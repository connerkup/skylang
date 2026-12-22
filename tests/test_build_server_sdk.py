"""End-to-end tests for PR 4: `skylang build` full-stack Node/Express server, HS256 JWT auth, and typed client.ts SDK."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.build import build_project
from skylang.cli import main as cli_main
from test_query_aggregates import AGGREGATE_SPEC
from test_query_joins import JOIN_SPEC

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

BATCH_CALC_Z = """module fleet.batch_calc

struct BatchLine {
  qty: i64
  unit_weight: i64
}

struct BatchSummary {
  total_qty: i64
  total_weight: i64
  overweight: bool
}

pub fn summarize_batch(lines_ptr: *BatchLine, lines_len: i64, weight_limit: i64) -> *BatchSummary
  requires lines_len >= 0 && lines_len <= 16 && weight_limit >= 1
  ensures result.total_qty >= 0 && result.total_weight >= 0
{
  let mut q: i64 = 0;
  let mut w: i64 = 0;
  for i in 0..lines_len
    invariant q >= 0 && q <= i * 1000 && w >= 0 && w <= i * 1000000
  {
    let mut lq: i64 = lines_ptr[i].qty;
    let mut lw: i64 = lines_ptr[i].unit_weight;
    if lq < 0 {
      lq = 0;
    }
    if lq > 1000 {
      lq = 1000;
    }
    if lw < 0 {
      lw = 0;
    }
    if lw > 1000 {
      lw = 1000;
    }
    q = q + lq;
    w = w + (lq * lw);
  }
  let out: *BatchSummary = mem_alloc(3);
  out.total_qty = q;
  out.total_weight = w;
  out.overweight = w > weight_limit;
  return out;
}

