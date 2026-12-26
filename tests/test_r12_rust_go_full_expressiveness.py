"""R12 tests: Rust and Go emitter parity for loops, FK joins with read policies, SSE seams, and live fabrics."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN_EXT = ".exe" if os.name == "nt" else ""
SKYLANG_BIN = ROOT / "rust" / "target" / "release" / f"skylang{BIN_EXT}"

needs_skylang = pytest.mark.skipif(
    not SKYLANG_BIN.exists(),
    reason="build rust/target/release/skylang first",
)

EXPRESSIVE_R12_LX = """system ExprR12 {
  principal User {
    tenantId: UUID
  }
  entity Customer {
    id: UUID
    tenantId: UUID
    enabled: Bool
    note: String
  }
  entity Order {
    id: UUID
    tenantId: UUID
    customer: ref<Customer>
    backup: Optional<ref<Customer>>
    total: Quantity
  }
  store Db: Relational<Order, Customer>

  policy OrdersRead on read Order: row.tenantId == actor.tenantId
  policy SameTenant on read Customer: row.tenantId == actor.tenantId
  policy Enabled on Customer: if row.enabled then true else false

  fabric Scorer (rust) from "./fabrics/Scorer/src/main.rs" {
    fn score(x: Quantity) -> Quantity
  }

  stitch OrderEvent {
    CreateOrder(orderId: UUID, tenantId: UUID, customerId: UUID, total: Quantity)
  }

  contract RecordOrder(id: UUID, tenantId: UUID, customerId: UUID, total: Quantity) {
    guarantee: Atomic
    onExecute {
      o = Order(id: id, tenantId: tenantId, customer: customerId, backup: null, total: total)
      Db.save(o)
    }
  }

  contract SumItems(id: UUID, tenantId: UUID, customerId: UUID, items: List<Quantity, 8>, extraSteps: Quantity) {
    guarantee: Atomic
    onExecute {
      let acc = 0
      for x in items {
        acc = acc + x
      }
      let k = 0
      while k < extraSteps {
        k = k + 1
      }
      let s = Scorer.score(acc)
      o = Order(id: id, tenantId: tenantId, customer: customerId, backup: null, total: s + k)
      Db.save(o)
    }
  }

  query FindOrders(requester: User) -> List<Order, 8> {
    rows = Db.where(Order, o => o.tenantId == requester.tenantId, limit: 8, include: [customer, backup])
    return rows
  }

  seam OrderIngress() binds OrderEvent {
    on stitch (ev) {
      match ev {
        CreateOrder(orderId, tenantId, customerId, total) => {
          invoke RecordOrder(id: orderId, tenantId: tenantId, customerId: customerId, total: total)
        }
      }
    }
  }
}
"""

SCORER_CARGO = '[package]\nname = "scorer-fab"\nversion = "0.1.0"\nedition = "2021"\n'
SCORER_RS = """use std::io::{self, Read};

fn parse_first_i64(s: &str) -> Option<i64> {
    let idx = s.find("\\"args\\"")?;
    let a = &s[idx + 6..];
    let c = a.find(':')?;
    let b = &a[c + 1..];
    let o = b.find('[')?;
    let cl = b[o + 1..].find(']')?;
    let inner = b[o + 1..o + 1 + cl].trim();
    inner.split(',').next()?.trim().parse::<i64>().ok()
}

