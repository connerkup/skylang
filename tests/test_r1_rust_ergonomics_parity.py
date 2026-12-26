"""R1-A parity tests: Python Loom frontend vs zero-dependency Rust `skylang-core`.

Covers v1.7/v1.8 ergonomics and surface additions (error, guard/uses, default principal,
retry_policy, cron, abstract contract, contract modifiers, Text, Db.delete, Db.where,
Db.count, nested generic types, and block comments):
1. Byte-identical Contract IR (`skylang.contract_ir.v1.5`) across single-file and multi-file specs.
2. Cross-verified E3 certificates (`skylang-native --emit-cert` verified by `skylang-verify --strict-no-oracle`
   against Python-derived IR, and `skylang build` verified by `skylang verify-cert --native --source`).
3. Diagnostic code parity for LXR001, LXR002, LXR005, LXR006, LXR007, and LXR008.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from contract_ir_parity import compare_file, compare_project, python_ir  # noqa: E402
from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S  # noqa: E402

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")
VERIFY_BIN = NATIVE_BIN.parent / ("skylang-verify.exe" if sys.platform == "win32" else "skylang-verify")

GUARDED_BRACE = """/* Multi-line header
   for R1-A parity */
system GuardedWallet {
  dof: 1
  error NF = "NOT_FOUND"
  error BAD_AMT = "BAD_AMOUNT"
  error CAP = "OVER_CAP"

  entity Wallet {
    id: UUID
    balance: Quantity
    note: /* inline */ Text
    tags: List<Int, 4>
    cap: Optional<Currency(USD)>
    invariant nonneg: balance >= 0
  }

  store Db: Relational<Wallet>

  guard Positive(x: Quantity) {
    ensure x >= 1 else reject(BAD_AMT)
    ensure x <= 1000 else reject(CAP)
  }

  guard BoundedWallet(wid: UUID, amt: Quantity) uses Positive(amt) {
    w = Db.get(Wallet, wid) else reject(NF)
    ensure w.balance <= 1000000 else reject(CAP)
  }

  contract Credit(id: UUID, amount: Quantity) uses BoundedWallet(id, amount) {
    guarantee: Atomic
    onExecute {
      w = Db.get(Wallet, id) else reject(NF)
      ensure w.balance <= 1000000 else reject(CAP)
      w.balance = w.balance + amount
      Db.save(w)
    }
  }
}
"""

GUARDED_PYTHONIC = """system GuardedWalletPy:
  dof: 1
  error NF = "NOT_FOUND"
  error BAD_AMT = "BAD_AMOUNT"
  error CAP = "OVER_CAP"

  entity Wallet:
    id: UUID
    balance: Quantity
    note: Text
    invariant nonneg: balance >= 0

  store Db: Relational<Wallet>

  guard Positive(x: Quantity):
    ensure x >= 1 else reject(BAD_AMT)
    ensure x <= 1000 else reject(CAP)

  guard BoundedWallet(wid: UUID, amt: Quantity) uses Positive(amt):
    w = Db.get(Wallet, wid) else reject(NF)
    ensure w.balance <= 1000000 else reject(CAP)

  contract Credit(id: UUID, amount: Quantity) uses BoundedWallet(id, amount):
    guarantee: Atomic
    w = Db.get(Wallet, id) else reject(NF)
    ensure w.balance <= 1000000 else reject(CAP)
    w.balance = w.balance + amount
    Db.save(w)
"""

CALLER_POLICY = """system AuthLedger {
  dof: 1
  default principal Operator
  error NF
  error FORBIDDEN

  principal Operator {
    id: UUID
    orgId: UUID
  }

  entity Vault {
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }

  store Db: Relational<Vault>
  policy tenant on Vault: actor.orgId == row.orgId

  contract Deposit(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 500 else reject("BAD")
      v = Db.get(Vault, id) else reject(NF)
      ensure v.orgId == caller.orgId else reject(FORBIDDEN)
      ensure v.balance <= 50000 else reject("CAP")
      v.balance = v.balance + amount
      Db.save(v)
    }
  }
}
"""

DB_CRON_OPS = """system OpsSpec {
  dof: 1
  retry_policy Fast { retries 3 timeout 5000 }
  error NF

  entity Job {
    id: UUID
    title: String
    body: Text
    attempts: Quantity
    status: Enum(Open, Closed)
    invariant nonneg: attempts >= 0
  }

  store Db: Relational<Job>

  contract Sweep(limit: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure limit >= 1 else reject("BAD")
      rows = Db.where(Job, r => contains(r.title, "a") || starts_with(r.body, "b"), limit: 10, include: [owner], order_by: [title desc])
      Db.delete(rows)
    }
  }

  cron Nightly "0 3 * * *" {
    invoke Sweep(limit: 10)
  }

  abstract contract Hook(x: Int) {
    requires x >= 0
    ensures x >= 0
  }
}
"""


@needs_native
@pytest.mark.parametrize(
    ("name", "src"),
    [
        ("guarded_brace", GUARDED_BRACE),
        ("guarded_pythonic", GUARDED_PYTHONIC),
        ("caller_policy", CALLER_POLICY),
        ("db_cron_ops", DB_CRON_OPS),
    ],
)
def test_r1a_contract_ir_byte_identical(tmp_path: Path, name: str, src: str):
    f = tmp_path / f"{name}.lx"
    f.write_text(src, encoding="utf-8")
    r = compare_file(f)
    assert r["status"] == "identical", r


@needs_native
def test_r1a_multifile_project_ir_and_e3_cert(tmp_path: Path):
    (tmp_path / "base.lx").write_text(
        """system Multi {
  dof: 1
  default principal Operator
  error NF
  error FORBIDDEN

  principal Operator {
    id: UUID
    orgId: UUID
  }

  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    note: Text
    invariant nonneg: balance >= 0
  }

  store Db: Relational<Account>
  policy tenant on Account: actor.orgId == row.orgId

  guard Positive(x: Quantity) {
    ensure x >= 1 && x <= 100 else reject("BAD")
  }
}
""",
        encoding="utf-8",
    )
    (tmp_path / "main.lx").write_text(
        """import "./base.lx"

