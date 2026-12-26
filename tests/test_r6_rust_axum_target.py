"""R6 tests: `--target rust` (Axum 0.7 + SQLx 0.8 + PostgreSQL 16) deployment target.

- Verifies zero-Python `skylang build --target rust` emits a complete Axum + SQLx
  crate sharing the exact SQL schema, OpenAPI spec, `client.ts`, and proof cert.
- Verifies the emitted crate compiles with `cargo check`.
- When `LX_DATABASE_URL` is set (CI `postgres-integration`), compiles the binary,
  applies `migrations/0001_initial.sql`, starts the HTTP server, and tests live
  HS256 JWT auth, atomic 2-row deadlock-free transfer locking, underflow rollback,
  alias conflict (`409 ALIASED_ROW_MUTATION`), and idempotency replay.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN_EXT = ".exe" if os.name == "nt" else ""
SKYLANG_BIN = ROOT / "rust" / "target" / "release" / f"skylang{BIN_EXT}"
TIMEOUT_S = 30

needs_skylang = pytest.mark.skipif(
    not SKYLANG_BIN.exists(),
    reason="build rust/target/release/skylang first",
)

AXUM_LEDGER_SRC = """system AxumLedger {
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  contract CreateAccount(actor: Operator, id: UUID, orgId: UUID, balance: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure balance >= 0 else reject("BAD_BAL")
      a = Account(id: id, orgId: orgId, balance: balance, status: Open)
      Db.save(a)
    }
  }
  contract Deposit(actor: Operator, accountId: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 100000 else reject("BAD_AMT")
      a = Db.get(Account, accountId) else reject("NO_ACCT")
      ensure a.balance <= 1000000 else reject("BAL_CAP")
      a.balance = a.balance + amount
      Db.save(a)
    }
  }
  contract Transfer(actor: Operator, fromId: UUID, toId: UUID, amount: Quantity) {
    guarantee: Atomic, Idempotent
    onExecute {
      ensure amount >= 1 && amount <= 100000 else reject("BAD_AMT")
      src = Db.get(Account, fromId) else reject("NO_SRC")
      dst = Db.get(Account, toId) else reject("NO_DST")
      ensure src.balance >= amount else reject("INSUFFICIENT_FUNDS")
      ensure dst.balance <= 1000000 else reject("BAL_CAP")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src)
      Db.save(dst)
    }
  }
}
"""


def _zero_python_env() -> dict[str, str]:
    env: dict[str, str] = {"PATH": ""}
    for key in ("SystemRoot", "WINDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _run_skylang(args: list[str], *, expect_rc: int = 0) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        [str(SKYLANG_BIN), *args],
        capture_output=True,
        timeout=TIMEOUT_S,
        env=_zero_python_env(),
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\n"
        f"stdout={proc.stdout.decode('utf-8', errors='replace')}\n"
        f"stderr={proc.stderr.decode('utf-8', errors='replace')}"
    )
    return proc


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_hs256_jwt(payload: dict, secret: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    body = _b64url(json.dumps(payload).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), f"{header}.{body}".encode("ascii"), hashlib.sha256).digest()
    return f"{header}.{body}.{_b64url(sig)}"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(
    method: str,
    url: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    req_headers = {"content-type": "application/json"}
    if headers:
        req_headers.update(headers)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@needs_skylang
def test_r6_rust_axum_bundle_structure_and_cert(tmp_path: Path) -> None:
    lx_path = tmp_path / "ledger.lx"
    dist = tmp_path / "dist_rust"
    lx_path.write_text(AXUM_LEDGER_SRC, encoding="utf-8", newline="\n")

    res = json.loads(
        _run_skylang(["build", str(lx_path), "--target", "rust", "--out", str(dist), "--json"]).stdout.decode("utf-8")
    )
    assert res["halted"] is False
    assert res["target"] == "rust"
    for rel in ("Cargo.toml", "src/lib.rs", "src/main.rs", "migrations/0001_initial.sql", "openapi.json", "client.ts", "proof_cert.json", "build_manifest.json"):
        assert (dist / rel).is_file(), f"missing {rel}"

    manifest = json.loads((dist / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["target"] == "rust"

    cert = json.loads(
        _run_skylang(
            ["verify-cert", str(dist / "proof_cert.json"), "--strict-no-oracle", "--source", str(lx_path), "--json"]
        ).stdout.decode("utf-8")
    )
    assert cert["ok"] is True

    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.skip("cargo not installed")
    cargo_env = dict(os.environ)
    target_dir = os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR")
    if target_dir:
        cargo_env["CARGO_TARGET_DIR"] = target_dir
    chk = subprocess.run(
        [cargo, "check", "--manifest-path", str(dist / "Cargo.toml")],
        capture_output=True,
        text=True,
        env=cargo_env,
        timeout=300,
    )
    assert chk.returncode == 0, f"cargo check failed:\n{chk.stdout}\n{chk.stderr}"


@needs_skylang
@pytest.mark.skipif(not os.environ.get("LX_DATABASE_URL"), reason="LX_DATABASE_URL not set")
def test_r6_rust_axum_live_postgres_integration(tmp_path: Path) -> None:
    import psycopg

    db_url = os.environ["LX_DATABASE_URL"]
    cargo = shutil.which("cargo")
    assert cargo is not None

    lx_path = tmp_path / "ledger.lx"
    dist = tmp_path / "dist_rust_live"
    lx_path.write_text(AXUM_LEDGER_SRC, encoding="utf-8", newline="\n")
    _run_skylang(["build", str(lx_path), "--target", "rust", "--out", str(dist), "--json"])

    # Isolate schema so tests never collide.
    schema_name = f"lx_r6_{uuid.uuid4().hex[:10]}"
    mig_sql = (dist / "migrations" / "0001_initial.sql").read_text(encoding="utf-8")
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema_name}"')
        conn.execute(f'SET search_path TO "{schema_name}"')
        conn.execute(mig_sql)

    sep = "&" if "?" in db_url else "?"
    scoped_url = f"{db_url}{sep}options=-csearch_path%3D{schema_name}"

    cargo_env = dict(os.environ)
    target_dir = os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR") or str(tmp_path / "target")
    cargo_env["CARGO_TARGET_DIR"] = target_dir
    bld = subprocess.run(
        [cargo, "build", "--manifest-path", str(dist / "Cargo.toml")],
        capture_output=True,
        text=True,
        env=cargo_env,
        timeout=300,
    )
    assert bld.returncode == 0, f"cargo build failed:\n{bld.stdout}\n{bld.stderr}"
    server_bin = Path(target_dir) / "debug" / f"axum-ledger-axum{BIN_EXT}"
    assert server_bin.is_file(), f"missing compiled binary {server_bin}"

    port = _free_port()
    secret = "test-secret-r6"
    proc_env = dict(os.environ)
    proc_env["DATABASE_URL"] = scoped_url
    proc_env["JWT_SECRET"] = secret
    proc_env["PORT"] = str(port)
    srv = subprocess.Popen([str(server_bin)], env=proc_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    try:
        # Wait for /api/health
        ready = False
        for _ in range(50):
            try:
                st, payload = _http_json("GET", f"{base}/api/health")
                if st == 200 and payload.get("target") == "rust-axum":
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "Axum server did not become healthy"

        st, spec = _http_json("GET", f"{base}/api/openapi.json")
        assert st == 200 and spec["openapi"] == "3.0.3"

        org_id = str(uuid.uuid4())
        a_id = str(uuid.uuid4())
        b_id = str(uuid.uuid4())
        tok = _make_hs256_jwt({"id": str(uuid.uuid4()), "orgId": org_id, "role": "Admin"}, secret)
        auth_h = {"Authorization": f"Bearer {tok}"}

        # Missing JWT -> 401
        st, err = _http_json("POST", f"{base}/api/deposit", {"accountId": a_id, "amount": 10})
        assert st == 401 and err["error"] == "UNAUTHORIZED"

        # Create accounts and deposit
        st, _ = _http_json("POST", f"{base}/api/createaccount", {"id": a_id, "orgId": org_id, "balance": 100}, auth_h)
        assert st == 200
        st, _ = _http_json("POST", f"{base}/api/createaccount", {"id": b_id, "orgId": org_id, "balance": 20}, auth_h)
        assert st == 200
        st, _ = _http_json("POST", f"{base}/api/deposit", {"accountId": a_id, "amount": 50}, auth_h)
        assert st == 200

        # Atomic transfer with idempotency key
        idem = str(uuid.uuid4())
        st, r1 = _http_json(
            "POST",
            f"{base}/api/transfer",
            {"fromId": a_id, "toId": b_id, "amount": 40},
            {**auth_h, "Idempotency-Key": idem},
        )
        assert st == 200 and r1["ok"] is True

        # Replay with same idempotency key must not double-debit
        st, r2 = _http_json(
            "POST",
            f"{base}/api/transfer",
            {"fromId": a_id, "toId": b_id, "amount": 40},
            {**auth_h, "Idempotency-Key": idem},
        )
        assert st == 200 and r2 == r1

        # Underflow rollback
        st, err = _http_json("POST", f"{base}/api/transfer", {"fromId": a_id, "toId": b_id, "amount": 9999}, auth_h)
        assert st == 400 and err["error"] == "INSUFFICIENT_FUNDS"

        # Alias conflict
        st, err = _http_json("POST", f"{base}/api/transfer", {"fromId": a_id, "toId": a_id, "amount": 1}, auth_h)
        assert st == 409 and err["error"] == "ALIASED_ROW_MUTATION"

        # Verify exact final balances in PostgreSQL 16 (100 + 50 - 40 = 110, 20 + 40 = 60)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'SET search_path TO "{schema_name}"')
            rows = dict(conn.execute("SELECT id::text, balance::bigint FROM accounts").fetchall())
            assert rows[a_id] == 110
            assert rows[b_id] == 60
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
