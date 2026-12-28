"""R10 tests: SkyLang Registry & Cert Attestation control plane powered by SkyLang.

- Verifies `services/registry/SkyLangRegistryCore.lx` with zero-Python constructive
  E3 and `--strict-no-oracle --source` certificate binding across Node, Rust, and Go.
- Builds `services/registry/SkyLangRegistry.lx` to Rust (Axum + SQLx), Go
  (net/http + pgx/v5), and Node bundles.
- When `LX_DATABASE_URL` is set (CI `postgres-integration`), runs the exact same
  HTTP conformance suite against both the Rust and Go emitted binaries on PG16.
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
REG_DIR = ROOT / "services" / "registry"
CORE_LX = REG_DIR / "SkyLangRegistryCore.lx"
FULL_LX = REG_DIR / "SkyLangRegistry.lx"
BIN_EXT = ".exe" if os.name == "nt" else ""
SKYLANG_BIN = ROOT / "rust" / "target" / "release" / f"skylang{BIN_EXT}"
TIMEOUT_S = 30

needs_skylang = pytest.mark.skipif(
    not SKYLANG_BIN.exists(),
    reason="build rust/target/release/skylang first",
)


def _zero_python_env(*, include_toolchains: bool = False) -> dict[str, str]:
    if not include_toolchains:
        env: dict[str, str] = {"PATH": ""}
        for key in ("SystemRoot", "WINDIR"):
            if key in os.environ:
                env[key] = os.environ[key]
        return env
    env = dict(os.environ)
    kept: list[str] = []
    for d in env.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        low = d.lower()
        if "python" in low or ".venv" in low:
            continue
        kept.append(d)
    env["PATH"] = os.pathsep.join(kept)
    return env


def _run_skylang(
    args: list[str],
    *,
    expect_rc: int = 0,
    include_toolchains: bool = False,
    timeout_s: int = TIMEOUT_S,
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        [str(SKYLANG_BIN), *args],
        capture_output=True,
        timeout=timeout_s,
        env=_zero_python_env(include_toolchains=include_toolchains),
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


def _build_go(go_bin: str, dist: Path) -> Path:
    for cmd in ([go_bin, "mod", "tidy"], [go_bin, "vet", "./..."]):
        proc = subprocess.run(cmd, cwd=dist, capture_output=True, text=True, timeout=180)
        assert proc.returncode == 0, f"{cmd} failed:\n{proc.stdout}\n{proc.stderr}"
    out_bin = dist / f"registry-go-server{BIN_EXT}"
    bld = subprocess.run([go_bin, "build", "-o", str(out_bin), "."], cwd=dist, capture_output=True, text=True, timeout=180)
    assert bld.returncode == 0, f"go build failed:\n{bld.stdout}\n{bld.stderr}"
    return out_bin


def _run_registry_conformance(
    base: str,
    db_url: str,
    schema_name: str,
    secret: str,
    expected_target: str,
    cert_json_str: str,
    source_lx: str,
    *,
    run_cli_publish: bool = False,
) -> None:
    import psycopg

    ready = False
    for _ in range(50):
        try:
            st, payload = _http_json("GET", f"{base}/readyz")
            if st == 200 and payload.get("ready") is True:
                ready = True
                break
        except Exception:
            time.sleep(0.1)
    assert ready, f"{expected_target} registry did not become ready"

    st, health = _http_json("GET", f"{base}/api/health")
    assert st == 200 and health["target"] == expected_target
    with urllib.request.urlopen(f"{base}/livez", timeout=5) as resp:
        assert resp.status == 200 and resp.headers.get("traceparent", "").startswith("00-")

    org1 = str(uuid.uuid4())
    org2 = str(uuid.uuid4())
    r1, r2, r3 = sorted([str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())])
    h1 = {"Authorization": f"Bearer {_make_hs256_jwt({'id': str(uuid.uuid4()), 'orgId': org1, 'role': 'Member'}, secret)}"}
    h2 = {"Authorization": f"Bearer {_make_hs256_jwt({'id': str(uuid.uuid4()), 'orgId': org2, 'role': 'Member'}, secret)}"}

    for rid, ver in ((r1, "1.0.0"), (r2, "1.1.0"), (r3, "1.2.0")):
        st, _ = _http_json(
            "POST",
            f"{base}/api/createrelease",
            {"id": rid, "orgId": org1, "name": "skylang-core", "version": ver},
            h1,
        )
        assert st == 200

    # Cross-org policy rejection
    st, err = _http_json("POST", f"{base}/api/verifyrelease", {"id": r1}, h2)
    assert st == 403 and err["error"] == "FORBIDDEN"

    # Illegal Draft -> Published transition rejected
    st, err = _http_json("POST", f"{base}/api/publishrelease", {"id": r1}, h1)
    assert st == 409 and err["error"] == "INVALID_TRANSITION"

    # Durable workflow success: Draft -> Verified -> real skylang-e3 CertVerifier -> Attestation Recorded -> Published + outbox emit
    cert_obj = json.loads(cert_json_str)
    expected_sha = cert_obj["certificate_sha256"]
    st, wf_ok = _http_json(
        "POST",
        f"{base}/api/workflows/verifyAndPublish",
        {
            "releaseId": r1,
            "attestId": str(uuid.uuid4()),
            "orgId": org1,
            "certJson": cert_json_str,
            "sourceLx": source_lx,
        },
        h1,
    )
    assert st == 200 and wf_ok["ok"] is True and wf_ok["status"] == "completed", wf_ok
    assert "cert_step" in wf_ok["completedSteps"]
    st, wf_ok_state = _http_json("GET", f"{base}/api/workflows/{wf_ok['runId']}")
    cert_res = wf_ok_state["run"]["step_results"]["cert_step"]
    assert st == 200 and cert_res["checkedCount"] >= 1 and cert_res["certSha256"] == expected_sha, wf_ok_state

    # Durable workflow failure: 1-byte tampered cert triggers CERT_HASH_MISMATCH and compensates step 1 via YankRelease
    tampered_obj = dict(cert_obj)
    tampered_obj["certificate_sha256"] = "sha256:" + ("0" * 64)
    st, wf_bad = _http_json(
        "POST",
        f"{base}/api/workflows/verifyAndPublish",
        {
            "releaseId": r2,
            "attestId": str(uuid.uuid4()),
            "orgId": org1,
            "certJson": json.dumps(tampered_obj),
            "sourceLx": source_lx,
        },
        h1,
    )
    assert st == 200 and wf_bad["ok"] is False and wf_bad["status"] == "compensated", wf_bad
    assert wf_bad["error"] == "CERT_HASH_MISMATCH", wf_bad
    st, wf_state = _http_json("GET", f"{base}/api/workflows/{wf_bad['runId']}")
    assert st == 200 and wf_state["run"]["status"] == "compensated"
    assert [s["status"] for s in wf_state["steps"]] == ["compensated", "failed"]

    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'SET search_path TO "{schema_name}"')
        statuses = dict(conn.execute("SELECT id::text, status FROM packagereleases").fetchall())
        assert statuses[r1] == "Published"
        assert statuses[r2] == "Yanked"
        assert statuses[r3] == "Draft"
        attest_row = conn.execute(
            "SELECT obligations_count::bigint, cert_sha256 FROM certattestations WHERE release_id = %s",
            (r1,),
        ).fetchone()
        assert attest_row is not None and attest_row[0] == cert_res["checkedCount"] and attest_row[1] == expected_sha
        outbox_cnt = conn.execute("SELECT COUNT(*) FROM lx_outbox").fetchone()[0]
        assert outbox_cnt == 1

    # Public published releases and attestations queries
    st, pub_rel = _http_json("GET", f"{base}/api/listpublishedreleases?limit=20")
    assert st == 200 and any(it["id"] == r1 and it["status"] == "Published" for it in pub_rel["items"])
    st, rel_att = _http_json("GET", f"{base}/api/listreleaseattestations?releaseId={r1}")
    assert st == 200 and len(rel_att["items"]) == 1 and rel_att["items"][0]["cert_sha256"] == expected_sha

    # Downloads, cursor pagination, aggregates, snippets
    for _ in range(3):
        st, _ = _http_json("POST", f"{base}/api/recorddownload", {"id": r1}, h1)
        assert st == 200
    st, p1 = _http_json("GET", f"{base}/api/listorgreleases?orgId={org1}&limit=2")
    assert st == 200 and len(p1["items"]) == 2 and p1["next_cursor"] == r2
    st, p2 = _http_json("POST", f"{base}/api/listorgreleases", {"orgId": org1, "cursor": p1["next_cursor"], "limit": 2})
    assert st == 200 and [x["id"] for x in p2["items"]] == [r3] and p2["next_cursor"] is None
    st, cnt = _http_json("POST", f"{base}/api/countorgreleases", {"orgId": org1})
    assert st == 200 and cnt["value"] == 3
    st, dls = _http_json("GET", f"{base}/api/totalorgdownloads?orgId={org1}")
    assert st == 200 and dls["value"] == 3

    st, _ = _http_json(
        "POST",
        f"{base}/api/createsnippet",
        {"id": str(uuid.uuid4()), "orgId": org1, "title": "Wallet", "sourceHash": "abc123"},
        h1,
    )
    assert st == 200
    st, snips = _http_json("GET", f"{base}/api/listsnippets?orgId={org1}")
    assert st == 200 and len(snips["items"]) == 1

    # Public snippet share (no JWT required) + retrieval
    pub_snip_id = str(uuid.uuid4())
    pub_src = "system DemoSnippet { entity X { id: UUID } store Db: Relational<X> }"
    pub_hash = hashlib.sha256(pub_src.encode("utf-8")).hexdigest()
    st, _ = _http_json(
        "POST",
        f"{base}/api/sharepublicsnippet",
        {
            "id": pub_snip_id,
            "title": "Public Demo",
            "lang": "Loom",
            "sourceCode": pub_src,
            "sourceHash": pub_hash,
            "verified": True,
            "obligationsCount": 1,
        },
    )
    assert st == 200
    st, got_snip = _http_json("GET", f"{base}/api/getsnippet?id={pub_snip_id}")
    assert st == 200 and got_snip["source_code"] == pub_src and got_snip["lang"] == "Loom" and got_snip["verified"] is True

    if run_cli_publish:
        cli_env = _zero_python_env()
        cli_env["SKYLANG_REGISTRY_TOKEN"] = _make_hs256_jwt(
            {"id": str(uuid.uuid4()), "orgId": org1, "role": "Member"},
            secret,
        )
        cli_proc = subprocess.run(
            [
                str(SKYLANG_BIN),
                "publish",
                str(CORE_LX),
                "--name",
                "skylang-core-cli",
                "--version",
                "1.8.2",
                "--registry",
                base,
                "--json",
            ],
            capture_output=True,
            timeout=60,
            env=cli_env,
        )
        assert cli_proc.returncode == 0, (
            f"skylang publish failed:\nstdout={cli_proc.stdout.decode('utf-8', errors='replace')}\n"
            f"stderr={cli_proc.stderr.decode('utf-8', errors='replace')}"
        )
        cli_out = json.loads(cli_proc.stdout.decode("utf-8"))
        assert cli_out["ok"] is True and cli_out["status"] == "completed", cli_out
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'SET search_path TO "{schema_name}"')
            row = conn.execute(
                "SELECT status FROM packagereleases WHERE name = 'skylang-core-cli' AND version = '1.8.2'"
            ).fetchone()
            assert row is not None and row[0] == "Published"

    with urllib.request.urlopen(f"{base}/metrics", timeout=5) as resp:
        txt = resp.read().decode("utf-8")
        assert "skylang_http_requests_total" in txt
        assert "skylang_workflow_runs_total" in txt


@needs_skylang
def test_r10_registry_core_e3_cert_and_multi_target_build(tmp_path: Path) -> None:
    assert CORE_LX.is_file() and FULL_LX.is_file()
    assert (REG_DIR / "fabrics" / "CertVerifier" / "src" / "main.rs").is_file()

    chk = json.loads(_run_skylang(["check", str(CORE_LX), "--no-z3", "--json"]).stdout.decode("utf-8"))
    assert chk["passed"] is True, chk

    for tgt in ("node", "rust", "go"):
        out = tmp_path / f"core_{tgt}"
        _run_skylang(["build", str(CORE_LX), "--target", tgt, "--out", str(out), "--json"])
        cert = json.loads(
            _run_skylang(
                ["verify-cert", str(out / "proof_cert.json"), "--strict-no-oracle", "--source", str(CORE_LX), "--json"]
            ).stdout.decode("utf-8")
        )
        assert cert["ok"] is True

    # Build full Registry control plane for all 3 targets (compiling CertVerifier with zero Python)
    fab_bin_name = "fabric.exe" if os.name == "nt" else "fabric"
    node_dist = tmp_path / "full_node"
    _run_skylang(
        ["build", str(FULL_LX), "--target", "node", "--skip-verify", "--out", str(node_dist), "--json"],
        include_toolchains=True,
        timeout_s=180,
    )
    assert (node_dist / "server.ts").is_file() and (node_dist / "openapi.json").is_file()
    assert (node_dist / "fabrics" / "CertVerifier" / fab_bin_name).is_file()
    node_manifest = json.loads((node_dist / "build_manifest.json").read_text(encoding="utf-8"))
    assert any(f["name"] == "CertVerifier" and f.get("compiled_bin") for f in node_manifest["fabrics"])

    rust_dist = tmp_path / "full_rust"
    _run_skylang(
        ["build", str(FULL_LX), "--target", "rust", "--skip-verify", "--out", str(rust_dist), "--json"],
        include_toolchains=True,
        timeout_s=180,
    )
    assert 'name = "sky-lang-registry-axum"' in (rust_dist / "Cargo.toml").read_text(encoding="utf-8")
    assert (rust_dist / "fabrics" / "CertVerifier" / fab_bin_name).is_file()
    cargo = shutil.which("cargo")
    if cargo is not None:
        cargo_env = dict(os.environ)
        if os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR"):
            cargo_env["CARGO_TARGET_DIR"] = os.environ["SKYLANG_STAGE0_CARGO_TARGET_DIR"]
        rc = subprocess.run([cargo, "check", "--manifest-path", str(rust_dist / "Cargo.toml")], capture_output=True, text=True, env=cargo_env, timeout=300)
        assert rc.returncode == 0, f"cargo check failed:\n{rc.stdout}\n{rc.stderr}"

    go_dist = tmp_path / "full_go"
    _run_skylang(
        ["build", str(FULL_LX), "--target", "go", "--skip-verify", "--out", str(go_dist), "--json"],
        include_toolchains=True,
        timeout_s=180,
    )
    assert (go_dist / "fabrics" / "CertVerifier" / fab_bin_name).is_file()
    go_bin = shutil.which("go")
    if go_bin is not None:
        _build_go(go_bin, go_dist)


@needs_skylang
@pytest.mark.skipif(not os.environ.get("LX_DATABASE_URL"), reason="LX_DATABASE_URL not set")
def test_r10_registry_live_postgres_rust_and_go(tmp_path: Path) -> None:
    import psycopg

    db_url = os.environ["LX_DATABASE_URL"]
    cargo = shutil.which("cargo")
    go_bin = shutil.which("go")
    assert cargo is not None and go_bin is not None

    core_dist = tmp_path / "core_cert"
    _run_skylang(["build", str(CORE_LX), "--target", "rust", "--out", str(core_dist), "--json"])
    cert_json_str = (core_dist / "proof_cert.json").read_text(encoding="utf-8")
    source_lx = CORE_LX.read_text(encoding="utf-8")

    # 1. Rust Axum live conformance (with compiled skylang-e3 CertVerifier fabric + skylang publish CLI)
    rs_dist = tmp_path / "reg_rust"
    _run_skylang(
        ["build", str(FULL_LX), "--target", "rust", "--skip-verify", "--out", str(rs_dist), "--json"],
        include_toolchains=True,
        timeout_s=180,
    )
    rs_schema = f"lx_r10r_{uuid.uuid4().hex[:10]}"
    mig_sql = (rs_dist / "migrations" / "0001_initial.sql").read_text(encoding="utf-8")
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{rs_schema}"')
        conn.execute(f'SET search_path TO "{rs_schema}"')
        conn.execute(mig_sql)
    sep = "&" if "?" in db_url else "?"
    cargo_env = dict(os.environ)
    tdir = os.environ.get("SKYLANG_STAGE0_CARGO_TARGET_DIR") or str(tmp_path / "cargo_target")
    cargo_env["CARGO_TARGET_DIR"] = tdir
    bld = subprocess.run([cargo, "build", "--manifest-path", str(rs_dist / "Cargo.toml")], capture_output=True, text=True, env=cargo_env, timeout=300)
    assert bld.returncode == 0, f"cargo build failed:\n{bld.stdout}\n{bld.stderr}"
    rs_bin = Path(tdir) / "debug" / f"sky-lang-registry-axum{BIN_EXT}"
    rs_port = _free_port()
    rs_env = dict(os.environ)
    rs_env["DATABASE_URL"] = f"{db_url}{sep}options=-csearch_path%3D{rs_schema}"
    rs_env["JWT_SECRET"] = "reg-secret-rust"
    rs_env["PORT"] = str(rs_port)
    rs_srv = subprocess.Popen([str(rs_bin)], cwd=rs_dist, env=rs_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _run_registry_conformance(
            f"http://127.0.0.1:{rs_port}",
            db_url,
            rs_schema,
            "reg-secret-rust",
            "rust-axum",
            cert_json_str,
            source_lx,
            run_cli_publish=True,
        )
    finally:
        rs_srv.terminate()
        rs_srv.wait(timeout=5)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{rs_schema}" CASCADE')

    # 2. Go pgx/v5 live conformance (with compiled CertVerifier fabric)
    go_dist = tmp_path / "reg_go"
    _run_skylang(
        ["build", str(FULL_LX), "--target", "go", "--skip-verify", "--out", str(go_dist), "--json"],
        include_toolchains=True,
        timeout_s=180,
    )
    go_schema = f"lx_r10g_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{go_schema}"')
        conn.execute(f'SET search_path TO "{go_schema}"')
        conn.execute((go_dist / "migrations" / "0001_initial.sql").read_text(encoding="utf-8"))
    go_srv_bin = _build_go(go_bin, go_dist)
    go_port = _free_port()
    go_env = dict(os.environ)
    go_env["DATABASE_URL"] = f"{db_url}{sep}search_path={go_schema}"
    go_env["JWT_SECRET"] = "reg-secret-go"
    go_env["PORT"] = str(go_port)
    go_srv = subprocess.Popen([str(go_srv_bin)], cwd=go_dist, env=go_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _run_registry_conformance(
            f"http://127.0.0.1:{go_port}",
            db_url,
            go_schema,
            "reg-secret-go",
            "go-pgx",
            cert_json_str,
            source_lx,
        )
    finally:
        go_srv.terminate()
        go_srv.wait(timeout=5)
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{go_schema}" CASCADE')
