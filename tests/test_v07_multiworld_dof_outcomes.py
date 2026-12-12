"""Tests for v0.7 PR 2: Multi-world AllSAT DoF enumeration (`skylang worlds`), enforced `dof: k` outcomes (`LXD003`), and deepened `verify_refinement` (`LXD001`)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.worlds import enumerate_system_worlds, verify_refinement

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def test_dof_k_outcomes_exhaustiveness_lxd003() -> None:
    # 1. dof: 2 without outcomes -> LXD003
    no_outcomes = """
system S {
  entity E { id: UUID qty: Quantity }
  store Db: Relational<E>
  contract Decide(id: UUID, qty: Quantity) {
    guarantee: Atomic
    dof: 2
    onExecute {
      ensure qty >= 1 else reject("BAD")
      e = E(id: id, qty: qty)
      Db.save(e)
    }
  }
}
"""
    r1 = compile_source(no_outcomes, run_surfaces=False)
    assert r1.halted and any(d["code"] == "LXD003" for d in r1.diagnostics)

    # 2. dof: 2 with 3 outcomes -> LXD003
    wrong_card = """
system S {
  entity E { id: UUID qty: Quantity }
  store Db: Relational<E>
  contract Decide(id: UUID, qty: Quantity) {
    guarantee: Atomic
    dof: 2
    outcomes: A, B, C
    onExecute {
      ensure qty >= 1 else reject("BAD")
      e = E(id: id, qty: qty)
      Db.save(e)
    }
  }
}
"""
    r2 = compile_source(wrong_card, run_surfaces=False)
    assert r2.halted and any(d["code"] == "LXD003" for d in r2.diagnostics)

    # 3. Workflow invoking 2-outcome contract without handling both outcomes -> LXD003
    wf_missing = """
system S {
  entity E { id: UUID qty: Quantity }
  store Db: Relational<E>
  contract Decide(id: UUID, qty: Quantity) {
    guarantee: Atomic
    dof: 2
    outcomes: Approved, ManualReview
    onExecute {
      ensure qty >= 1 else reject("BAD")
      if qty <= 10 { outcome Approved } else { outcome ManualReview }
      e = E(id: id, qty: qty)
      Db.save(e)
    }
  }
  contract AutoFulfill(id: UUID) {
    guarantee: Atomic
    onExecute {
      e = Db.get(E, id) else reject("NF")
      Db.save(e)
    }
  }
  workflow Process(id: UUID, qty: Quantity) {
    step1: invoke Decide(id: id, qty: qty) on outcome {
      Approved => invoke AutoFulfill(id: id)
    }
  }
}
"""
    r3 = compile_source(wf_missing, run_surfaces=False)
    assert r3.halted and any(d["code"] == "LXD003" for d in r3.diagnostics)

    # 4. View binding 2-outcome contract missing onOutcome -> LXD003
    view_missing = """
system S {
  entity E { id: UUID qty: Quantity }
  store Db: Relational<E>
  contract Decide(id: UUID, qty: Quantity) {
    guarantee: Atomic
    dof: 2
    outcomes: Approved, ManualReview
    onExecute {
      ensure qty >= 1 else reject("BAD")
      if qty <= 10 { outcome Approved } else { outcome ManualReview }
      e = E(id: id, qty: qty)
      Db.save(e)
    }
  }
  view Board binds Decide {
    onOutcome(Approved) { label: "Approved" }
  }
}
"""
    r4 = compile_source(view_missing, run_surfaces=False)
    assert r4.halted and any(d["code"] == "LXD003" for d in r4.diagnostics)


@pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)
def test_dof_2_workflow_outcome_routing_end_to_end(tmp_path: Path) -> None:
    proj = tmp_path / "dof2_app"
    proj.mkdir()
    (proj / "main.lx").write_text(
        """