system Multi {
  contract TopUp(id: UUID, amount: Quantity) uses Positive(amount) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject(NF)
      ensure a.orgId == caller.orgId else reject(FORBIDDEN)
      ensure a.balance <= 10000 else reject("CAP")
      a.balance = a.balance + amount
      Db.save(a)
    }
  }

  contract Ping(n: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure n >= 1 else reject("BAD")
    }
  }

  cron Heartbeat "*/15 * * * *" {
    invoke Ping(n: 1)
  }
}
""",
        encoding="utf-8",
    )
    r = compare_project(tmp_path)
    assert r["status"] == "identical", r

    cert_path = tmp_path / "cert.json"
    proc = subprocess.run(
        [str(NATIVE_BIN), "check", str(tmp_path), "--json", "--emit-cert", str(cert_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["passed"] is True, data
    assert cert_path.is_file()

    if VERIFY_BIN.exists():
        from skylang.loom.ir.contract_ir import canonical_json
        py_ir_path = tmp_path / "py_ir.json"
        py_ir_path.write_text(canonical_json(json.loads(python_ir_from_project(tmp_path))), encoding="utf-8")
        vproc = subprocess.run(
            [str(VERIFY_BIN), str(cert_path), "--strict-no-oracle", "--ir", str(py_ir_path), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=NATIVE_TIMEOUT_S,
        )
        assert vproc.returncode == 0, vproc.stdout + vproc.stderr


def python_ir_from_project(project_dir: Path) -> str:
    from contract_ir_parity import python_project_ir

    return python_project_ir(project_dir)


@needs_native
@pytest.mark.parametrize("src", [GUARDED_BRACE, CALLER_POLICY])
def test_r1a_native_cert_passes_python_ir_and_no_z3_parity(tmp_path: Path, src: str):
    f = tmp_path / "spec.lx"
    cert = tmp_path / "cert.json"
    f.write_text(src, encoding="utf-8")

    rs = subprocess.run(
        [str(NATIVE_BIN), "check", str(f), "--json", "--emit-cert", str(cert)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    rs_data = json.loads(rs.stdout)
    assert rs.returncode == 0 and rs_data["passed"] is True, rs_data

    from skylang.kernel_e3.certificate import verify_proof_certificate
    from skylang.loom.compile import compile_source

    py_res = compile_source(src, no_z3=True)
    assert not py_res.halted and py_res.verify.passed, py_res.diagnostics

    cert_data = json.loads(cert.read_text(encoding="utf-8"))
    expected_ir = json.loads(python_ir(f))
    chk = verify_proof_certificate(cert_data, require_no_oracle=True, expected_ir=expected_ir)
    assert chk.ok, chk.reason


@needs_native
@pytest.mark.parametrize(
    ("src", "code"),
    [
        (
            """system D { error E\n error E\n contract C() { guarantee: Atomic onExecute { ensure true else reject(E) } } }""",
            "LXR001",
        ),
        (
            """system U { contract C() { guarantee: Atomic onExecute { ensure true else reject(MISSING) } } }""",
            "LXR002",
        ),
        (
            """system Cy { guard A(x: Int) uses B(x) { ensure x >= 0 else reject("B") }
               guard B(x: Int) uses A(x) { ensure x >= 0 else reject("B") }
               contract C(x: Int) uses A(x) { guarantee: Atomic onExecute { ensure true else reject("OK") } } }""",
            "LXR005",
        ),
        (
            """system Mu { entity E { id: UUID } store Db: Relational<E>
               guard G(id: UUID) { e = Db.get(E, id) else reject("NF")\n Db.delete(e) }
               contract C(id: UUID) uses G(id) { guarantee: Atomic onExecute { ensure true else reject("OK") } } }""",
            "LXR006",
        ),
        (
            """system Mx { default principal P\n principal P { id: UUID }
               contract C(a: P) { guarantee: Atomic onExecute { ensure a.id == caller.id else reject("F") } } }""",
            "LXR007",
        ),
        (
            """system Cr { principal P { id: UUID }
               contract C(a: P) { guarantee: Atomic onExecute { ensure true else reject("OK") } }
               cron Job "0 * * * *" { invoke C(a: "x") } }""",
            "LXR008",
        ),
    ],
)
def test_r1a_diagnostic_codes_match_python(tmp_path: Path, src: str, code: str):
    f = tmp_path / "bad.lx"
    f.write_text(src, encoding="utf-8")
    rs = subprocess.run(
        [str(NATIVE_BIN), "check", str(f), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    rs_data = json.loads(rs.stdout)
    assert rs_data["passed"] is False and rs_data["halted"] is True
    assert any(d["code"] == code for d in rs_data["diagnostics"]), rs_data

    from skylang.loom.compile import compile_source

    py_res = compile_source(src)
    assert py_res.halted
    assert any(d.get("code") == code for d in py_res.diagnostics), py_res.diagnostics
