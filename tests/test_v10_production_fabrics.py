"""Tests for v1.0-3 production polyglot fabrics: manifest pinning, crash-respawn & packaging."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.project import compile_project, diff_against_lock, write_lockfile

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def test_grammar_files_remain_byte_identical():
    a = (ROOT / "grammar" / "loom.lark").read_bytes()
    b = (ROOT / "src" / "skylang" / "loom" / "grammar" / "loom.lark").read_bytes()
    assert a == b


def test_fabric_manifest_missing_fails_lxf001_and_lockfile_detects_drift(tmp_path: Path):
    proj = tmp_path / "fab_proj"
    proj.mkdir()
    py_mod = proj / "worker.py"
    py_mod.write_text("def score(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
    req = proj / "requirements.txt"
    req.write_text("numpy==1.26.4\n", encoding="utf-8")

    (proj / "main.lx").write_text(
        """
system FabProd {
  entity Item {
    id: UUID
    val: Int
    invariant nonneg: val >= 0
  }
  store Db: Relational<Item>

  fabric PyMod (python) from "./worker.py" timeout 2000 manifest "./requirements.txt" pool_size 2 memory_mb 128 {
    fn score(x: Int) -> Int
      requires x >= 0 && x <= 100
      ensures result >= 0 && result <= 1000
  }

  contract ScoreItem(it_id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      it = Db.get(Item, it_id) else reject("NF")
      ensure x >= 0 && x <= 100 else reject("BAD_X")
      let r: Int = PyMod.score(x)
      it.val = r
      Db.save(it)
    }
  }
}
""",
        encoding="utf-8",
    )

    res, _ = compile_project(proj, run_surfaces=False, use_cache=False)
    assert res.halted is False, res.diagnostics

    lp = write_lockfile(proj)
    lock_obj = json.loads(lp.read_text(encoding="utf-8"))
    assert "PyMod" in lock_obj["fabric_digests"]
    assert lock_obj["fabric_digests"]["PyMod"]["manifest_sha256"].startswith("sha256:")

    # Mutate requirements.txt and verify diff_against_lock catches LXF002 drift
    req.write_text("numpy==2.0.0\n", encoding="utf-8")
    diff = diff_against_lock(proj)
    assert any(d.get("code") == "LXF002" for d in diff.migration_diagnostics)

    # Missing manifest fails closed LXF001
    req.unlink()
    res_missing, _ = compile_project(proj, run_surfaces=False, use_cache=False)
    assert res_missing.halted is True
    assert any(d.get("code") == "LXF001" for d in res_missing.diagnostics)


def test_build_emits_hermetic_dockerfile_and_compose_with_manifests(tmp_path: Path):
    proj = tmp_path / "pkg_proj"
    proj.mkdir()
    (proj / "worker.py").write_text("def ping(x: int) -> int:\n    return x\n", encoding="utf-8")
    (proj / "requirements.txt").write_text("pydantic==2.9.0\n", encoding="utf-8")
    (proj / "main.lx").write_text(
        """
system PkgSys:
  dof: 1
  entity Row:
    id: UUID
    v: Quantity
    invariant nn: v >= 0
  store Db: Relational<Row>

  fabric PyMod (python) from "./worker.py" timeout 2000 manifest "./requirements.txt" pool_size 2 memory_mb 128:
    fn ping(x: Quantity) -> Quantity
      requires x >= 0 && x <= 100
      ensures result >= 0 && result <= 100

  contract Ping(id: UUID, x: Quantity):
    guarantee: Atomic
    require x >= 0 && x <= 100 else "BAD"
    let r: Quantity = PyMod.ping(x)
    row = Row(id: id, v: r)

  view RowView binds Ping:
    onOutcome(ok):
      label: "OK"
