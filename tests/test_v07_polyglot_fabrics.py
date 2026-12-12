"""Tests for v0.7 PR 1: Pooled Python worker, recursive boundary guards, and real C++/Rust/Go/Java fabrics."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def test_polyglot_static_validation_lxf001_all_languages(tmp_path: Path) -> None:
    cpp_bad = tmp_path / "bad.cpp"
    cpp_bad.write_text("#include <cstdint>\nint64_t calc(int64_t a) { return a; }\n", encoding="utf-8")

    rust_bad = tmp_path / "bad.rs"
    rust_bad.write_text("pub fn calc(a: i64) -> i64 { a }\n", encoding="utf-8")

    go_bad = tmp_path / "bad.go"
    go_bad.write_text("package bad\nfunc calc(a int64) int64 { return a }\n", encoding="utf-8")

    java_bad = tmp_path / "BadCalc.java"
    java_bad.write_text("public class BadCalc {\n  public static long calc(long a) { return a; }\n}\n", encoding="utf-8")

    for lang, fp in (("cpp", cpp_bad), ("rust", rust_bad), ("go", go_bad), ("java", java_bad)):
        # Arity mismatch: Loom declares 2 args, target has 1 -> LXF001
        src = f"""
system Check_{lang} {{
  entity E {{ id: UUID val: Int }}
  store Db: Relational<E>
  fabric F ({lang}) from "{fp.as_posix()}" {{
    fn calc(a: Int, b: Int) -> Int
      requires a >= 0 && b >= 0
      ensures result >= 0
  }}
  contract Run(id: UUID, a: Int, b: Int) {{
    guarantee: Atomic
    onExecute {{
      ensure a >= 0 && b >= 0 else reject("BAD")
      e = E(id: id, val: F.calc(a, b))
      Db.save(e)
    }}
  }}
}}
"""
        res = compile_source(src, source_dir=tmp_path, run_surfaces=False)
        assert res.halted, f"Expected {lang} arity mismatch to halt"
        assert any(d["code"] == "LXF001" for d in res.diagnostics), (lang, res.diagnostics)

        # Incompatible type annotation -> LXF001
        src_type = f"""
system CheckType_{lang} {{
  entity E {{ id: UUID val: Int }}
  store Db: Relational<E>
  fabric F ({lang}) from "{fp.as_posix()}" {{
    fn calc(a: Bool) -> Int
      requires a == true || a == false
      ensures result >= 0
  }}
  contract Run(id: UUID, a: Bool) {{
    guarantee: Atomic
    onExecute {{
      e = E(id: id, val: F.calc(a))
      Db.save(e)
    }}
  }}
}}
"""
        res_t = compile_source(src_type, source_dir=tmp_path, run_surfaces=False)
        assert res_t.halted, f"Expected {lang} type mismatch to halt"
        assert any(d["code"] == "LXF001" for d in res_t.diagnostics), (lang, res_t.diagnostics)


@pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)
def test_pooled_python_worker_pid_reuse_records_lists_and_timeout_respawn(tmp_path: Path) -> None:
    py_file = tmp_path / "pooled_mod.py"
    py_file.write_text(
        """import os, time

def get_worker_pid(x: int) -> int:
    if x == 777:
        time.sleep(1.5)
    return os.getpid()

def summarize_items(items: list, tag: str) -> dict:
    if tag == "BAD_TYPE":
        return {"total": "not_an_int", "count": 1}  # fails recursive record field guard -> 502
    return {"total": sum(items), "count": len(items)}
""",
        encoding="utf-8",
    )

    lx_file = tmp_path / "pooled.lx"
    lx_file.write_text(
        f"""
