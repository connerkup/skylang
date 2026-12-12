"""v1.0.0 Conformance & Adversarial Security Suite.

Covers:
1. Diagnostic matrix (LXP*, LXS*, LXV*, LXD*, LXF002, LXE302, LXU001).
2. Adversarial proof_cert.json tampering rejection (>=4 mutation classes).
3. Adversarial HTTP/Auth (401/403) and SQLi rejection against emitted server.ts.
4. Flagship example conformance across examples/.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.build import build_project
from skylang.kernel_e3.certificate import verify_proof_certificate
from skylang.loom.compile import compile_source
from skylang.project import compile_project, diff_against_lock, write_lockfile
from skylang.ui_emitter import verify_ui_surface_bindings

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def test_diagnostic_code_matrix(tmp_path: Path):
    # 1. LXP* parse error
    res_parse = compile_source("system Broken {\n  entity (\n}\n", run_surfaces=False)
    assert res_parse.halted is True
    assert any(str(d.get("code", "")).startswith("LXP") for d in res_parse.diagnostics), res_parse.diagnostics

    # 2. LXS* semantic / unresolved type
    res_sem = compile_source(
        """
system UnresolvedSys:
  dof: 1
  store Db: Relational<MissingEntity>
""",
        run_surfaces=False,
    )
    assert res_sem.halted is True
    assert any(str(d.get("code", "")).startswith(("LXR", "LXS")) for d in res_sem.diagnostics), res_sem.diagnostics

    # 3. LXV* verification failure with counterexample
    res_ver = compile_source(
        """
system BadMath:
  dof: 1
  entity Box:
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  store Db: Relational<Box>
  contract Take(id: UUID):
    guarantee: Atomic
    b = Db.get(Box, id) else "NF"
    b.qty = b.qty - 1
    Db.save(b)
""",
        run_surfaces=False,
    )
    assert res_ver.halted is True
    assert any(ob.status in {"sat", "failed"} and ob.counterexample for ob in res_ver.verify.obligations), res_ver.verify.obligations

    # 4. LXD002 DoF=0 halt at resolution
    res_dof = compile_source(
        """
system ZeroSys {
  dof: 0
  entity Item { id: UUID }
  store Db: Relational<Item>
}
""",
        run_surfaces=False,
    )
    assert res_dof.halted is True
    assert any(d.get("code") == "LXD002" for d in res_dof.diagnostics), res_dof.diagnostics

    # 5. LXF002 fabric manifest digest drift via diff_against_lock
    fab_dir = tmp_path / "fab_drift"
    fab_dir.mkdir()
    mod_py = fab_dir / "worker.py"
    mod_py.write_text("def double(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
    req = fab_dir / "requirements.txt"
    req.write_text("numpy==1.26.0\n", encoding="utf-8")
    (fab_dir / "main.lx").write_text(
        """
system FabSys {
  entity Item {
    id: UUID
    val: Int
    invariant nonneg: val >= 0
  }
  store Db: Relational<Item>

  fabric PyMod (python) from "./worker.py" timeout 2000 manifest "./requirements.txt" pool_size 2 memory_mb 128 {
    fn double(x: Int) -> Int
      requires x >= 0 && x <= 100
      ensures result >= 0 && result <= 1000
  }

  contract DoubleItem(it_id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      it = Db.get(Item, it_id) else reject("NF")
      ensure x >= 0 && x <= 100 else reject("BAD_X")
      let r: Int = PyMod.double(x)
      it.val = r
      Db.save(it)
    }
  }
}
""",
        encoding="utf-8",
    )
    write_lockfile(fab_dir)
    req.write_text("numpy==2.0.0\n", encoding="utf-8")
    diff = diff_against_lock(fab_dir)
    assert any(d.get("code") == "LXF002" for d in diff.migration_diagnostics), diff.migration_diagnostics

    # 6. LXE302 --require-e3 rejects z3 oracle fallback
    proj_e3 = tmp_path / "e3_req"
    proj_e3.mkdir()
    (proj_e3 / "main.lx").write_text(
        """
