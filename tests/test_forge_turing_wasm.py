"""Tests for Turing-complete Forge (.z -> .ly -> .wasm): inductive loops, break/continue,
recursion, linear-memory arrays, fuel exhaustion, and Loom unbounded boundary postchecks."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path

from skylang.clay.backend.wasm_compiler import compile_forge_to_wasm
from skylang.forge.parser import parse_z_source
from skylang.forge.verify import verify_forge_module
from skylang.loom.compile import compile_path

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def _run_node_wasm(wasm_bytes: bytes, js_body: str) -> dict:
    b64 = base64.b64encode(wasm_bytes).decode("ascii")
    script = (
        f'const buf = Buffer.from("{b64}", "base64");'
        "if (!WebAssembly.validate(buf)) throw new Error('invalid wasm');"
        "const inst = new WebAssembly.Instance(new WebAssembly.Module(buf));"
        "const ex = inst.exports;"
        f"{js_body}"
    )
    node_bin = shutil.which("node") or "node"
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout.strip())


def test_verified_inductive_while_loop_proves_and_runs_in_wasm():
    z_src = """module math.inductive

pub fn isqrt(n: i64) -> i64
  requires n >= 0 && n <= 100000000
  ensures result * result <= n && (result + 1) * (result + 1) > n
{
  let mut k: i64 = 0;
  while (k + 1) * (k + 1) <= n
    invariant k >= 0 && k <= 10000 && k * k <= n
    decreases 10000 - k
  {
    k += 1;
  }
  return k;
}
"""
    mod = parse_z_source(z_src)
    rep = verify_forge_module(mod)
    assert rep.passed, [o.as_dict() for o in rep.obligations if o.status != "unsat"]
    clay_src, wasm = compile_forge_to_wasm(mod)
    assert "while" in clay_src

    out = _run_node_wasm(
        wasm,
        "console.log(JSON.stringify({ s0: Number(ex.isqrt(0n)), s15: Number(ex.isqrt(15n)), s144: Number(ex.isqrt(144n)), s10000: Number(ex.isqrt(100000000n)) }));",
    )
    assert out == {"s0": 0, "s15": 3, "s144": 12, "s10000": 10000}


def test_broken_loop_invariant_or_decreases_halts_with_lzf001():
    bad_inv = """module math.bad_inv

pub fn count_to(n: i64) -> i64
  requires n >= 0 && n <= 100
  ensures result == n
{
  let mut k: i64 = 0;
  while k < n
    invariant k >= 0 && k < n
    decreases n - k
  {
    k += 1;
  }
  return k;
}
"""
    rep = verify_forge_module(parse_z_source(bad_inv))
    assert not rep.passed

    non_dec = """module math.non_dec

pub fn bad_dec(n: i64) -> i64
  requires n >= 1 && n <= 100
  ensures result >= 0
{
  let mut k: i64 = 0;
  while k < n
    invariant k >= 0 && k <= n
    decreases n
  {
    k += 1;
  }
  return k;
}
"""
    rep2 = verify_forge_module(parse_z_source(non_dec))
    assert not rep2.passed


def test_unbounded_recursion_break_continue_linear_memory_and_fuel():
    z_src = """module turing.suite

pub unbounded fn fib(n: i64) -> i64
  fuel 50000
{
  if n <= 1 {
    return n;
  }
  return fib(n - 1) + fib(n - 2);
}

pub unbounded fn scratch_sum_skip_even(n: i64) -> i64
  fuel 10000
{
  let arr: *i64 = mem_alloc(n);
  for i in 0..n {
    if i % 2 == 0 {
      arr[i] = 0;
      continue;
    }
    arr[i] = i * 3;
    if i > 9 {
      break;
    }
  }
  let mut acc: i64 = 0;
  let mut j: i64 = 0;
  while j < n {
    acc += arr[j];
    if j >= 9 {
      break;
    }
    j += 1;
  }
  return acc;
}

pub unbounded fn spin_loop(x: i64) -> i64
  fuel 200
{
  let mut i: i64 = x;
  while i >= 0 {
    i += 1;
  }
  return i;
}

