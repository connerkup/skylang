"""E3 v2 source binding: the checker derives obligations from the contract IR.

Charter: docs/MOUTH_E_Z3_TCB.md (v2). Format and rules: docs/E3_CONTRACT_IR_V1.md.

- A certificate carries the contract IR; the root digest covers it.
- Every invariant of every entity a contract writes must have an entry.
- A non-oracle witness may only claim an obligation the IR implies, in a contract with no
  `["other"]` and no field write through a non-entity name.
- Cross-verification (exit gate item 2): Python certificates pass `skylang-verify` bound to the
  Rust front end's IR, and Rust certificates pass `certificate.py` bound to the Python IR.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, example_files  # noqa: E402

from skylang.kernel_e3.certificate import (  # noqa: E402
    TIER_CERTIFICATE,
    TIER_CONSTRUCTION,
    TIER_Z3_ORACLE,
    build_proof_certificate,
    derive_obligations,
    verify_proof_certificate,
)
from skylang.loom.compile import compile_source  # noqa: E402
from skylang.loom.ir.contract_ir import contract_ir  # noqa: E402
from skylang.loom.parser import parse_source  # noqa: E402
from skylang.project import compile_project  # noqa: E402

VERIFY_BIN = NATIVE_BIN.with_name(NATIVE_BIN.name.replace("skylang-native", "skylang-verify"))
needs_native = pytest.mark.skipif(
    not (NATIVE_BIN.exists() and VERIFY_BIN.exists()), reason="build rust/target/release first"
)

BOUND = {"kind": "interval_bound", "derived": {"lo": 0, "hi": 1}, "goal": {"lo": 0}}
ORACLE = {"kind": "z3_oracle"}

LEDGER = """
system Treasury {
  entity Vault {
    id: UUID
    balance: Int
    invariant non_negative: balance >= 0
    invariant capped: balance <= 2000000
  }
  entity Audit {
    id: UUID
    seq: Int
    invariant seq_nonneg: seq >= 0
  }
  store Db: Relational<Vault, Audit>
  contract withdraw(v_id: UUID, a_id: UUID, amount: Int) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 0 else reject("negative amount")
      v = Db.get(Vault, v_id) else reject("not found")
      a = Db.get(Audit, a_id) else reject("no audit")
      ensure v.balance >= amount else reject("insufficient funds")
      v.balance = v.balance - amount
      Db.save(v)
    }
  }
}
"""


def _ir(body):
    return {
        "schema": "skylang.contract_ir.v1.5",
        "system": "S",
        "principals": [],
        "refinements": [],
        "entities": [
            {"name": "E", "fields": [["q", "Int"]], "invariants": [["a", ["bool", True]], ["b", ["bool", True]]], "transitions": []}
        ],
        "functions": [],
        "policies": [],
        "contracts": [{"name": "C", "params": [], "body": body}],
    }


WRITE = [["lookup", "x", "E", ["int", 1]], ["assign", "x.q", "=", ["int", 1]]]


def _entry(entity, inv, tier=TIER_CONSTRUCTION, witness=None, contract="C"):
    w = witness if witness is not None else (ORACLE if tier == TIER_Z3_ORACLE else BOUND)
    return {"contract": contract, "entity": entity, "invariant": inv, "formula": "", "status": "unsat", "proof_tier": tier, "witness": w}


def _reason(ir, entries):
    return verify_proof_certificate(build_proof_certificate("S", entries, ir)).reason


def test_derive_required_and_bindable():
    required, bindable = derive_obligations(_ir(WRITE))
    assert required == {("C", "E", "a"), ("C", "E", "b")}
    assert bindable == required | {("C", "arithmetic", "overflow"), ("S", "E", "non_vacuity.entity")}
    # Lookup without a write: nothing required, still bindable.
    required, bindable = derive_obligations(_ir([["lookup", "x", "E", ["int", 1]]]))
    assert required == set() and ("C", "E", "a") in bindable
    # A name rebound in one branch and written in the other writes every entity it named.
    two = _ir([["lookup", "x", "E", ["int", 1]], ["if", ["bool", True], [["lookup", "x", "F", ["int", 2]]], [["assign", "x.q", "=", ["int", 1]]]]])
    two["entities"].append({"name": "F", "fields": [], "invariants": [["c", ["bool", True]]], "transitions": []})
    assert derive_obligations(two)[0] == {("C", "E", "a"), ("C", "E", "b"), ("C", "F", "c")}
    # Construction inside a branch is a write.
    required, _ = derive_obligations(_ir([["if", ["bool", True], [["construct", "y", "E", []]], []]]))
    assert required == {("C", "E", "a"), ("C", "E", "b")}


def test_checker_binds_obligations_to_the_ir():
    both = [_entry("E", "a"), _entry("E", "b")]
    assert _reason(_ir(WRITE), both) == "ok"
    assert "omits obligation C/E/b" in _reason(_ir(WRITE), both[:1])
    # Oracle-tier claims outside the IR are allowed; certified ones are not.
    assert _reason(_ir(WRITE), both + [_entry("arithmetic", "div_zero", TIER_Z3_ORACLE)]) == "ok"
    assert "not derivable" in _reason(_ir(WRITE), both + [_entry("arithmetic", "div_zero", TIER_CERTIFICATE)])
    assert "not derivable" in _reason(_ir(WRITE), both + [_entry("E", "a", contract="Ghost")])
    # ["other"] anywhere closes the contract; required obligations then need oracle witnesses.
    other = [["lookup", "x", "E", ["int", 1]], ["if", ["bool", True], [["other"]], []], ["assign", "x.q", "=", ["int", 1]]]
    assert "not derivable" in _reason(_ir(other), both)
    assert _reason(_ir(other), [_entry("E", "a", TIER_Z3_ORACLE), _entry("E", "b", TIER_Z3_ORACLE)]) == "ok"
    # A field write through a name that is not an entity binding closes the contract too.
    alias = [["lookup", "x", "E", ["int", 1]], ["let", "y", None, ["name", "x"]], ["assign", "y.q", "=", ["int", 1]]]
    assert "not derivable" in _reason(_ir(alias), both)
    # The IR is under the root digest, and must name the certificate's system.
    cert = build_proof_certificate("S", both, _ir(WRITE))
    cert["contract_ir"] = _ir([["lookup", "x", "E", ["int", 1]]])
    assert verify_proof_certificate(cert).reason == "certificate_sha256 digest mismatch"
    assert "system" in verify_proof_certificate(build_proof_certificate("T", both, _ir(WRITE))).reason
    assert verify_proof_certificate(build_proof_certificate("S", both, None)).reason == "missing or invalid contract_ir"
    # A v1 certificate (no IR) is refused.
    v1 = dict(build_proof_certificate("S", both, _ir(WRITE)), schema="skylang.proof_cert.v1")
    assert verify_proof_certificate(v1).reason == "invalid certificate schema"


def test_constructive_certificate_binds_to_its_source(tmp_path: Path):
    res = compile_source(LEDGER, run_surfaces=False, use_cache=False, no_z3=True)
    cert = res.verify.proof_certificate
    assert cert is not None, res.diagnostics
    ir = contract_ir(parse_source(LEDGER))
    assert cert["contract_ir"] == ir
    chk = verify_proof_certificate(cert, require_no_oracle=True, expected_ir=ir)
    assert chk.ok, chk.reason
    # The Audit lookup is unwritten: allowed in the certificate but not required.
    assert ("withdraw", "Audit", "seq_nonneg") not in derive_obligations(ir)[0]

    other_src = LEDGER.replace("v.balance - amount", "v.balance - amount - 1")
    assert verify_proof_certificate(cert, expected_ir=contract_ir(parse_source(other_src))).reason == (
        "contract_ir does not match the source"
    )
    cert_path, src, other = tmp_path / "proof_cert.json", tmp_path / "ledger.lx", tmp_path / "other.lx"
    cert_path.write_text(json.dumps(cert), encoding="utf-8")
    src.write_text(LEDGER, encoding="utf-8")
    other.write_text(other_src, encoding="utf-8")

    def cli(*extra):
        return subprocess.run(
            [sys.executable, "-m", "skylang.cli", "verify-cert", str(cert_path), "--strict-no-oracle", *extra],
            cwd=str(ROOT), capture_output=True, text=True,
        )

    assert cli("--source", str(src)).returncode == 0
    bad = cli("--source", str(other))
    assert bad.returncode == 1 and "does not match the source" in bad.stdout


def _farkas_ir(op, rhs):
    """`C(n: Int)`: `ensure n >= 0`, look up `x: E`, `x.q <op> rhs`; `E.nonneg` is `q >= 0`."""
    return {
        "schema": "skylang.contract_ir.v1.5",
        "system": "S",
        "principals": [],
        "refinements": [],
        "entities": [{"name": "E", "fields": [["q", "Int"]], "invariants": [["nonneg", ["bin", ">=", ["name", "q"], ["int", 0]]]], "transitions": []}],
        "functions": [["M.f", [["a", "Int"]], "Int", [], [["bin", ">=", ["name", "result"], ["int", 0]]]]],
        "policies": [],
        "contracts": [{"name": "C", "params": [["n", "Int"]], "body": [
            ["ensure", ["bin", ">=", ["name", "n"], ["int", 0]]], ["lookup", "x", "E", ["int", 1]], ["assign", "x.q", op, rhs]]}],
    }


def test_ir_farkas_binds_rows_to_the_source():
    """Twin of `skylang-e3` `ir_farkas_binds_rows_to_the_source`: same IR, rows and multipliers."""
    plus, minus = _farkas_ir("+=", ["name", "n"]), _farkas_ir("-=", ["name", "n"])
    w = {"kind": "ir_farkas", "cases": [[0, 0, 1, 0, 0, 1, 1]]}
    assert _reason(plus, [_entry("E", "nonneg", TIER_CERTIFICATE, w)]) == "ok"
    # The same multipliers against a different source (q' = q - n) are not a refutation.
    assert "not a refutation" in _reason(minus, [_entry("E", "nonneg", TIER_CERTIFICATE, w)])
    # A callee's ensures can be used, and the obligation must say it assumes the callee.
    call = _farkas_ir("+=", ["call", "M.f", [["name", "n"]]])
    wc = {"kind": "ir_farkas", "cases": [[0, 0, 0, 0, 0, 1, 0, 0, 1, 1]]}
    assert "witness uses ['M.f']" in _reason(call, [_entry("E", "nonneg", TIER_CERTIFICATE, wc)])
    assumed = dict(_entry("E", "nonneg", TIER_CERTIFICATE, wc), assumes=["M.f"])
    assert _reason(call, [assumed]) == "ok"
    cert = build_proof_certificate("S", [assumed], call)
    assert "whose ensures is not certified" in verify_proof_certificate(cert, require_no_oracle=True).reason
    # An ir_farkas witness cannot hide inside another witness kind, and farkas_linear is gone.
    nested = {"kind": "case_split", "branches": [w]}
    assert "ir_farkas" in _reason(plus, [_entry("E", "nonneg", TIER_CERTIFICATE, nested)])
    unbound = {"kind": "farkas_linear", "variables": [], "constraints": [{"coeffs": {}, "rhs": "-1"}], "multipliers": ["1"]}
    assert "unknown witness kind" in _reason(plus, [_entry("E", "nonneg", TIER_CERTIFICATE, unbound)])


def test_ir_farkas_binds_overflow_to_the_source():
    """Python twin of `skylang-e3` `ir_farkas_binds_overflow_to_the_source` plus edge cases."""
    from skylang.kernel_e3.certificate import derive_cases

    def ovf_ir(body, extra_entities=None):
        ents = [
            {"name": "E", "fields": [["q", "Int"], ["tag", "String"], ["st", "Enum(A,B)"]], "invariants": [["nonneg", ["bin", ">=", ["name", "q"], ["int", 0]]]], "transitions": []}
        ] + (extra_entities or [])
        return {
            "schema": "skylang.contract_ir.v1.5",
            "system": "S",
            "principals": [],
            "refinements": [],
            "entities": ents,
            "functions": [["M.f", [["a", "Int"]], "Int", [], [["bin", ">=", ["name", "result"], ["int", 0]], ["bin", "<=", ["name", "result"], ["int", 5]]]]],
            "policies": [],
            "contracts": [{"name": "C", "params": [["n", "Int"], ["q_cap", "Int"], ["big", "Quantity"]], "body": body}],
        }

    base_body = [
        ["ensure", ["bin", ">=", ["name", "n"], ["int", 0]]],
        ["ensure", ["bin", "<=", ["name", "n"], ["int", 10]]],
        ["lookup", "x", "E", ["int", 1]],
        ["ensure", ["bin", "<=", ["name", "q_cap"], ["int", 100]]],
        ["ensure", ["bin", "<=", ["field", ["name", "x"], "q"], ["name", "q_cap"]]],
    ]
    good = ovf_ir(base_body + [["assign", "x.q", "+=", ["name", "n"]]])
    inv_w = {"kind": "ir_farkas", "cases": [[0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 1]]}
    ovf_w = {"kind": "ir_farkas", "cases": [[0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 1], [0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1]]}
    both = [_entry("E", "nonneg", TIER_CERTIFICATE, inv_w), _entry("arithmetic", "overflow", TIER_CERTIFICATE, ovf_w)]
    assert _reason(good, both) == "ok"

    # Removing the upper cap on `n` breaks the overflow refutation.
    uncapped = json.loads(json.dumps(good).replace('["int", 10]', '["int", 2147483647]'))
    assert "not a refutation" in _reason(uncapped, both)

    # Narrowing `let narrow: Int = big` produces Int-bounded cases (different count / fails old witness).
    narrow = ovf_ir(base_body + [["let", "narrow", "Int", ["name", "big"]], ["assign", "x.q", "+=", ["name", "n"]]])
    assert "needs" in _reason(narrow, both)
    assert len(derive_cases(narrow, "C", "arithmetic", "overflow")) == 4

    # Widening `let wide: Quantity = n` stays within Quantity bounds; non-numeric String/Enum skipped.
    wide_and_nonnum = ovf_ir(base_body + [
        ["let", "wide", "Quantity", ["name", "n"]],
        ["assign", "x.tag", "=", ["str", "ok"]],
        ["assign", "x.st", "=", ["name", "A"]],
        ["assign", "x.q", "+=", ["name", "n"]],
    ])
    assert len(derive_cases(wide_and_nonnum, "C", "arithmetic", "overflow")) == 4

    # Arithmetic inside ensure, if-condition, lookup key, return, construct, and entity pre-invariants.
    nested = ovf_ir(
        base_body + [
            ["ensure", ["bin", "<=", ["bin", "+", ["name", "n"], ["int", 1]], ["int", 11]]],
            ["if", ["bin", ">=", ["bin", "+", ["name", "n"], ["int", 0]], ["int", 0]], [["return", ["bin", "+", ["name", "n"], ["int", 1]]]], []],
            ["construct", "y", "E", [["q", ["bin", "+", ["name", "n"], ["int", 1]]]]],
        ],
        extra_entities=[{
            "name": "P",
            "fields": [["a", "Int"], ["b", "Int"]],
            "invariants": [["sum_ok", ["bin", ">=", ["bin", "+", ["name", "a"], ["name", "b"]], ["int", 0]]]],
            "transitions": [],
        }],
    )
    nested["contracts"][0]["body"].insert(0, ["lookup", "p", "P", ["bin", "+", ["name", "n"], ["int", 1]]])
    # lookup key n+1 (2) + pre-inv a+b (2) + ensure n+1 (2) + if-cond n+0 (2)
    # + then-branch return n+1 (2) + post-if 2 paths * (construct arg n+1 (2) + field q (2)) = 18.
    assert len(derive_cases(nested, "C", "arithmetic", "overflow")) == 18

    # Unbound interval_bound on overflow is rejected; nonlinear multiplication fails closed (incl. in _atoms fallback).
    assert "requires ir_farkas" in _reason(good, [_entry("E", "nonneg", TIER_Z3_ORACLE), _entry("arithmetic", "overflow", TIER_CERTIFICATE, BOUND)])
    nonlin = ovf_ir(base_body + [["assign", "x.q", "=", ["bin", "*", ["name", "n"], ["name", "n"]]]])
    assert "linear value" in _reason(nonlin, [_entry("E", "nonneg", TIER_Z3_ORACLE), _entry("arithmetic", "overflow", TIER_CERTIFICATE, ovf_w)])
    nonlin_pred = ovf_ir(base_body + [["ensure", ["call", "pred", [["bin", "*", ["name", "n"], ["name", "n"]]]]], ["assign", "x.q", "+=", ["name", "n"]]])
    assert "linear value" in _reason(nonlin_pred, [_entry("E", "nonneg", TIER_Z3_ORACLE), _entry("arithmetic", "overflow", TIER_CERTIFICATE, ovf_w)])

    # Unknown type (e.g. unmodelled refinement or unknown call) fails closed on overflow.
    unk_let = ovf_ir(base_body + [["let", "u", "DiscountPct", ["name", "n"]], ["assign", "x.q", "+=", ["name", "n"]]])
    assert "known numeric type" in _reason(unk_let, both)

    # Callee assumption in overflow is enforced.
    call_ovf = ovf_ir(base_body + [["assign", "x.q", "+=", ["call", "M.f", [["name", "n"]]]]])
    call_w = {"kind": "ir_farkas", "cases": [[0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1], [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 1, 1]]}
    assert "witness uses ['M.f']" in _reason(call_ovf, [_entry("E", "nonneg", TIER_Z3_ORACLE), _entry("arithmetic", "overflow", TIER_CERTIFICATE, call_w)])
    assumed = dict(_entry("arithmetic", "overflow", TIER_CERTIFICATE, call_w), assumes=["M.f"])
    assert _reason(call_ovf, [_entry("E", "nonneg", TIER_Z3_ORACLE), assumed]) == "ok"


def test_z3_path_emits_ir_farkas_bound_to_the_source():
    showcase = ROOT / "examples" / "polyglot_control_plane"
    res, _loaded = compile_project(showcase, run_surfaces=False, use_cache=False)
    cert = res.verify.proof_certificate
    inv_farkas = {o["invariant"]: o["assumes"] for o in cert["obligations"] if o["witness"]["kind"] == "ir_farkas" and o["entity"] != "arithmetic"}
    # nonneg_res needs `fee >= 0`, which only ClearingMath.settled_fee's ensures supplies.
    assert inv_farkas == {"nonneg_bal": [], "nonneg_res": ["ClearingMath.settled_fee"]}
    ovf_farkas = [o for o in cert["obligations"] if o["entity"] == "arithmetic" and o["invariant"] == "overflow" and o["contract"] == "SettleClearing"]
    assert len(ovf_farkas) == 6
    assert all(o["witness"]["kind"] == "ir_farkas" and o["assumes"] == ["ClearingMath.settled_fee", "RiskWorker.score_margin"] for o in ovf_farkas)
    assert verify_proof_certificate(cert).ok
    # Reusing the witnesses on an edited source fails: they are bound to the IR's rows.
    other = json.loads(json.dumps(cert["contract_ir"]).replace(
        '["field", ["name", "acct"], "reserved"], ["name", "fee"]]', '["field", ["name", "acct"], "reserved"], ["int", 0]]'))
    assert other != cert["contract_ir"]
    edited = build_proof_certificate(cert["system"], cert["obligations"], other)
    assert "not a refutation" in verify_proof_certificate(edited).reason


@needs_native
def test_z3_path_binds_overflow_on_showcase_and_worlddiff(tmp_path: Path):
    base_lx = ROOT / "examples" / "laser_forge" / "worlddiff" / "base.lx"
    res = compile_source(base_lx.read_text(encoding="utf-8"), source_dir=base_lx.parent, run_surfaces=False, use_cache=False)
    assert res.halted is False, res.diagnostics
    cert = res.verify.proof_certificate
    assert cert is not None
    assert cert["summary"]["total"] == 4
    assert cert["summary"][TIER_Z3_ORACLE] == 0
    assert all(o["witness"]["kind"] == "ir_farkas" for o in cert["obligations"])
    ir_py = contract_ir(parse_source(base_lx.read_text(encoding="utf-8")))
    chk = verify_proof_certificate(cert, require_no_oracle=True, expected_ir=ir_py)
    assert chk.ok and chk.checked_count == 4 and chk.oracle_count == 0

    ir_proc = subprocess.run([str(NATIVE_BIN), "parse", str(base_lx), "--json", "--ir"], capture_output=True, text=True, encoding="utf-8")
    assert ir_proc.returncode == 0, ir_proc.stderr
    cert_path, ir_path = tmp_path / "cert.json", tmp_path / "ir.json"
    cert_path.write_text(json.dumps(cert), encoding="utf-8")
    ir_path.write_text(ir_proc.stdout, encoding="utf-8")
    out = subprocess.run([str(VERIFY_BIN), str(cert_path), "--ir", str(ir_path), "--strict-no-oracle", "--json"], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout
    rs = json.loads(out.stdout)
    assert rs["ok"] is True and rs["checked_count"] == 4 and rs["oracle_count"] == 0


def _python_certs():
    for p in example_files():
        res = compile_source(p.read_text(encoding="utf-8"), source_dir=p.parent, run_surfaces=False, use_cache=False)
        if res.verify is not None and res.verify.proof_certificate is not None:
            yield p, res.verify.proof_certificate


def test_every_example_certificate_passes_the_binding_checker():
    seen = 0
    for p, cert in _python_certs():
        chk = verify_proof_certificate(cert, expected_ir=contract_ir(parse_source(p.read_text(encoding="utf-8"))))
        assert chk.ok, f"{p}: {chk.reason}"
        seen += 1
    assert seen >= 8


@needs_native
def test_python_certificates_pass_skylang_verify_bound_to_the_rust_ir(tmp_path: Path):
    """Exit gate item 2, Python -> Rust: the IR comes from the independent Rust front end."""
    for p, cert in _python_certs():
        ir = subprocess.run([str(NATIVE_BIN), "parse", str(p), "--json", "--ir"], capture_output=True, text=True, encoding="utf-8")
        assert ir.returncode == 0, f"{p}: {ir.stderr}"
        cert_path, ir_path = tmp_path / "cert.json", tmp_path / "ir.json"
        cert_path.write_text(json.dumps(cert), encoding="utf-8")
        ir_path.write_text(ir.stdout, encoding="utf-8")
        out = subprocess.run([str(VERIFY_BIN), str(cert_path), "--ir", str(ir_path), "--json"], capture_output=True, text=True)
        assert json.loads(out.stdout)["ok"] is True, f"{p}: {out.stdout}"


@needs_native
def test_rust_certificates_pass_certificate_py_bound_to_the_python_ir(tmp_path: Path):
    """Exit gate item 2, Rust -> Python."""
    src = tmp_path / "ledger.lx"
    src.write_text(LEDGER, encoding="utf-8")
    out = subprocess.run([str(NATIVE_BIN), "check", str(src), "--json"], capture_output=True, text=True, encoding="utf-8")
    cert = json.loads(out.stdout).get("proof_certificate")
    assert cert is not None, out.stdout
    chk = verify_proof_certificate(cert, require_no_oracle=True, expected_ir=contract_ir(parse_source(LEDGER)))
    assert chk.ok, chk.reason


SLICE1A_FULL = """system Treasury:
  principal Actor:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  refine PosAmount: Currency(USD) where self >= 0.01 && self <= 5000.00

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    limit: Currency(USD)
    status: Enum(Open, Frozen, Closed)
    transitions status:
      Open -> Frozen | Closed
      Frozen -> Open | Closed
    invariant nonneg: balance >= 0.00

  store Db: Relational<Account>

  policy acct_tenant on Account: actor.orgId == row.orgId || actor.role == Admin
  policy acct_freeze on Account.status: actor.role == Admin

  contract AdjustAndFreeze(actor: Actor, id: UUID, delta: PosAmount, mode: Int):
    guarantee: Atomic
    a = Db.get(Account, id) else "NF"
    if (actor.orgId != a.orgId):
      require actor.role == Admin else "FORBIDDEN"
    require actor.role == Admin else "ROLE"
    require a.status == Open else "NOT_OPEN"
    require mode >= 0 && mode <= 2 else "MODE"
    if (mode == 0):
      require a.balance <= 10000.00 else "CAP"
      a.balance += delta
    elif (mode == 1):
      a.balance += 0.00
    else:
      a.status = Frozen
    Db.save(a)