system QuadraticOracle {
  entity Curve {
    id: UUID
    val: Int
    invariant nonneg: val >= 0
  }
  store Db: Relational<Curve>
  contract square(c_id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      c = Db.get(Curve, c_id) else reject("NF")
      ensure x >= 0 && x <= 100 else reject("X_BND")
      c.val = x * x
      Db.save(c)
    }
  }
}
""",
        encoding="utf-8",
    )
    rep_e3, _ = compile_project(proj_e3 / "main.lx", require_e3=True, use_cache=False)
    assert rep_e3.halted is True
    assert any(d.get("code") == "LXE302" for d in rep_e3.diagnostics), rep_e3.diagnostics

    # 7. LXU001 surface binding missing outcomes/errors
    ui_dir = tmp_path / "bad_ui"
    ui_dir.mkdir()
    (ui_dir / "App.tsx").write_text("export function App() { return null; }\n", encoding="utf-8")
    from skylang.loom.parser import parse_source

    prog = parse_source(
        """
system UiSys:
  dof: 1
  entity Task:
    id: UUID
    prio: Quantity
    invariant nonneg: prio >= 0
  store Db: Relational<Task>

  contract Triage(id: UUID, prio: Quantity):
    dof: 2
    outcomes: Fast, Normal
    guarantee: Atomic
    require prio >= 0 && prio <= 100 else "BAD_PRIO"
    if prio >= 50:
      outcome Fast
    else:
      outcome Normal
    t = Task(id: id, prio: prio)

  view TaskBoard binds Triage:
    onOutcome(Fast):
      label: "Fast"
    onOutcome(Normal):
      label: "Normal"
    onError(BAD_PRIO):
      message: "Bad priority"
"""
    )
    diags_u = verify_ui_surface_bindings(prog.first_system(), ui_dir)
    assert any(d.get("code") == "LXU001" for d in diags_u), diags_u


def test_adversarial_certificate_tampering_fails_closed():
    res = compile_source(
        """
