"""Stage 0 integrity tests for the LedgerGuard benchmark (`#15`, zero LLM spend)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

import pytest

from skylang.build import build_project
from skylang.kernel_e3.certificate import verify_proof_certificate
from skylang.loom.ir.contract_ir import contract_ir
from skylang.project import compile_project, load_project

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "agent_invariants"
TSCHECK = ROOT / "tooling" / "tscheck"

sys.path.insert(0, str(BENCH))
from pg_harness import find_pg_bin  # noqa: E402
from verify_stage0 import run_stage0_verification  # noqa: E402


def test_stage0_specs_are_language_agnostic():
    for fname in ("SPEC.md", "PHASE2_SPEC.md"):
        text = (BENCH / fname).read_text(encoding="utf-8")
        low = text.lower()
        for leak in ("skylang", ".lx", ".z", "loom", "forge", "z3"):
            assert leak not in low, f"spec file {fname} leaks implementation keyword {leak!r}"


@pytest.mark.parametrize("phase", ("phase1", "phase2"))
def test_skylang_ground_truth_verifies_builds_and_cert_binds(tmp_path: Path, phase: str):
    proj = BENCH / "ground_truth" / "skylang_ref" / phase
    chk, _ = compile_project(proj, run_surfaces=False, use_cache=False)
    assert not chk.halted, chk.diagnostics

    out = tmp_path / f"dist_{phase}"
    rep = build_project(proj, out)
    assert not rep.halted, rep.diagnostics
    assert (out / "server.ts").is_file()
    assert (out / "migrate.ts").is_file()
    assert (out / "wasm" / "PolicyMath.wasm").is_file()

    cert = json.loads((out / "proof_cert.json").read_text(encoding="utf-8"))
    ir = contract_ir(load_project(proj).program)
    v = verify_proof_certificate(cert, require_no_oracle=False, expected_ir=ir)
    assert v.ok, v.reason


@pytest.mark.skipif(
    find_pg_bin("initdb") is None or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="PostgreSQL 16 binaries and tooling/tscheck node_modules required",
)
def test_stage0_oracle_passes_both_baselines_live_on_postgres_16():
    summary = run_stage0_verification()
    assert summary["ok"] is True, json.dumps(summary, indent=2)
    by_label = {r["label"]: r for r in summary["results"]}
    assert by_label["reference_ts_phase1"]["passed_probes"] == 14
    assert by_label["reference_ts_phase2"]["passed_probes"] == 17
    assert by_label["skylang_ref_phase1"]["passed_probes"] == 14
    assert by_label["skylang_ref_phase2"]["passed_probes"] == 17
    assert by_label["negative_bug_skip_sod"]["passed"] is False
