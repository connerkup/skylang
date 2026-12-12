"""Tests for PR 2: composite numeric/Bool record & List<T, N> Loom <-> Wasm ABI."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from skylang.forge.parser import parse_z_source
from skylang.forge.verify import verify_forge_module
from skylang.loom.compile import compile_path

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


FORALL_Z = """module grid.forall_check

struct BatchLine {
  qty: i64
  unit_weight: i64
}

pub fn sum_verified_forall(lines_ptr: *BatchLine, lines_len: i64) -> i64
  requires lines_len >= 0 && lines_len <= 16
  requires forall(k, 0, lines_len, lines_ptr[k].qty >= 0 && lines_ptr[k].qty <= 1000)
  ensures result >= 0 && result <= lines_len * 1000
{
  let mut acc: i64 = 0;
  for i in 0..lines_len
    invariant acc >= 0 && acc <= i * 1000
  {
    acc = acc + lines_ptr[i].qty;
  }
  return acc;
}
"""

COMPOSITE_Z = """module grid.batch_calc

struct BatchLine {
  qty: i64
  unit_weight: i64
}

struct BatchSummary {
  total_qty: i64
  total_weight: i64
  overweight: bool
}

pub fn sum_batch_qty(lines_ptr: *BatchLine, lines_len: i64) -> i64
  requires lines_len >= 0 && lines_len <= 16
  ensures result >= 0 && result <= lines_len * 1000
{
  let mut acc: i64 = 0;
  for i in 0..lines_len
    invariant acc >= 0 && acc <= i * 1000
  {
    let mut q: i64 = lines_ptr[i].qty;
    if q < 0 {
      q = 0;
    }
    if q > 1000 {
      q = 1000;
    }
    acc = acc + q;
  }
  return acc;
}

pub fn summarize_batch(lines_ptr: *BatchLine, lines_len: i64, weight_limit: i64) -> *BatchSummary
  requires lines_len >= 0 && lines_len <= 16 && weight_limit >= 1
  ensures result.total_qty >= 0 && result.total_weight >= 0
{
  let mut q: i64 = 0;
  let mut w: i64 = 0;
  for i in 0..lines_len
    invariant q >= 0 && q <= i * 1000 && w >= 0 && w <= i * 1000000
  {
    let mut lq: i64 = lines_ptr[i].qty;
    let mut lw: i64 = lines_ptr[i].unit_weight;
    if lq < 0 {
      lq = 0;
    }
    if lq > 1000 {
      lq = 1000;
    }
    if lw < 0 {
      lw = 0;
    }
    if lw > 1000 {
      lw = 1000;
    }
    q = q + lq;
    w = w + (lq * lw);
  }
  let out: *BatchSummary = mem_alloc(3);
  out.total_qty = q;
  out.total_weight = w;
  out.overweight = w > weight_limit;
  return out;
}