system CertSys:
  dof: 1
  entity Vault:
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  store Db: Relational<Vault>
  contract Deposit(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 1000 else "MAX"
    v = Db.get(Vault, id) else "NF"
    require v.qty <= 1000000 else "CAP"
    v.qty = v.qty + amt
    Db.save(v)
""",
        run_surfaces=False,
    )
    assert res.halted is False
    cert = res.verify.proof_certificate
    assert cert is not None
    chk = verify_proof_certificate(cert)
    assert chk.ok is True

    # Mutation 1: corrupt certificate_sha256
    c1 = json.loads(json.dumps(cert))
    c1["certificate_sha256"] = "0" * 64
    assert verify_proof_certificate(c1).ok is False

    # Mutation 2: forge/mutate obligation formula
    c2 = json.loads(json.dumps(cert))
    if c2.get("obligations"):
        c2["obligations"][0]["formula"] = "false"
        assert verify_proof_certificate(c2).ok is False

    # Mutation 3: mark obligation failed while claiming valid cert
    c3 = json.loads(json.dumps(cert))
    if c3.get("obligations"):
        c3["obligations"][0]["status"] = "failed"
        assert verify_proof_certificate(c3).ok is False

    # Mutation 4: require_no_oracle rejects z3_oracle tier
    c4 = json.loads(json.dumps(cert))
    if c4.get("obligations"):
        c4["obligations"][0]["proof_tier"] = "proved_by_z3_oracle"
        c4["obligations"][0]["witness"] = {"kind": "z3_oracle"}
        assert verify_proof_certificate(c4, require_no_oracle=True).ok is False


def test_adversarial_http_auth_and_sqli_safety(tmp_path: Path):
    proj = tmp_path / "sec_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(
        """system SecApp:
  dof: 1
  principal Operator:
    userId: UUID
    role: String

  entity Account:
    id: UUID
    ownerId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0

  store Db: Relational<Account>

  contract AdminCredit(actor: Operator, id: UUID, amount: Quantity):
    guarantee: Atomic
    require actor.role == "admin" else "FORBIDDEN"
    require amount >= 1 && amount <= 1000 else "BAD_AMT"
    acc = Db.get(Account, id) else "NF"
    require acc.balance <= 1000000 else "CAP"
    acc.balance = acc.balance + amount
    Db.save(acc)
""",
        encoding="utf-8",
    )
    dist = tmp_path / "dist"
    bres = build_project(proj, dist)
    assert bres.halted is False, bres.diagnostics

    gen = tmp_path / "gen"
    gen.mkdir()
    for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
        (gen / fname).write_text((dist / fname).read_text(encoding="utf-8"), encoding="utf-8")
    mem_rel = (TSCHECK / "memory_runtime.ts").resolve().as_posix()
    (gen / "infrastructure.ts").write_text(
        f'export * from "{mem_rel[:-3]}";\n'
        f'import * as mem from "{mem_rel[:-3]}";\n'
        "export const db = mem.db;\n"
        "export const eventQueue = mem.eventQueue;\n",
        encoding="utf-8",
    )
    (gen / "sec_driver.ts").write_text(
        """
import { createApp } from "./server";
import { signJwtHs256 } from "./auth";
import { resetMemoryDb, seedTable, db } from "./infrastructure";

async function main() {
  process.env.JWT_SECRET = "super-secret-v1-test";
  resetMemoryDb();
  const aid = "11111111-1111-4111-8111-111111111111";
  const uid = "22222222-2222-4222-8222-222222222222";
  seedTable("accounts", [{ id: aid, ownerId: uid, balance: "100" }]);
  const app = createApp({ jwtSecret: "super-secret-v1-test" });
  const srv = app.listen(0);
  const port = (srv.address() as any).port;
  try {
    // 1. Unauthenticated -> 401
    const rUnauth = await fetch(`http://127.0.0.1:${port}/admincredit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: aid, amount: 10 }),
    });
    if (rUnauth.status !== 401) throw new Error("expected 401 unauth, got " + rUnauth.status);

    // 2. Wrong secret JWT -> 401
    const badJwt = signJwtHs256({ sub: uid, userId: uid, role: "admin" }, "wrong-secret");
    const rBadSig = await fetch(`http://127.0.0.1:${port}/admincredit`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${badJwt}` },
      body: JSON.stringify({ id: aid, amount: 10 }),
    });
    if (rBadSig.status !== 401) throw new Error("expected 401 bad sig, got " + rBadSig.status);

    // 3. Wrong role JWT -> 403 or 400 (contract require rejection)
    const viewerJwt = signJwtHs256({ sub: uid, userId: uid, role: "viewer" }, "super-secret-v1-test");
    const rWrongRole = await fetch(`http://127.0.0.1:${port}/admincredit`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${viewerJwt}` },
      body: JSON.stringify({ id: aid, amount: 10 }),
    });
    if (rWrongRole.status < 400) throw new Error("expected 4xx wrong role, got " + rWrongRole.status);

    // 4. SQLi payload in UUID field -> rejected 400 and DB intact
    const adminJwt = signJwtHs256({ sub: uid, userId: uid, role: "admin" }, "super-secret-v1-test");
    const rSqli = await fetch(`http://127.0.0.1:${port}/admincredit`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${adminJwt}` },
      body: JSON.stringify({ id: "'; DROP TABLE accounts; --", amount: 10 }),
    });
    if (rSqli.status !== 400) throw new Error("expected 400 SQLi UUID reject, got " + rSqli.status);
    const row = await db("accounts").where({ id: aid }).first();
    if (!row || Number(row.balance) !== 100) throw new Error("DB corrupted after SQLi test");

    console.log("SEC_OK");
  } finally {
    srv.close();
  }
}
main().catch((e) => { console.error(e); process.exit(1); });
""",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["NODE_PATH"] = str(TSCHECK / "node_modules")
    npx_bin = shutil.which("npx") or "npx"
    proc = subprocess.run([npx_bin, "tsx", str(gen / "sec_driver.ts")], cwd=str(TSCHECK), env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "SEC_OK" in proc.stdout


@pytest.mark.parametrize(
    "example_name",
    [
        "polyglot_control_plane",
        "multi_fabric_showcase",
        "web_surface_mvp",
        "grid_control_tower",
    ],
)
def test_flagship_examples_conform(example_name: str):
    ex_dir = ROOT / "examples" / example_name
    assert ex_dir.is_dir(), f"Missing example {ex_dir}"
    rep, _ = compile_project(ex_dir)
    assert rep.halted is False, f"{example_name} failed compile_project: {rep.diagnostics}"