system Dof2OrderRouter:
  dof: 2
  entity Order:
    id: UUID
    amount: Quantity
    route: Enum(Pending, AutoFulfilled, ManualQueued)
    invariant nonneg_amt: amount >= 1

  store Db: Relational<Order>

  contract ClassifyOrder(orderId: UUID, amount: Quantity):
    guarantee: Atomic
    dof: 2
    outcomes: Approved, ManualReview
    require amount >= 1 && amount <= 100000 else "BAD_AMT"
    ord = Order(id: orderId, amount: amount, route: Pending)
    if amount <= 500:
      outcome Approved
    else:
      outcome ManualReview

  contract AutoFulfill(orderId: UUID):
    guarantee: Atomic
    ord = Db.get(Order, orderId) else "NOT_FOUND"
    ord.route = AutoFulfilled

  contract QueueReview(orderId: UUID):
    guarantee: Atomic
    ord = Db.get(Order, orderId) else "NOT_FOUND"
    ord.route = ManualQueued

  workflow RouteOrder(orderId: UUID, amount: Quantity):
    decide: invoke ClassifyOrder(orderId: orderId, amount: amount) on outcome { Approved => invoke AutoFulfill(orderId: orderId) ManualReview => invoke QueueReview(orderId: orderId) }

  view RouterBoard binds ClassifyOrder:
    onOutcome(Approved):
      label: "Auto-Approved"
    onOutcome(ManualReview):
      label: "Needs Manual Review"
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics
    manifest = json.loads((dist_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["outcomes"]["ClassifyOrder"] == ["Approved", "ManualReview"]

    workdir = TSCHECK / "generated" / "v07_dof2_outcomes"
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

        driver = workdir / "run_dof2.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });
  const id1 = "11111111-1111-4111-8111-111111111111";
  const id2 = "22222222-2222-4222-8222-222222222222";
  try {
    const r1 = await client.runRouteOrder({ orderId: id1, amount: 100 });
    const r2 = await client.runRouteOrder({ orderId: id2, amount: 2500 });
    if (r1.outcomes?.decide !== "Approved" || !r1.completedSteps.includes("decide:Approved")) {
      throw new Error("Expected Approved outcome route: " + JSON.stringify(r1));
    }
    if (r2.outcomes?.decide !== "ManualReview" || !r2.completedSteps.includes("decide:ManualReview")) {
      throw new Error("Expected ManualReview outcome route: " + JSON.stringify(r2));
    }
    const row1 = await db("orders").where({ id: id1 }).first();
    const row2 = await db("orders").where({ id: id2 }).first();
    if (row1.route !== "AutoFulfilled" || row2.route !== "ManualQueued") {
      throw new Error(`Unexpected DB routes: ${row1?.route} vs ${row2?.route}`);
    }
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
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "dof2_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["ok"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_skylang_worlds_allsat_enumeration(tmp_path: Path) -> None:
    src = """
system WorldEnumDemo {
  entity Pinned {
    x: Int
    invariant fixed: x == 5
  }
  entity ThreeWay {
    mode: Int
    invariant bounded: mode >= 1 && mode <= 3
  }
  entity OpenRange {
    qty: Int
    invariant pos: qty >= 1
  }
  entity Contradictory {
    y: Int
    invariant low: y <= 2
    invariant high: y >= 10
  }
}
"""
    prog = parse_source(src)
    rep = enumerate_system_worlds(prog, max_worlds=5)
    by_scope = {s.scope: s for s in rep.scopes}
    assert by_scope["WorldEnumDemo.Pinned"].status == "singleton"
    assert by_scope["WorldEnumDemo.Pinned"].witness_count == 1
    assert by_scope["WorldEnumDemo.Pinned"].free_dimensions == []

    assert by_scope["WorldEnumDemo.ThreeWay"].status == "finite"
    assert by_scope["WorldEnumDemo.ThreeWay"].witness_count == 3
    assert by_scope["WorldEnumDemo.ThreeWay"].free_dimensions == ["mode"]

    assert by_scope["WorldEnumDemo.OpenRange"].status == "open"
    assert by_scope["WorldEnumDemo.OpenRange"].witness_count == 5

    assert by_scope["WorldEnumDemo.Contradictory"].status == "empty"
    assert rep.has_empty is True

    lx_path = tmp_path / "worlds.lx"
    lx_path.write_text(src, encoding="utf-8")
    cli_res = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "worlds", str(lx_path), "--max-worlds", "4", "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert cli_res.returncode == 2  # empty scope returns exit 2
    payload = json.loads(cli_res.stdout)
    assert payload["has_empty"] is True


def test_refinement_preserves_outcomes_seams_fabrics_workflows_lxd001(tmp_path: Path) -> None:
    py_f = tmp_path / "calc.py"
    py_f.write_text("def step(x: int) -> int:\n    return x + 1\n", encoding="utf-8")

    spec_src = f"""
system SpecSystem {{
  dof: 2
  entity Item {{
    id: UUID
    qty: Quantity
    invariant pos: qty >= 1
  }}
  store Db: Relational<Item>
  fabric PyCalc (python) from "{py_f.as_posix()}" {{
    fn step(x: Quantity) -> Quantity
      requires x >= 1 && x <= 100
      ensures result >= 1
  }}
  stitch Events {{
    Add(id: UUID, qty: Quantity)
  }}
  seam Ingress binds Events {{
    on stitch (ev) {{
      match ev {{
        Add(id, qty) => {{ invoke Decide(id: id, qty: qty) }}
      }}
    }}
  }}
  contract Decide(id: UUID, qty: Quantity) {{
    guarantee: Atomic
    dof: 2
    outcomes: Fast, Slow
    onExecute {{
      ensure qty >= 1 && qty <= 100 else reject("BAD")
      let v = PyCalc.step(qty)
      if v <= 10 {{ outcome Fast }} else {{ outcome Slow }}
      it = Item(id: id, qty: v)
      Db.save(it)
    }}
  }}
  workflow Flow(id: UUID, qty: Quantity) {{
    s1: invoke Decide(id: id, qty: qty)
      on outcome {{
        Fast => invoke Decide(id: id, qty: qty)
        Slow => invoke Decide(id: id, qty: qty)
      }}
  }}
}}
"""
    good_impl = f"""
system ImplSystem refines SpecSystem {{
  dof: 2
  collapse SpecSystem using ImplSystem
  entity Item {{
    id: UUID
    qty: Quantity
    invariant pos: qty >= 1
  }}
  store Db: Relational<Item>
  fabric PyCalc (python) from "{py_f.as_posix()}" {{
    fn step(x: Quantity) -> Quantity
      requires x >= 1 && x <= 100
      ensures result >= 1
  }}
  stitch Events {{
    Add(id: UUID, qty: Quantity)
  }}
  seam Ingress binds Events {{
    on stitch (ev) {{
      match ev {{
        Add(id, qty) => {{ invoke Decide(id: id, qty: qty) }}
      }}
    }}
  }}
  contract Decide(id: UUID, qty: Quantity) {{
    guarantee: Atomic
    dof: 2
    outcomes: Fast, Slow
    onExecute {{
      ensure qty >= 1 && qty <= 50 else reject("BAD")
      let v = PyCalc.step(qty)
      if v <= 10 {{ outcome Fast }} else {{ outcome Slow }}
      it = Item(id: id, qty: v)
      Db.save(it)
    }}
  }}
  workflow Flow(id: UUID, qty: Quantity) {{
    s1: invoke Decide(id: id, qty: qty)
      on outcome {{
        Fast => invoke Decide(id: id, qty: qty)
        Slow => invoke Decide(id: id, qty: qty)
      }}
  }}
}}
"""
    spec_prog = parse_source(spec_src)
    good_prog = parse_source(good_impl)
    rep_ok = verify_refinement(spec_prog, good_prog)
    assert rep_ok.passed, [f.as_dict() for f in rep_ok.failures]

    # Dropping `seam Ingress` must fail refinement with LXD001
    bad_no_seam = good_impl.replace(
        "  seam Ingress binds Events {\n    on stitch (ev) {\n      match ev {\n        Add(id, qty) => { invoke Decide(id: id, qty: qty) }\n      }\n    }\n  }\n",
        "",
    )
    rep_bad_seam = verify_refinement(spec_prog, parse_source(bad_no_seam))
    assert not rep_bad_seam.passed
    assert any(f.code == "LXD001" and "seam.Ingress" in f.scope for f in rep_bad_seam.failures)

    # Dropping `workflow Flow` must fail refinement with LXD001
    bad_no_wf = good_impl.replace(
        "  workflow Flow(id: UUID, qty: Quantity) {\n    s1: invoke Decide(id: id, qty: qty)\n      on outcome {\n        Fast => invoke Decide(id: id, qty: qty)\n        Slow => invoke Decide(id: id, qty: qty)\n      }\n  }\n",
        "",
    )
    rep_bad_wf = verify_refinement(spec_prog, parse_source(bad_no_wf))
    assert not rep_bad_wf.passed
    assert any(f.code == "LXD001" and "workflow.Flow" in f.scope for f in rep_bad_wf.failures)