pub unbounded fn weighted_total(lines_ptr: *BatchLine, lines_len: i64) -> i64
  requires lines_len >= 0 && lines_len <= 16
  ensures result >= 0
{
  let mut i: i64 = 0;
  let mut total: i64 = 0;
  while i < lines_len {
    total = total + (lines_ptr[i].qty * lines_ptr[i].unit_weight);
    i = i + 1;
  }
  if total < 0 {
    return 0;
  }
  return total;
}
"""

SERVICE_LX = """system FleetService {
  principal Operator {
    userId: UUID
    tenantId: UUID
  }

  record BatchLine {
    qty: Int
    unit_weight: Int
  }

  record BatchSummary {
    total_qty: Int
    total_weight: Int
    overweight: Bool
  }

  forge BatchCalc from "./batch_calc.z" {
    fn summarize_batch(lines: List<BatchLine, 16>, weight_limit: Int) -> BatchSummary
      requires lines.length >= 0 && lines.length <= 16 && weight_limit >= 1
      ensures result.total_qty >= 0 && result.total_weight >= 0

    unbounded fn weighted_total(lines: List<BatchLine, 16>) -> Int
      requires lines.length >= 0 && lines.length <= 16
      ensures result >= 0
  }

  entity Manifest {
    id: UUID
    tenantId: UUID
    totalQty: Int
    totalWeight: Int
    overweight: Bool

    invariant NonNegQty: totalQty >= 0
    invariant NonNegWeight: totalWeight >= 0
  }

  store Db: Relational<Manifest>
  stream Events: EventQueue<Manifest>

  policy TenantIsolation on Manifest: actor.tenantId == row.tenantId

  contract CreateManifest(
    requestId: UUID,
    actor: Operator,
    tenantId: UUID,
    lines: List<BatchLine, 16>,
    weightLimit: Int
  ) {
    guarantee: ExactlyOnce, Atomic
    idempotency: requestId

    onExecute {
      ensure weightLimit >= 1 else reject("BAD_LIMIT")
      ensure lines.length >= 0 && lines.length <= 16 else reject("BAD_LEN")
      ensure actor.tenantId == tenantId else reject("TENANT_MISMATCH")

      let summary = BatchCalc.summarize_batch(lines, weightLimit)
      m = Manifest(
        id: UUID.generate(),
        tenantId: tenantId,
        totalQty: summary.total_qty,
        totalWeight: summary.total_weight,
        overweight: summary.overweight
      )
      Db.save(m)
      Events.emit(m)
    }
  }

  query ListTenantManifests(actor: Operator, tenantId: UUID) -> List<Manifest, 25> {
    ensure actor.tenantId == tenantId else reject("TENANT_MISMATCH")
    rows = Db.where(Manifest, row => row.tenantId == tenantId, limit: 25)
    return rows
  }
}
"""


def test_skylang_build_emits_server_sdk_and_runs_e2e(tmp_path: Path):
    proj = tmp_path / "fleet_proj"
    proj.mkdir()
    (proj / "batch_calc.z").write_text(BATCH_CALC_Z, encoding="utf-8")
    (proj / "main.lx").write_text(SERVICE_LX, encoding="utf-8")

    out_dir = tmp_path / "dist_out"
    rc = cli_main(["build", str(proj), "--out", str(out_dir)])
    assert rc == 0

    expected_files = [
        "server.ts",
        "client.ts",
        "routers.ts",
        "auth.ts",
        "infrastructure.ts",
        "migrate.ts",
        "outbox_worker.ts",
        "schema.sql",
        "migrations/0001_initial.sql",
        "openapi.json",
        "Dockerfile",
        "package.json",
        "tsconfig.json",
        "wasm/BatchCalc.wasm",
        "build_manifest.json",
    ]
    for rel in expected_files:
        assert (out_dir / rel).is_file(), f"missing built file {rel}"

    wasm_bytes = (out_dir / "wasm" / "BatchCalc.wasm").read_bytes()
    assert wasm_bytes[:4] == b"\x00asm"

    client_src = (out_dir / "client.ts").read_text(encoding="utf-8")
    assert "express" not in client_src
    assert "knex" not in client_src

    # Copy to TSCHECK/generated/build_sdk_test for full tsc --noEmit + live HTTP/JWT execution
    gen_dir = TSCHECK / "generated" / "build_sdk_test"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    shutil.copytree(out_dir, gen_dir)

    # Typecheck emitted build against tooling/tscheck node_modules
    (gen_dir / "tsconfig.tscheck.json").write_text(
        json.dumps(
            {
                "extends": "../../tsconfig.json",
                "compilerOptions": {"noEmit": True},
                "include": [
                    "server.ts",
                    "client.ts",
                    "routers.ts",
                    "auth.ts",
                    "migrate.ts",
                    "outbox_worker.ts",
                    "infrastructure.ts",
                ],
            }
        ),
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    subprocess.run(
        [npx_bin, "--prefix", str(TSCHECK), "tsc", "-p", str(gen_dir / "tsconfig.tscheck.json")],
        check=True,
        capture_output=True,
        text=True,
    )

    # Swap infrastructure.ts to memory_runtime.ts so we can boot real HTTP server + JWT auth without Postgres
    (gen_dir / "infrastructure.ts").write_text(
        'export * from "../../memory_runtime";\n'
        'import * as mem from "../../memory_runtime";\n'
        "export const db = mem.db;\n"
        "export const eventQueue = mem.eventQueue;\n",
        encoding="utf-8",
    )

    driver = '''import * as http from "node:http";
import { resetMemoryDb } from "../../memory_runtime";
import { createApp, signJwtHs256 } from "./server";
import { createClient, createBatchCalcWasm, isCreateManifestReject, SkyLangApiError } from "./client";

async function main() {
  resetMemoryDb();
  const secret = "test-jwt-secret-v03";
  const app = createApp({ jwtSecret: secret });
  const srv = http.createServer(app);
  await new Promise<void>((resolve) => srv.listen(0, "127.0.0.1", () => resolve()));
  const addr = srv.address() as { port: number };
  const baseUrl = `http://127.0.0.1:${addr.port}`;

  const tenantA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const tenantB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  const userA = "11111111-1111-4111-8111-111111111111";

  let currentToken: string | null = null;
  const client = createClient({
    baseUrl,
    getToken: () => currentToken,
  });

  try {
    const health = await client.health();
    if (!health.ok || health.system !== "FleetService") {
      throw new Error("health check failed: " + JSON.stringify(health));
    }
    const spec = await client.openapi();
    if (!spec.paths || !spec.paths["/createmanifest"]) {
      throw new Error("openapi missing paths");
    }

    // 1. Unauthenticated request -> 401
    let unauthStatus = 0;
    try {
      await client.createManifest({
        requestId: "99999999-9999-4999-8999-999999999999",
        tenantId: tenantA,
        lines: [{ qty: 2, unit_weight: 10 }],
        weightLimit: 100,
      });
    } catch (e) {
      if (e instanceof SkyLangApiError) unauthStatus = e.status;
    }
    if (unauthStatus !== 401) throw new Error("expected 401 without JWT, got " + unauthStatus);

    // 2. Tampered JWT -> 401
    currentToken = signJwtHs256({ userId: userA, tenantId: tenantA }, "wrong-secret");
    let badSigStatus = 0;
    try {
      await client.createManifest({
        requestId: "88888888-8888-4888-8888-888888888888",
        tenantId: tenantA,
        lines: [{ qty: 2, unit_weight: 10 }],
        weightLimit: 100,
      });
    } catch (e) {
      if (e instanceof SkyLangApiError) badSigStatus = e.status;
    }
    if (badSigStatus !== 401) throw new Error("expected 401 on bad JWT sig, got " + badSigStatus);

    // 3. Valid JWT for Tenant A + spoofed actor in raw body (server must overwrite from JWT and succeed for Tenant A)
    const tokenA = signJwtHs256({ userId: userA, tenantId: tenantA }, secret);
    const spoofRes = await fetch(`${baseUrl}/createmanifest`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${tokenA}`,
      },
      body: JSON.stringify({
        requestId: "77777777-7777-4777-8777-777777777777",
        actor: { userId: userA, tenantId: tenantB },
        tenantId: tenantA,
        lines: [{ qty: 3, unit_weight: 10 }, { qty: 5, unit_weight: 20 }],
        weightLimit: 100,
      }),
    });
    const spoofBody = await spoofRes.json();
    if (spoofRes.status !== 200) throw new Error("expected 200 when JWT is TenantA, got " + spoofRes.status + " " + JSON.stringify(spoofBody));

    // 4. Cross-tenant attempt with TenantA JWT -> rejected by TenantA != TenantB check
    currentToken = tokenA;
    let crossStatus = 0;
    try {
      await client.createManifest({
        requestId: "66666666-6666-4666-8666-666666666666",
        tenantId: tenantB,
        lines: [{ qty: 1, unit_weight: 10 }],
        weightLimit: 50,
      });
    } catch (e) {
      if (isCreateManifestReject(e) && e.code === "TENANT_MISMATCH") crossStatus = e.status;
    }
    if (crossStatus < 400) throw new Error("expected cross-tenant rejection, got " + crossStatus);

    // 5. Protected GET query via SDK
    const listRows = await client.listTenantManifests({ tenantId: tenantA });
    if (!Array.isArray(listRows) || listRows.length !== 1 || listRows[0].total_weight !== 130) {
      throw new Error("unexpected query rows: " + JSON.stringify(listRows));
    }

    // 6. Browser-callable Wasm export from client.ts
    const wasm = createBatchCalcWasm();
    const summary = wasm.summarize_batch([{ qty: 3, unit_weight: 10 }, { qty: 5, unit_weight: 20 }], 100);
    const wtotal = wasm.weighted_total([{ qty: 3, unit_weight: 10 }, { qty: 5, unit_weight: 20 }]);
    if (summary.total_qty !== 8 || summary.total_weight !== 130 || summary.overweight !== true || wtotal !== 130) {
      throw new Error("client wasm mismatch: " + JSON.stringify({ summary, wtotal }));
    }

    console.log(JSON.stringify({ ok: true, summary, wtotal, rowCount: listRows.length }));
  } finally {
    srv.close();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    (gen_dir / "driver.ts").write_text(driver, encoding="utf-8")
    proc = subprocess.run(
        [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "driver.ts")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"driver failed:\n{proc.stdout}\n{proc.stderr}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload == {
        "ok": True,
        "summary": {"total_qty": 8, "total_weight": 130, "overweight": True},
        "wtotal": 130,
        "rowCount": 1,
    }


@pytest.mark.parametrize(
    ("example", "consumer", "wrong_access", "wrong_field"),
    [
        (
            "grid_control_tower",
            """import { createClient, isRegisterSKUReject, RegisterSKURejectCode } from "./client";