pub unbounded fn scratch_weighted_sum(lines_ptr: *BatchLine, lines_len: i64) -> i64
  requires lines_len >= 0 && lines_len <= 16
  ensures result >= 0
{
  let scratch: i64 = mem_alloc(16);
  let mut i: i64 = 0;
  let mut total: i64 = 0;
  while i < lines_len {
    let w: i64 = lines_ptr[i].qty * lines_ptr[i].unit_weight;
    scratch[i] = w;
    total = total + scratch[i];
    i = i + 1;
  }
  if total < 0 {
    return 0;
  }
  return total;
}
"""


COMPOSITE_LOOM = """system BatchDispatch {
  record BatchLine {
    qty: Int
    unit_weight: Int
  }

  record BatchSummary {
    total_qty: Int
    total_weight: Int
    overweight: Bool
  }

  forge BatchCalc from "./batch_calc.z" {
    fn sum_batch_qty(lines: List<BatchLine, 16>) -> Int
      requires lines.length >= 0 && lines.length <= 16
      ensures result >= 0 && result <= lines.length * 1000

    fn summarize_batch(lines: List<BatchLine, 16>, weight_limit: Int) -> BatchSummary
      requires lines.length >= 0 && lines.length <= 16 && weight_limit >= 1
      ensures result.total_qty >= 0 && result.total_weight >= 0

    unbounded fn scratch_weighted_sum(lines: List<BatchLine, 16>) -> Int
      requires lines.length >= 0 && lines.length <= 16
      ensures result >= 0
  }

  entity Manifest {
    id: UUID
    total_qty: Int
    total_weight: Int
    overweight: Bool
    scratch_weight: Int

    invariant NonNegQty: total_qty >= 0
    invariant NonNegWeight: total_weight >= 0
    invariant NonNegScratch: scratch_weight >= 0
  }

  store Db: Relational<Manifest>

  contract RecordManifest(requestId: UUID, lines: List<BatchLine, 16>, weight_limit: Int) {
    guarantee: Atomic

    onExecute {
      ensure weight_limit >= 1 else reject("BAD_LIMIT")
      ensure lines.length >= 0 && lines.length <= 16 else reject("BAD_LEN")

      let sum_q = BatchCalc.sum_batch_qty(lines)
      ensure sum_q >= 0 else reject("BAD_QTY")

      let summary = BatchCalc.summarize_batch(lines, weight_limit)
      let scratch_w = BatchCalc.scratch_weighted_sum(lines)

      m = Manifest(
        id: UUID.generate(),
        total_qty: summary.total_qty,
        total_weight: summary.total_weight,
        overweight: summary.overweight,
        scratch_weight: scratch_w
      )
      Db.save(m)
    }
  }
}
"""


def test_composite_wasm_abi_verifies_and_executes(tmp_path: Path):
    z_forall_report = verify_forge_module(parse_z_source(FORALL_Z))
    assert z_forall_report.passed, [
        o.as_dict() for o in z_forall_report.obligations if o.status != "unsat"
    ]

    (tmp_path / "batch_calc.z").write_text(COMPOSITE_Z, encoding="utf-8")
    loom_path = tmp_path / "batch_dispatch.lx"
    loom_path.write_text(COMPOSITE_LOOM, encoding="utf-8")

    result = compile_path(loom_path)
    assert not result.halted, (
        result.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.formula, o.counterexample) for o in result.verify.obligations if o.status != "unsat"],
    )
    assert result.verify.passed, [
        (o.contract, o.entity, o.invariant, o.status, o.formula, o.counterexample) for o in result.verify.obligations if o.status != "unsat"
    ]

    ts_code = result.emissions["typescript"]
    assert "reset_heap()" in ts_code
    assert "BigInt64Array" in ts_code
    assert "_forgeBool" in ts_code

    gen_dir = TSCHECK / "generated" / "composite_abi_test"
    gen_dir.mkdir(parents=True, exist_ok=True)
    (gen_dir / "typescript.ts").write_text(ts_code, encoding="utf-8")
    (gen_dir / "infrastructure.ts").write_text(
        'export * from "../../memory_runtime";\nimport * as mem from "../../memory_runtime";\nexport const db = mem.db;\nexport const eventQueue = mem.eventQueue;\n',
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
    npx_bin = shutil.which("npx") or "npx"
    subprocess.run(
        [npx_bin, "--prefix", str(TSCHECK), "tsc", "-p", str(gen_dir / "tsconfig.json")],
        check=True,
        capture_output=True,
        text=True,
    )

    driver = (
        'import { resetMemoryDb, dumpTable } from "../../memory_runtime";\n'
        'import { recordManifestRouterExecute } from "./typescript";\n'
        "async function main() {\n"
        "  resetMemoryDb();\n"
        "  const res1 = await recordManifestRouterExecute({\n"
        '    requestId: "11111111-1111-4111-8111-111111111111",\n'
        "    lines: [{ qty: 3, unit_weight: 10 }, { qty: 5, unit_weight: 20 }],\n"
        "    weight_limit: 100,\n"
        "  });\n"
        "  const res2 = await recordManifestRouterExecute({\n"
        '    requestId: "22222222-2222-4222-8222-222222222222",\n'
        "    lines: [{ qty: 2, unit_weight: 5 }, { qty: 4, unit_weight: 10 }],\n"
        "    weight_limit: 100,\n"
        "  });\n"
        '  console.log(JSON.stringify({ res1, res2, rows: dumpTable("manifests") }));\n'
        "}\n"
        "main();\n"
    )
    (gen_dir / "driver.ts").write_text(driver, encoding="utf-8")
    run_proc = subprocess.run(
        [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "driver.ts")],
        check=True,
        capture_output=True,
        text=True,
    )
    out = json.loads(run_proc.stdout.strip().splitlines()[-1])
    assert out["res1"]["status"] == 200
    assert out["res2"]["status"] == 200
    rows = out["rows"]
    assert len(rows) == 2
    assert rows[0]["total_qty"] == 8
    assert rows[0]["total_weight"] == 130
    assert rows[0]["overweight"] is True
    assert rows[0]["scratch_weight"] == 130
    assert rows[1]["total_qty"] == 6
    assert rows[1]["total_weight"] == 50
    assert rows[1]["overweight"] is False
    assert rows[1]["scratch_weight"] == 50


def test_composite_wasm_rejects_string_field_in_record(tmp_path: Path):
    z_src = """module bad.mod
struct BadRec {
  label: i64
}
pub fn inspect(r_ptr: i64) -> i64
  requires true
  ensures result >= 0
{
  return 1;
}
"""
    loom_src = """system BadSys {
  record BadRec {
    label: String
  }

  forge BadMod from "./bad.z" {
    fn inspect(r: BadRec) -> Int
  }

  entity Item {
    id: UUID
    v: Int
    invariant PosV: v >= 0
  }

  store Db: Relational<Item>

  contract Ping(requestId: UUID, r: BadRec) {
    onExecute {
      let x = BadMod.inspect(r)
      i = Item(id: UUID.generate(), v: x)
      Db.save(i)
    }
  }
}
"""
    (tmp_path / "bad.z").write_text(z_src, encoding="utf-8")
    loom_path = tmp_path / "bad.lx"
    loom_path.write_text(loom_src, encoding="utf-8")

    res = compile_path(loom_path)
    assert res.halted is True
    assert any(d.get("code") == "LXR004" for d in res.diagnostics), res.diagnostics