"""


def test_ir_transitions_and_policy_source_binding():
    res = compile_source(SLICE1A_FULL, run_surfaces=False, use_cache=False, no_z3=True)
    assert not res.halted, res.diagnostics
    cert = res.verify.proof_certificate
    assert cert is not None
    kinds = {o["invariant"]: o["witness"]["kind"] for o in cert["obligations"]}
    assert kinds["transitions.status"] == "ir_transitions"
    assert kinds["policy.acct_tenant"] == "ir_policy"
    assert kinds["policy.acct_freeze"] == "ir_policy"
    assert kinds["non_vacuity.entity"] == "ir_non_vacuity"
    assert verify_proof_certificate(cert, require_no_oracle=True, expected_ir=contract_ir(parse_source(SLICE1A_FULL))).ok

    # Disallowed transition fails sat.
    bad_tr = SLICE1A_FULL.replace("require a.status == Open", "require a.status == Closed")
    r_tr = compile_source(bad_tr, run_surfaces=False, use_cache=False, no_z3=True)
    assert r_tr.halted
    assert any(o.invariant == "transitions.status" and o.status == "sat" for o in r_tr.verify.obligations)

    # Unguarded tenant policy fails closed; missing principal fails sat.
    bad_pol = (
        SLICE1A_FULL
        .replace("    if (actor.orgId != a.orgId):\n      require actor.role == Admin else \"FORBIDDEN\"\n", "")
        .replace("    require actor.role == Admin else \"ROLE\"\n", "")
    )
    r_pol = compile_source(bad_pol, run_surfaces=False, use_cache=False, no_z3=True)
    assert r_pol.halted
    assert any(o.invariant == "policy.acct_tenant" and o.status in ("needs_z3", "sat") for o in r_pol.verify.obligations)

    no_prin = SLICE1A_FULL.replace("  principal Actor:\n    id: UUID\n    orgId: UUID\n    role: Enum(Member, Admin)\n\n", "").replace("actor: Actor", "actor: Int")
    r_np = compile_source(no_prin, run_surfaces=False, use_cache=False, no_z3=True)
    assert r_np.halted

    # Broken elif branch fails sat; broken refine fails sat; non-zero int in Currency fails closed.
    bad_elif = SLICE1A_FULL.replace("a.balance += 0.00", "a.balance = 0.00 - 1.00")
    r_el = compile_source(bad_elif, run_surfaces=False, use_cache=False, no_z3=True)
    assert r_el.halted
    assert any(o.invariant == "nonneg" and o.status == "sat" for o in r_el.verify.obligations)

    bad_ref = SLICE1A_FULL.replace("a.balance += delta", "let x: PosAmount = 0.00\n      a.balance += delta")
    r_rf = compile_source(bad_ref, run_surfaces=False, use_cache=False, no_z3=True)
    assert r_rf.halted
    assert any(o.invariant == "refine.PosAmount" and o.status == "sat" for o in r_rf.verify.obligations)

    bad_cur = SLICE1A_FULL.replace("a.balance += 0.00", "a.balance += 5")
    r_cu = compile_source(bad_cur, run_surfaces=False, use_cache=False, no_z3=True)
    assert r_cu.halted


@needs_native
def test_bidirectional_cross_verification_slice_1a(tmp_path: Path):
    lx = tmp_path / "treasury.lx"
    lx.write_text(SLICE1A_FULL, encoding="utf-8")

    # 1. Python --no-z3 -> skylang-verify against Rust IR
    py_res = compile_source(SLICE1A_FULL, run_surfaces=False, use_cache=False, no_z3=True)
    assert not py_res.halted, py_res.diagnostics
    py_cert = py_res.verify.proof_certificate
    ir_proc = subprocess.run([str(NATIVE_BIN), "parse", str(lx), "--json", "--ir"], capture_output=True, text=True, encoding="utf-8")
    assert ir_proc.returncode == 0, ir_proc.stderr
    cp, ip = tmp_path / "py_cert.json", tmp_path / "rs_ir.json"
    cp.write_text(json.dumps(py_cert), encoding="utf-8")
    ip.write_text(ir_proc.stdout, encoding="utf-8")
    chk_rs = subprocess.run([str(VERIFY_BIN), str(cp), "--ir", str(ip), "--strict-no-oracle", "--json"], capture_output=True, text=True, encoding="utf-8")
    assert chk_rs.returncode == 0, chk_rs.stdout + chk_rs.stderr
    assert json.loads(chk_rs.stdout)["ok"] is True

    # Tampered policy IR rejected by skylang-verify
    tampered_ir = json.loads(ir_proc.stdout)
    tampered_ir["policies"][1][3] = ["bin", "==", ["field", ["name", "actor"], "role"], ["name", "Member"]]
    tip = tmp_path / "tampered_ir.json"
    tip.write_text(json.dumps(tampered_ir), encoding="utf-8")
    bad_chk = subprocess.run([str(VERIFY_BIN), str(cp), "--ir", str(tip), "--strict-no-oracle", "--json"], capture_output=True, text=True, encoding="utf-8")
    assert json.loads(bad_chk.stdout)["ok"] is False

    # 2. skylang-native -> Python verify_proof_certificate against Python IR
    rs_out = subprocess.run([str(NATIVE_BIN), "check", str(lx), "--json"], capture_output=True, text=True, encoding="utf-8")
    rs_json = json.loads(rs_out.stdout)
    assert rs_json["passed"] is True, rs_out.stdout
    rs_cert = rs_json.get("proof_certificate")
    assert rs_cert is not None
    chk_py = verify_proof_certificate(rs_cert, require_no_oracle=True, expected_ir=contract_ir(parse_source(SLICE1A_FULL)))
    assert chk_py.ok, chk_py.reason


@needs_native
def test_ir_non_vacuity_entity_and_relation_cross_verification(tmp_path: Path):
    # 1. Bidirectional cross-verification on standalone entity invariants + refinement.
    ent_src = """system NonVacEntity:
  refine PosPrice: Currency(USD) where self > 0.00
  entity Item:
    id: UUID
    price: PosPrice
    qty: Quantity
    invariant min_qty: qty >= 1
  entity Note:
    id: UUID
    status: Enum(Draft, Active)
    note: Optional<String>
    invariant active_note: status != Active || note.isSome
  store Db: Relational<Item, Note>
  contract Restock(id: UUID, add: Quantity):
    guarantee: Atomic
    require add >= 1 && add <= 100 else "BAD"
    row = Db.get(Item, id) else reject("NF")
    require row.qty <= 1000000 else "CAP"
    row.qty += add
    Db.save(row)
