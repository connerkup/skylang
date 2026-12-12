"""Honesty lock: TCB MVP autofab is Mouths A–F, not Phase 9 form-densify.

See tooling/native_lxb_ladder/sprints.json and docs/TCB_MVP.md.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPRINTS = ROOT / "tooling" / "native_lxb_ladder" / "sprints.json"
PROMPTS = ROOT / "tooling" / "native_lxb_ladder" / "prompts.py"
SPEC = ROOT / "docs" / "TCB_MVP.md"


def _cfg() -> dict:
    return json.loads(SPRINTS.read_text(encoding="utf-8"))


def test_tcb_mvp_ladder_tranche_ids_and_kind():
    cfg = _cfg()
    ids = [s["id"] for s in cfg["sprints"]]
    expected = ["A-n1d", "A-seed", "B1", "D1", "C1", "F1"]
    for sid in expected:
        assert sid in ids, sid
    mouths = [s for s in cfg["sprints"] if s["id"] in expected]
    assert [s["id"] for s in mouths] == expected
    assert all(s.get("kind") == "tcb_mvp" for s in mouths)
    assert ids.index("A-n1d") > ids.index("F11n")
    assert ids.index("D1") < ids.index("C1"), "Forge must feed Clay before denser Loom"


def test_tcb_mvp_ladder_is_not_phase_9_densify():
    cfg = _cfg()
    ids = [s["id"] for s in cfg["sprints"]]
    assert "F11o" not in ids
    assert all("Phase 9" not in (s.get("title") or "") for s in cfg["sprints"])
    prompts = PROMPTS.read_text(encoding="utf-8")
    assert "_worker_tcb_mvp" in prompts
    assert "not** Phase 9 form-densify" in prompts or "not Phase 9 form-densify" in prompts
    spec = SPEC.read_text(encoding="utf-8")
    assert "kind: tcb_mvp" in spec
    assert "A-n1d" in spec
    assert "Phase 9 form-densify" in spec
    mouths = [s for s in cfg["sprints"] if s.get("kind") == "tcb_mvp"]
    assert mouths, "TCB MVP mouths must exist"
    assert all(s.get("kind") != "floor11" for s in mouths)


def test_tcb_mvp_ladder_refuses_z3_lxbvm_full_grammar():
    mouths = [s for s in _cfg()["sprints"] if s.get("kind") == "tcb_mvp"]
    blob = " ".join(s.get("out_of_scope", "") + " " + s.get("goal", "") for s in mouths)
    assert "Z3-in-Y" in blob
    assert "LXBVM" in blob or "N3-complete LXB" in blob
    assert "language_x.lark" in blob or "full grammar" in blob.lower()
    a = next(s for s in mouths if s["id"] == "A-n1d")
    assert "eval 42" in a["goal"]
    assert "N1–N3 LXB parity" in a["goal"] or "N3-complete LXB" in a["out_of_scope"]
    f1 = next(s for s in mouths if s["id"] == "F1")
    assert "Studio" in f1["goal"] or "Studio" in f1["out_of_scope"]