system PooledPyApp {{
  record Summary {{
    total: Quantity
    count: Int
  }}
  entity Job {{
    id: UUID
    pid: Int
    total: Quantity
    invariant nonneg: total >= 0
  }}
  store Db: Relational<Job>

  fabric PyPool (python) from "{py_file.as_posix()}" timeout 250 {{
    fn get_worker_pid(x: Int) -> Int
      requires x >= 0
      ensures result >= 0
    fn summarize_items(items: List<Int, 4>, tag: String) -> Summary
      requires items.length >= 0 && items.length <= 4
      ensures result.total >= 0
  }}

  contract RunJob(id: UUID, x: Int, items: List<Int, 4>, tag: String) {{
    guarantee: Atomic
    onExecute {{
      ensure x >= 0 else reject("NEG_X")
      ensure items.length >= 0 && items.length <= 4 else reject("BAD_ITEMS")
      let pid = PyPool.get_worker_pid(x)
      let sm = PyPool.summarize_items(items, tag)
      j = Job(id: id, pid: pid, total: sm.total)
      Db.save(j)
    }}
  }}
}}
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(lx_file, dist_dir)
    assert not brep.halted, brep.diagnostics
    manifest = json.loads((dist_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["fabrics"][0]["persistent"] is True

    workdir = TSCHECK / "generated" / "v07_pooled_py"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

        driver = workdir / "run_pooled.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";
import { shutdownFabricPools } from "./routers";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });
  const u1 = "11111111-1111-4111-8111-111111111111";
  const u2 = "22222222-2222-4222-8222-222222222222";
  const u3 = "33333333-3333-4333-8333-333333333333";
  const u4 = "44444444-4444-4444-8444-444444444444";
  try {
    await client.runJob({ id: u1, x: 1, items: [10, 20], tag: "OK" });
    await client.runJob({ id: u2, x: 2, items: [5], tag: "OK" });
    const r1 = await db("jobs").where({ id: u1 }).first();
    const r2 = await db("jobs").where({ id: u2 }).first();
    if (Number(r1.pid) !== Number(r2.pid)) {
      throw new Error(`Expected persistent Python PID reuse, got ${r1.pid} vs ${r2.pid}`);
    }
    if (Number(r1.total) !== 30) {
      throw new Error(`Expected Summary.total === 30, got ${r1.total}`);
    }

    // Bad field type inside returned record must trigger 502 FABRIC_RETURN_TYPE_MISMATCH
    let badFieldCaught = false;
    try {
      await client.runJob({ id: u3, x: 3, items: [1], tag: "BAD_TYPE" });
    } catch (e: any) {
      badFieldCaught = String(e.message).includes("502");
    }
    if (!badFieldCaught) throw new Error("Expected 502 on recursive record field type mismatch");

    // Timeout triggers 504 FABRIC_TIMEOUT and kills the worker; next call spawns a fresh PID
    let timeoutCaught = false;
    try {
      await client.runJob({ id: u3, x: 777, items: [1], tag: "OK" });
    } catch (e: any) {
      timeoutCaught = String(e.message).includes("504");
    }
    if (!timeoutCaught) throw new Error("Expected 504 FABRIC_TIMEOUT");

    await client.runJob({ id: u4, x: 4, items: [7], tag: "OK" });
    const r4 = await db("jobs").where({ id: u4 }).first();
    if (Number(r4.pid) === Number(r1.pid)) {
      throw new Error(`Expected fresh Python PID after timeout kill, still got ${r4.pid}`);
    }
    console.log(JSON.stringify({ ok: true, pid1: Number(r1.pid), pid4: Number(r4.pid) }));
  } finally {
    shutdownFabricPools();
    srv.close();
  }
}

