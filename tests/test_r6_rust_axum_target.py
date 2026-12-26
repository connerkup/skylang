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


AXUM_FULL_SRC = """system AxumFull {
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
    transitions status {
      Open -> Frozen
    }
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  stream Events: Event<String>
  policy tenant on update Account: actor.orgId == row.orgId || actor.role == Admin
  contract CreateAccount(actor: Operator, id: UUID, orgId: UUID, balance: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure balance >= 0 else reject("BAD_BAL")
      a = Account(id: id, orgId: orgId, balance: balance, status: Open)
      Db.save(a)
    }
  }
  contract Debit(actor: Operator, id: UUID, amount: Quantity) {
    guarantee: Atomic, ExactlyOnce
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      ensure a.balance >= amount else reject("LOW_BAL")
      a.balance = a.balance - amount
      Db.save(a)
      Events.emit("debited")
    }
  }
  contract Refund(actor: Operator, id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.balance = a.balance + amount
      Db.save(a)
    }
  }
  contract Freeze(actor: Operator, id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.status = Frozen
      Db.save(a)
    }
  }
  contract Unfreeze(actor: Operator, id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.status = Open
      Db.save(a)
    }
  }
  query ListAccounts(orgId: UUID) -> Page<Account, 2> {
    rows = Db.where(Account, a => a.orgId == orgId)
    return rows
  }
  query CountAccounts(orgId: UUID) -> Quantity {
    n = Db.count(Account, a => a.orgId == orgId)
    return n
  }
  query SumBalances(orgId: UUID) -> Quantity {
    s = Db.sum(Account, a => a.balance, a => a.orgId == orgId)
    return s
  }
  workflow SafeDebit(actor: Operator, fromId: UUID, toId: UUID, amount: Quantity) {
    step1: invoke Debit(id: fromId, amount: amount) compensate Refund(id: fromId, amount: amount)
    step2: invoke Debit(id: toId, amount: amount)
  }
}
"""


