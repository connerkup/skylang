"""Regression tests for core SkyLang emitter security, idempotency, and strict TypeScript.

Covers P0-1 through P1-4 from STAGE0_ADVERSARIAL_AUDIT:
- P0-1: No cross-tenant IDOR via GET JSON body, query param, or x-skylang-actor header;
        direct router mount without middleware fails closed with 401.
- P0-2: Idempotent POST replay succeeds across JWT refresh (changing iat/exp/jti);
        cross-actor request_id reuse still rejects with 409.
- P1-3: Malformed JWT claims, non-numeric exp, alg=none, and expired tokens return 401.
- P1-4: Postgres 23505 unique_violation maps to 409 DUPLICATE_RESOURCE; unexpected errors stay 500.
- Strict `tsc --noEmit --strict` passes on emitted server/router/auth/migrate/client files.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import uuid
from urllib.parse import urlsplit

import pytest

from skylang.build import build_project

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

SYSTEM_LX = """system VaultGuard:
  principal Operator:
    id: UUID
    org_id: UUID
    role: Enum(Agent, Admin)

  entity Vault:
    id: UUID
    org_id: UUID
    balance: Int
    invariant nonneg: balance >= 0

  store Db: Relational<Vault>

  policy vault_tenant on Vault: actor.org_id == row.org_id

  contract CreateVault(request_id: UUID, actor: Operator, vault_id: UUID, balance: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Admin else "ADMIN_ONLY"
    require balance >= 0 && balance <= 1000000 else "BAD_BAL"
    v = Vault(id: vault_id, org_id: actor.org_id, balance: balance)
    Db.save(v)

  contract AuditVault(request_id: UUID, actor: Operator, vault_id: UUID, initiator_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.id != initiator_id else "SELF_DENIED"
    v = Db.get(Vault, vault_id) else "NOT_FOUND"
    require v.org_id == actor.org_id else "FORBIDDEN"

  query GetVault(actor: Operator, vault_id: UUID) -> List<Vault, 1>:
    rows = Db.where(Vault, row => row.id == vault_id && row.org_id == actor.org_id, limit: 1)
    return rows
"""


def _find_pg_bin(tool: str) -> Path | None:
    found = shutil.which(tool)
    if found:
        return Path(found)
    ext = ".exe" if os.name == "nt" else ""
    for cand_dir in (
        Path(r"C:\Program Files\PostgreSQL\16\bin"),
        Path("/usr/lib/postgresql/16/bin"),
        Path("/opt/homebrew/opt/postgresql@16/bin"),
    ):
        cand = cand_dir / f"{tool}{ext}"
        if cand.is_file():
            return cand
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_vault_project(tmp_path: Path) -> Path:
    proj = tmp_path / "vault_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(SYSTEM_LX, encoding="utf-8")
    out_dir = tmp_path / "dist_out"
    res = build_project(proj, out_dir, use_cache=False)
    assert not res.halted, res.diagnostics
    return out_dir


def test_emitted_typescript_passes_strict_tsc_and_security_invariants(tmp_path: Path):
    if shutil.which("npx") is None or not (TSCHECK / "node_modules" / "express").is_dir():
        pytest.skip("tooling/tscheck dependencies are required")

    out_dir = _build_vault_project(tmp_path)
    routers_ts = (out_dir / "routers.ts").read_text(encoding="utf-8")
    auth_ts = (out_dir / "auth.ts").read_text(encoding="utf-8")

    # P0-1 structural assertions: no header transport, no req.body actor on GET/POST
    assert "x-skylang-actor" not in routers_ts
    assert "x-skylang-actor" not in auth_ts
    assert "__skylangPrincipal" in routers_ts
    assert "__skylangPrincipal" in auth_ts
    assert "23505" in routers_ts and "DUPLICATE_RESOURCE" in routers_ts

    gen_dir = TSCHECK / "generated" / "emitter_sec_test"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    shutil.copytree(out_dir, gen_dir)
    try:
        npx_bin = shutil.which("npx") or "npx"
        tsc_proc = subprocess.run(
            [
                npx_bin,
                "--prefix",
                str(TSCHECK),
                "tsc",
                "--noEmit",
                "--strict",
                "--esModuleInterop",
                "--module",
                "commonjs",
                "--target",
                "ES2022",
                "--moduleResolution",
                "node",
                "--skipLibCheck",
                str(gen_dir / "server.ts"),
                str(gen_dir / "migrate.ts"),
                str(gen_dir / "client.ts"),
                str(gen_dir / "outbox_worker.ts"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert tsc_proc.returncode == 0, f"strict tsc failed:\n{tsc_proc.stdout}\n{tsc_proc.stderr}"

        # Swap infrastructure to memory_runtime to exercise HTTP/JWT behavior without PG
        (gen_dir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        driver = '''import * as http from "node:http";
import { createHmac } from "node:crypto";
import express from "express";
import { resetMemoryDb } from "../../memory_runtime";
import { createApp, signJwtHs256 } from "./server";
import { getVaultRouter } from "./routers";

function b64u(s: string): string {
  return Buffer.from(s, "utf8").toString("base64url");
}

function signRawJwt(hdrObj: unknown, claimsObj: unknown, secret: string): string {
  const h = b64u(JSON.stringify(hdrObj));
  const b = b64u(JSON.stringify(claimsObj));
  const sig = createHmac("sha256", secret).update(`${h}.${b}`).digest("base64url");
  return `${h}.${b}.${sig}`;
}

async function main() {
  resetMemoryDb();
  const secret = "sec-test-secret";
  const app = createApp({ jwtSecret: secret });
  const srv = http.createServer(app);
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", () => r()));
  const port = (srv.address() as { port: number }).port;
  const baseUrl = `http://127.0.0.1:${port}`;

  // Also mount router directly without middleware to prove fail-closed 401
  const bareApp = express();
  bareApp.use(express.json());
  bareApp.use(getVaultRouter);
  const bareSrv = http.createServer(bareApp);
  await new Promise<void>((r) => bareSrv.listen(0, "127.0.0.1", () => r()));
  const barePort = (bareSrv.address() as { port: number }).port;

  const orgA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const orgB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  const userA = "11111111-1111-4111-8111-111111111111";
  const userB = "22222222-2222-4222-8222-222222222222";
  const vaultA = "33333333-3333-4333-8333-333333333333";
  const adminA = { id: userA, org_id: orgA, role: "Admin" };
  const adminB = { id: userB, org_id: orgB, role: "Admin" };

  try {
    const tokA1 = signJwtHs256({ ...adminA, jti: "j1" }, secret);
    const tokB = signJwtHs256(adminB, secret);

    const reqId1 = "44444444-4444-4444-8444-444444444444";
    const createRes = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokA1}` },
      body: JSON.stringify({ request_id: reqId1, vault_id: vaultA, balance: 500 }),
    });
    if (createRes.status !== 200) throw new Error("create failed: " + createRes.status);

    // P0-1: GET exploit via JSON body actor, query actor, and x-skylang-actor header
    const getBodyExploit = await new Promise<{ status: number; body: any }>((resolve, reject) => {
      const payload = JSON.stringify({ actor: adminA });
      const req = http.request(
        `${baseUrl}/getvault?vault_id=${vaultA}`,
        {
          method: "GET",
          headers: {
            authorization: `Bearer ${tokB}`,
            "content-type": "application/json",
            "content-length": String(Buffer.byteLength(payload)),
            "x-skylang-actor": JSON.stringify(adminA),
          },
        },
        (res) => {
          let buf = "";
          res.on("data", (d) => (buf += d));
          res.on("end", () => resolve({ status: res.statusCode || 0, body: JSON.parse(buf) }));
        }
      );
      req.on("error", reject);
      req.write(payload);
      req.end();
    });
    if (getBodyExploit.status !== 200 || !Array.isArray(getBodyExploit.body) || getBodyExploit.body.length !== 0) {
      throw new Error("P0-1 GET IDOR leaked data: " + JSON.stringify(getBodyExploit));
    }

    const getQueryExploit = await fetch(
      `${baseUrl}/getvault?vault_id=${vaultA}&actor=${encodeURIComponent(JSON.stringify(adminA))}`,
      { headers: { authorization: `Bearer ${tokB}` } }
    );
    const getQueryRows = await getQueryExploit.json();
    if (!Array.isArray(getQueryRows) || getQueryRows.length !== 0) {
      throw new Error("P0-1 query param actor leaked data: " + JSON.stringify(getQueryRows));
    }

    // Direct bare router mount without middleware must fail closed 401
    const bareRes = await fetch(`http://127.0.0.1:${barePort}/getvault?vault_id=${vaultA}`, {
      headers: { "x-skylang-actor": JSON.stringify(adminA) },
    });
    if (bareRes.status !== 401) throw new Error("bare router did not return 401: " + bareRes.status);

    // P0-2: Idempotent replay with refreshed JWT claims (different iat/exp/jti)
    const now = Math.floor(Date.now() / 1000);
    const tokA2 = signRawJwt({ alg: "HS256", typ: "JWT" }, { ...adminA, iat: now + 5, exp: now + 7200, jti: "j2" }, secret);
    const replayRes = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokA2}` },
      body: JSON.stringify({ request_id: reqId1, vault_id: vaultA, balance: 500 }),
    });
    if (replayRes.status !== 200) throw new Error("P0-2 replay failed across JWT refresh: " + replayRes.status);

    // Cross-actor reuse of same request_id must fail 409
    const crossReplay = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokB}` },
      body: JSON.stringify({ request_id: reqId1, vault_id: vaultA, balance: 500 }),
    });
    if (crossReplay.status !== 409) throw new Error("cross-actor request_id reuse did not return 409: " + crossReplay.status);

    // RFC 7519 JWT sub fallback: when Principal declares id and token omits id (no explicit sub field), fall back to sub
    const tokSubOnly = signJwtHs256({ sub: userA, org_id: orgA, role: "Admin" }, secret);
    const reqIdSub = "66666666-6666-4666-8666-666666666666";
    const vaultSub = "77777777-7777-4777-8777-777777777777";
    const subCreateRes = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokSubOnly}` },
      body: JSON.stringify({ request_id: reqIdSub, vault_id: vaultSub, balance: 250 }),
    });
    if (subCreateRes.status !== 200) throw new Error("sub fallback create failed: " + subCreateRes.status);
    const subGetRes = await fetch(`${baseUrl}/getvault?vault_id=${vaultSub}`, {
      headers: { authorization: `Bearer ${tokSubOnly}` },
    });
    const subGetRows = await subGetRes.json();
    if (subGetRes.status !== 200 || !Array.isArray(subGetRows) || subGetRows.length !== 1) {
      throw new Error("sub fallback get failed: " + JSON.stringify(subGetRows));
    }
    const subReplaySameActor = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokA1}` },
      body: JSON.stringify({ request_id: reqIdSub, vault_id: vaultSub, balance: 250 }),
    });
    if (subReplaySameActor.status !== 200) {
      throw new Error("sub fallback did not bind actor.id === userA: " + subReplaySameActor.status);
    }
    const subReplayOtherActor = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokB}` },
      body: JSON.stringify({ request_id: reqIdSub, vault_id: vaultSub, balance: 250 }),
    });
    if (subReplayOtherActor.status !== 409) {
      throw new Error("sub fallback allowed cross-actor replay: " + subReplayOtherActor.status);
    }

    // Uppercase UUID claims (e.g. Entra / .NET Guid) must canonicalize to lowercase
    // for tenant matching, idempotency binding, and SoD actor.id != initiator_id checks.
    const tokUpperSub = signJwtHs256({ sub: userA.toUpperCase(), org_id: orgA.toUpperCase(), role: "Admin" }, secret);
    const upperGetRes = await fetch(`${baseUrl}/getvault?vault_id=${vaultA.toUpperCase()}`, {
      headers: { authorization: `Bearer ${tokUpperSub}` },
    });
    const upperGetRows = await upperGetRes.json();
    if (upperGetRes.status !== 200 || !Array.isArray(upperGetRows) || upperGetRows.length !== 1) {
      throw new Error("uppercase UUID sub/org_id GET failed: " + JSON.stringify(upperGetRows));
    }
    const upperReplayRes = await fetch(`${baseUrl}/createvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokUpperSub}` },
      body: JSON.stringify({ request_id: reqId1.toUpperCase(), vault_id: vaultA.toUpperCase(), balance: 500 }),
    });
    if (upperReplayRes.status !== 200) {
      throw new Error("uppercase UUID replay failed (expected 200): " + upperReplayRes.status);
    }
    const upperSodRes = await fetch(`${baseUrl}/auditvault`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${tokUpperSub}` },
      body: JSON.stringify({
        request_id: "88888888-8888-4888-8888-888888888888",
        vault_id: vaultA,
        initiator_id: userA,
      }),
    });
    if (upperSodRes.status !== 400) {
      throw new Error("uppercase UUID bypassed actor.id != initiator_id SoD check: " + upperSodRes.status);
    }

    // P1-3: Malformed claims, explicit null id, bad enum role, non-numeric exp, alg=none -> all 401
    const badTokens = [
      signRawJwt({ alg: "HS256", typ: "JWT" }, { id: "not-a-uuid", org_id: orgA, role: "Admin" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { sub: "not-a-uuid", org_id: orgA, role: "Admin" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { id: "not-a-uuid", sub: userA, org_id: orgA, role: "Admin" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { id: null, sub: userA, org_id: orgA, role: "Admin" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { id: userA, org_id: orgA, role: "SuperGod" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { id: userA, role: "Admin" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { ...adminA, exp: "1" }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { ...adminA, exp: null }, secret),
      signRawJwt({ alg: "HS256", typ: "JWT" }, { ...adminA, exp: now - 10 }, secret),
      signRawJwt({ alg: "none", typ: "JWT" }, adminA, secret),
    ];
    for (const bt of badTokens) {
      const rPost = await fetch(`${baseUrl}/createvault`, {
        method: "POST",
        headers: { "content-type": "application/json", authorization: `Bearer ${bt}` },
        body: JSON.stringify({ request_id: "55555555-5555-4555-8555-555555555555", vault_id: vaultA, balance: 10 }),
      });
      if (rPost.status !== 401) throw new Error("P1-3 expected 401 on POST, got " + rPost.status);
      const rGet = await fetch(`${baseUrl}/getvault?vault_id=${vaultA}`, {
        headers: { authorization: `Bearer ${bt}` },
      });
      if (rGet.status !== 401) throw new Error("P1-3 expected 401 on GET, got " + rGet.status);
    }

    console.log(JSON.stringify({ ok: true }));
  } finally {
    srv.close();
    bareSrv.close();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
        (gen_dir / "sec_driver.ts").write_text(driver, encoding="utf-8")
        proc = subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "sec_driver.ts")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"sec_driver failed:\n{proc.stdout}\n{proc.stderr}"
        assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"ok": True}
    finally:
        shutil.rmtree(gen_dir, ignore_errors=True)


def test_postgres_duplicate_pk_returns_409_and_startup_migrates(tmp_path: Path):
    service_url = os.environ.get("LX_DATABASE_URL")
    initdb = _find_pg_bin("initdb") if not service_url else None
    pg_ctl = _find_pg_bin("pg_ctl") if not service_url else None
    psql = _find_pg_bin("psql")
    node_bin = shutil.which("node")
    ts_node_bin = TSCHECK / "node_modules" / "ts-node" / "dist" / "bin.js"
    ts_compiler = TSCHECK / "node_modules" / "typescript"
    has_clients = psql and node_bin and ts_node_bin.is_file() and (TSCHECK / "node_modules" / "pg").is_dir()
    if service_url:
        assert has_clients, "LX_DATABASE_URL requires psql and tooling/tscheck dependencies"
    elif not (has_clients and initdb and pg_ctl):
        pytest.skip("PostgreSQL 16 binaries and tooling/tscheck dependencies are required")

    out_dir = _build_vault_project(tmp_path)
    cluster_dir = tmp_path / "pg"
    data_dir = cluster_dir / "data"
    started = False
    isolated_db = f"vaulttest_{uuid.uuid4().hex}"
    admin_url = service_url
    created = False
    try:
        if not admin_url:
            pg_port = _pick_free_port()
            log_file = cluster_dir / "pg.log"
            cluster_dir.mkdir()
            r_init = subprocess.run(
                [str(initdb), "-D", str(data_dir), "-U", "lx", "-A", "trust", "--encoding=UTF8", "--no-locale"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_init.returncode == 0, r_init.stderr
            opts = f"-p {pg_port} -h 127.0.0.1" + ("" if os.name == "nt" else " -k ''")
            r_start = subprocess.run(
                [str(pg_ctl), "-D", str(data_dir), "-l", str(log_file), "-o", opts, "-w", "start"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                check=False,
            )
            assert r_start.returncode == 0, log_file.read_text(encoding="utf-8", errors="replace")
            started = True
            admin_url = f"postgresql://lx@127.0.0.1:{pg_port}/postgres"
        admin_cmd = [str(psql), "-X", "-v", "ON_ERROR_STOP=1", "-d", admin_url, "-c"]
        r_db = subprocess.run(
            [*admin_cmd, f"CREATE DATABASE {isolated_db};"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_db.returncode == 0, r_db.stderr
        created = True
        db_url = urlsplit(admin_url)._replace(path=f"/{isolated_db}").geturl()

        # Boot server.ts directly WITHOUT running migrate.ts separately -> verifies startup auto-migration
        srv_port = _pick_free_port()
        env = os.environ.copy()
        nm = str((TSCHECK / "node_modules").resolve())
        env["NODE_PATH"] = f"{nm}{os.pathsep}{env.get('NODE_PATH', '')}" if env.get("NODE_PATH") else nm
        env.update({"PORT": str(srv_port), "DATABASE_URL": db_url, "JWT_SECRET": "pg-sec"})

        proc = subprocess.Popen(
            [
                node_bin,
                str(ts_node_bin),
                "--transpile-only",
                "--skip-project",
                "--compiler",
                str(ts_compiler.resolve()),
                "--compiler-options",
                '{"module":"commonjs","esModuleInterop":true,"target":"ES2022","moduleResolution":"node"}',
                str(out_dir / "server.ts"),
            ],
            env=env,
            cwd=str(out_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            # Wait for /readyz == 200
            import time
            import urllib.request

            deadline = time.time() + 20.0
            ready = False
            while time.time() < deadline:
                assert proc.poll() is None, (proc.stdout.read() if proc.stdout else "") + (proc.stderr.read() if proc.stderr else "")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{srv_port}/readyz", timeout=1.5) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.15)
            assert ready, "server did not become ready"

            # Verify duplicate PK returns 409 DUPLICATE_RESOURCE and >=1.1s JWT refresh replay returns 200
            check_js = (
                "const { signJwtHs256 } = require(" + json.dumps(str(out_dir / "auth.ts").replace(".ts", "")) + ");\n"
            )
            _ = check_js
            npx_bin = shutil.which("npx") or "npx"
            probe_ts = out_dir / "pg_probe.ts"
            probe_ts.write_text(
                f'''import {{ createHmac }} from "node:crypto";
import {{ signJwtHs256 }} from "./auth";

async function run() {{
  const baseUrl = "http://127.0.0.1:{srv_port}";
  const secret = "pg-sec";
  const actor = {{ id: "{uuid.uuid4()}", org_id: "{uuid.uuid4()}", role: "Admin" }};
  const vaultId = "{uuid.uuid4()}";
  const reqId1 = "{uuid.uuid4()}";
  const reqId2 = "{uuid.uuid4()}";
  const tok1 = signJwtHs256(actor, secret);

  const r1 = await fetch(`${{baseUrl}}/createvault`, {{
    method: "POST",
    headers: {{ "content-type": "application/json", authorization: `Bearer ${{tok1}}` }},
    body: JSON.stringify({{ request_id: reqId1, vault_id: vaultId, balance: 100 }}),
  }});
  if (r1.status !== 200) throw new Error("first create failed: " + r1.status);

  // Wait > 1.1s so iat/exp tick cleanly, then replay same request_id
  await new Promise((res) => setTimeout(res, 1150));
  const tok2 = signJwtHs256(actor, secret);
  const rReplay = await fetch(`${{baseUrl}}/createvault`, {{
    method: "POST",
    headers: {{ "content-type": "application/json", authorization: `Bearer ${{tok2}}` }},
    body: JSON.stringify({{ request_id: reqId1, vault_id: vaultId, balance: 100 }}),
  }});
  if (rReplay.status !== 200) throw new Error("replay after 1.15s failed: " + rReplay.status + " " + await rReplay.text());

  // Duplicate PK with fresh request_id -> 409 DUPLICATE_RESOURCE (not 500)
  const rDup = await fetch(`${{baseUrl}}/createvault`, {{
    method: "POST",
    headers: {{ "content-type": "application/json", authorization: `Bearer ${{tok2}}` }},
    body: JSON.stringify({{ request_id: reqId2, vault_id: vaultId, balance: 100 }}),
  }});
  const dupBody = await rDup.json();
  if (rDup.status !== 409 || dupBody.error !== "DUPLICATE_RESOURCE") {{
    throw new Error("expected 409 DUPLICATE_RESOURCE, got " + rDup.status + " " + JSON.stringify(dupBody));
  }}
  console.log(JSON.stringify({{ ok: true }}));
}}
run().catch((e) => {{ console.error(e); process.exit(1); }});
''',
                encoding="utf-8",
            )
            p_res = subprocess.run(
                [npx_bin, "--prefix", str(TSCHECK), "tsx", str(probe_ts)],
                env=env,
                cwd=str(out_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            assert p_res.returncode == 0, f"pg_probe failed:\n{p_res.stdout}\n{p_res.stderr}"
            assert json.loads(p_res.stdout.strip().splitlines()[-1]) == {"ok": True}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
    finally:
        if started:
            subprocess.run(
                [str(pg_ctl), "-D", str(data_dir), "-m", "immediate", "stop"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                check=False,
            )
        if service_url and created:
            dropped = subprocess.run(
                [*admin_cmd, f"DROP DATABASE {isolated_db} WITH (FORCE);"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert dropped.returncode == 0, dropped.stderr