"""
    elx = tmp_path / "nonvac_ent.lx"
    elx.write_text(ent_src, encoding="utf-8")
    py_res = compile_source(ent_src, run_surfaces=False, use_cache=False, no_z3=True)
    assert not py_res.halted, py_res.diagnostics
    py_cert = py_res.verify.proof_certificate
    nv_py = [o for o in py_cert["obligations"] if o["invariant"] == "non_vacuity.entity"]
    assert len(nv_py) == 2 and all(o["witness"]["kind"] == "ir_non_vacuity" for o in nv_py)

    ir_proc = subprocess.run([str(NATIVE_BIN), "parse", str(elx), "--json", "--ir"], capture_output=True, text=True, encoding="utf-8")
    assert ir_proc.returncode == 0, ir_proc.stderr
    cp, ip = tmp_path / "py_nv.json", tmp_path / "rs_nv_ir.json"
    cp.write_text(json.dumps(py_cert), encoding="utf-8")
    ip.write_text(ir_proc.stdout, encoding="utf-8")
    chk_rs = subprocess.run([str(VERIFY_BIN), str(cp), "--ir", str(ip), "--strict-no-oracle", "--json"], capture_output=True, text=True, encoding="utf-8")
    assert chk_rs.returncode == 0, chk_rs.stdout + chk_rs.stderr
    assert json.loads(chk_rs.stdout)["ok"] is True

    rs_out = subprocess.run([str(NATIVE_BIN), "check", str(elx), "--json"], capture_output=True, text=True, encoding="utf-8")
    rs_json = json.loads(rs_out.stdout)
    assert rs_json["passed"] is True, rs_out.stdout
    rs_cert = rs_json["proof_certificate"]
    assert any(o["invariant"] == "non_vacuity.entity" and o["witness"]["kind"] == "ir_non_vacuity" for o in rs_cert["obligations"])
    chk_py = verify_proof_certificate(rs_cert, require_no_oracle=True, expected_ir=contract_ir(parse_source(ent_src)))
    assert chk_py.ok, chk_py.reason

    # Adversarial tampering: row breaking min_qty or refinement or edited IR rejected by both.
    bad_qty = json.loads(json.dumps(py_cert["obligations"]))
    bad_qty[0]["witness"]["rows"]["row"]["qty"] = 0
    bad_ref = json.loads(json.dumps(py_cert["obligations"]))
    bad_ref[0]["witness"]["rows"]["row"]["price"] = 0
    bad_kind = json.loads(json.dumps(py_cert["obligations"]))
    bad_kind[0]["witness"] = {"kind": "interval_bound", "derived": {"lo": 1, "hi": 1}, "goal": {"lo": 1}}
    for bad_obs, exp_sub in ((bad_qty, "invariant"), (bad_ref, "refinement"), (bad_kind, "requires ir_non_vacuity")):
        bc = build_proof_certificate("NonVacEntity", bad_obs, py_cert["contract_ir"])
        assert exp_sub in verify_proof_certificate(bc, require_no_oracle=True).reason
        bp = tmp_path / "bad_nv.json"
        bp.write_text(json.dumps(bc), encoding="utf-8")
        rchk = json.loads(subprocess.run([str(VERIFY_BIN), str(bp), "--strict-no-oracle", "--json"], capture_output=True, text=True).stdout)
        assert rchk["ok"] is False and exp_sub in rchk["reason"]

    # 2. Relation non-vacuity on both an example project and an inline relation spec.
    from skylang.project import compile_project
    grid_main = ROOT / "examples" / "grid_control_tower" / "main.lx"
    py_grid, _ = compile_project(grid_main, run_surfaces=False, use_cache=False, no_z3=True)
    assert any(o.invariant == "non_vacuity.relation.order_org_integrity" and o.status == "unsat" for o in py_grid.verify.obligations)
    rs_grid = json.loads(subprocess.run([str(NATIVE_BIN), "check", str(grid_main), "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
    assert any(o["invariant"] == "non_vacuity.relation.order_org_integrity" and o["status"] == "unsat" for o in rs_grid["obligations"])

    rel_src = """system NonVacRel:
  entity Org:
    id: UUID
  entity Order:
    id: UUID
    orgId: ref<Org>
    invariant ok: id != ""
  store Db: Relational<Org, Order>
  relation same_org on Order(orgId -> Org): row.orgId == orgId.id