const client = createClient({ baseUrl: "https://example.test" });
async function main() {
  const sku = await client.registerSKU({
    requestId: "request", skuId: "sku", skuCode: "GRID", partClass: "part",
    unitWeightKg: 10, maxCrateKg: 100, unitPrice: 500, tierDiscountBps: 100,
  });
  const weight: number = sku.unit_weight_kg;
  const lots = await client.listClearedLots({ targetOrgId: "org" });
  const inspected: number | null = lots[0].inspected_at;
  return { weight, inspected };
}

main().catch((error: unknown) => {
  if (isRegisterSKUReject(error)) {
    const code: RegisterSKURejectCode = error.code;
    const status: number = error.status;
    return { code, status };
  }
  throw error;
});
""",
            "sku.unitWeightKg",
            "unitWeightKg",
        ),
        (
            "polyglot_control_plane",
            """import { createClient, WorkflowRunStatus } from "./client";

const client = createClient({ baseUrl: "https://example.test" });
async function main() {
  const input = { acct_id: "account", amount: 100, bps: 10 };
  const settled = await client.settleClearing(input);
  const outcome: "settled" | "held" = settled.outcome;
  const result: null = settled.result;
  const drained: null = await client.drainReserve({ acct_id: "account", steps: 0 });
  const sent = await client.sendClearingIngress({ type: "Ping" });
  const eventType: "Ping" = sent.eventType;
  const started = await client.runSettlementSaga(input);
  const status = await client.getWorkflowRun(started.runId);
  const run: WorkflowRunStatus = status.run;
  const callResults: Record<string, unknown> = run.step_results;
  const stepIndex: number = status.steps[0].step_index;
  const resumed: number = (await client.resumeWorkflows()).resumed;
  return { outcome, result, drained, eventType, callResults, stepIndex, resumed };
}
""",
            "run.completedSteps",
            "completedSteps",
        ),
    ],
    ids=["grid_control_tower", "polyglot_control_plane"],
)
def test_example_client_response_types(
    tmp_path: Path, example: str, consumer: str, wrong_access: str, wrong_field: str
):
    result = build_project(ROOT / "examples" / example, tmp_path)
    assert not result.halted, result.diagnostics
    assert "Promise<any>" not in (tmp_path / "client.ts").read_text(encoding="utf-8")

    source = tmp_path / "consumer.ts"
    source.write_text(consumer, encoding="utf-8")
    checked = _typecheck_client(source)
    assert checked.returncode == 0, checked.stdout + checked.stderr

    source.write_text(consumer.replace("  return {", f"  {wrong_access};\n  return {{", 1), encoding="utf-8")
    checked = _typecheck_client(source)
    assert checked.returncode != 0
    assert f"Property '{wrong_field}' does not exist" in checked.stdout


def _typecheck_client(source: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([
        "node",
        str(TSCHECK / "node_modules" / "typescript" / "bin" / "tsc"),
        "--strict",
        "--noEmit",
        "--target", "ES2022",
        "--types", "node",
        "--typeRoots", str(TSCHECK / "node_modules" / "@types"),
        "--skipLibCheck",
        str(source),
    ], capture_output=True, text=True)


@pytest.mark.parametrize(
    ("spec", "consumer"),
    [
        (
            JOIN_SPEC,
            """import { createClient } from "./client";
