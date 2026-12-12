"""Tests for v0.8 PR 4: Pythonic filtered sum/count/elif/nested-imports, verified inductive while-loops, and rich reactive Vite/React UI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.project import compile_project

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"
STUDIO = ROOT / "studio"


def test_pythonic_filtered_sum_count_elif_and_nested_imports(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "pricing.lx").write_text(
        """
system ShopApp:
  record LineItem:
    qty: Quantity
    price: Quantity
    active: Bool

  def line_val(it: LineItem) -> Quantity:
    it.qty * it.price
""",
        encoding="utf-8",
    )
    (tmp_path / "main.lx").write_text(
        """
import "./sub/pricing.lx"

system ShopApp:
  dof: 1
  entity Batch:
    id: UUID
    total: Quantity
    activeCount: Quantity
    tier: String
    invariant nn_total: total >= 0
    invariant nn_cnt: activeCount >= 0

  store Db: Relational<Batch>

  contract SummarizeBatch(id: UUID, items: List<LineItem, 8>):
    guarantee: Atomic
    require items.length >= 0 && items.length <= 8 else "TOO_MANY"
    for it in items:
      require it.qty >= 0 && it.qty <= 100 && it.price >= 0 && it.price <= 1000 else "BAD_LINE"
    let total: Quantity = sum(line_val(it) for it in items if it.active)
    let activeCount: Quantity = count(it for it in items if it.active)
    let tier: String = "low"
    if total >= 1000:
      set tier = "high"
    elif total >= 100:
      set tier = "mid"
    else:
      set tier = "low"
    b = Batch(id: id, total: total, activeCount: activeCount, tier: tier)
""",
        encoding="utf-8",
    )

    res, _ = compile_project(tmp_path, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics


def test_verified_contract_while_loop_inductive_z3_and_node_exec(tmp_path: Path) -> None:
    good_src = """
system WhileLoopApp:
  dof: 1
  entity Tally:
    id: UUID
    total: Quantity
    invariant nonneg: total >= 0

  store Db: Relational<Tally>

  contract AccumulateTo(id: UUID, n: Quantity):
    guarantee: Atomic
    require n >= 0 && n <= 100 else "BAD_N"
    let i: Int = 0
    let total: Int = 0
    while i < n:
      invariant total >= 0 && total <= 100000 && i >= 0 && i <= n
      decreases n - i
      if total <= 99900:
        set total += i
      set i += 1
    t = Tally(id: id, total: total)
"""
    res_ok = compile_source(good_src, run_surfaces=False)
    assert not res_ok.halted, res_ok.diagnostics

    # Violating loop invariant (subtracting instead of adding -> total < 0) -> LXV001
    bad_inv_src = good_src.replace("set total += i", "set total -= 1")
    res_bad_inv = compile_source(bad_inv_src, run_surfaces=False)
    assert res_bad_inv.halted and any(d["code"] == "LXV001" for d in res_bad_inv.diagnostics)

    # Non-decreasing measure -> LXV001
    bad_dec_src = good_src.replace("set i += 1", "set total += 0")
    res_bad_dec = compile_source(bad_dec_src, run_surfaces=False)
    assert res_bad_dec.halted and any(d["code"] == "LXV001" for d in res_bad_dec.diagnostics)

    if not (TSCHECK / "node_modules").is_dir() or not shutil.which("npx"):
        pytest.skip("tooling/tscheck not installed")

    proj = tmp_path / "while_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(good_src, encoding="utf-8")
    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics

    workdir = TSCHECK / "generated" / "v08_while_loop"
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

        driver = workdir / "run_while.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });
  const id = "11111111-1111-4111-8111-111111111111";
  try {
    await client.accumulateTo({ id, n: 10 });
    const row = await db("tallys").where({ id }).first();
    if (Number(row.total) !== 45) throw new Error(`Expected 0+..+9=45, got ${row.total}`);
    console.log(JSON.stringify({ ok: true }));
  } finally {
    srv.close();
  }
}

main().catch((e) => {
  console.error(e);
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
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "while_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["ok"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_rich_reactive_vite_ui_builds_cleanly(tmp_path: Path) -> None:
    proj = tmp_path / "ui_app"
    proj.mkdir()
    (proj / "main.lx").write_text(
        """
system RichUiApp:
  dof: 2
  type Mode = | Standard(fee: Quantity) | Rush(fee: Quantity)

  entity Job:
    id: UUID
    kind: Enum(Build, Deploy)
    fee: Quantity
    invariant nonneg: fee >= 0

  store Db: Relational<Job>

  stitch JobEvents:
    Ping()

  contract CreateJob(id: UUID, kind: Enum(Build, Deploy), mode: Mode):
    guarantee: Atomic
    dof: 2
    outcomes: FastTrack, Queued
    let f = match mode { Standard(x) => x, Rush(x) => x }
    require f >= 0 && f <= 1000 else "BAD_FEE"
    if f <= 100:
      outcome FastTrack
    else:
      outcome Queued
    j = Job(id: id, kind: kind, fee: f)

  contract Noop(id: UUID):
    guarantee: Atomic
    j = Db.get(Job, id) else "NF"

  query ListJobs(kind: Enum(Build, Deploy)) -> List<Job, 16>:
    rows = Db.where(Job, row => row.kind == kind, limit: 16)
    return rows

  seam JobIngress() binds JobEvents:
    on stitch (ev):
      match ev:
        Ping():
          let ok = 1

  workflow RunJob(id: UUID, kind: Enum(Build, Deploy), mode: Mode):
    create: invoke CreateJob(id: id, kind: kind, mode: mode) on outcome { FastTrack => invoke Noop(id: id) Queued => invoke Noop(id: id) }

  view JobBoard binds CreateJob:
    onOutcome(FastTrack):
      label: "Fast-Tracked"
    onOutcome(Queued):
      label: "Queued"
    onError(BAD_FEE):
      message: "Fee must be 0..1000"
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics

    app_tsx = (dist_dir / "ui" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert (dist_dir / "ui" / "src" / "styles.css").is_file()
    assert "EventSource" in app_tsx
    assert "QUERIES" in app_tsx and "ListJobs" in app_tsx
    assert "WORKFLOWS" in app_tsx and "RunJob" in app_tsx
    assert "Fast-Tracked" in app_tsx
    assert "Fee must be 0..1000" in app_tsx

    vite_bin = STUDIO / "node_modules" / ".bin" / ("vite.cmd" if os.name == "nt" else "vite")
    if not (STUDIO / "node_modules").is_dir() or not vite_bin.exists():
        pytest.skip("studio node_modules / vite not installed")

    # Test real Vite bundle inside studio/.tmp_ui_build_test so node_modules resolve cleanly
    tmp_studio_ui = STUDIO / ".tmp_ui_build_test"
    if tmp_studio_ui.exists():
        shutil.rmtree(tmp_studio_ui)
    tmp_studio_ui.mkdir(parents=True)
    try:
        (tmp_studio_ui / "client.ts").write_text((dist_dir / "client.ts").read_text(encoding="utf-8"), encoding="utf-8")
        shutil.copytree(dist_dir / "ui", tmp_studio_ui / "ui")
        res = subprocess.run(
            [str(vite_bin), "build"],
            cwd=tmp_studio_ui / "ui",
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        assert (tmp_studio_ui / "ui" / "dist" / "index.html").is_file()
    finally:
        shutil.rmtree(tmp_studio_ui, ignore_errors=True)
