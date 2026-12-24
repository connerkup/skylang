"""Durable fabric call steps through the generated workflow runtime."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project
from skylang.fabrics import FabricResolvedMeta
from skylang.loom.ast.nodes import FabricDecl, ForgeFnSig, Param, System
from skylang.loom.compile import compile_source
from skylang.loom.emitters.typescript import _emit_fabrics_for_system


TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"
SOURCE = """
system Payouts:
  record Receipt:
    id: UUID
    valid: Bool

  fabric Payments (python) from "payments.py" breaker_failures 6:
    effect fn charge(payoutId: UUID, mode: Int) -> Receipt ensures result.valid
    fn receiptId(receipt: Receipt) -> UUID

  entity Payout:
    id: UUID
    receipt: UUID
    released: Bool

  store Db: Relational<Payout>

  contract ReserveFunds(payoutId: UUID):
    guarantee: Atomic
    payout = Payout(id: payoutId, receipt: payoutId, released: false)

  contract ReleaseFunds(payoutId: UUID):
    guarantee: Atomic
    payout = Db.get(Payout, payoutId) else "MISSING"
    payout.released = true

  contract ConfirmPayout(payoutId: UUID, receiptId: UUID, reportedId: UUID):
    guarantee: Atomic
    require receiptId == reportedId else "RECEIPT_MISMATCH"
    payout = Db.get(Payout, payoutId) else "MISSING"
    payout.receipt = receiptId

  workflow Pay(payoutId: UUID, mode: Int):
    reserve: invoke ReserveFunds(payoutId: payoutId) compensate ReleaseFunds(payoutId: payoutId)
    charge: call Payments.charge(mode: mode, payoutId: payoutId) -> receipt retries 3 timeout 300
    identify: call Payments.receiptId(receipt: receipt) -> receiptId
    confirm: invoke ConfirmPayout(payoutId: payoutId, receiptId: receiptId, reportedId: receipt.id)
"""

FABRIC = '''
import json
import os
from pathlib import Path
import time
from uuid import uuid4

def charge(payoutId: str, mode: int) -> dict:
    key = os.environ["SKYLANG_IDEMPOTENCY_KEY"]
    ledger = Path(os.environ["PAYOUT_LEDGER"])
    entries = json.loads(ledger.read_text()) if ledger.exists() else {}
    entry = entries.setdefault(key, {"attempts": 0, "charges": 0})
    entry["attempts"] += 1
    if (mode == 1 and entry["attempts"] <= 2) or mode == 4:
        ledger.write_text(json.dumps(entries))
        raise RuntimeError("transient failure")
    if mode == 5:
        ledger.write_text(json.dumps(entries))
        return b"invalid receipt"
    if "receipt" not in entry:
        entry["receipt"] = {"id": str(uuid4()), "valid": mode != 2}
        entry["charges"] += int(mode != 2)
    ledger.write_text(json.dumps(entries))
    if mode == 3 and entry["attempts"] == 1:
        time.sleep(2)
    return entry["receipt"]

def receiptId(receipt: dict) -> str:
    return receipt["id"]
'''


@pytest.fixture
def project(tmp_path):
    (tmp_path / "main.lx").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "payments.py").write_text(FABRIC, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("original", "replacement", "code"),
    [
        ("mode: mode, payoutId:", "amount: mode, payoutId:", "LXF001"),
        ("mode: mode, payoutId:", "mode: mode, mode: mode, payoutId:", "LXF001"),
        ("mode: mode, payoutId:", "mode: payoutId, payoutId:", "LXF001"),
        ("mode: mode, payoutId:", "mode: receiptId, payoutId:", "LXF001"),
        ("call Payments.charge", "call ConfirmPayout", "LXF001"),
        ("call Payments.charge", "call Payments.missing", "LXF001"),
        ("reportedId: receipt.id", "reportedId: receipt.valid", "LXR001"),
        ("reportedId: receipt.id", "reportedId: receipt.missing", "LXR001"),
        ("-> receipt retries", "-> mode retries", "LXF001"),
    ],
)
def test_workflow_rejects_invalid_calls(project, original, replacement, code):
    result = compile_source(SOURCE.replace(original, replacement), source_dir=project, use_cache=False)
    assert result.halted
    assert any(d["code"] == code for d in result.diagnostics), result.diagnostics


def test_workflow_effect_remains_forbidden_in_contract(project):
    result = compile_source(
        SOURCE.replace("payout.released = true", "let receipt = Payments.charge(payoutId, 0)\n    payout.released = true"),
        source_dir=project, use_cache=False,
    )
    assert result.halted
    assert any(d["code"] == "LXF003" for d in result.diagnostics), result.diagnostics


def test_workflow_call_rejects_forge_joint(project):
    (project / "math.z").write_text(
        "module math\n\npub fn identity(mode: i64) -> i64 { return mode; }\n", encoding="utf-8",
    )
    source = """