fn main() -> io::Result<()> {
    let mut req = String::new();
    io::stdin().read_to_string(&mut req)?;
    match (std::env::args().nth(1).as_deref(), parse_first_i64(&req)) {
        (Some("score"), Some(v)) => println!(r#"{{"ok":true,"value":{}}}"#, v * 2),
        _ => println!(r#"{{"ok":false,"error":"BAD_SCORER_REQ"}}"#),
    }
    Ok(())
}
"""


def _write_project(root: Path) -> Path:
    proj = root / "r12_proj"
    (proj / "fabrics" / "Scorer" / "src").mkdir(parents=True)
    (proj / "fabrics" / "Scorer" / "Cargo.toml").write_text(SCORER_CARGO, encoding="utf-8")
    (proj / "fabrics" / "Scorer" / "src" / "main.rs").write_text(SCORER_RS, encoding="utf-8")
    (proj / "main.lx").write_text(EXPRESSIVE_R12_LX, encoding="utf-8")
    return proj


def _build_env() -> dict[str, str]:
    env = dict(os.environ)
    py_exe = "python.exe" if os.name == "nt" else "python3"
    kept: list[str] = []
    for d in env.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        low = d.lower()
        if "python" in low or ".venv" in low:
            continue
        try:
            if (Path(d) / py_exe).is_file():
                continue
        except OSError:
            pass
        kept.append(d)
    env["PATH"] = os.pathsep.join(kept)
    return env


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


def _http_json(method: str, url: str, body: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    hdrs = {"content-type": "application/json"}
    if headers:
        hdrs.update(headers)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _build_go(go_bin: str, dist: Path) -> Path:
    for cmd in ([go_bin, "mod", "tidy"], [go_bin, "vet", "./..."]):
        proc = subprocess.run(cmd, cwd=dist, capture_output=True, text=True, timeout=180)
        assert proc.returncode == 0, f"{cmd} failed:\n{proc.stdout}\n{proc.stderr}"
    out_bin = dist / f"r12-go-server{BIN_EXT}"
    bld = subprocess.run([go_bin, "build", "-o", str(out_bin), "."], cwd=dist, capture_output=True, text=True, timeout=180)
    assert bld.returncode == 0, f"go build failed:\n{bld.stdout}\n{bld.stderr}"
    return out_bin


def _run_r12_conformance(port: int, db_url: str, schema: str, secret: str, expected_target: str) -> None:
    import psycopg

    base = f"http://127.0.0.1:{port}"
    ready = False
    for _ in range(50):
        try:
            st, payload = _http_json("GET", f"{base}/readyz")
            if st == 200 and payload.get("ready") is True:
                ready = True
                break
        except Exception:
            time.sleep(0.1)
    assert ready, f"{expected_target} R12 server did not become ready"

    st, health = _http_json("GET", f"{base}/api/health")
    assert st == 200 and health["target"] == expected_target
    assert health["seams"] == ["OrderIngress"]

    tenant = str(uuid.uuid4())
    other = str(uuid.uuid4())
    c_ok, c_wrong, c_off = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    o_sum, o_join_a, o_join_b, o_hidden, o_sse = [str(uuid.uuid4()) for _ in range(5)]
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'SET search_path TO "{schema}"')
        conn.execute(
            "INSERT INTO customers (id, tenant_id, enabled, note) VALUES (%s, %s, %s, %s)",
            (c_ok, tenant, True, "visible"),
        )
        conn.execute(
            "INSERT INTO customers (id, tenant_id, enabled, note) VALUES (%s, %s, %s, %s)",
            (c_wrong, other, True, "other-secret"),
        )
        conn.execute(
            "INSERT INTO customers (id, tenant_id, enabled, note) VALUES (%s, %s, %s, %s)",
            (c_off, tenant, False, "disabled-secret"),
        )
        conn.execute(
            "INSERT INTO orders (id, tenant_id, customer, backup, total) VALUES (%s, %s, %s, %s, 1)",
            (o_join_a, tenant, c_ok, c_wrong),
        )
        conn.execute(
            "INSERT INTO orders (id, tenant_id, customer, backup, total) VALUES (%s, %s, %s, NULL, 2)",
            (o_join_b, tenant, c_off),
        )
        conn.execute(
            "INSERT INTO orders (id, tenant_id, customer, backup, total) VALUES (%s, %s, %s, NULL, 3)",
            (o_hidden, other, c_ok),
        )

    # 1. for + while + live Scorer fabric dispatch: (10+20+5)*2 + 3 = 73
    st, _ = _http_json(
        "POST",
        f"{base}/api/sumitems",
        {"id": o_sum, "tenantId": tenant, "customerId": c_ok, "items": [10, 20, 5], "extraSteps": 3},
    )
    assert st == 200
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'SET search_path TO "{schema}"')
        tot = conn.execute("SELECT total::BIGINT FROM orders WHERE id = %s", (o_sum,)).fetchone()[0]
        assert tot == 73

    # 2. Loop bound guard (> 100,000 -> 400 LOOP_LIMIT_EXCEEDED)
    st, err = _http_json(
        "POST",
        f"{base}/api/sumitems",
        {"id": str(uuid.uuid4()), "tenantId": tenant, "customerId": c_ok, "items": [], "extraSteps": 100001},
    )
    assert st == 400 and err["error"] == "LOOP_LIMIT_EXCEEDED"

    # 3. FK join with base & target read policies (denied FK targets -> null)
    hdr = {"Authorization": f"Bearer {_make_hs256_jwt({'tenantId': tenant}, secret)}"}
    st, found = _http_json("GET", f"{base}/api/findorders", headers=hdr)
    assert st == 200
    by_id = {row["id"]: row for row in found["items"]}
    assert o_hidden not in by_id
    assert by_id[o_join_a]["included"]["customer"]["note"] == "visible"
    assert by_id[o_join_a]["included"]["backup"] is None
    assert by_id[o_join_b]["included"]["customer"] is None

    # 4. SSE seam receives frame emitted by POST /api/seams/orderIngress
    received: list[str] = []
    connected = threading.Event()

    def listen_sse() -> None:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/api/seams/orderIngress/events")
        resp = conn.getresponse()
        connected.set()
        while True:
            line = resp.fp.readline().decode("utf-8", errors="replace")
            if not line:
                break
            received.append(line)
            if line.startswith("data:"):
                break
        conn.close()

    th = threading.Thread(target=listen_sse, daemon=True)
    th.start()
    assert connected.wait(timeout=5)
    time.sleep(0.15)
    st, seam_res = _http_json(
        "POST",
        f"{base}/api/seams/orderIngress",
        {
            "event": {
                "type": "CreateOrder",
                "orderId": o_sse,
                "tenantId": tenant,
                "customerId": c_ok,
                "total": 99,
            }
        },
    )
    assert st == 200 and seam_res["ok"] is True and seam_res["eventType"] == "CreateOrder"
    th.join(timeout=5)
    joined = "".join(received)
    assert "event: stitch" in joined and o_sse in joined
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'SET search_path TO "{schema}"')
        sse_tot = conn.execute("SELECT total::BIGINT FROM orders WHERE id = %s", (o_sse,)).fetchone()[0]
        assert sse_tot == 99


@needs_skylang
def test_r12_rust_and_go_emit_and_compile_loops_joins_seams_fabrics(tmp_path: Path) -> None:
    proj = _write_project(tmp_path)
    fab_bin = "fabric.exe" if os.name == "nt" else "fabric"

    rs_dist = tmp_path / "dist_rust"
    rs_bld = subprocess.run(
        [str(SKYLANG_BIN), "build", str(proj), "--target", "rust", "--skip-verify", "--out", str(rs_dist), "--json"],
        capture_output=True,
        text=True,
        env=_build_env(),
        timeout=180,
    )
    assert rs_bld.returncode == 0, f"{rs_bld.stdout}\n{rs_bld.stderr}"
    assert (rs_dist / "fabrics" / "Scorer" / fab_bin).is_file()
    rs_lib = (rs_dist / "src" / "lib.rs").read_text(encoding="utf-8")
    assert "LOOP_LIMIT_EXCEEDED" in rs_lib and "invoke_fabric" in rs_lib and "handle_seam_events_" in rs_lib
    cargo = shutil.which("cargo")
    if cargo is not None:
        cargo_env = dict(os.environ)
        if os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR"):
            cargo_env["CARGO_TARGET_DIR"] = os.environ["SKYLANG_STAGE0_CARGO_TARGET_DIR"]
        rc = subprocess.run([cargo, "check", "--manifest-path", str(rs_dist / "Cargo.toml")], capture_output=True, text=True, env=cargo_env, timeout=300)
        assert rc.returncode == 0, f"cargo check failed:\n{rc.stdout}\n{rc.stderr}"

    go_dist = tmp_path / "dist_go"
    go_bld = subprocess.run(
        [str(SKYLANG_BIN), "build", str(proj), "--target", "go", "--skip-verify", "--out", str(go_dist), "--json"],
        capture_output=True,
        text=True,
        env=_build_env(),
        timeout=180,
    )
    assert go_bld.returncode == 0, f"{go_bld.stdout}\n{go_bld.stderr}"
    assert (go_dist / "fabrics" / "Scorer" / fab_bin).is_file()
    go_src = (go_dist / "main.go").read_text(encoding="utf-8")
    assert "LOOP_LIMIT_EXCEEDED" in go_src and "invokeFabric" in go_src and "handleSeamEvents" in go_src
    go_bin = shutil.which("go")
    if go_bin is not None:
        _build_go(go_bin, go_dist)


@needs_skylang
@pytest.mark.skipif(not os.environ.get("LX_DATABASE_URL"), reason="LX_DATABASE_URL not set")
def test_r12_live_postgres_rust_and_go_full_expressiveness(tmp_path: Path) -> None:
    import psycopg

    db_url = os.environ["LX_DATABASE_URL"]
    cargo = shutil.which("cargo")
    go_bin = shutil.which("go")
    assert cargo is not None and go_bin is not None
    proj = _write_project(tmp_path)
    sep = "&" if "?" in db_url else "?"

    # 1. Rust Axum live R12
    rs_dist = tmp_path / "live_rust"
    rs_bld = subprocess.run(
        [str(SKYLANG_BIN), "build", str(proj), "--target", "rust", "--skip-verify", "--out", str(rs_dist), "--json"],
        capture_output=True,
        text=True,
        env=_build_env(),
        timeout=180,
    )
    assert rs_bld.returncode == 0, f"{rs_bld.stdout}\n{rs_bld.stderr}"
    rs_schema = f"lx_r12r_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{rs_schema}"')
        conn.execute(f'SET search_path TO "{rs_schema}"')
        conn.execute((rs_dist / "migrations" / "0001_initial.sql").read_text(encoding="utf-8"))
    tdir = os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR") or str(tmp_path / "cargo_target")
    cargo_env = dict(os.environ)
    cargo_env["CARGO_TARGET_DIR"] = tdir
    cb = subprocess.run([cargo, "build", "--manifest-path", str(rs_dist / "Cargo.toml")], capture_output=True, text=True, env=cargo_env, timeout=300)
    assert cb.returncode == 0, f"cargo build failed:\n{cb.stdout}\n{cb.stderr}"
    rs_bin = Path(tdir) / "debug" / f"expr-r12-axum{BIN_EXT}"
    rs_port = _free_port()
    rs_env = dict(os.environ)
    rs_env["DATABASE_URL"] = f"{db_url}{sep}options=-csearch_path%3D{rs_schema}"
    rs_env["JWT_SECRET"] = "r12-secret-rust"
    rs_env["PORT"] = str(rs_port)
    rs_srv = subprocess.Popen([str(rs_bin)], cwd=rs_dist, env=rs_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _run_r12_conformance(rs_port, db_url, rs_schema, "r12-secret-rust", "rust-axum")
    finally:
        rs_srv.terminate()
        rs_srv.wait(timeout=5)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{rs_schema}" CASCADE')

    # 2. Go pgx/v5 live R12
    go_dist = tmp_path / "live_go"
    go_bld = subprocess.run(
        [str(SKYLANG_BIN), "build", str(proj), "--target", "go", "--skip-verify", "--out", str(go_dist), "--json"],
        capture_output=True,
        text=True,
        env=_build_env(),
        timeout=180,
    )
    assert go_bld.returncode == 0, f"{go_bld.stdout}\n{go_bld.stderr}"
    go_schema = f"lx_r12g_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{go_schema}"')
        conn.execute(f'SET search_path TO "{go_schema}"')
        conn.execute((go_dist / "migrations" / "0001_initial.sql").read_text(encoding="utf-8"))
    go_srv_bin = _build_go(go_bin, go_dist)
    go_port = _free_port()
    go_env = dict(os.environ)
    go_env["DATABASE_URL"] = f"{db_url}{sep}search_path={go_schema}"
    go_env["JWT_SECRET"] = "r12-secret-go"
    go_env["PORT"] = str(go_port)
    go_srv = subprocess.Popen([str(go_srv_bin)], cwd=go_dist, env=go_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _run_r12_conformance(go_port, db_url, go_schema, "r12-secret-go", "go-pgx")
    finally:
        go_srv.terminate()
        go_srv.wait(timeout=5)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{go_schema}" CASCADE')
