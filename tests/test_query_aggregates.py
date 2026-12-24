"""Compiler coverage for policy-checked Loom aggregates."""

import json

import pytest

from skylang.loom.compile import compile_source


AGGREGATE_SPEC = """system Ledger {
  principal User { tenantId: UUID }
  entity Entry { id: UUID tenantId: UUID category: String amount: Quantity }
  record Totals { key: String count: Int sum: Quantity }
  store Db: Relational<Entry>
  policy TenantRead on Entry: row.tenantId == actor.tenantId

  query CountEntries(requester: User) -> Int {
    total = Db.count(Entry, row => row.tenantId == requester.tenantId)
    return total
  }
  query SumEntries(requester: User) -> Quantity {
    total = Db.sum(Entry, entry => entry.amount, row => row.tenantId == requester.tenantId)
    return total
  }
  query MinEntries(requester: User) -> Optional<Quantity> {
    lowest = Db.min(Entry, row => row.amount, row => row.tenantId == requester.tenantId)
    return lowest
  }
  query MaxEntries(requester: User) -> Optional<Quantity> {
    highest = Db.max(Entry, row => row.amount, row => row.tenantId == requester.tenantId)
    return highest
  }
  query GroupEntries(requester: User) -> List<Totals, 2> ensures result.length <= 2 {
    groups = Db.group(Entry, row => row.tenantId == requester.tenantId, by: row.category, limit: 2, count: true, sum: row.amount)
    return groups
  }
}
"""


def _compile(source=AGGREGATE_SPEC, **kwargs):
    return compile_source(source, run_surfaces=False, use_cache=False, **kwargs)


def test_aggregates_emit_policy_scoped_bigint_sql_and_bounded_grouping():
    result = _compile()
    assert not result.halted, (result.diagnostics, result.verify.obligations)
    policies = [ob for ob in result.verify.obligations if ob.invariant == "policy.TenantRead"]
    assert len(policies) == 5 and all(ob.status == "unsat" for ob in policies)
    runtime = result.emissions["typescript"]
    assert runtime.count('["tenant_id", requester.tenantId]') == 5
    assert "count(*)::text" in runtime
    assert "coalesce(sum(??::bigint), 0)::text" in runtime
    assert "min(??::bigint)::text" in runtime and "max(??::bigint)::text" in runtime
    assert ".min === null ? null :" in runtime and ".max === null ? null :" in runtime
    assert '.groupBy("entrys.category").orderBy("entrys.category").limit(2)' in runtime
    assert 'new HttpError(400, "AGGREGATE_OVERFLOW")' in runtime


def test_currency_aggregates_use_exact_minor_units():
    source = AGGREGATE_SPEC.replace("amount: Quantity", "amount: Optional<Currency(USD)>")
    source = source.replace("sum: Quantity", "sum: Currency(USD)").replace("-> Quantity", "-> Currency(USD)")
    source = source.replace("Optional<Quantity>", "Optional<Currency(USD)>")
    result = _compile(source)
    assert not result.halted, result.diagnostics
    assert "coalesce(sum((?? * 100)::bigint), 0)::text" in result.emissions["typescript"]