system Payouts {
  forge Math from "math.z" { fn identity(mode: Int) -> Int }
  workflow Pay(mode: Int) {
    charge: call Math.identity(mode: mode)
  }
}
"""
    result = compile_source(source, source_dir=project, use_cache=False)
    assert result.halted
    assert any(d["code"] == "LXF001" for d in result.diagnostics), result.diagnostics


@pytest.mark.parametrize(
    ("lang", "invoker"),
    [
        ("rust", "_invokePooledFabric"),
        ("go", "_invokePooledFabric"),
        ("java", "_invokePooledFabric"),
        ("rust", "_invokeOneShotFabric"),
        ("go", "_invokeOneShotFabric"),
        ("native", "_invokeNativeFabric"),
    ],
)
def test_workflow_fabric_bridge_emits_key_and_timeout(lang, invoker):
    persistent = invoker == "_invokePooledFabric"
    fabric = FabricDecl(
        name="Payments", lang=lang, path="payments", timeout_ms=7000,
        functions=[ForgeFnSig(name="charge", params=[Param("amount", "Int")])],
        resolved_meta=FabricResolvedMeta(
            lang=lang, source_path="payments", source_sha256="", extra={"persistent": persistent},
        ),
    )
    emitted = "\n".join(_emit_fabrics_for_system(System("Payouts", fabric_decls=[fabric])))
    call = next(line for line in emitted.splitlines() if f"await {invoker}(" in line)
    if persistent:
        assert (
            '{ idempotency_key: $fabricCall?.idempotencyKey, fn: "charge", args: [amount] }, '
            '$fabricCall?.timeoutMs ?? 7000, true, undefined, undefined, _fabricOptions_Payments)'
        ) in call
        assert 'const input = JSON.stringify(reqObj);' in emitted
        assert 'const payload = input + "\\n";' in emitted
        assert "_waitForFabricWorker(slot, entry, timeoutMs, payload)" in emitted
    else:
        assert (
            f'{invoker}(_fabric_Payments_bin, "charge", [amount], '
            '$fabricCall?.timeoutMs ?? 7000, $fabricCall?.idempotencyKey, _fabricOptions_Payments)'
        ) in call
        assert "JSON.stringify({ idempotency_key: idempotencyKey, fn: fnName, args })" in emitted
        assert "setTimeout(() => fail(new HttpError(504, \"FABRIC_TIMEOUT\")), timeoutMs)" in emitted
        if invoker == "_invokeNativeFabric":
            assert "return _invokeOneShotFabric(binPath, fnName, args, timeoutMs, idempotencyKey, options)" in emitted


@pytest.mark.skipif(not shutil.which("cargo") or not shutil.which("rustc"), reason="Rust toolchain required")
def test_workflow_rust_fabric_receives_idempotency_key(tmp_path):
    node = shutil.which("node")
    ts_node = TSCHECK / "node_modules" / "ts-node" / "register"
    if not node or not ts_node.is_dir():
        pytest.skip("tooling/tscheck dependencies required")

    (tmp_path / "main.lx").write_text(
        """
system Payouts:
  fabric Payments (rust) from "payments.rs":
    effect fn read_key(payoutId: UUID) -> String

  workflow Pay(payoutId: UUID):
    charge: call Payments.read_key(payoutId: payoutId) -> key timeout 2000
""",
        encoding="utf-8",
    )
    (tmp_path / "payments.rs").write_text(
        'pub fn read_key(_payout_id: String) -> String {\n'
        '    crate::skylang_idempotency_key().expect("workflow key")\n'
        '}\n',
        encoding="utf-8",
    )
    dist = tmp_path / "dist"
    report = build_project(tmp_path, dist, use_cache=False)
    assert not report.halted, report.diagnostics

    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="workflow_rust_fabric_", dir=generated) as directory:
        workdir = Path(directory)
        for name in ("routers.ts", "tsconfig.json"):
            shutil.copyfile(dist / name, workdir / name)
        (workdir / "infrastructure.ts").write_text('export * from "../../memory_runtime";\n', encoding="utf-8")
        (workdir / "run.ts").write_text(
            """import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { db } from "./infrastructure";
import { runPayWorkflow, shutdownFabricPools } from "./routers";

