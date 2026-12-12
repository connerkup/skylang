"""Tests for v1.0-2 deterministic world-collapse protocol and custom-UI surface bindings."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from skylang.build import build_project
from skylang.loom.parser import parse_source
from skylang.loom.worlds.collapse import build_collapse_plan, collapse_program
from skylang.studio_server import create_studio_server
from skylang.ui_emitter import verify_ui_surface_bindings

ROOT = Path(__file__).resolve().parents[1]

OPEN_SPEC = """
system DispatchSpec {
  dof: open
  entity Job {
    id: UUID
    tier: Int
    invariant non_neg: tier >= 0
    invariant cap: tier <= 10
  }
  store Db: Relational<Job>

  contract Schedule(j_id: UUID, level: Int) {
    dof: open
    guarantee: Atomic
    onExecute {
      j = Db.get(Job, j_id) else reject("NF")
      ensure level >= 1 && level <= 5 else reject("BAD_LVL")
      j.tier = level
      Db.save(j)
    }
  }
}
"""

UI_SPEC = """
system UiSys:
  dof: 1
  entity Task:
    id: UUID
    prio: Quantity
    invariant nonneg: prio >= 0
  store Db: Relational<Task>

  contract Triage(id: UUID, prio: Quantity):
    dof: 2
    outcomes: Fast, Normal
    guarantee: Atomic
    require prio >= 0 && prio <= 100 else "BAD_PRIO"
    if prio >= 50:
      outcome Fast
    else:
      outcome Normal
    t = Task(id: id, prio: prio)

  view TaskBoard binds Triage:
    onOutcome(Fast):
      label: "Fast"
    onOutcome(Normal):
      label: "Normal"
    onError(BAD_PRIO):
      message: "Bad priority"
"""


def test_collapse_plan_defaults_choices_and_cli(tmp_path: Path):
    spec_path = tmp_path / "spec.lx"
    spec_path.write_text(OPEN_SPEC, encoding="utf-8")

    prog = parse_source(OPEN_SPEC)
    plan = build_collapse_plan(prog, max_worlds=4)
    assert plan.spec_system == "DispatchSpec"
    assert plan.has_empty is False
    assert len(plan.open_scopes) >= 1

    # CLI --plan
    p_plan = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "collapse", str(spec_path), "--plan", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert p_plan.returncode == 0, p_plan.stderr + p_plan.stdout
    plan_json = json.loads(p_plan.stdout)
    assert plan_json["spec_system"] == "DispatchSpec"

    # CLI --defaults -> --out impl.lx -> skylang check --refines -> build_project
    impl_path = tmp_path / "impl.lx"
    p_def = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "collapse", str(spec_path), "--defaults", "--out", str(impl_path), "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert p_def.returncode == 0, p_def.stderr + p_def.stdout
    def_json = json.loads(p_def.stdout)
    assert def_json["ok"] is True and def_json["refinement_passed"] is True
    assert impl_path.is_file()

    p_ref = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "check", str(impl_path), "--refines", str(spec_path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert p_ref.returncode == 0, p_ref.stderr + p_ref.stdout

    dist = tmp_path / "dist"
    bres = build_project(impl_path, dist)
    assert bres.halted is False, bres.diagnostics

    # Valid choice pin passes; contradictory pin fails closed
    ok_res = collapse_program(prog, mode="choices", choices={"pins": {"Schedule": {"level": 3}}})
    assert ok_res.ok is True and ok_res.refinement_passed is True

    bad_res = collapse_program(prog, mode="choices", choices={"pins": {"Schedule": {"level": 99}}})
    assert bad_res.ok is False and bad_res.compile_halted is True


def test_studio_collapse_endpoint(tmp_path: Path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.lx").write_text(OPEN_SPEC, encoding="utf-8")

    server, state = create_studio_server(proj, host="127.0.0.1", port=0)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/collapse",
            data=json.dumps({"mode": "defaults"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["ok"] is True and data["refinement_passed"] is True
    finally:
        server.shutdown()
        server.server_close()
        state.stop()


def test_verify_ui_surface_bindings(tmp_path: Path):
    proj = tmp_path / "ui_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(UI_SPEC, encoding="utf-8")
    dist = tmp_path / "dist"
    bres = build_project(proj, dist)
    assert bres.halted is False, bres.diagnostics

    sys0 = parse_source(UI_SPEC).first_system()
    diags_ok = verify_ui_surface_bindings(sys0, dist / "ui")
    assert diags_ok == []

    custom_ui = tmp_path / "custom_ui"
    custom_ui.mkdir()
    (custom_ui / "Board.tsx").write_text('export function Board() { return <div>Fast only</div>; }\n', encoding="utf-8")
    diags_bad = verify_ui_surface_bindings(sys0, custom_ui)
    assert len(diags_bad) == 1
    assert diags_bad[0]["code"] == "LXU001"
    assert "Normal" in diags_bad[0]["missing_outcomes"]
    assert "BAD_PRIO" in diags_bad[0]["missing_errors"]
