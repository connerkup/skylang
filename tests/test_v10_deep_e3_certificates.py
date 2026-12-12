"""Tests for v1.0-1 Deep E3 zero-Z3 certificate coverage and --require-e3 gate."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
import subprocess
import sys

from skylang.build import build_project
from skylang.kernel_e3.certificate import (
    TIER_Z3_ORACLE,
    verify_proof_certificate,
    verify_witness,
)
from skylang.loom.compile import compile_source
from skylang.project import compile_project

ROOT = Path(__file__).resolve().parents[1]
KERNEL_DIR = ROOT / "src" / "skylang" / "kernel_e3"
SHOWCASE_DIR = ROOT / "examples" / "polyglot_control_plane"


# E3 v2 source binding (docs/E3_CONTRACT_IR_V1.md): only obligations the checker derives from the
# contract IR keep a non-oracle witness, and Farkas witnesses (invariants and overflow) must refute
# rows the checker itself derives from the IR (`ir_farkas`). On this showcase that is 8 of 25:
# SettleClearing's two invariants (`nonneg_res` assumes ClearingMath.settled_fee's ensures) plus
# its 6 overflow side conditions (assuming ClearingMath.settled_fee and RiskWorker.score_margin).
# The other 17 are outside the IR (4 Forge function obligations, 2 `forge_requires` call
# conditions, 11 from DrainReserve's `while` loop).
SHOWCASE_BOUND = 8
SHOWCASE_TOTAL = 25


def test_polyglot_control_plane_certificate_is_source_bound(tmp_path: Path):
    res, _loaded = compile_project(SHOWCASE_DIR, run_surfaces=False, use_cache=False)
    assert res.halted is False, res.diagnostics
    cert = res.verify.proof_certificate
    assert cert is not None
    assert cert["summary"]["total"] == SHOWCASE_TOTAL
    assert cert["summary"][TIER_Z3_ORACLE] == SHOWCASE_TOTAL - SHOWCASE_BOUND
    chk = verify_proof_certificate(cert, require_no_oracle=False)
    assert chk.ok is True and chk.checked_count == SHOWCASE_TOTAL
    assert chk.oracle_count == SHOWCASE_TOTAL - SHOWCASE_BOUND
    assert not verify_proof_certificate(cert, require_no_oracle=True).ok

    res_strict, _ = compile_project(SHOWCASE_DIR, run_surfaces=False, use_cache=False, require_e3=True)
    assert res_strict.halted is True
    assert any(d.get("code") == "LXE302" for d in res_strict.diagnostics)

    dist = tmp_path / "dist"
    bres = build_project(SHOWCASE_DIR, dist)
    assert bres.halted is False
    proc = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "verify-cert", "--source", str(SHOWCASE_DIR), str(dist / "proof_cert.json")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert f"ok=True checked={SHOWCASE_TOTAL} oracle={SHOWCASE_TOTAL - SHOWCASE_BOUND}" in proc.stdout


def test_require_e3_rejects_oracle_obligation_with_lxe302():
    # Nonlinear quadratic arithmetic (x * x >= 0) passes Z3 but has no linear Farkas / Forge interval witness
    oracle_src = """
system QuadraticOracle {
  entity Curve {
    id: UUID
    val: Int
    invariant nonneg: val >= 0
  }
  store Db: Relational<Curve>
  contract square(c_id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      c = Db.get(Curve, c_id) else reject("NF")
      ensure x >= 0 && x <= 100 else reject("X_BND")
      c.val = x * x
      Db.save(c)
    }
  }
}
"""
    res_z3 = compile_source(oracle_src, run_surfaces=False, use_cache=False, require_e3=False)
    assert res_z3.halted is False
    assert any(o.proof_tier == TIER_Z3_ORACLE for o in res_z3.verify.obligations)

    res_strict = compile_source(oracle_src, run_surfaces=False, use_cache=False, require_e3=True)
    assert res_strict.halted is True
    assert any(d.get("code") == "LXE302" for d in res_strict.diagnostics)


def test_new_e3_witness_kinds_and_tamper_rejection():
    # 1. interval_eval (valid vs tampered)
    iv_w = {
        "kind": "interval_eval",
        "env": {"amount": [0, 100000], "bps": [0, 500]},
        "expr": ["/", ["*", ["var", "amount"], ["var", "bps"]], ["const", 10000]],
        "goal": {"le_var": "amount", "numerator_factor_var": "bps", "divisor": 10000},
    }
    assert verify_witness(iv_w)[0] is True
    iv_bad = copy.deepcopy(iv_w)
    iv_bad["env"]["bps"] = [0, 20000]  # > divisor 10000
    assert verify_witness(iv_bad)[0] is False

    # 2. finite_state (valid vs disallowed transition)
    fs_w = {
        "kind": "finite_state",
        "allowed_edges": [["pending", "settled"], ["pending", "held"]],
        "checked_edges": [["pending", "settled"], ["held", "held"]],
    }
    assert verify_witness(fs_w)[0] is True
    fs_bad = copy.deepcopy(fs_w)
    fs_bad["checked_edges"].append(["held", "settled"])
    assert verify_witness(fs_bad)[0] is False

    # 3. inductive_loop (valid vs tampered sub-witness)
    bound_ok = {"kind": "interval_bound", "derived": {"lo": 0, "hi": 5}, "goal": {"lo": 0}}
    loop_w = {"kind": "inductive_loop", "base": bound_ok, "step": bound_ok, "decreases": bound_ok}
    assert verify_witness(loop_w)[0] is True
    loop_bad = copy.deepcopy(loop_w)
    loop_bad["decreases"]["derived"]["lo"] = -1
    assert verify_witness(loop_bad)[0] is False

    # 4. congruence_case (valid vs missing guard)
    cc_w = {"kind": "congruence_case", "cases": [{"guard": "flag == true", "witness": bound_ok}]}
    assert verify_witness(cc_w)[0] is True
    assert verify_witness({"kind": "congruence_case", "cases": [{"guard": "", "witness": bound_ok}]})[0] is False

    # 5. Farkas proofs are only accepted bound to the contract IR (ir_farkas, whole obligations).
    assert verify_witness({"kind": "farkas_linear", "variables": [], "constraints": [], "multipliers": []})[0] is False
    assert verify_witness({"kind": "case_split", "branches": [{"kind": "ir_farkas", "cases": []}]})[0] is False


def test_kernel_e3_zero_z3():
    total = 0
    for p in sorted(KERNEL_DIR.glob("*.py")):
        src = p.read_text(encoding="utf-8")
        total += len(src.splitlines())
        tree = ast.parse(src, filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(not a.name.startswith("z3") for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("z3")
    # Line budgets moved to tests/test_e3_v2_budgets.py (E3 v2 charter).