async function main() {
  const runId = randomUUID();
  const result = await runPayWorkflow({ payoutId: randomUUID() }, { runId });
  assert.equal(result.status, "completed");
  const run = await db("lx_workflow_runs").where({ run_id: runId }).first();
  const results = typeof run.step_results === "string" ? JSON.parse(run.step_results) : run.step_results;
  assert.equal(results.charge, `${runId}:charge`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
}).finally(shutdownFabricPools);
""",
            encoding="utf-8",
        )
        result = subprocess.run(
            [node, "-r", str(ts_node), "run.ts"], cwd=workdir, capture_output=True, text=True, timeout=45,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("postgres", [False, True], ids=["memory", "postgres16"])
def test_durable_workflow_fabric_calls(project, postgres):
    if postgres and not os.environ.get("LX_DATABASE_URL"):
        pytest.skip("LX_DATABASE_URL required")
    bins = TSCHECK / "node_modules" / ".bin"
    suffix = ".cmd" if os.name == "nt" else ""
    tsc = bins / f"tsc{suffix}"
    node = shutil.which("node")
    if not node or not tsc.is_file():
        pytest.skip("tooling/tscheck dependencies required")

    dist = project / "dist"
    report = build_project(project, dist, use_cache=False)
    assert not report.halted, report.diagnostics
    assert "step_results JSONB NOT NULL DEFAULT '{}'::jsonb" in (dist / "schema.sql").read_text()
    migration = dist / "migrations" / "skylang_workflow_step_results.sql"
    assert "ADD COLUMN IF NOT EXISTS step_results" in migration.read_text()

    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="workflow_fabric_", dir=generated) as directory:
        workdir = Path(directory)
        for name in ("routers.ts", "server.ts", "auth.ts", "client.ts", "infrastructure.ts", "schema.sql", "tsconfig.json"):
            shutil.copyfile(dist / name, workdir / name)
        if not postgres:
            (workdir / "infrastructure.ts").write_text(
                'export * from "../../memory_runtime";\n', encoding="utf-8",
            )
        driver = workdir / "run.ts"
        driver.write_text(DRIVER, encoding="utf-8")
        compiled = workdir / "compiled"
        checked = subprocess.run(
            [str(tsc), "-p", ".", "--noEmit", "false", "--rootDir", str(TSCHECK), "--outDir", str(compiled)],
            cwd=workdir, capture_output=True, text=True, timeout=90,
        )
        assert checked.returncode == 0, checked.stdout + checked.stderr
        compiled_driver = compiled / driver.relative_to(TSCHECK).with_suffix(".js")
        shutil.copyfile(dist / "schema.sql", compiled_driver.with_name("schema.sql"))
        shutil.copyfile(migration, compiled_driver.with_name(migration.name))
        env = {
            **os.environ,
            "PAYOUT_LEDGER": str(project / "ledger.json"),
            "LX_STATE_FILE": str(project / "state.json"),
            "SKYLANG_PYTHON_BIN": sys.executable,
            "WORKFLOW_TEST_PG": str(int(postgres)),
        }
        if postgres:
            env["DATABASE_URL"] = os.environ["LX_DATABASE_URL"]
        result = subprocess.run(
            [node, str(compiled_driver)], cwd=workdir, env=env, capture_output=True, text=True, timeout=90,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "workflow fabric calls passed" in result.stdout


DRIVER = """
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";

async function main() {
  if (process.env.WORKFLOW_TEST_PG === "1") {
    await db.raw("DROP TABLE IF EXISTS lx_workflow_steps, lx_workflow_runs, payouts CASCADE");
    await db.raw(fs.readFileSync(__dirname + "/schema.sql", "utf8"));
    await db.raw("ALTER TABLE lx_workflow_runs DROP COLUMN step_results");
    await db.raw(fs.readFileSync(__dirname + "/skylang_workflow_step_results.sql", "utf8"));
  }
  const srv = createApp().listen(0);
  const client = createClient({ baseUrl: `http://127.0.0.1:${(srv.address() as any).port}` });
  try {
    for (const scenario of ["happy", "crash", "retry", "timeout", "permanent", "exhausted", "badType"]) {
      const payoutId = randomUUID();
      const runId = randomUUID();
      const mode = { happy: 0, crash: 0, retry: 1, timeout: 3, permanent: 2, exhausted: 4, badType: 5 }[scenario];
      const failureCode: Record<string, string> = {
        permanent: "FABRIC_POSTCONDITION_FAILED", exhausted: "FABRIC_RUNTIME_ERROR", badType: "FABRIC_RETURN_TYPE_MISMATCH",
      };
      const failed = Object.hasOwn(failureCode, scenario);
      const input = { payoutId, runId, mode };
      const ledgerEntry = () => JSON.parse(fs.readFileSync(process.env.PAYOUT_LEDGER!, "utf8"))[runId + ":charge"];
      if (scenario === "crash") {
        await assert.rejects(client.runPay({ ...input, crashAfterStep: "charge" }), /503/);
        const mid = await client.getWorkflowRun(runId);
        assert.equal(mid.run.status, "running");
        const results = typeof mid.run.step_results === "string" ? JSON.parse(mid.run.step_results) : mid.run.step_results;
        assert.deepEqual(results.charge, ledgerEntry().receipt);
        assert.equal(mid.steps.find((s: any) => s.step_name === "charge")?.status, "completed");
        assert.equal((await client.resumeWorkflows()).completed, 1);
      } else if (failed) {
        await assert.rejects(client.runPay(input), scenario === "permanent" ? /500/ : /502/);
      } else {
        await client.runPay(input);
      }
      const final = await client.getWorkflowRun(runId);
      const payout = await db("payouts").where({ id: payoutId }).first();
      const ledger = ledgerEntry();
      const expectedAttempts = { happy: 1, crash: 1, retry: 3, timeout: 2, permanent: 1, exhausted: 4, badType: 1 };
      assert.equal(ledger.attempts, expectedAttempts[scenario]);
      if (failed) {
        assert.equal(ledger.charges, 0);
        assert.equal(final.run.status, "failed");
        assert.equal(final.run.error_code, failureCode[scenario]);
        assert.equal(final.steps[0].status, "compensated");
        assert.equal(payout.released, true);
      } else {
        assert.equal(ledger.charges, 1);
        assert.equal(final.run.status, "completed");
        assert.equal(payout.receipt, ledger.receipt.id);
        assert.equal(payout.released, false);
      }
    }
  } finally {
    srv.close();
    await db.destroy();
  }
}

