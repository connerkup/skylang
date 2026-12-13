"""Differential & tamper-rejection tests for zero-dependency Rust `skylang-verify` (`v1.1-1`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from skylang.build import build_project
from skylang.kernel_e3.certificate import (
    TIER_CERTIFICATE,
    TIER_CONSTRUCTION,
    TIER_Z3_ORACLE,
    build_proof_certificate,
    verify_proof_certificate,
)

ROOT = Path(__file__).resolve().parents[1]
RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"


def _ensure_rust_verify() -> Path:
    ext = ".exe" if os.name == "nt" else ""
    bin_path = ROOT / "rust" / "target" / "release" / f"skylang-verify{ext}"
    if not bin_path.is_file():
        proc = subprocess.run(
            ["cargo", "build", "--release", "--manifest-path", str(RUST_MANIFEST), "--bin", "skylang-verify"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
    assert bin_path.is_file()
    return bin_path


def _run_rust_verify(bin_path: Path, cert_path: Path, *, strict: bool = False) -> tuple[int, dict]:
    cmd = [str(bin_path), str(cert_path), "--json"]
    if strict:
        cmd.append("--strict-no-oracle")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    payload = json.loads(proc.stdout.strip())
    return proc.returncode, payload


def _ir_for(system: str, entries: list) -> dict:
    """A contract IR binding every entry: each contract looks up entity E, which has every invariant."""
    invariants = sorted({e["invariant"] for e in entries})
    contracts = sorted({e["contract"] for e in entries})
    return {
        "schema": "skylang.contract_ir.v1.5",
        "system": system,
        "principals": [],
        "refinements": [],
        "entities": [{"name": "E", "fields": [], "invariants": [[i, ["bool", True]] for i in invariants], "transitions": []}],
        "functions": [],
        "policies": [],
        "contracts": [{"name": c, "params": [], "body": [["lookup", "x", "E", ["int", 1]]]} for c in contracts],
    }


def _cert(system: str, entries: list) -> dict:
    return build_proof_certificate(system, entries, _ir_for(system, entries))


def _farkas_cert(op: str, rhs: list, cases: list, assumes: list) -> dict:
    """`C(n: Int)`: `ensure n >= 0`, look up `x: E`, `x.q <op> rhs`; certify `E.nonneg` (`q >= 0`)."""
    ir = {
        "schema": "skylang.contract_ir.v1.5",
        "system": "F",
        "principals": [],
        "refinements": [],
        "entities": [{"name": "E", "fields": [["q", "Int"]], "invariants": [["nonneg", ["bin", ">=", ["name", "q"], ["int", 0]]]], "transitions": []}],
        "functions": [["M.f", [["a", "Int"]], "Int", [], [["bin", ">=", ["name", "result"], ["int", 0]]]]],
        "policies": [],
        "contracts": [{"name": "C", "params": [["n", "Int"]], "body": [
            ["ensure", ["bin", ">=", ["name", "n"], ["int", 0]]], ["lookup", "x", "E", ["int", 1]], ["assign", "x.q", op, rhs]]}],
    }
    entry = {"contract": "C", "entity": "E", "invariant": "nonneg", "formula": "q >= 0", "status": "unsat",
             "proof_tier": TIER_CERTIFICATE, "witness": {"kind": "ir_farkas", "cases": cases}, "assumes": assumes}
    return build_proof_certificate("F", [entry], ir)


N, CALL = ["name", "n"], ["call", "M.f", [["name", "n"]]]
FARKAS_OK, CALL_OK = [[0, 0, 1, 0, 0, 1, 1]], [[0, 0, 0, 0, 0, 1, 0, 0, 1, 1]]


def test_skylang_e3_crate_has_zero_external_dependencies():
    cargo_toml = (ROOT / "rust" / "crates" / "skylang-e3" / "Cargo.toml").read_text(encoding="utf-8")
    after_deps = cargo_toml.split("[dependencies]", 1)[1].strip()
    assert after_deps == "", f"Expected zero external dependencies in skylang-e3, found: {after_deps}"


def test_polyglot_control_plane_cert_parity_python_vs_rust(tmp_path: Path):
    bin_path = _ensure_rust_verify()
    dist = tmp_path / "dist"
    bres = build_project(ROOT / "examples" / "polyglot_control_plane", dist)
    assert bres.halted is False, bres.diagnostics

    cert_path = dist / "proof_cert.json"
    assert cert_path.is_file()
    cert_obj = json.loads(cert_path.read_text(encoding="utf-8"))

    py_res = verify_proof_certificate(cert_obj, require_no_oracle=False)
    rc, rs_res = _run_rust_verify(bin_path, cert_path, strict=False)

    assert py_res.ok is True
    assert rc == 0
    assert rs_res["ok"] is True
    # 17 of 25 are oracle (tests/test_v10_deep_e3_certificates.py, SHOWCASE_BOUND).
    assert rs_res["checked_count"] == py_res.checked_count == 25
    assert rs_res["oracle_count"] == py_res.oracle_count == 17
    assert _run_rust_verify(bin_path, cert_path, strict=True)[0] == 1

    # Also test `skylang verify-cert --native --source --json`
    cli_proc = subprocess.run(
        [sys.executable, "-m", "skylang", "verify-cert", str(cert_path), "--native", "--json",
         "--source", str(ROOT / "examples" / "polyglot_control_plane")],
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    assert json.loads(cli_proc.stdout)["ok"] is True


def test_all_nine_witness_kinds_and_adversarial_tamper_parity(tmp_path: Path):
    bin_path = _ensure_rust_verify()
    entries = [
        {
            "contract": "C1",
            "entity": "E",
            "invariant": "farkas",
            "formula": "lookup only: no written binding, so no Farkas cases",
            "status": "unsat",
            "proof_tier": TIER_CERTIFICATE,
            "witness": {"kind": "ir_farkas", "cases": []},
        },
        {
            "contract": "C2",
            "entity": "E",
            "invariant": "iv_bound",
            "formula": "qty >= 0",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {"kind": "interval_bound", "derived": {"lo": 0, "hi": 10}, "goal": {"lo": 0, "hi": 100}},
        },
        {
            "contract": "C3",
            "entity": "E",
            "invariant": "diff_bound",
            "formula": "hi - lo >= 0",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {"kind": "difference_bound", "diff_lo": 2, "goal_min": 0},
        },
        {
            "contract": "C4",
            "entity": "E",
            "invariant": "iv_eval_neg_floor",
            "formula": "-5 // 2 >= -3",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {
                "kind": "interval_eval",
                "env": {"a": [-5, -1], "b": [2, 2]},
                "expr": ["/", ["var", "a"], ["var", "b"]],
                "goal": {"lo": -3, "hi": 0},
            },
        },
        {
            "contract": "C4b",
            "entity": "E",
            "invariant": "iv_eval_le_var",
            "formula": "x * p / 100 <= x",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {
                "kind": "interval_eval",
                "env": {"x": [0, 100], "p": [0, 50]},
                "expr": ["/", ["*", ["var", "x"], ["var", "p"]], ["const", 100]],
                "goal": {"le_var": "x", "numerator_factor_var": "p", "divisor": 100},
            },
        },
        {
            "contract": "C5",
            "entity": "E",
            "invariant": "fsm",
            "formula": "Open -> Closed",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {
                "kind": "finite_state",
                "allowed_edges": [["Open", "Closed"]],
                "checked_edges": [["Open", "Closed"], ["Open", "Open"]],
            },
        },
        {
            "contract": "C6",
            "entity": "E",
            "invariant": "loop",
            "formula": "loop inv",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {
                "kind": "inductive_loop",
                "base": {"kind": "interval_bound", "derived": {"lo": 0, "hi": 0}, "goal": {"lo": 0}},
                "step": {"kind": "difference_bound", "diff_lo": 0, "goal_min": 0},
                "decreases": {"kind": "interval_bound", "derived": {"lo": 1, "hi": 5}, "goal": {"lo": 1}},
            },
        },
        {
            "contract": "C7",
            "entity": "E",
            "invariant": "cong",
            "formula": "x == 1 => x >= 0",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {
                "kind": "congruence_case",
                "cases": [{"guard": "x == 1", "witness": {"kind": "interval_bound", "derived": {"lo": 1, "hi": 1}, "goal": {"lo": 0}}}],
            },
        },
        {
            "contract": "C8",
            "entity": "E",
            "invariant": "split",
            "formula": "a && b",
            "status": "unsat",
            "proof_tier": TIER_CONSTRUCTION,
            "witness": {
                "kind": "case_split",
                "branches": [{"kind": "interval_bound", "derived": {"lo": 0, "hi": 1}, "goal": {"lo": 0}}],
            },
        },
    ]

    cert = _cert("AllWitnesses", entries)
    valid_path = tmp_path / "valid.json"
    valid_path.write_text(json.dumps(cert), encoding="utf-8")

    py_ok = verify_proof_certificate(cert, require_no_oracle=True)
    rc_ok, rs_ok = _run_rust_verify(bin_path, valid_path, strict=True)
    assert py_ok.ok is True and rc_ok == 0 and rs_ok["ok"] is True
    assert rs_ok["checked_count"] == py_ok.checked_count == 9

    # Oracle witness: passes non-strict, rejected in --strict-no-oracle
    cert_or = _cert(
        "OracleSys",
        [{"contract": "O", "entity": "E", "invariant": "i", "formula": "x*x>=0", "status": "unsat", "proof_tier": TIER_Z3_ORACLE, "witness": {"kind": "z3_oracle"}}],
    )
    or_path = tmp_path / "oracle.json"
    or_path.write_text(json.dumps(cert_or), encoding="utf-8")
    assert verify_proof_certificate(cert_or, require_no_oracle=False).ok is True
    assert _run_rust_verify(bin_path, or_path, strict=False)[0] == 0
    assert verify_proof_certificate(cert_or, require_no_oracle=True).ok is False
    assert _run_rust_verify(bin_path, or_path, strict=True)[0] == 1

    # Adversarial tamper mutations -> BOTH Python & Rust must fail closed
    mutations = []

    m1 = json.loads(json.dumps(cert))
    m1["certificate_sha256"] = "sha256:" + ("0" * 64)
    mutations.append(("bad_root_hash", m1))

    m2 = json.loads(json.dumps(cert))
    m2["obligations"][0]["sha256"] = "sha256:" + ("f" * 64)
    mutations.append(("bad_ob_hash", m2))

    # Farkas witnesses bound to the IR: both valid forms pass both checkers.
    for label, good in (("farkas", _farkas_cert("+=", N, FARKAS_OK, [])), ("farkas_call", _farkas_cert("+=", CALL, CALL_OK, ["M.f"]))):
        p = tmp_path / f"{label}.json"
        p.write_text(json.dumps(good), encoding="utf-8")
        assert verify_proof_certificate(good).ok and _run_rust_verify(bin_path, p)[1]["ok"] is True, label
    # Re-signed negative / non-cancelling multipliers, the same witness on an edited source, and
    # a callee assumption left out or not certified (strict).
    mutations.append(("neg_farkas_lambda", _farkas_cert("+=", N, [[0, 0, 1, 0, 0, 1, -1]], [])))
    mutations.append(("non_cancel_farkas", _farkas_cert("+=", N, [[0, 0, 1, 0, 0, 1, 2]], [])))
    mutations.append(("farkas_edited_source", _farkas_cert("-=", N, FARKAS_OK, [])))
    mutations.append(("farkas_missing_case", _farkas_cert("+=", N, [], [])))
    mutations.append(("farkas_hidden_assumption", _farkas_cert("+=", CALL, CALL_OK, [])))
    strict_bad = _farkas_cert("+=", CALL, CALL_OK, ["M.f"])
    sp = tmp_path / "strict_assumption.json"
    sp.write_text(json.dumps(strict_bad), encoding="utf-8")
    assert not verify_proof_certificate(strict_bad, require_no_oracle=True).ok
    assert _run_rust_verify(bin_path, sp, strict=True)[0] == 1

    # Overflow content binding: valid witness passes both checkers; edited source, unbound
    # witness on overflow, and narrowing `let` fail closed in both Python and Rust.
    ovf_ir = lambda extra, cap=10: {
        "schema": "skylang.contract_ir.v1.5",
        "system": "O",
        "principals": [],
        "refinements": [],
        "entities": [{"name": "E", "fields": [["q", "Int"]], "invariants": [["nonneg", ["bin", ">=", ["name", "q"], ["int", 0]]]], "transitions": []}],
        "functions": [],
        "policies": [],
        "contracts": [{"name": "C", "params": [["n", "Int"], ["q_cap", "Int"], ["big", "Quantity"]], "body": [
            ["ensure", ["bin", ">=", ["name", "n"], ["int", 0]]],
            ["ensure", ["bin", "<=", ["name", "n"], ["int", cap]]],
            ["lookup", "x", "E", ["int", 1]],
            ["ensure", ["bin", "<=", ["name", "q_cap"], ["int", 100]]],
            ["ensure", ["bin", "<=", ["field", ["name", "x"], "q"], ["name", "q_cap"]]],
            *extra,
            ["assign", "x.q", "+=", ["name", "n"]],
        ]}],
    }
    ovf_good_entries = [
        {"contract": "C", "entity": "E", "invariant": "nonneg", "formula": "q >= 0", "status": "unsat",
         "proof_tier": TIER_Z3_ORACLE, "witness": {"kind": "z3_oracle"}},
        {"contract": "C", "entity": "arithmetic", "invariant": "overflow", "formula": "q + n in Int", "status": "unsat",
         "proof_tier": TIER_CERTIFICATE, "witness": {"kind": "ir_farkas", "cases": [[0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 1], [0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1]]}},
    ]
    ovf_ok = build_proof_certificate("O", ovf_good_entries, ovf_ir([]))
    op = tmp_path / "ovf_ok.json"
    op.write_text(json.dumps(ovf_ok), encoding="utf-8")
    assert verify_proof_certificate(ovf_ok).ok and _run_rust_verify(bin_path, op)[1]["ok"] is True

    mutations.append(("overflow_edited_source", build_proof_certificate("O", ovf_good_entries, ovf_ir([], cap=2147483647))))
    mutations.append(("overflow_unbound_interval", build_proof_certificate("O", [
        ovf_good_entries[0],
        dict(ovf_good_entries[1], witness={"kind": "interval_bound", "derived": {"lo": 0, "hi": 1}, "goal": {"lo": 0}}),
    ], ovf_ir([]))))
    mutations.append(("overflow_narrowing_let", build_proof_certificate("O", ovf_good_entries, ovf_ir([["let", "narrow", "Int", ["name", "big"]]]))))

    # Re-signed disallowed FSM edge
    bad_fsm = json.loads(json.dumps(entries[5]))
    bad_fsm["witness"]["checked_edges"] = [["Open", "Deleted"]]
    mutations.append(("bad_fsm_edge", _cert("M5", [bad_fsm])))

    # Re-signed certified claim on an obligation the contract IR does not imply
    mutations.append(("unbound_claim", build_proof_certificate("AllWitnesses", entries, _ir_for("AllWitnesses", entries[1:]))))

    # Re-signed certificate whose IR names another system
    mutations.append(("ir_system_mismatch", build_proof_certificate("M7", entries, _ir_for("Other", entries))))

    # Re-signed summary count mismatch
    m6 = json.loads(json.dumps(cert))
    m6["summary"]["total"] = 999
    mutations.append(("bad_summary", m6))

    # Differential ir_non_vacuity (entity + relation) valid vs tampered
    nv_ir = {
        "schema": "skylang.contract_ir.v1.5",
        "system": "NV",
        "principals": [],
        "refinements": [],
        "entities": [
            {"name": "Org", "fields": [["id", "UUID"]], "invariants": [], "transitions": []},
            {"name": "Order", "fields": [["id", "UUID"], ["orgId", "UUID"], ["qty", "Quantity"]], "invariants": [["pos", ["bin", ">=", ["name", "qty"], ["int", 1]]]], "transitions": []},
        ],
        "relations": [["org_ok", "Order", [["orgId", "Org"]], ["bin", "==", ["field", ["name", "row"], "orgId"], ["field", ["name", "orgId"], "id"]]]],
        "functions": [],
        "policies": [],
        "contracts": [],
    }
    nv_entries = [
        {"contract": "NV", "entity": "Order", "invariant": "non_vacuity.entity", "formula": "exists row", "status": "unsat",
         "proof_tier": TIER_CONSTRUCTION, "witness": {"kind": "ir_non_vacuity", "rows": {"row": {"id": "u0", "orgId": "u0", "qty": 1}}}},
        {"contract": "NV", "entity": "Order", "invariant": "non_vacuity.relation.org_ok", "formula": "exists row", "status": "unsat",
         "proof_tier": TIER_CONSTRUCTION, "witness": {"kind": "ir_non_vacuity", "rows": {"row": {"id": "u0", "orgId": "u0", "qty": 1}, "orgId": {"id": "u0"}}}},
    ]
    nv_ok = build_proof_certificate("NV", nv_entries, nv_ir)
    nv_p = tmp_path / "nv_ok.json"
    nv_p.write_text(json.dumps(nv_ok), encoding="utf-8")
    assert verify_proof_certificate(nv_ok, require_no_oracle=True).ok
    assert _run_rust_verify(bin_path, nv_p, strict=True)[1]["ok"] is True

    bad_nv_row = json.loads(json.dumps(nv_entries))
    bad_nv_row[0]["witness"]["rows"]["row"]["qty"] = 0
    mutations.append(("nonvac_tampered_row", build_proof_certificate("NV", bad_nv_row, nv_ir)))
    bad_nv_fk = json.loads(json.dumps(nv_entries))
    bad_nv_fk[1]["witness"]["rows"]["orgId"]["id"] = "u1"
    mutations.append(("nonvac_tampered_fk", build_proof_certificate("NV", bad_nv_fk, nv_ir)))
    bad_nv_kind = json.loads(json.dumps(nv_entries))
    bad_nv_kind[0]["witness"] = {"kind": "interval_bound", "derived": {"lo": 1, "hi": 1}, "goal": {"lo": 1}}
    mutations.append(("nonvac_wrong_kind", build_proof_certificate("NV", bad_nv_kind, nv_ir)))
    bad_nv_ir = json.loads(json.dumps(nv_ir))
    bad_nv_ir["entities"][1]["invariants"][0][1][3] = ["int", 5]
    mutations.append(("nonvac_edited_ir", build_proof_certificate("NV", nv_entries, bad_nv_ir)))

    for label, bad_cert in mutations:
        p = tmp_path / f"{label}.json"
        p.write_text(json.dumps(bad_cert), encoding="utf-8")
        py_bad = verify_proof_certificate(bad_cert, require_no_oracle=False)
        rc_bad, rs_bad = _run_rust_verify(bin_path, p, strict=False)
        assert py_bad.ok is False, f"Python failed to reject {label}"
        assert rc_bad == 1 and rs_bad["ok"] is False, f"Rust failed to reject {label}: {rs_bad}"
