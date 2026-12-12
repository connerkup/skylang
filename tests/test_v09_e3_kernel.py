"""Tests for v0.9-1 Tiny Zero-Z3 Constructive & Proof-Certificate Kernel (E3)."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
import subprocess
import sys

from skylang.build import build_project
from skylang.kernel_e3.certificate import (
    TIER_CERTIFICATE,
    TIER_CONSTRUCTION,
    TIER_Z3_ORACLE,
    build_proof_certificate,
    verify_proof_certificate,
)
from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
KERNEL_DIR = ROOT / "src" / "skylang" / "kernel_e3"

CONSTRUCTIVE_LEDGER = """
system Treasury {
  entity Vault {
    id: UUID
    balance: Int
    invariant non_negative: balance >= 0
  }
  store Db: Relational<Vault>

  contract deposit(v_id: UUID, delta: Int) {
    guarantee: Atomic
    onExecute {
      ensure delta >= 0 else reject("negative delta")
      ensure delta <= 1000 else reject("delta too large")
      v = Db.get(Vault, v_id) else reject("not found")
      ensure v.balance <= 1000000 else reject("balance cap")
      v.balance = v.balance + delta
      Db.save(v)
    }
  }

  contract withdraw(v_id: UUID, amount: Int) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 0 else reject("negative amount")
      v = Db.get(Vault, v_id) else reject("not found")
      ensure v.balance >= amount else reject("insufficient funds")
      v.balance = v.balance - amount
      Db.save(v)
    }
  }
}
"""


def test_e3_kernel_zero_z3_imports_and_loc_budget():
    total_lines = 0
    py_files = sorted(KERNEL_DIR.glob("*.py"))
    assert py_files, "kernel_e3 must contain Python modules"
    for path in py_files:
        src = path.read_text(encoding="utf-8")
        total_lines += len(src.splitlines())
        tree = ast.parse(src, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("z3"), f"{path} imports z3"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith("z3"), f"{path} imports from z3"
    # Line budgets moved to tests/test_e3_v2_budgets.py (E3 v2 charter).


def test_e3_no_z3_cli_subprocess_never_loads_z3(tmp_path: Path):
    spec_path = tmp_path / "treasury.lx"
    spec_path.write_text(CONSTRUCTIVE_LEDGER, encoding="utf-8")

    probe = f"""
import sys
from skylang.cli import main
rc = main(["check", "--no-z3", "--json", {str(spec_path)!r}])
assert "z3" not in sys.modules, f"z3 was loaded: {{'z3' in sys.modules}}"
raise SystemExit(rc)
"""
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(proc.stdout)
    assert data["halted"] is False
    assert data["verify"]["passed"] is True
    assert all(t == TIER_CONSTRUCTION for t in data["verify"]["proof_tiers"].values())
    cert = data["verify"]["proof_certificate"]
    assert cert is not None
    chk = verify_proof_certificate(cert, require_no_oracle=True)
    assert chk.ok is True and chk.checked_count >= 2 and chk.oracle_count == 0


def test_e3_constructive_rejects_violation_overspec_and_z3_only(tmp_path: Path):
    # 1. Invariant violation
    bad_violation = """
system Bad {
  entity Box {
    id: UUID
    qty: Int
    invariant non_neg: qty >= 0
  }
  store Db: Relational<Box>
  contract drop(b_id: UUID) {
    guarantee: Atomic
    onExecute {
      b = Db.get(Box, b_id) else reject("not found")
      b.qty = 0 - 1
      Db.save(b)
    }
  }
}
"""
    res_bad = compile_source(bad_violation, run_surfaces=False, no_z3=True)
    assert res_bad.halted is True
    assert any(o.status == "sat" for o in res_bad.verify.obligations), (
        res_bad.diagnostics,
        res_bad.verify.obligations,
    )

    # 2. Overspecified entity (DoF = 0)
    overspec = """
system Contra {
  entity Band {
    id: UUID
    level: Int
    invariant lo: level >= 10
    invariant hi: level <= 5
  }
  store Db: Relational<Band>
  contract noop(b_id: UUID) {
    guarantee: Atomic
    onExecute {
      b = Db.get(Band, b_id) else reject("not found")
      b.level = 10
      Db.save(b)
    }
  }
}
"""
    res_over = compile_source(overspec, run_surfaces=False, no_z3=True)
    assert res_over.halted is True
    assert any(o.invariant == "dof.overspecified" and o.status == "sat" for o in res_over.verify.obligations), (
        res_over.diagnostics,
        res_over.verify.obligations,
    )

    # 3. While loop outside Tier 1 fails closed with LXE301
    while_spec = """