main().then(() => {
  console.log("workflow fabric calls passed");
  process.exit(0);
}).catch((error) => {
  console.error(error);
  process.exit(1);
});
"""


def test_workflow_call_accepts_principal_field_projection(tmp_path):
    (tmp_path / "scanner.py").write_text(
        "def run_scan(workspaceId: str, targetId: str) -> bool:\n    return True\n",
        encoding="utf-8",
    )
    spec = """system ScanDemo:
  principal User:
    workspace_id: UUID
    display_name: String

  fabric Scanner (python) from "scanner.py":
    effect fn run_scan(workspaceId: UUID, targetId: UUID) -> Bool

  workflow DeepScan(requester: User, targetId: UUID):
    scan: call Scanner.run_scan(workspaceId: requester.workspace_id, targetId: targetId) -> ok
"""
    res = compile_source(spec, source_dir=tmp_path, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    assert "input.requester.workspace_id" in res.emissions["typescript"]

    bad_type = spec.replace("workspaceId: requester.workspace_id", "workspaceId: requester.display_name")
    r_bad = compile_source(bad_type, source_dir=tmp_path, run_surfaces=False, use_cache=False)
    assert r_bad.halted
    assert any(d["code"] == "LXF001" for d in r_bad.diagnostics), r_bad.diagnostics

    missing_field = spec.replace("workspaceId: requester.workspace_id", "workspaceId: requester.missing")
    r_missing = compile_source(missing_field, source_dir=tmp_path, run_surfaces=False, use_cache=False)
    assert r_missing.halted
    assert any(d["code"] == "LXF001" for d in r_missing.diagnostics), r_missing.diagnostics


def test_workflow_with_principal_mounts_jwt_auth_and_omits_client_principal(tmp_path):
    (tmp_path / "scanner.py").write_text(
        "def run_scan(workspaceId: str, targetId: str) -> bool:\n    return True\n",
        encoding="utf-8",
    )
    entry = tmp_path / "main.lx"
    entry.write_text(
        """system ScanAuth:
  principal User:
    workspace_id: UUID
    display_name: String

  fabric Scanner (python) from "scanner.py":
    effect fn run_scan(workspaceId: UUID, targetId: UUID) -> Bool

  workflow DeepScan(requester: User, targetId: UUID):
    scan: call Scanner.run_scan(workspaceId: requester.workspace_id, targetId: targetId) -> ok
""",
        encoding="utf-8",
    )
    out = tmp_path / "dist"
    res = build_project(entry, out, use_cache=False)
    assert not res.halted, res.diagnostics
    server = (out / "server.ts").read_text(encoding="utf-8")
    assert "SKYLANG_PRINCIPAL_LOCAL" in server
    assert 'app.post("/api/workflows/deepScan", requirePrincipalMiddleware("requester",' in server
    assert 'wfInput["requester"] = (res.locals as Record<string, unknown>)[SKYLANG_PRINCIPAL_LOCAL];' in server
    client = (out / "client.ts").read_text(encoding="utf-8")
    assert 'export type DeepScanWorkflowClientInput = Omit<DeepScanWorkflowInput, "requester">;' in client
    assert "async runDeepScan(input: DeepScanWorkflowClientInput &" in client