"""
    rlx = tmp_path / "nonvac_rel.lx"
    rlx.write_text(rel_src, encoding="utf-8")
    rel_py = compile_source(rel_src, run_surfaces=False, use_cache=False, no_z3=True)
    rel_ir_rs = json.loads(subprocess.run([str(NATIVE_BIN), "parse", str(rlx), "--json", "--ir"], capture_output=True, text=True, encoding="utf-8").stdout)
    rel_obs = [o for o in json.loads(json.dumps(build_proof_certificate("NonVacRel", [
        {"contract": "NonVacRel", "entity": "Order", "invariant": "non_vacuity.entity", "formula": "exists row", "status": "unsat", "proof_tier": TIER_CONSTRUCTION,
         "witness": {"kind": "ir_non_vacuity", "rows": {"row": {"id": "u0", "orgId": "u0"}}}, "assumes": []},
        {"contract": "NonVacRel", "entity": "Order", "invariant": "non_vacuity.relation.same_org", "formula": "exists row", "status": "unsat", "proof_tier": TIER_CONSTRUCTION,
         "witness": {"kind": "ir_non_vacuity", "rows": {"row": {"id": "u0", "orgId": "u0"}, "orgId": {"id": "u0"}}}, "assumes": []},
    ], contract_ir(parse_source(rel_src)))))["obligations"]]
    rel_cert = build_proof_certificate("NonVacRel", rel_obs, rel_ir_rs)
    assert verify_proof_certificate(rel_cert, require_no_oracle=True, expected_ir=contract_ir(parse_source(rel_src))).ok
    rcp = tmp_path / "rel_cert.json"
    rcp.write_text(json.dumps(rel_cert), encoding="utf-8")
    assert json.loads(subprocess.run([str(VERIFY_BIN), str(rcp), "--strict-no-oracle", "--json"], capture_output=True, text=True).stdout)["ok"] is True

    # Tampered FK target id fails closed in both checkers.
    bad_rel = json.loads(json.dumps(rel_obs))
    bad_rel[1]["witness"]["rows"]["orgId"]["id"] = "u1"
    bad_rel_cert = build_proof_certificate("NonVacRel", bad_rel, rel_ir_rs)
    assert "foreign key link" in verify_proof_certificate(bad_rel_cert, require_no_oracle=True).reason
    brp = tmp_path / "bad_rel.json"
    brp.write_text(json.dumps(bad_rel_cert), encoding="utf-8")
    br_rs = json.loads(subprocess.run([str(VERIFY_BIN), str(brp), "--strict-no-oracle", "--json"], capture_output=True, text=True).stdout)
    assert br_rs["ok"] is False and "foreign key link" in br_rs["reason"]
    assert len(list(tmp_path.glob("*.json"))) >= 1 and len(rel_py.verify.obligations) >= 2