const client = createClient({ baseUrl: "https://example.test" });
async function main() {
  const [row] = await client.findOrders({});
  const fk: string = row.customer;
  const note: string | undefined = row.included?.customer?.private_note;
  const backup: boolean | undefined = row.included?.backup?.enabled;
  // @ts-expect-error the included row can be missing or null
  row.included?.customer.private_note;
  // @ts-expect-error only declared include fields exist
  row.included?.tenantId;
  // @ts-expect-error entities use wire field names
  row.included?.customer?.privateNote;
  return { fk, note, backup };
}
""",
        ),
        (
            JOIN_SPEC.replace("List<JoinOrder, 4>", "Page<JoinOrder, 4>").replace(
                "include: [customer, backup]", "include: [customer], order_by: [id asc]",
            ),
            """import { createClient, isFindOrdersReject, FindOrdersRejectCode } from "./client";
const client = createClient({ baseUrl: "https://example.test" });
async function main() {
  const first = await client.findOrders({ limit: 2 });
  const next: string | null = first.next_cursor;
  const page = await client.findOrders({ cursor: next ?? undefined });
  const note: string | undefined = page.items[0].included?.customer?.private_note;
  // @ts-expect-error the base FK was not included on the page
  page.items[0].included?.backup;
  // @ts-expect-error the response is a page object
  page.length;
  // @ts-expect-error a cursor must be a string
  await client.findOrders({ cursor: 123 });
  // @ts-expect-error a limit must be numeric
  await client.findOrders({ limit: "2" });
  return note;
}
function reject(error: unknown) {
  if (isFindOrdersReject(error)) {
    const code: FindOrdersRejectCode = error.code;
    const cursor: "INVALID_CURSOR" = code;
    return cursor;
  }
}
""",
        ),
        (
            AGGREGATE_SPEC,
            """import { createClient, isGroupEntriesReject, GroupEntriesRejectCode } from "./client";
