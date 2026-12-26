"""R3 tests: zero-dependency Rust optional external Z3 SMT-LIB2 bridge.

Verifies that `skylang-native` talks directly to an external `z3` binary over
stdin/stdout pipes with zero Python on PATH:
- `check --z3` proves out-of-E3 nonlinear obligations (`tier="z3_smtlib"`,
  `proof_certificate=None`), rejects buggy nonlinear contracts with `LXV001`
  counterexamples, and fails closed (`LXE303`) under `--no-z3` /
  `--strict-no-oracle` or when Z3 is unavailable.
- `diff-schema --z3` proves invariant weakening safe with byte-for-byte SQL
  parity against Python `diff_against_lock`, catches tightening with `LXM001`
  and a concrete counterexample, and fails closed under `--no-z3`.
- `worlds --json` classifies `equivalent`, `tightened`, `relaxed`, and
  `incomparable` entity invariant pairs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S  # noqa: E402


def _find_z3() -> str | None:
    for cand in [
        ROOT / ".venv" / "bin" / "z3.exe",
        ROOT / ".venv" / "bin" / "z3",
        ROOT / ".venv" / "Scripts" / "z3.exe",
    ]:
        if cand.is_file():
            return str(cand)
    return shutil.which("z3")


Z3_BIN = _find_z3()

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")
needs_z3 = pytest.mark.skipif(Z3_BIN is None, reason="external z3 binary not installed")


def _zero_python_env(z3_bin: str | None) -> dict[str, str]:
    env: dict[str, str] = {"PATH": ""}
    if "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]
    if "WINDIR" in os.environ:
        env["WINDIR"] = os.environ["WINDIR"]
    if z3_bin is not None:
        env["SKYLANG_Z3_BIN"] = z3_bin
    else:
        env["SKYLANG_Z3_BIN"] = str(ROOT / ".nonexistent_z3_binary")
    return env


def _run_native_nopy(
    args: list[str],
    *,
    expect_rc: int = 0,
    z3_bin: str | None = Z3_BIN,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [str(NATIVE_BIN), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
        env=_zero_python_env(z3_bin),
        cwd=str(cwd) if cwd is not None else None,
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )
    return proc


NONLINEAR_SAFE_SRC = """system NonlinearSafe {
  entity Square {
    id: UUID
    d: Int
    val: Int
    invariant nonNegVal: val >= 0
  }
  store Db: Relational<Square>
  contract SetSquare(sid: UUID, a: Int, b: Int) {
    guarantee: Atomic
    onExecute {
      s = Db.get(Square, sid) else reject("NOT_FOUND")
      ensure a >= -100 && a <= 100 else reject("BAD_A")
      ensure b >= -100 && b <= 100 else reject("BAD_B")
      s.d = a - b
      s.val = s.d * s.d
      Db.save(s)
    }
  }
}
"""

NONLINEAR_BUGGY_SRC = """system NonlinearBuggy {
  entity DiffSq {
    id: UUID
    val: Int
    invariant nonNegVal: val >= 0
  }
  store Db: Relational<DiffSq>
  contract SetDiffSq(did: UUID, a: Int, b: Int) {
    guarantee: Atomic
    onExecute {
      s = Db.get(DiffSq, did) else reject("NOT_FOUND")
      ensure a >= -100 && a <= 100 else reject("BAD_A")
      ensure b >= -100 && b <= 100 else reject("BAD_B")
      s.val = a * a - b * b
      Db.save(s)
    }
  }
}
"""


@needs_native
@needs_z3
def test_r3_check_z3_proves_nonlinear_safe_without_python(tmp_path: Path) -> None:
    lx_path = tmp_path / "nl_safe.lx"
    lx_path.write_text(NONLINEAR_SAFE_SRC, encoding="utf-8", newline="\n")

    proc = _run_native_nopy(["check", str(lx_path), "--no-imports", "--json", "--z3"], expect_rc=0, cwd=tmp_path)
    rep = json.loads(proc.stdout)
    assert rep["passed"] is True
    assert rep["halted"] is False
    assert rep["tier"] == "z3_smtlib"
    assert rep["proof_certificate"] is None
    assert rep["obligations"]
    assert all(ob["status"] == "unsat" and ob["tier"] == "z3_smtlib" for ob in rep["obligations"])


@needs_native
@needs_z3
def test_r3_check_z3_rejects_nonlinear_bug_with_counterexample(tmp_path: Path) -> None:
    lx_path = tmp_path / "nl_buggy.lx"
    lx_path.write_text(NONLINEAR_BUGGY_SRC, encoding="utf-8", newline="\n")

    proc = _run_native_nopy(["check", str(lx_path), "--no-imports", "--json", "--z3"], expect_rc=2, cwd=tmp_path)
    rep = json.loads(proc.stdout)
    assert rep["passed"] is False
    assert rep["halted"] is True
    assert rep["tier"] == "z3_smtlib"
    assert rep["proof_certificate"] is None
    diags = rep["diagnostics"]
    assert any(d["code"] == "LXV001" and d.get("counterexample") for d in diags)


@needs_native
@needs_z3
@pytest.mark.parametrize("flags", [["--no-z3"], ["--strict-no-oracle"], ["--z3", "--strict-no-oracle"]])
def test_r3_check_fails_closed_without_z3_oracle(tmp_path: Path, flags: list[str]) -> None:
    lx_path = tmp_path / "nl_safe.lx"
    lx_path.write_text(NONLINEAR_SAFE_SRC, encoding="utf-8", newline="\n")

    proc = _run_native_nopy(
        ["check", str(lx_path), "--no-imports", "--json", *flags],
        expect_rc=2,
        cwd=tmp_path,
    )
    rep = json.loads(proc.stdout)
    assert rep["passed"] is False
    assert rep["halted"] is True
    assert any(d["code"] in ("LXE301", "LXE303") for d in rep["diagnostics"])


@needs_native
def test_r3_check_z3_fails_closed_when_z3_missing(tmp_path: Path) -> None:
    lx_path = tmp_path / "nl_safe.lx"
    lx_path.write_text(NONLINEAR_SAFE_SRC, encoding="utf-8", newline="\n")

    proc = _run_native_nopy(
        ["check", str(lx_path), "--no-imports", "--json", "--z3"],
        expect_rc=2,
        z3_bin=None,
        cwd=tmp_path,
    )
    rep = json.loads(proc.stdout)
    assert rep["passed"] is False
    assert rep["halted"] is True
    assert any(d["code"] == "LXE303" for d in rep["diagnostics"])


@needs_native
@needs_z3
def test_r3_diff_schema_z3_weakening_sql_byte_parity(tmp_path: Path) -> None:
    old_src = """system Ledger {
  entity Account {
    id: UUID
    balance: Int
    invariant minFloor: balance >= 100
  }
  store Db: Relational<Account>
}
"""
    new_src = """system Ledger {
  entity Account {
    id: UUID
    balance: Int
    invariant minFloor: balance >= 0
  }
  store Db: Relational<Account>
}
"""
    old_lx = tmp_path / "old.lx"
    new_lx = tmp_path / "new.lx"
    lock_path = tmp_path / "skylang.lock.json"
    old_lx.write_text(old_src, encoding="utf-8", newline="\n")
    new_lx.write_text(new_src, encoding="utf-8", newline="\n")

    _run_native_nopy(["lock", str(old_lx), "--revision", "1", "--out", str(lock_path)], cwd=tmp_path)

    # Without Z3, invariant weakening must fail closed.
    no_z3_proc = _run_native_nopy(
        ["diff-schema", str(lock_path), str(new_lx), "--no-z3"],
        expect_rc=2,
        cwd=tmp_path,
    )
    no_z3_rep = json.loads(no_z3_proc.stdout)
    assert no_z3_rep["migration_safe"] is False

    # With Z3 (zero Python on PATH), weakening is proved safe.
    z3_proc = _run_native_nopy(
        ["diff-schema", str(lock_path), str(new_lx), "--z3"],
        expect_rc=0,
        cwd=tmp_path,
    )
    rust_rep = json.loads(z3_proc.stdout)
    assert rust_rep["migration_safe"] is True
    assert rust_rep["migration_name"] == "0002_schema_evolution.sql"

    # Byte-for-byte SQL parity with Python diff_against_lock.
    from skylang.project import diff_against_lock

    py_dir = tmp_path / "pyproj"
    py_dir.mkdir()
    (py_dir / "main.lx").write_text(new_src, encoding="utf-8", newline="\n")
    (py_dir / "skylang.lock.json").write_text(lock_path.read_text(encoding="utf-8"), encoding="utf-8")
    py_rep = diff_against_lock(py_dir)
    assert py_rep.migration_safe is True
    assert rust_rep["migration_name"] == py_rep.migration_name
    assert rust_rep["migration_sql"] == py_rep.migration_sql


@needs_native
@needs_z3
def test_r3_diff_schema_z3_tightening_rejected_with_cex(tmp_path: Path) -> None:
    old_src = """system Ledger {
  entity Account {
    id: UUID
    balance: Int
    invariant minFloor: balance >= 0
  }
}
"""
    new_src = """system Ledger {
  entity Account {
    id: UUID
    balance: Int
    invariant minFloor: balance >= 100
  }
}
"""
    old_lx = tmp_path / "old.lx"
    new_lx = tmp_path / "new.lx"
    old_lx.write_text(old_src, encoding="utf-8", newline="\n")
    new_lx.write_text(new_src, encoding="utf-8", newline="\n")

    proc = _run_native_nopy(["diff-schema", str(old_lx), str(new_lx), "--z3"], expect_rc=2, cwd=tmp_path)
    rep = json.loads(proc.stdout)
    assert rep["migration_safe"] is False
    lxm = [d for d in rep["migration_diagnostics"] if d["code"] == "LXM001"]
    assert lxm
    cex = lxm[0].get("counterexample", {})
    assert "balance" in cex
    bal = int(cex["balance"])
    assert 0 <= bal < 100


@needs_native
@needs_z3
def test_r3_worlds_classifies_all_four_relations(tmp_path: Path) -> None:
    old_src = """system W {
  entity Equiv {
    id: UUID
    x: Int
    invariant inv: x >= 10
  }
  entity Tight {
    id: UUID
    x: Int
    invariant inv: x >= 0
  }
  entity Relax {
    id: UUID
    x: Int
    invariant inv: x >= 50
  }
  entity Incomp {
    id: UUID
    x: Int
    invariant inv: x >= 0 && x <= 10
  }
}
"""
    new_src = """system W {
  entity Equiv {
    id: UUID
    x: Int
    invariant inv: x > 9
  }
  entity Tight {
    id: UUID
    x: Int
    invariant inv: x >= 10
  }
  entity Relax {
    id: UUID
    x: Int
    invariant inv: x >= 0
  }
  entity Incomp {
    id: UUID
    x: Int
    invariant inv: x >= 5 && x <= 20
  }
}
"""
    old_lx = tmp_path / "w_old.lx"
    new_lx = tmp_path / "w_new.lx"
    old_lx.write_text(old_src, encoding="utf-8", newline="\n")
    new_lx.write_text(new_src, encoding="utf-8", newline="\n")

    proc = _run_native_nopy(["worlds", str(old_lx), str(new_lx), "--json"], expect_rc=0, cwd=tmp_path)
    rep = json.loads(proc.stdout)
    by_entity = {e["entity"]: e for e in rep["entities"]}
    assert by_entity["Equiv"]["relation"] == "equivalent"
    assert by_entity["Tight"]["relation"] == "tightened"
    assert "x" in by_entity["Tight"]["old_to_new_cex"]
    assert by_entity["Relax"]["relation"] == "relaxed"
    assert "x" in by_entity["Relax"]["new_to_old_cex"]
    assert by_entity["Incomp"]["relation"] == "incomparable"
    assert "x" in by_entity["Incomp"]["old_to_new_cex"]
    assert "x" in by_entity["Incomp"]["new_to_old_cex"]