pub unbounded fn spin_rec(x: i64) -> i64
  fuel 100
{
  return spin_rec(x + 1);
}
"""
    mod = parse_z_source(z_src)
    rep = verify_forge_module(mod)
    assert rep.passed
    _, wasm = compile_forge_to_wasm(mod)

    out = _run_node_wasm(
        wasm,
        """
        ex.reset_heap();
        const fib10 = Number(ex.fib(10n));
        const oddSum = Number(ex.scratch_sum_skip_even(12n));
        let loopTrapped = false;
        try { ex.spin_loop(1n); } catch { loopTrapped = true; }
        let recTrapped = false;
        try { ex.spin_rec(1n); } catch { recTrapped = true; }
        console.log(JSON.stringify({ fib10, oddSum, loopTrapped, recTrapped }));
        """,
    )
    # odd indices <= 9: 1, 3, 5, 7, 9 -> sum = 25 * 3 = 75
    assert out == {"fib10": 55, "oddSum": 75, "loopTrapped": True, "recTrapped": True}


def test_loom_unbounded_boundary_enforces_postcondition_and_requires_opt_in(tmp_path: Path):
    # 1. Missing `unbounded` on Loom signature must halt resolution
    z_path = tmp_path / "solver.z"
    z_path.write_text(
        """module demo.solver
pub unbounded fn estimate(n: i64) -> i64
  fuel 500
{
  if n == 999 {
    return -5;
  }
  let mut s: i64 = 0;
  let mut i: i64 = 0;
  while i < n {
    s += 1;
    i += 1;
  }
  return s;
}
""",
        encoding="utf-8",
    )
    lx_missing_kw = tmp_path / "bad.lx"
    lx_missing_kw.write_text(
        """system S {
  entity Rec {
    id: UUID
    val: Quantity
    invariant NonNeg: val >= 0
  }
  store Db: Relational<Rec>
  forge Solver from "./solver.z" {
    fn estimate(n: Quantity) -> Quantity
      requires n >= 0 && n <= 10000
      ensures result >= 0
  }
  contract Run(requestId: UUID, id: UUID, n: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure n >= 0 && n <= 10000 else reject("BAD_N")
      let v = Solver.estimate(n)
      r = Rec(id: id, val: v)
      Db.save(r)
    }
  }
}
""",
        encoding="utf-8",
    )
    r_bad = compile_path(lx_missing_kw, run_surfaces=False, use_cache=False)
    assert r_bad.halted is True

    # 2. With `unbounded fn`, Loom proves DB invariant assuming ensures, and TS enforces ensures at runtime
    lx_ok = tmp_path / "ok.lx"
    lx_ok.write_text(
        lx_missing_kw.read_text(encoding="utf-8").replace(
            "fn estimate(", "unbounded fn estimate("
        ),
        encoding="utf-8",
    )
    res = compile_path(lx_ok, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics

    gen_dir = TSCHECK / "generated" / "turing_forge_test"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    gen_dir.mkdir(parents=True, exist_ok=True)
    npx_bin = shutil.which("npx") or "npx"
    try:
        (gen_dir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (gen_dir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (gen_dir / "tsconfig.json").write_text(
            json.dumps(
                {
                    "extends": "../../tsconfig.json",
                    "compilerOptions": {"noEmit": True},
                    "include": ["typescript.ts", "infrastructure.ts"],
                }
            ),
            encoding="utf-8",
        )
        subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsc", "-p", str(gen_dir / "tsconfig.json")],
            check=True,
            capture_output=True,
            text=True,
        )
        driver = """import { resetMemoryDb, dumpTable } from "../../memory_runtime";
import { runRouterExecute } from "./typescript";
async function main() {
  resetMemoryDb();
  await runRouterExecute({ requestId: "10000000-0000-4000-8000-000000000001", id: "20000000-0000-4000-8000-000000000001", n: 12 });
  let postFailedCode = "";
  try {
    await runRouterExecute({ requestId: "10000000-0000-4000-8000-000000000002", id: "20000000-0000-4000-8000-000000000002", n: 999 });
  } catch (e: any) {
    postFailedCode = e.code || e.message;
  }
  let fuelFailedCode = "";
  try {
    await runRouterExecute({ requestId: "10000000-0000-4000-8000-000000000003", id: "20000000-0000-4000-8000-000000000003", n: 5000 });
  } catch (e: any) {
    fuelFailedCode = e.code || e.message;
  }
  console.log(JSON.stringify({ rows: dumpTable("recs").length, val: dumpTable("recs")[0].val, postFailedCode, fuelFailedCode }));
}
main();
"""
        (gen_dir / "driver.ts").write_text(driver, encoding="utf-8")
        run_proc = subprocess.run(
            [npx_bin, "ts-node", "--transpile-only", str(gen_dir / "driver.ts")],
            cwd=TSCHECK,
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(run_proc.stdout.strip())
        assert out == {
            "rows": 1,
            "val": "12",
            "postFailedCode": "FORGE_POSTCONDITION_FAILED",
            "fuelFailedCode": "FORGE_FUEL_EXHAUSTED",
        }
    finally:
        shutil.rmtree(gen_dir, ignore_errors=True)
