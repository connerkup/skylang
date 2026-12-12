"""Tests for v0.6 PR F: Wasm dynamic memory.grow + byte I/O, typed workflow sagas with LIFO compensation, and reactive Vite/React UI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from skylang.build import build_project
from skylang.clay.backend.wasm_compiler import compile_forge_to_wasm
from skylang.forge.parser import parse_z_source
from skylang.forge.verify import verify_forge_module

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def test_forge_wasm_dynamic_memory_grow_and_byte_io() -> None:
    src = """
module test.grow

pub fn test_grow_and_byte(offset_val: i64, byte_val: i64) -> i64
  requires offset_val >= 0 && offset_val <= 1024 && byte_val >= 0 && byte_val <= 255
{
  let ptr: i64 = alloc(300000);
  let target: i64 = ptr + offset_val;
  let _w: i64 = store_u8(target, byte_val);
  let read_back: i64 = load_u8(target);
  let pages: i64 = memory_pages();
  if pages > 4 {
    return read_back;
  }
  return -1;
}
"""
    mod = parse_z_source(src)
    vrep = verify_forge_module(mod)
    assert vrep.passed, [o for o in vrep.obligations if o.status != "unsat"]
    _clay_ir, wasm_bytes = compile_forge_to_wasm(mod)
    assert wasm_bytes[:8] == b"\x00asm\x01\x00\x00\x00"

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")

    js = (
        "const b = Buffer.from(process.argv[1], 'base64');"
        "const mod = new WebAssembly.Module(b);"
        "const inst = new WebAssembly.Instance(mod, {});"
        "const res = inst.exports.test_grow_and_byte(17n, 173n);"
        "const pages = inst.exports.memory_pages();"
        "console.log(JSON.stringify({ res: res.toString(), pages: pages.toString() }));"
    )
    import base64

    out = subprocess.run(
        [node_bin, "-e", js, base64.b64encode(wasm_bytes).decode("ascii")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout.strip())
    assert int(data["res"]) == 173
    assert int(data["pages"]) > 4


def test_workflow_saga_happy_and_lifo_compensation_rollback(tmp_path: Path) -> None:
    proj = tmp_path / "wf_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(
        """
system WorkflowSagaDemo:
  dof: 1
  entity Account:
    id: UUID
    balance: Quantity
    held: Quantity
    invariant nonneg_bal: balance >= 0
    invariant nonneg_held: held >= 0

  store Db: Relational<Account>

  contract SeedAccount(accountId: UUID, balance: Quantity):
    guarantee: Atomic
    require balance >= 0 && balance <= 100000 else "BAD_BAL"
    acc = Account(id: accountId, balance: balance, held: 0)

  contract HoldFunds(accountId: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 10000 else "BAD_AMT"
    acc = Db.get(Account, accountId) else "NOT_FOUND"
    require acc.balance >= amount else "INSUFFICIENT_FUNDS"
    require acc.held <= 9007199254740991 - amount else "HOLD_OVERFLOW"
    acc.balance -= amount
    acc.held += amount

  contract ReleaseHold(accountId: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 10000 else "BAD_AMT"
    acc = Db.get(Account, accountId) else "NOT_FOUND"
    require acc.held >= amount else "NO_HOLD"
    require acc.balance <= 9007199254740991 - amount else "BAL_OVERFLOW"
    acc.held -= amount
    acc.balance += amount

  contract FinalizeCharge(accountId: UUID, amount: Quantity, failFlag: Int):
    guarantee: Atomic
    require failFlag == 0 else "DOWNSTREAM_DECLINED"
    require amount >= 1 && amount <= 10000 else "BAD_AMT"
    acc = Db.get(Account, accountId) else "NOT_FOUND"
    require acc.held >= amount else "NO_HOLD"
    acc.held -= amount

  workflow TransferSaga(accountId: UUID, amount: Quantity, failFlag: Int):
    hold: invoke HoldFunds(accountId: accountId, amount: amount) compensate ReleaseHold(accountId: accountId, amount: amount)
    finalize: invoke FinalizeCharge(accountId: accountId, amount: amount, failFlag: failFlag)
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics
    manifest = json.loads((dist_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert "TransferSaga" in manifest["workflows"]
    assert "/api/workflows/transferSaga" in (dist_dir / "server.ts").read_text(encoding="utf-8")

    if not (TSCHECK / "node_modules").exists() or not shutil.which("npx"):
        pytest.skip("tooling/tscheck node_modules or npx not available")

    workdir = TSCHECK / "generated" / "v06_workflow_e2e"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

        driver = workdir / "run_workflow.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const baseUrl = `http://127.0.0.1:${addr.port}`;
  const client = createClient({ baseUrl });
  const id1 = "11111111-1111-4111-8111-111111111111";
  const id2 = "22222222-2222-4222-8222-222222222222";

  try {
    await client.seedAccount({ accountId: id1, balance: 500 });
    const okRes = await client.runTransferSaga({ accountId: id1, amount: 200, failFlag: 0 });
    if (!okRes.ok || okRes.completedSteps.length !== 2) {
      throw new Error("Expected happy workflow completion: " + JSON.stringify(okRes));
    }
    const row1 = await db("accounts").where({ id: id1 }).first();
    if (Number(row1.balance) !== 300 || Number(row1.held) !== 0) {
      throw new Error("Unexpected balance after happy saga: " + JSON.stringify(row1));
    }

    await client.seedAccount({ accountId: id2, balance: 500 });
    let failedAsExpected = false;
    try {
      await client.runTransferSaga({ accountId: id2, amount: 200, failFlag: 1 });
    } catch {
      failedAsExpected = true;
    }
    if (!failedAsExpected) {
      throw new Error("Expected step 2 failure to propagate HTTP error");
    }
    const row2 = await db("accounts").where({ id: id2 }).first();
    if (Number(row2.balance) !== 500 || Number(row2.held) !== 0) {
      throw new Error("Expected LIFO compensate ReleaseHold to restore balance=500, held=0, got: " + JSON.stringify(row2));
    }
    console.log(JSON.stringify({ ok: true }));
  } finally {
    srv.close();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        tsx_bin = TSCHECK / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
        cmd = [str(tsx_bin), str(driver)] if tsx_bin.exists() else [npx_bin, "tsx", str(driver)]
        run_res = subprocess.run(
            cmd,
            cwd=workdir,
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "wf_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["ok"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_multi_fabric_showcase_and_reactive_vite_ui_build(tmp_path: Path) -> None:
    showcase_dir = ROOT / "examples" / "multi_fabric_showcase"
    dist_dir = tmp_path / "showcase_dist"
    brep = build_project(showcase_dir, dist_dir)
    assert not brep.halted, brep.diagnostics

    for rel in (
        "ui/package.json",
        "ui/index.html",
        "ui/vite.config.ts",
        "ui/src/main.tsx",
        "ui/src/App.tsx",
        "client.ts",
        "wasm/WasmPack.wasm",
        "build_manifest.json",
    ):
        assert (dist_dir / rel).is_file(), f"Missing emitted artifact: {rel}"

    manifest = json.loads((dist_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert "FulfillOrder" in manifest["workflows"]
    assert "OrderBoard" in manifest["ui"]
    assert any(f["name"] == "PyPricing" for f in manifest["fabrics"])
    assert "OrderIngress" in manifest["seams"]

    if not (TSCHECK / "node_modules").exists() or not shutil.which("npx"):
        pytest.skip("tooling/tscheck node_modules or npx not available")

    workdir = TSCHECK / "generated" / "v06_showcase_e2e"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