""",
        encoding="utf-8",
    )

    dist = tmp_path / "dist"
    bres = build_project(proj, dist)
    assert bres.halted is False, bres.diagnostics
    assert (dist / "fabrics" / "PyMod" / "requirements.txt").is_file()
    dockerfile = (dist / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY --from=build /app/fabrics ./fabrics" in dockerfile
    assert "COPY --from=build /app/ui ./ui" in dockerfile
    assert "requirements.txt" in dockerfile
    compose = (dist / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:16-alpine" in compose and "outbox_worker:" in compose
    manifest = json.loads((dist / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["fabrics"][0]["pool_size"] == 2
    assert manifest["fabrics"][0]["memory_mb"] == 128
    assert manifest["fabrics"][0]["manifest_sha256"].startswith("sha256:")


def test_pooled_python_worker_crash_then_respawn_in_node(tmp_path: Path):
    py_file = tmp_path / "flaky.py"
    flag = tmp_path / "crashed_once.flag"
    py_file.write_text(
        f"""
import os
from pathlib import Path

FLAG = Path({str(flag)!r})

def step(x: int) -> int:
    if x == 999 and not FLAG.exists():
        FLAG.write_text("1", encoding="utf-8")
        os._exit(1)
    return x + 1
""",
        encoding="utf-8",
    )

    src = f"""
system CrashSys {{
  entity Box {{
    id: UUID
    v: Int
    invariant nn: v >= 0
  }}
  store Db: Relational<Box>
  fabric PyPool (python) from "{py_file.as_posix()}" timeout 2000 pool_size 1 memory_mb 128 {{
    fn step(x: Int) -> Int
      requires x >= 0 && x <= 2000
      ensures result >= 0 && result <= 2001
  }}
  contract Step(b_id: UUID, x: Int) {{
    guarantee: Atomic
    onExecute {{
      b = Db.get(Box, b_id) else reject("NF")
      ensure x >= 0 && x <= 2000 else reject("BAD")
      let r: Int = PyPool.step(x)
      b.v = r
      Db.save(b)
    }}
  }}
}}
"""
    lx_file = tmp_path / "crash.lx"
    lx_file.write_text(src, encoding="utf-8")
    dist_dir = tmp_path / "dist"
    bres = build_project(lx_file, dist_dir)
    assert bres.halted is False, bres.diagnostics

    gen = tmp_path / "gen"
    gen.mkdir()
    for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
        (gen / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
    mem_rel = (TSCHECK / "memory_runtime.ts").resolve().as_posix()
    (gen / "infrastructure.ts").write_text(
        f'export * from "{mem_rel[:-3]}";\n'
        f'import * as mem from "{mem_rel[:-3]}";\n'
        "export const db = mem.db;\n"
        "export const eventQueue = mem.eventQueue;\n",
        encoding="utf-8",
    )
    (gen / "driver.ts").write_text(
        """
import { createApp } from "./server";
import { resetMemoryDb, seedTable } from "./infrastructure";

async function main() {
  resetMemoryDb();
  seedTable("boxs", [{ id: "11111111-1111-4111-8111-111111111111", v: 0 }]);
  const app = createApp();
  const srv = app.listen(0);
  const port = (srv.address() as any).port;
  try {
    const r1 = await fetch(`http://127.0.0.1:${port}/step`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ b_id: "11111111-1111-4111-8111-111111111111", x: 10 }),
    });
    if (r1.status !== 200) throw new Error("expected 200 on r1, got " + r1.status + " " + (await r1.text()));

    const rCrash = await fetch(`http://127.0.0.1:${port}/step`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ b_id: "11111111-1111-4111-8111-111111111111", x: 999 }),
    });
    if (rCrash.status < 500) throw new Error("expected 5xx on crash, got " + rCrash.status);

    const r2 = await fetch(`http://127.0.0.1:${port}/step`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ b_id: "11111111-1111-4111-8111-111111111111", x: 20 }),
    });
    if (r2.status !== 200) throw new Error("expected 200 after respawn, got " + r2.status);
    console.log("RESPAWN_OK");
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
    proc = subprocess.run([npx_bin, "tsx", str(gen / "driver.ts")], cwd=str(TSCHECK), env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "RESPAWN_OK" in proc.stdout
