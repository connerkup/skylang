"""Tests for v0.4 PR B: DoF collapse gate (LXD002), abstract contracts, and Spec-vs-Realization refinement (LXD001)."""

from __future__ import annotations

from pathlib import Path
import json

from skylang.build import build_project
from skylang.cli import main as cli_main
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.worlds import verify_refinement


ABSTRACT_SPEC_SOURCE = """
system LedgerSpec {
  dof: open

  entity Account {
    id: UUID
    balance: Quantity
    invariant non_neg: balance >= 10
  }

  store Db: Relational<Account>

  abstract contract Debit(account_id: UUID, amount: Quantity) {
    requires amount > 0
    ensures Account.balance >= 10
  }

  contract TopUp(account_id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, account_id) else reject("NOT_FOUND")
      ensure amount > 0 else reject("BAD_AMOUNT")
      ensure amount <= 9007199254740991 else reject("OVER_CAP")
      ensure acc.balance <= 9007199254740991 - amount else reject("OVERFLOW")
      acc.balance += amount
      Db.save(acc)
    }
  }
}
"""


VALID_IMPL_SOURCE = """
system LedgerProd refines LedgerSpec {
  dof: 1

  entity Account {
    id: UUID
    balance: Quantity
    invariant non_neg: balance >= 10
    invariant capped: balance <= 1000000
  }

  store Db: Relational<Account>

  contract Debit(account_id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, account_id) else reject("NOT_FOUND")
      ensure amount > 0 else reject("BAD_AMOUNT")
      ensure acc.balance - amount >= 10 else reject("INSUFFICIENT_FUNDS")
      acc.balance -= amount
      Db.save(acc)
    }
  }

  contract TopUp(account_id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, account_id) else reject("NOT_FOUND")
      ensure amount > 0 else reject("BAD_AMOUNT")
      ensure amount <= 5000 else reject("OVER_CAP")
      ensure acc.balance + amount <= 1000000 else reject("CAP_EXCEEDED")
      acc.balance += amount
      Db.save(acc)
    }
  }
}
"""


def test_open_spec_compiles_cleanly_but_halts_build_with_lxd002(tmp_path: Path) -> None:
    res = compile_source(ABSTRACT_SPEC_SOURCE, run_surfaces=False)
    assert not res.halted, f"abstract spec should compile cleanly, got {res.diagnostics}"

    spec_file = tmp_path / "spec.lx"
    spec_file.write_text(ABSTRACT_SPEC_SOURCE, encoding="utf-8")
    out_dir = tmp_path / "dist"
    brep = build_project(spec_file, out_dir)
    assert brep.halted
    codes = {d["code"] for d in brep.diagnostics}
    assert "LXD002" in codes
    assert not (out_dir / "server.ts").exists()


def test_explicit_dof_zero_halts_at_resolution_with_lxd002() -> None:
    src = """
    system ZeroSys {
      dof: 0
      entity Item { id: UUID }
      store Db: Relational<Item>
    }
    """
    res = compile_source(src, run_surfaces=False)
    assert res.halted
    assert any(d["code"] == "LXD002" for d in res.diagnostics)


def test_valid_refinement_proves_lxd_and_builds_manifest(tmp_path: Path, capsys) -> None:
    spec_prog = parse_source(ABSTRACT_SPEC_SOURCE)
    impl_prog = parse_source(VALID_IMPL_SOURCE)
    rrep = verify_refinement(spec_prog, impl_prog)
    assert rrep.passed, f"expected valid refinement, got {rrep.failures}"

    spec_file = tmp_path / "spec.lx"
    impl_file = tmp_path / "impl.lx"
    spec_file.write_text(ABSTRACT_SPEC_SOURCE, encoding="utf-8")
    impl_file.write_text(VALID_IMPL_SOURCE, encoding="utf-8")

    rc = cli_main(["check", str(impl_file), "--refines", str(spec_file), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["refinement"]["passed"] is True

    out_dir = tmp_path / "dist"
    brep = build_project(impl_file, out_dir)
    assert not brep.halted, f"expected build success, got {brep.diagnostics}"
    manifest = json.loads((out_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["dof_spec"] == 1
    assert manifest["refines"] == "LedgerSpec"
    assert "semantic_dof" in manifest
    assert "waivers" in manifest


def test_finite_dof_envelope_two_builds_cleanly(tmp_path: Path) -> None:
    src = """
    system DualOutcome {
      dof: 2
      entity Ticket {
        id: UUID
        status: Enum(Open, Closed)
      }
      store Db: Relational<Ticket>
      contract Close(id: UUID) {
        guarantee: Atomic
        onExecute {
          t = Db.get(Ticket, id) else reject("NOT_FOUND")
          t.status = Closed
          Db.save(t)
        }
      }
    }
    """
    f = tmp_path / "dual.lx"
    f.write_text(src, encoding="utf-8")
    out_dir = tmp_path / "dist"
    brep = build_project(f, out_dir)
    assert not brep.halted, f"dof: 2 should build cleanly, got {brep.diagnostics}"
    manifest = json.loads((out_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["dof_spec"] == 2


def test_invalid_refinement_violating_invariant_contract_and_ensures_fails_lxd001() -> None:
    spec_prog = parse_source(ABSTRACT_SPEC_SOURCE)

    # 1. Entity invariant weakened (allows balance < 10)
    bad_ent = VALID_IMPL_SOURCE.replace("invariant non_neg: balance >= 10", "invariant non_neg: balance >= 0")
    r_ent = verify_refinement(spec_prog, parse_source(bad_ent))
    assert not r_ent.passed
    assert any(f.code == "LXD001" for f in r_ent.failures)

    # 2. Concrete contract TopUp expanded (removes amount > 0 guard, violating spec TopUp)
    bad_contract = VALID_IMPL_SOURCE.replace('ensure amount > 0 else reject("BAD_AMOUNT")\n      ensure amount <= 5000', 'ensure amount >= 0 else reject("BAD_AMOUNT")\n      ensure amount <= 5000')
    r_con = verify_refinement(spec_prog, parse_source(bad_contract))
    assert not r_con.passed
    assert any(f.code == "LXD001" and "contract.TopUp" in f.scope for f in r_con.failures)

    # 3. Abstract contract Debit violates `requires amount > 0` (allows amount == 0)
    bad_abs = VALID_IMPL_SOURCE.replace(
        'ensure amount > 0 else reject("BAD_AMOUNT")\n      ensure acc.balance - amount >= 10',
        'ensure amount >= 0 else reject("BAD_AMOUNT")\n      ensure acc.balance - amount >= 10',
    )
    r_abs = verify_refinement(spec_prog, parse_source(bad_abs))
    assert not r_abs.passed
    assert any(f.code == "LXD001" and "abstract_contract.Debit" in f.scope for f in r_abs.failures)


def test_contradictory_abstract_contract_halts_with_lxv002() -> None:
    src = """
    system BadAbs {
      dof: open
      entity Account { id: UUID balance: Quantity }
      store Db: Relational<Account>
      abstract contract Impossible(x: Quantity) {
        requires x > 10
        ensures x < 5
      }
    }
    """
    res = compile_source(src, run_surfaces=False)
    assert res.halted
    diags = [d for d in res.diagnostics if d["code"] == "LXV002"]
    assert diags
    failed_obs = [o for o in res.verify.obligations if o.status != "unsat"]
    assert failed_obs
    assert "unsat_core" in failed_obs[0].counterexample
    assert res.verify.semantic_dof["BadAbs/Impossible"]["status"] == "empty"