main().catch((e) => {
  shutdownFabricPools();
  console.error(e);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        tsx_bin = TSCHECK / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
        cmd = [str(tsx_bin), str(driver)] if tsx_bin.exists() else [npx_bin, "tsx", str(driver)]
        run_res = subprocess.run(
            cmd,
            cwd=workdir,
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "pooled_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["ok"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.mark.skipif(
    shutil.which("npx") is None
    or not (TSCHECK / "node_modules").is_dir()
    or shutil.which("g++") is None
    or shutil.which("rustc") is None
    or shutil.which("go") is None,
    reason="C++/Rust/Go compilers or tooling/tscheck not installed",
)
def test_compiled_cpp_rust_go_fabrics_end_to_end(tmp_path: Path) -> None:
    cpp_src = tmp_path / "math_cpp.hpp"
    cpp_src.write_text(
        "#include <cstdint>\ninline int64_t cpp_mul_add(int64_t a, int64_t b) { return a * b + 1; }\n",
        encoding="utf-8",
    )
    rs_src = tmp_path / "math_rs.rs"
    rs_src.write_text(
        "pub fn rs_square_plus(x: i64) -> i64 { x * x + 2 }\n",
        encoding="utf-8",
    )
    go_src = tmp_path / "math_go.go"
    go_src.write_text(
        "package mathgo\nfunc GoClampBonus(val int64) int64 { if val < 0 { return 0 }; return val + 3 }\n",
        encoding="utf-8",
    )

    lx_file = tmp_path / "tri_native.lx"
    lx_file.write_text(
        f"""
system TriNative {{
  entity Result {{
    id: UUID
    score: Quantity
    invariant nn: score >= 0
  }}
  store Db: Relational<Result>

  fabric CppMath (cpp) from "{cpp_src.as_posix()}" timeout 3000 {{
    fn cpp_mul_add(a: Quantity, b: Quantity) -> Quantity
      requires a >= 0 && a <= 100 && b >= 0 && b <= 100
      ensures result >= 0 && result <= 100000
  }}
  fabric RustMath (rust) from "{rs_src.as_posix()}" timeout 3000 {{
    fn rs_square_plus(x: Quantity) -> Quantity
      requires x >= 0 && x <= 100
      ensures result >= 0 && result <= 100000
  }}
  fabric GoMath (go) from "{go_src.as_posix()}" timeout 3000 {{
    fn GoClampBonus(val: Quantity) -> Quantity
      requires val >= 0 && val <= 200000
      ensures result >= 0 && result <= 300000
  }}

  contract Compute(id: UUID, a: Quantity, b: Quantity) {{
    guarantee: Atomic
    onExecute {{
      ensure a >= 0 && a <= 100 && b >= 0 && b <= 100 else reject("RANGE")
      let s1 = CppMath.cpp_mul_add(a, b)
      let s2 = RustMath.rs_square_plus(a)
      let s3 = GoMath.GoClampBonus(s1 + s2)
      r = Result(id: id, score: s3)
      Db.save(r)
    }}
  }}
}}
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(lx_file, dist_dir)
    assert not brep.halted, brep.diagnostics

    workdir = TSCHECK / "generated" / "v07_tri_native"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

        driver = workdir / "run_tri.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";
import { shutdownFabricPools } from "./routers";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });
  const id = "55555555-5555-4555-8555-555555555555";
  try {
    // a=3, b=4 -> cpp=13, rs=11, go=(13+11)+3 = 27
    await client.compute({ id, a: 3, b: 4 });
    const row = await db("results").where({ id }).first();
    if (Number(row.score) !== 27) {
      throw new Error(`Expected 27, got ${row.score}`);
    }
    console.log(JSON.stringify({ ok: true, score: Number(row.score) }));
  } finally {
    shutdownFabricPools();
    srv.close();
  }
}

main().catch((e) => {
  shutdownFabricPools();
  console.error(e);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        tsx_bin = TSCHECK / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
        cmd = [str(tsx_bin), str(driver)] if tsx_bin.exists() else [npx_bin, "tsx", str(driver)]
        run_res = subprocess.run(
            cmd,
            cwd=workdir,
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "tri_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["score"] == 27
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.mark.skipif(
    shutil.which("npx") is None
    or not (TSCHECK / "node_modules").is_dir()
    or shutil.which("javac") is None
    or shutil.which("java") is None,
    reason="javac/java or tooling/tscheck not installed",
)
def test_java_fabric_end_to_end(tmp_path: Path) -> None:
    java_src = tmp_path / "JvmTax.java"
    java_src.write_text(
        "public class JvmTax {\n  public static long calcFee(long amount, long bps) { return (amount * bps) / 10000L; }\n}\n",
        encoding="utf-8",
    )
    lx_file = tmp_path / "jvm_app.lx"
    lx_file.write_text(
        f"""
system JvmApp {{
  entity Fee {{
    id: UUID
    val: Quantity
    invariant nn: val >= 0
  }}
  store Db: Relational<Fee>

  fabric TaxJvm (java) from "{java_src.as_posix()}" timeout 5000 {{
    fn calcFee(amount: Quantity, bps: Quantity) -> Quantity
      requires amount >= 0 && bps >= 0 && bps <= 10000
      ensures result >= 0
  }}

  contract Assess(id: UUID, amount: Quantity, bps: Quantity) {{
    guarantee: Atomic
    onExecute {{
      ensure amount >= 0 && bps >= 0 && bps <= 10000 else reject("BAD")
      f = Fee(id: id, val: TaxJvm.calcFee(amount, bps))
      Db.save(f)
    }}
  }}
}}
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(lx_file, dist_dir)
    assert not brep.halted, brep.diagnostics

    workdir = TSCHECK / "generated" / "v07_jvm"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

        driver = workdir / "run_jvm.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";
import { shutdownFabricPools } from "./routers";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });
  const id = "66666666-6666-4666-8666-666666666666";
  try {
    await client.assess({ id, amount: 2000, bps: 250 });
    const row = await db("fees").where({ id }).first();
    if (Number(row.val) !== 50) throw new Error(`Expected 50, got ${row.val}`);
    console.log(JSON.stringify({ ok: true, val: Number(row.val) }));
  } finally {
    shutdownFabricPools();
    srv.close();
  }
}

main().catch((e) => {
  shutdownFabricPools();
  console.error(e);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        tsx_bin = TSCHECK / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
        cmd = [str(tsx_bin), str(driver)] if tsx_bin.exists() else [npx_bin, "tsx", str(driver)]
        run_res = subprocess.run(
            cmd,
            cwd=workdir,
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "jvm_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["val"] == 50
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