const client = createClient({ baseUrl: "https://example.test" });
async function main() {
  const count: number = await client.countEntries({});
  const sum: number = await client.sumEntries({});
  const min: number | null = await client.minEntries({});
  const max: number | null = await client.maxEntries({});
  const [group] = await client.groupEntries({});
  const key: string = group.key;
  const groupCount: number = group.count;
  const groupSum: number = group.sum;
  // @ts-expect-error scalar aggregates have no fields
  count.total;
  // @ts-expect-error extrema can be null
  const nonNull: number = await client.maxEntries({});
  // @ts-expect-error group rows have only key, count, and sum
  group.category;
  return { count, sum, min, max, key, groupCount, groupSum };
}
function reject(error: unknown) {
  if (isGroupEntriesReject(error)) {
    const code: GroupEntriesRejectCode = error.code;
    const overflow: "AGGREGATE_OVERFLOW" = code;
    return overflow;
  }
}
""",
        ),
    ],
    ids=["include", "page-with-include", "aggregates"],
)
def test_query_client_response_types(tmp_path: Path, spec: str, consumer: str):
    source = tmp_path / "main.lx"
    source.write_text(spec, encoding="utf-8")
    out = tmp_path / "dist"
    result = build_project(source, out, use_cache=False)
    assert not result.halted, result.diagnostics
    consumer_path = out / "consumer.ts"
    consumer_path.write_text(consumer, encoding="utf-8")
    checked = _typecheck_client(consumer_path)
    assert checked.returncode == 0, checked.stdout + checked.stderr
