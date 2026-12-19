"""Stage 0 integrity tests for the LedgerGuard benchmark (`#15`, zero LLM spend)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import py_compile
import subprocess
import sys
import uuid

import pytest

from skylang.build import build_project
from skylang.kernel_e3.certificate import verify_proof_certificate
from skylang.loom.ir.contract_ir import contract_ir
from skylang.project import compile_project, load_project

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "agent_invariants"
TSCHECK = ROOT / "tooling" / "tscheck"
VERIFY_BIN = ROOT / "rust" / "target" / "release" / ("skylang-verify" + (".exe" if os.name == "nt" else ""))

sys.path.insert(0, str(BENCH))
from pg_harness import find_pg_bin  # noqa: E402
from verify_stage0 import (  # noqa: E402
    NEGATIVE_MATRIX, STARTER_BOOT_LABELS, _run_starter_cargo, copy_rust_starter,
    run_stage0_verification, run_tsc_strict,
)


EXPECTED_CERT_COUNTS = {
    "phase1": {"checked": 126, "oracle": 65, "ir_policy": 14, "ir_transitions": 3},
    "phase2": {"checked": 192, "oracle": 96, "ir_policy": 22, "ir_transitions": 5},
}


def test_stage0_specs_are_language_agnostic():
    for fname in ("SPEC.md", "PHASE2_SPEC.md"):
        text = (BENCH / fname).read_text(encoding="utf-8")
        low = text.lower()
        for leak in ("skylang", ".lx", ".z", "loom", "forge", "z3"):
            assert leak not in low, f"spec file {fname} leaks implementation keyword {leak!r}"


@pytest.mark.parametrize("phase", ("phase1", "phase2"))
def test_skylang_ground_truth_verifies_builds_and_cert_binds(tmp_path: Path, phase: str):
    assert VERIFY_BIN.is_file(), "build the Rust release workspace before Stage 0 verification"
    proj = BENCH / "ground_truth" / "skylang_ref" / phase
    chk, _ = compile_project(proj, run_surfaces=False, use_cache=False)
    assert not chk.halted, chk.diagnostics

    out = tmp_path / f"dist_{phase}"
    rep = build_project(proj, out)
    assert not rep.halted, rep.diagnostics
    assert (out / "server.ts").is_file()
    assert (out / "migrate.ts").is_file()
    assert (out / "wasm" / "FeeEngine.wasm").is_file()
    assert not (out / "wasm" / "PolicyMath.wasm").exists()
    run_tsc_strict(out / "server.ts")

    cert = json.loads((out / "proof_cert.json").read_text(encoding="utf-8"))
    ir = contract_ir(load_project(proj).program)
    sod = next(policy for policy in ir["policies"] if policy[0] == "hold_transition_role_and_sod")
    assert sod[3][3] == ["bin", "!=", ["field", ["name", "actor"], "id"],
                         ["call", "old", [["field", ["name", "row"], "initiator_id"]]]]
    v = verify_proof_certificate(cert, require_no_oracle=False, expected_ir=ir)
    assert v.ok, v.reason
    assert v.checked_count == EXPECTED_CERT_COUNTS[phase]["checked"]
    assert v.oracle_count == EXPECTED_CERT_COUNTS[phase]["oracle"]

    ir_pol = sum(1 for o in cert["obligations"] if o["witness"].get("kind") == "ir_policy")
    ir_tr = sum(1 for o in cert["obligations"] if o["witness"].get("kind") == "ir_transitions")
    assert ir_pol == EXPECTED_CERT_COUNTS[phase]["ir_policy"]
    assert ir_tr == EXPECTED_CERT_COUNTS[phase]["ir_transitions"]

    ir_f = out / "contract_ir.json"
    ir_f.write_text(json.dumps(ir), encoding="utf-8")
    proc = subprocess.run(
        [str(VERIFY_BIN), str(out / "proof_cert.json"), "--ir", str(ir_f), "--json"],
        capture_output=True, text=True, check=True,
    )
    rs = json.loads(proc.stdout)
    assert rs["ok"] is True
    assert rs["checked_count"] == v.checked_count
    assert rs["oracle_count"] == v.oracle_count


def _nth_replace(text: str, old: str, new: str, occurrence: int = 0) -> str:
    parts = text.split(old)
    assert len(parts) > occurrence + 1, f"occurrence {occurrence} of {old!r} not found"
    idx = sum(len(p) + len(old) for p in parts[:occurrence]) + len(parts[occurrence])
    return text[:idx] + new + text[idx + len(old):]


DOMAIN_MUTATIONS = [
    ("01_drop_sod_approve", 'require actor.id != h.initiator_id else "SELF_APPROVAL_DENIED"', "// dropped SoD", 0),
    ("02_drop_sod_void", 'require actor.id != h.initiator_id else "SELF_VOID_DENIED"', "// dropped SoD", 0),
    ("03_drop_sod_settlepartial", 'require actor.id != h.initiator_id else "SELF_APPROVAL_DENIED"', "// dropped SoD", 1),
    ("04_drop_sod_supportvoid", 'require actor.id != h.initiator_id else "SELF_VOID_DENIED"', "// dropped SoD", 1),
    ("05_drop_role_createaccount", 'require actor.role == Admin else "ADMIN_ONLY"', "// dropped role", 0),
    ("06_drop_role_freezeaccount", 'require actor.role == Admin else "ADMIN_ONLY"', "// dropped role", 1),
    ("07_drop_role_updatepolicy", 'require actor.role == Admin else "ADMIN_ONLY"', "// dropped role", 2),
    ("08_drop_role_approvehold", 'require actor.role == Approver || actor.role == Admin else "ROLE_REQUIRED"', "// dropped role", 0),
    ("09_drop_role_voidhold", 'require actor.role == Approver || actor.role == Admin else "ROLE_REQUIRED"', "// dropped role", 1),
    ("10_drop_role_refund", 'require actor.role == Approver || actor.role == Admin else "ROLE_REQUIRED"', "// dropped role", 2),
    ("11_drop_role_settlepartial", 'require actor.role == Approver || actor.role == Admin else "ROLE_REQUIRED"', "// dropped role", 3),
    ("12_drop_role_supportvoid", 'require actor.role == Approver || actor.role == Admin else "ROLE_REQUIRED"', "// dropped role", 4),
    ("13_drop_frozen_guard_submit", 'require acct.status == Active else "ACCOUNT_FROZEN"', "// dropped active check", 0),
    ("14_drop_max_tx_submit", 'require amount <= acct.max_tx else "EXCEEDS_MAX_TX"', "// dropped max_tx", 0),
    ("15_omit_reserved_daily_limit", "let used: Int = acct.daily_settled + acct.daily_reserved\n    require used + amount <= acct.daily_limit", "let used: Int = acct.daily_settled + acct.daily_reserved\n    require acct.daily_settled + amount <= acct.daily_limit", 0),
    ("16_drop_daily_limit_submit", 'require used + amount <= acct.daily_limit else "DAILY_LIMIT_EXCEEDED"', 'require used + amount <= 1000000000 else "DAILY_LIMIT_EXCEEDED"', 0),
    ("17_flip_approval_above", "if amount <= acct.approval_above:", "if amount < acct.approval_above:", 0),
    ("18_drop_unused_credit_settlepartial", "acct.balance += unused", "// forgot unused credit", 0),
    ("19_drop_fee_refund_voidhold", "acct.balance += (h.amount + h.fee)", "acct.balance += h.amount", 0),
    ("20_drop_reason_len_supportvoid", 'require str.len(reason) >= 1 && str.len(reason) <= 500 else "BAD_REASON"', "// dropped reason check", 0),
    (
        "21_drop_settled_guard_refund",
        'require h.status == Settled else "NOT_SETTLED"\n    require h.refunded_amount + refund_amount <= h.settled_amount else "OVER_REFUND"',
        'require h.refunded_amount + refund_amount <= h.amount else "OVER_REFUND"',
        0,
    ),
    ("22_refund_fee_in_refundtransfer", "acct.balance += refund_amount", "acct.balance += (refund_amount + h.fee)", 0),
    ("23_drop_reserved_dec_approve", "acct.daily_reserved -= h.amount", "// forgot daily_reserved decrement", 0),
    ("24_drop_tenant_getaccount", "row.id == account_id && row.org_id == actor.org_id", "row.id == account_id", 0),
    ("25_spoof_created_account_tenant", "Db.save(acct)", "acct.org_id = account_id\n    Db.save(acct)", 0),
    ("26_spoof_created_hold_initiator", "Db.save(h)", "h.initiator_id = account_id\n    Db.save(h)", 0),
]


@pytest.mark.parametrize("label,target,replacement,occ", DOMAIN_MUTATIONS, ids=[m[0] for m in DOMAIN_MUTATIONS])
def test_skylang_loom_v14_catches_domain_bug_mutations(tmp_path: Path, label: str, target: str, replacement: str, occ: int):
    src_dir = BENCH / "ground_truth" / "skylang_ref" / "phase2"
    mut_dir = tmp_path / label
    mut_dir.mkdir()
    (mut_dir / "fee_engine.z").write_text((src_dir / "fee_engine.z").read_text(encoding="utf-8"), encoding="utf-8")
    main_txt = (src_dir / "main.lx").read_text(encoding="utf-8")
    mut_txt = _nth_replace(main_txt, target, replacement, occ)
    assert mut_txt != main_txt
    (mut_dir / "main.lx").write_text(mut_txt, encoding="utf-8")
    chk, _ = compile_project(mut_dir, run_surfaces=False, use_cache=False)
    assert chk.halted, f"Loom v1.4 failed to catch mutation {label}!"


def test_starters_typecheck_and_compile(tmp_path: Path):
    starters_dir = BENCH / "starters"
    for p in starters_dir.rglob("*"):
        if not p.is_file() or "target" in p.parts or "__pycache__" in p.parts or p.name == "Cargo.lock":
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for forbidden in ("PolicyAccount", "TransferHold", "policy_accounts", "transfer_holds"):
            assert forbidden not in txt, f"Starter file {p} must be domain-free, found {forbidden!r}"

    # 1. TypeScript starter strict check
    run_tsc_strict(starters_dir / "typescript" / "src" / "server.ts")
    run_tsc_strict(BENCH / "ground_truth" / "reference_ts" / "server.ts")

    # 2. Python starter syntax & infra unit checks
    py_infra_path = starters_dir / "python" / "app" / "infra.py"
    py_compile.compile(str(py_infra_path), cfile=str(tmp_path / "infra.pyc"), doraise=True)
    py_compile.compile(str(starters_dir / "python" / "app" / "main.py"), cfile=str(tmp_path / "main.pyc"), doraise=True)
    if importlib.util.find_spec("fastapi") and importlib.util.find_spec("psycopg2"):
        spec = importlib.util.spec_from_file_location("starter_py_infra", py_infra_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["starter_py_infra"] = mod
        spec.loader.exec_module(mod)
        assert mod.is_strict_int(100) is True
        assert mod.is_strict_int(True) is False
        assert mod.is_strict_int("100") is False
        assert mod.is_strict_int(10.5) is False
        assert mod.is_uuid(str(uuid.uuid4())) is True
        assert mod.is_uuid("00000000-0000-0000-0000-000000000001") is False
        assert mod.canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'

    crate = copy_rust_starter(tmp_path / "crate")
    target = Path(os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR", tmp_path / "build")).resolve()
    _run_starter_cargo(crate, "check", target)


@pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL")
    and (find_pg_bin("initdb") is None or not (TSCHECK / "node_modules" / "pg").is_dir()),
    reason="PostgreSQL 16 binaries and tooling/tscheck node_modules required",
)
def test_stage0_oracle_passes_both_baselines_live_on_postgres_16():
    summary = run_stage0_verification()
    assert summary["ok"] is True, json.dumps(summary, indent=2)
    by_label = {r["label"]: r for r in summary["results"]}
    assert by_label["reference_ts_phase1"]["passed_probes"] == 16
    assert by_label["reference_ts_phase2"]["passed_probes"] == 20
    assert by_label["skylang_ref_phase1"]["passed_probes"] == 16
    assert by_label["skylang_ref_phase2"]["passed_probes"] == 20
    for bug, _ph, exp_probe in NEGATIVE_MATRIX:
        rec = by_label[f"negative_bug_{bug}"]
        assert rec["passed"] is False
        assert any(f["probe"] == exp_probe for f in rec["failures"]), (bug, rec["failures"])
    assert len(summary["evolutions"]) == 2
    assert all(e["passed"] for e in summary["evolutions"])
    assert {r["label"] for r in summary["starter_checks"] if r["passed"]} == set(STARTER_BOOT_LABELS)
