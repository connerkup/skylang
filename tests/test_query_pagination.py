"""Compiler coverage for ordered queries and cursor pages."""

import json

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.repair import build_check_repair
from test_query_joins import JOIN_SPEC


PAGE_SPEC = """system Timeline {
  principal User {
    tenantId: UUID
  }
  entity Entry {
    id: UUID
    tenantId: UUID
    postedAt: Timestamp
    priority: Optional<Int>
    index(postedAt, priority)
  }
  store Db: Relational<Entry>
  policy EntriesRead on Entry: row.tenantId == actor.tenantId

  query ListEntries(requester: User) -> Page<Entry, 3> ensures result.items.length <= 3 {
    rows = Db.where(Entry, row => row.tenantId == requester.tenantId, order_by: [postedAt asc, id desc])
    return rows
  }
}
"""


@pytest.mark.parametrize(
    ("index", "order", "message", "hint"),
    [
        ("", "postedAt asc, id desc", "Entry.postedAt is not indexed", "index(postedAt)"),
        ("index(postedAt, priority)", "postedAt asc", "last order_by field Entry.postedAt must be unique", "id asc"),
        ("unique(postedAt, priority)", "postedAt asc", "last order_by field Entry.postedAt must be unique", "id asc"),
        ("index(postedAt) unique(postedAt) where row.priority.isNone", "postedAt asc",
         "last order_by field Entry.postedAt must be unique", "id asc"),
    ],
)
def test_invalid_order_keys_have_repair_hints(index, order, message, hint):
    spec = PAGE_SPEC.replace("index(postedAt, priority)", index).replace("postedAt asc, id desc", order)
    result = compile_source(spec, run_surfaces=False, use_cache=False)
    assert result.halted
    repair = build_check_repair(result)
    assert repair["schema"] == "skylang.repair.v1"
    assert any(message in item["message"] and hint in item["hint"] for item in repair["items"]), repair


def test_page_emits_order_lookahead_and_typed_client(tmp_path):
    src = tmp_path / "main.lx"
    src.write_text(
        PAGE_SPEC.replace("requester: User", "requester: User, entryId: UUID, label: Optional<String>"),
        encoding="utf-8",
    )
    out = tmp_path / "dist"
    result = build_project(src, out, use_cache=False)
    assert not result.halted, result.diagnostics
    runtime = (out / "routers.ts").read_text(encoding="utf-8")
    assert '.where("tenant_id", "=", requester.tenantId).orderBy("posted_at", "asc").orderBy("id", "desc")' in runtime
    assert '$pageQuery.limit($limit + 1)' in runtime
    assert 'return { status: 200, body: { items: rows, next_cursor: $nextCursor } }' in runtime
    client = (out / "client.ts").read_text(encoding="utf-8")
    assert "cursor?: string;" in client and "limit?: number;" in client
    assert "Promise<{ items: Array<Entry>; next_cursor: string | null }>" in client
    spec = json.loads((out / "openapi.json").read_text(encoding="utf-8"))
    endpoint = spec["paths"]["/listentries"]["get"]
    assert [(param["name"], param["required"], param["schema"]["type"]) for param in endpoint["parameters"]] == [
        ("entryId", True, "string"), ("label", False, "string"),
        ("cursor", False, "string"), ("limit", False, "integer"),
    ]
    response = endpoint["responses"]["200"]["content"]["application/json"]["schema"]
    assert response == {"$ref": "#/components/schemas/ListEntries.Response"}
    schemas = spec["components"]["schemas"]
    page = schemas["ListEntries.Response"]
    assert page["required"] == ["items", "next_cursor"]
    assert page["properties"] == {
        "items": {"type": "array", "maxItems": 3, "items": {"$ref": "#/components/schemas/Entry"}},
        "next_cursor": {"type": "string", "nullable": True},
    }
    assert schemas["Entry"]["properties"]["posted_at"] == {"type": "integer", "format": "int64"}
    errors = endpoint["responses"]["400"]["content"]["application/json"]["examples"]
    assert errors == {"INVALID_CURSOR": {"value": {"error": "INVALID_CURSOR"}}}


def test_ordered_list_accepts_unique_key_without_pagination():
    spec = PAGE_SPEC.replace("Page<Entry, 3> ensures result.items.length <= 3", "List<Entry, 3>")
    spec = spec.replace("index(postedAt, priority)", "unique(postedAt)")
    spec = spec.replace("order_by: [postedAt asc, id desc]", "limit: 3, order_by: [postedAt desc]")
    result = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics
    runtime = result.emissions["typescript"]
    assert '.orderBy("posted_at", "desc").limit(3)' in runtime
    assert "$decodePageCursor" not in runtime


def test_page_can_order_the_base_row_of_an_included_query():
    spec = JOIN_SPEC.replace("List<JoinOrder, 4>", "Page<JoinOrder, 4>")
    spec = spec.replace(
        "include: [customer, backup])",
        "include: [customer], order_by: [id asc])\n"
        "    unused = Db.where(JoinOrder, row => row.tenantId == requester.tenantId, limit: 4, include: [backup])",
    )
    result = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics
    runtime = result.emissions["typescript"]
    assert '.orderBy("$base.id", "asc")' in runtime
    assert 'items: $project(rows), next_cursor: $nextCursor' in runtime
    schemas = json.loads(result.emissions["openapi"])["components"]["schemas"]
    row = schemas["FindOrders.Response"]["properties"]["items"]["items"]
    assert list(row["allOf"][1]["properties"]["included"]["properties"]) == ["customer"]


def test_page_keyword_still_allows_a_record_named_page():
    result = compile_source("""system Records {
  record Page { value: Int }
  query Read(p: Page) -> Page { return p }
}""", run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics


def test_page_requires_order_and_preserves_the_read_policy_proof():
    unordered = compile_source(PAGE_SPEC.replace(", order_by: [postedAt asc, id desc]", ""),
                               run_surfaces=False, use_cache=False)
    assert unordered.halted
    assert any("must return one ordered Db.where binding" in item["message"] for item in unordered.diagnostics)
    unscoped = compile_source(PAGE_SPEC.replace("row.tenantId == requester.tenantId", "row.id == row.id"),
                              run_surfaces=False, use_cache=False)
    assert unscoped.halted
    assert any(ob.invariant == "policy.EntriesRead" and ob.status == "sat" for ob in unscoped.verify.obligations)
    no_z3 = compile_source(PAGE_SPEC, run_surfaces=False, use_cache=False, no_z3=True)
    assert no_z3.halted
    assert any(ob.invariant == "query.order_by" and ob.status == "needs_z3" for ob in no_z3.verify.obligations)