def test_openapi_describes_aggregate_responses_and_overflow():
    source = AGGREGATE_SPEC.replace("category: String", "category: Bool")
    result = _compile(source.replace("key: String", "key: Bool"))
    assert not result.halted, result.diagnostics
    spec = json.loads(result.emissions["openapi"])
    schemas = spec["components"]["schemas"]
    for method, schema in {
        "Count": {"type": "integer"},
        "Sum": {"type": "integer", "format": "int64"},
        "Min": {"type": "integer", "format": "int64", "nullable": True},
        "Max": {"type": "integer", "format": "int64", "nullable": True},
        "Group": {"type": "array", "maxItems": 2, "items": {"$ref": "#/components/schemas/Totals"}},
    }.items():
        name = f"{method}Entries"
        endpoint = spec["paths"][f"/{name.lower()}"]["get"]
        assert endpoint["parameters"] == []
        response = endpoint["responses"]["200"]["content"]["application/json"]["schema"]
        assert response == {"$ref": f"#/components/schemas/{name}.Response"}
        assert schemas[f"{name}.Response"] == schema
        errors = endpoint["responses"]["400"]["content"]["application/json"]["examples"]
        assert errors == {"AGGREGATE_OVERFLOW": {"value": {"error": "AGGREGATE_OVERFLOW"}}}
    assert schemas["Totals"]["required"] == ["key", "count", "sum"]
    assert schemas["Totals"]["properties"] == {
        "key": {"type": "boolean"},
        "count": {"type": "integer"},
        "sum": {"type": "integer", "format": "int64"},
    }


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("CountEntries(requester: User)", "CountEntries()", "requires a principal parameter"),
        ("policy TenantRead on Entry: row.tenantId == actor.tenantId", "", "requires a read policy"),
        ("policy TenantRead on Entry", "policy TenantRead on create Entry", "requires a read policy"),
        ("entry => entry.amount", "entry => entry.missing", "unknown field Entry.missing"),
        ("by: row.category", "by: row.missing", "unknown field Entry.missing"),
        ("entry => entry.amount", "entry => entry.category", "requires a numeric field"),
        ("by: row.category, limit: 2", "by: row.category, limit: 3", "N equal to its limit"),
        ("by: row.category, limit: 2", "by: row.category, limit: 33", "Db.group limit must be an integer in 1..32"),
        ("key: String count: Int", "key: Bool count: Int", "requires key: String"),
    ],
)
def test_aggregate_type_and_policy_diagnostics(old, new, message):
    result = _compile(AGGREGATE_SPEC.replace(old, new))
    assert result.halted
    assert any(message in diagnostic["message"] for diagnostic in result.diagnostics), result.diagnostics


def test_aggregate_predicate_must_imply_every_read_policy():
    source = AGGREGATE_SPEC.replace(
        "policy TenantRead on Entry: row.tenantId == actor.tenantId",
        'policy TenantRead on Entry: row.tenantId == actor.tenantId\n'
        '  policy CategoryRead on read Entry: row.category != "private"',
    )
    result = _compile(source)
    assert result.halted
    rejected = [ob for ob in result.verify.obligations if ob.invariant == "policy.CategoryRead" and ob.status == "sat"]
    assert len(rejected) == 5
    scoped = _compile(source.replace(
        "row.tenantId == requester.tenantId", 'row.tenantId == requester.tenantId && row.category != "private"',
    ))
    assert not scoped.halted, (scoped.diagnostics, scoped.verify.obligations)


def test_aggregate_queries_fail_closed_without_z3():
    result = _compile(no_z3=True)
    assert result.halted
    assert sum(ob.invariant == "query.aggregate" and ob.status == "needs_z3" for ob in result.verify.obligations) == 5


@pytest.mark.parametrize("key_type", ["UUID", "ref<Zone>"])
def test_group_by_fk_ref_entity_accepts_uuid_and_ref_key(key_type):
    spec = f"""system ExposureLedger {{
  principal User {{ tenantId: UUID }}
  entity Zone {{ id: UUID code: String }}
  entity Policy {{ id: UUID tenantId: UUID zone_id: ref<Zone> tiv: Quantity }}
  record ZoneTotals {{ key: {key_type} count: Int sum: Quantity }}
  store Db: Relational<Zone, Policy>
  policy TenantRead on Policy: row.tenantId == actor.tenantId

  query GroupByZone(requester: User) -> List<ZoneTotals, 4> ensures result.length <= 4 {{
    groups = Db.group(Policy, row => row.tenantId == requester.tenantId, by: row.zone_id, limit: 4, count: true, sum: row.tiv)
    return groups
  }}
}}
"""
    res = _compile(spec)
    assert not res.halted, res.diagnostics
    runtime = res.emissions["typescript"]
    assert '.groupBy("policys.zone_id").orderBy("policys.zone_id").limit(4)' in runtime


def test_group_by_fk_ref_entity_rejects_mismatched_key_type():
    spec = """system ExposureLedger {
  principal User { tenantId: UUID }
  entity Zone { id: UUID code: String }
  entity Policy { id: UUID tenantId: UUID zone_id: ref<Zone> tiv: Quantity }
  record ZoneTotals { key: String count: Int sum: Quantity }
  store Db: Relational<Zone, Policy>
  policy TenantRead on Policy: row.tenantId == actor.tenantId

  query GroupByZone(requester: User) -> List<ZoneTotals, 4> ensures result.length <= 4 {
    groups = Db.group(Policy, row => row.tenantId == requester.tenantId, by: row.zone_id, limit: 4, count: true, sum: row.tiv)
    return groups
  }
}
"""
    res = _compile(spec)
    assert res.halted
    assert any("requires key: UUID (or Ref<Zone>)" in d["message"] for d in res.diagnostics), res.diagnostics