system LoopSys {
  entity Counter {
    id: UUID
    n: Int
    invariant non_neg: n >= 0
  }
  store Db: Relational<Counter>
  contract spin(c_id: UUID) {
    guarantee: Atomic
    onExecute {
      c = Db.get(Counter, c_id) else reject("not found")
      while c.n > 0 invariant c.n >= 0 decreases c.n {
        c.n = c.n - 1
      }
      Db.save(c)
    }
  }
}
"""
    lx = tmp_path / "loop.lx"
    lx.write_text(while_spec, encoding="utf-8")
    res_loop = compile_source(while_spec, run_surfaces=False, no_z3=True)
    assert res_loop.halted is True
    assert any(d.get("code") == "LXE301" for d in res_loop.diagnostics)


def test_e3_farkas_certificate_generation_cli_and_tamper_rejection(tmp_path: Path):
    # Requires linear Farkas reasoning across two variables where interval alone loses correlation:
    # b + d >= 10, c = b - 5, d <= 2  =>  b >= 8  =>  c >= 3 >= 0.
    farkas_src = """
system Correlated {
  entity Account {
    id: UUID
    bal: Int
    invariant positive: bal >= 0
  }
  store Db: Relational<Account>
  contract adjust(a_id: UUID, fee: Int, credit: Int) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, a_id) else reject("not found")
      ensure a.bal <= 1000000 else reject("bal cap")
      ensure credit >= 0 else reject("credit min")
      ensure credit <= 2 else reject("credit cap")
      ensure a.bal + credit >= 10 else reject("floor")
      ensure fee >= 0 else reject("fee min")
      ensure fee <= 8 else reject("fee cap")
      a.bal = a.bal - fee
      Db.save(a)
    }
  }
}
"""
    res = compile_source(farkas_src, run_surfaces=False, use_cache=False)
    assert res.halted is False
    cert = res.verify.proof_certificate
    assert cert is not None
    tiers = [e["proof_tier"] for e in cert["obligations"]]
    assert TIER_CERTIFICATE in tiers, f"expected Farkas proved_by_certificate in {cert}"
    farkas_entries = [e for e in cert["obligations"] if e["proof_tier"] == TIER_CERTIFICATE]
    assert [(e["entity"], e["invariant"], e["witness"]["kind"]) for e in farkas_entries] == [
        ("arithmetic", "overflow", "ir_farkas"),
        ("arithmetic", "overflow", "ir_farkas"),
        ("arithmetic", "overflow", "ir_farkas"),
        ("Account", "positive", "ir_farkas"),
    ]
    assert [e for e in cert["obligations"] if e["proof_tier"] == TIER_Z3_ORACLE] == []

    cert_path = tmp_path / "proof_cert.json"
    cert_path.write_text(json.dumps(cert, indent=2), encoding="utf-8")

    def cli(*extra):
        return subprocess.run(
            [sys.executable, "-m", "skylang.cli", "verify-cert", *extra, str(cert_path)],
            cwd=str(ROOT), capture_output=True, text=True,
        )

    proc = cli()
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "ok=True" in proc.stdout
    assert cli("--strict-no-oracle").returncode == 0

    # Tamper 1: corrupt the Farkas multipliers (the row they reference no longer cancels)
    t1 = copy.deepcopy(cert)
    for e in t1["obligations"]:
        if e["witness"]["kind"] == "ir_farkas":
            e["witness"]["cases"][0] = [m + 1 for m in e["witness"]["cases"][0]]
            break
    t1 = build_proof_certificate(t1["system"], t1["obligations"], t1["contract_ir"])
    assert verify_proof_certificate(t1).ok is False

    # Tamper 2: corrupt obligation sha256 or claim proved_by_construction with z3_oracle witness
    t2 = copy.deepcopy(cert)
    t2["obligations"][0]["proof_tier"] = TIER_CONSTRUCTION
    t2["obligations"][0]["witness"] = {"kind": "z3_oracle"}
    assert verify_proof_certificate(t2).ok is False


def test_e3_build_project_emits_proof_cert_json(tmp_path: Path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.lx").write_text(CONSTRUCTIVE_LEDGER, encoding="utf-8")
    out = tmp_path / "dist"
    bres = build_project(proj, out)
    assert bres.halted is False
    cert_file = out / "proof_cert.json"
    assert cert_file.is_file()
    cert_data = json.loads(cert_file.read_text(encoding="utf-8"))
    assert verify_proof_certificate(cert_data, require_no_oracle=True).ok is True
    assert [e for e in cert_data["obligations"] if e["proof_tier"] == TIER_Z3_ORACLE] == []
    manifest = json.loads((out / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["proof_tiers_summary"][TIER_CONSTRUCTION] >= 2
