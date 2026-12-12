"""Mouth E — Z3 TCB locked E3 (true by construction).

Host still imports z3 as a scaffold oracle. Product TCB does not include a solver.
See docs/MOUTH_E_Z3_TCB.md.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "MOUTH_E_Z3_TCB.md"
IDENTITY = ROOT / "docs" / "SKYLANG_STACK_IDENTITY.md"
SMT = ROOT / "src" / "skylang" / "loom" / "verify" / "smt.py"


def test_e_z3_tcb_locked_e3_true_by_construction():
    text = DOC.read_text(encoding="utf-8")
    assert "**LOCKED E3**" in text
    assert "re-locked as E3 v2" in text
    # The one sanctioned reopening is bounded by a written charter with an exit gate.
    assert "## v2 charter (approved 2026-12-05)" in text
    assert "Exit gate (re-lock as v2)" in text
    assert "test_e3_v2_budgets.py" in text
    assert "by construction" in text.lower()
    ident = IDENTITY.read_text(encoding="utf-8")
    assert "Loom → Forge → Clay → machine" in ident or "Loom → Forge → Clay → **machine**" in ident
    assert "host scaffolds" in ident
    smt = SMT.read_text(encoding="utf-8")
    assert "import z3" in smt, "host Z3 scaffold must still be named honestly"
