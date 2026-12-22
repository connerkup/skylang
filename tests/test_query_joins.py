"""Compiler coverage for policy-checked FK query includes."""

import json

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.repair import build_check_repair


JOIN_SPEC = """system JoinedOrders {
  principal User {
    tenantId: UUID
  }
  entity JoinCustomer {
    id: UUID
    tenantId: UUID
    enabled: Bool
    privateNote: String
  }
  entity JoinOrder {
    id: UUID
    tenantId: UUID
    customer: ref<JoinCustomer>
    backup: Optional<ref<JoinCustomer>>
  }
  store Db: Relational<JoinOrder, JoinCustomer>

  policy OrdersRead on read JoinOrder: row.tenantId == actor.tenantId
  policy SameTenant on read JoinCustomer: row.tenantId == actor.tenantId
  policy Enabled on JoinCustomer: if row.enabled then true else false
  policy IgnoreWrites on create JoinCustomer: false

  query FindOrders(requester: User) -> List<JoinOrder, 4> {
    rows = Db.where(JoinOrder, order => order.tenantId == requester.tenantId, limit: 4, include: [customer, backup])
    return rows
  }
}
"""


def test_multiple_includes_prove_and_emit_target_read_policies():
    res = compile_source(JOIN_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (res.diagnostics, res.verify.obligations)
    policies = [
        (ob.entity, ob.invariant, ob.status)
        for ob in res.verify.obligations if ob.invariant.startswith("policy.")
    ]
    assert policies.count(("JoinOrder", "policy.OrdersRead", "unsat")) == 1
    assert policies.count(("JoinCustomer", "policy.SameTenant", "unsat")) == 2
    assert policies.count(("JoinCustomer", "policy.Enabled", "unsat")) == 2
    assert len(policies) == 5
    ts = res.emissions["typescript"]
    assert '.leftJoin({ $join0: "joincustomers" }, function (this: any) { this.on("$base.customer", "$join0.id")' in ts
    assert '.leftJoin({ $join1: "joincustomers" }, function (this: any) { this.on("$base.backup", "$join1.id")' in ts
    assert '.where("$base.tenant_id", "=", requester.tenantId).limit(4)' in ts
    assert 'IS NOT DISTINCT FROM' in ts
    assert '["$join0.tenant_id", (requester.tenantId ?? null)]' in ts
    assert "((row.enabled) ? (true) : (false)) === true" in ts


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ("unknown", "is unknown"),
        ("tenantId", "is not an FK"),
        ("customer.tenantId", "depth cannot exceed 1"),
        ("customer: [tenantId]", "depth cannot exceed 1"),
        ("customer[tenantId]", "depth cannot exceed 1"),
    ],
)
def test_invalid_includes_have_repair_hints(fields, message):
    spec = JOIN_SPEC.replace("[customer, backup]", f"[{fields}]")
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert res.halted
    repair = build_check_repair(res)
    assert repair["schema"] == "skylang.repair.v1"
    assert any(message in item["message"] and "include: [field]" in item["hint"] for item in repair["items"])


def test_target_read_policy_requires_principal_even_without_base_policy():
    spec = JOIN_SPEC.replace("  policy OrdersRead on read JoinOrder: row.tenantId == actor.tenantId\n", "")
    spec = spec.replace("requester: User", "tenantId: UUID").replace("requester.tenantId", "tenantId")
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert res.halted
    assert any("including JoinCustomer requires a principal parameter" in d["message"] for d in res.diagnostics)


def test_join_projection_uses_declared_fields_over_optional_accessors():
    spec = JOIN_SPEC.replace("enabled", "isSome")
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not res.halted, (res.diagnostics, res.verify.obligations)
    assert "((row.is_some) ? (true) : (false)) === true" in res.emissions["typescript"]


def test_join_policy_safety_is_verified():
    spec = JOIN_SPEC.replace("if row.enabled then true else false", "row.enabled && 1 / 0 == 1")
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert res.halted
    assert any(ob.invariant == "division_by_zero" and ob.status == "sat" for ob in res.verify.obligations)


def test_includes_require_z3():
    res = compile_source(JOIN_SPEC, run_surfaces=False, use_cache=False, no_z3=True)
    assert res.halted
    assert any(ob.invariant == "query.include" and ob.status == "needs_z3" for ob in res.verify.obligations)


def test_build_describes_nullable_joined_rows(tmp_path):
    src = tmp_path / "main.lx"
    src.write_text(JOIN_SPEC, encoding="utf-8")
    out = tmp_path / "dist"
    res = build_project(src, out, use_cache=False)
    assert not res.halted, res.diagnostics
    assert (
        "Promise<Array<JoinOrder & { included?: { customer?: JoinCustomer | null; backup?: JoinCustomer | null } }>>"
        in (out / "client.ts").read_text(encoding="utf-8")
    )
    spec = json.loads((out / "openapi.json").read_text(encoding="utf-8"))
    endpoint = spec["paths"]["/findorders"]["get"]
    assert endpoint["parameters"] == []
    response = endpoint["responses"]["200"]["content"]["application/json"]["schema"]
    assert response == {"$ref": "#/components/schemas/FindOrders.Response"}
    schemas = spec["components"]["schemas"]
    result = schemas["FindOrders.Response"]
    assert result["type"] == "array" and result["maxItems"] == 4
    base, projection = result["items"]["allOf"]
    assert base == {"$ref": "#/components/schemas/JoinOrder"}
    assert schemas["JoinOrder"]["properties"]["customer"]["format"] == "uuid"
    assert "required" not in projection
    included = projection["properties"]["included"]
    assert "required" not in included
    assert included["additionalProperties"] is False
    target = {"anyOf": [
        {"$ref": "#/components/schemas/JoinCustomer"},
        {"type": "object", "nullable": True, "enum": [None]},
    ]}
    assert included["properties"] == {"customer": target, "backup": target}
    assert schemas["JoinCustomer"]["properties"]["private_note"] == {"type": "string"}