@needs_skylang
def test_r6_rust_axum_expressiveness_compiles(tmp_path: Path) -> None:
    lx_path = tmp_path / "full.lx"
    dist = tmp_path / "dist_rust_full"
    lx_path.write_text(AXUM_FULL_SRC, encoding="utf-8", newline="\n")
    _run_skylang(["build", str(lx_path), "--target", "rust", "--skip-verify", "--out", str(dist), "--json"])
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
def test_r6_rust_axum_expressiveness_live_postgres(tmp_path: Path) -> None:
    import psycopg

    db_url = os.environ["LX_DATABASE_URL"]
    cargo = shutil.which("cargo")
    assert cargo is not None

    lx_path = tmp_path / "full.lx"
    dist = tmp_path / "dist_rust_full_live"
    lx_path.write_text(AXUM_FULL_SRC, encoding="utf-8", newline="\n")
    _run_skylang(["build", str(lx_path), "--target", "rust", "--skip-verify", "--out", str(dist), "--json"])

    schema_name = f"lx_r6f_{uuid.uuid4().hex[:10]}"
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
    server_bin = Path(target_dir) / "debug" / f"axum-full-axum{BIN_EXT}"

    port = _free_port()
    secret = "test-secret-r6f"
    proc_env = dict(os.environ)
    proc_env["DATABASE_URL"] = scoped_url
    proc_env["JWT_SECRET"] = secret
    proc_env["PORT"] = str(port)
    srv = subprocess.Popen([str(server_bin)], env=proc_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(50):
            try:
                st, payload = _http_json("GET", f"{base}/readyz")
                if st == 200 and payload.get("ready") is True:
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "Axum full server did not become ready"

        with urllib.request.urlopen(f"{base}/livez", timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("traceparent", "").startswith("00-")

        org1 = str(uuid.uuid4())
        org2 = str(uuid.uuid4())
        a1, a2, a3 = sorted([str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())])
        tok_org1 = _make_hs256_jwt({"id": str(uuid.uuid4()), "orgId": org1, "role": "Member"}, secret)
        tok_org2 = _make_hs256_jwt({"id": str(uuid.uuid4()), "orgId": org2, "role": "Member"}, secret)
        h1 = {"Authorization": f"Bearer {tok_org1}"}
        h2 = {"Authorization": f"Bearer {tok_org2}"}

        for aid, bal in ((a1, 100), (a2, 200), (a3, 10)):
            st, _ = _http_json("POST", f"{base}/api/createaccount", {"id": aid, "orgId": org1, "balance": bal}, h1)
            assert st == 200

        # Policy enforcement: org2 Member cannot debit org1 account
        st, err = _http_json("POST", f"{base}/api/debit", {"id": a1, "amount": 5}, h2)
        assert st == 403 and err["error"] == "FORBIDDEN"

        # Transition enforcement: Open -> Frozen OK, Frozen -> Open rejected
        st, _ = _http_json("POST", f"{base}/api/freeze", {"id": a3}, h1)
        assert st == 200
        st, err = _http_json("POST", f"{base}/api/unfreeze", {"id": a3}, h1)
        assert st == 409 and err["error"] == "INVALID_TRANSITION"

        # Atomic outbox emit: success persists to lx_outbox, failed ensure rolls back
        st, _ = _http_json("POST", f"{base}/api/debit", {"id": a1, "amount": 25}, h1)
        assert st == 200
        st, err = _http_json("POST", f"{base}/api/debit", {"id": a3, "amount": 999}, h1)
        assert st == 400 and err["error"] == "LOW_BAL"
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'SET search_path TO "{schema_name}"')
            outbox_cnt = conn.execute("SELECT COUNT(*) FROM lx_outbox").fetchone()[0]
            assert outbox_cnt == 1

        # Parameterized query + Page cursor pagination (limit 2 across 3 rows)
        st, p1 = _http_json("GET", f"{base}/api/listaccounts?orgId={org1}&limit=2")
        assert st == 200 and len(p1["items"]) == 2 and p1["next_cursor"] == a2
        st, p2 = _http_json("POST", f"{base}/api/listaccounts", {"orgId": org1, "cursor": p1["next_cursor"], "limit": 2})
        assert st == 200 and [r["id"] for r in p2["items"]] == [a3] and p2["next_cursor"] is None

        # Aggregate queries: count=3, sum=(75+200+10)=285
        st, cnt_r = _http_json("POST", f"{base}/api/countaccounts", {"orgId": org1})
        assert st == 200 and cnt_r["value"] == 3
        st, sum_r = _http_json("GET", f"{base}/api/sumbalances?orgId={org1}")
        assert st == 200 and sum_r["value"] == 285

        # Workflow success: debit 15 from a1 (75->60) and a2 (200->185)
        st, wf_ok = _http_json("POST", f"{base}/api/workflows/safeDebit", {"fromId": a1, "toId": a2, "amount": 15}, h1)
        assert st == 200 and wf_ok["ok"] is True and wf_ok["status"] == "completed"

        # Workflow failure with compensation: step1 debits a1 (60->10), step2 fails on a3 (bal 10 < 50), step1 refunded (10->60)
        st, wf_bad = _http_json("POST", f"{base}/api/workflows/safeDebit", {"fromId": a1, "toId": a3, "amount": 50}, h1)
        assert st == 200 and wf_bad["ok"] is False and wf_bad["status"] == "compensated"
        st, wf_status = _http_json("GET", f"{base}/api/workflows/{wf_bad['runId']}")
        assert st == 200 and wf_status["run"]["status"] == "compensated"
        assert [s["status"] for s in wf_status["steps"]] == ["compensated", "failed"]

        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'SET search_path TO "{schema_name}"')
            bals = dict(conn.execute("SELECT id::text, balance::bigint FROM accounts").fetchall())
            assert bals[a1] == 60
            assert bals[a2] == 185
            assert bals[a3] == 10

        with urllib.request.urlopen(f"{base}/metrics", timeout=5) as resp:
            metrics_txt = resp.read().decode("utf-8")
            assert "skylang_http_requests_total" in metrics_txt
            assert "skylang_workflow_runs_total" in metrics_txt
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
