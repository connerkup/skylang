"""End-to-end tests for compositional Loom <-> Forge (.z) <-> Clay (.ly -> .wasm) joint."""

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

PACKING_Z_OK = """module grid.packing

pub fn pack_crates(units: i64, units_per_crate: i64, unit_weight_kg: i64, max_crate_kg: i64) -> i64
  requires units >= 1 && units_per_crate >= 1 && unit_weight_kg >= 1 && max_crate_kg >= unit_weight_kg
  ensures result >= 1 && result <= units
{
  let weight_cap: i64 = max_crate_kg / unit_weight_kg;
  let mut eff_cap: i64 = units_per_crate;
  if weight_cap < eff_cap {
    eff_cap = weight_cap;
  }
  if eff_cap < 1 {
    eff_cap = 1;
  }
  return ((units - 1) / eff_cap) + 1;
}

pub fn tier_quote_minor(
  qty: i64,
  unit_price_minor: i64,
  tier_threshold: i64,
  discount_bps: i64,
  crate_count: i64,
  freight_per_crate_minor: i64
) -> i64
  requires qty >= 1 && qty <= 100000 && unit_price_minor >= 0 && unit_price_minor <= 10000000 && tier_threshold >= 1 && discount_bps >= 0 && discount_bps <= 2500 && crate_count >= 1 && crate_count <= 100000 && freight_per_crate_minor >= 0 && freight_per_crate_minor <= 10000000
  ensures result >= crate_count * freight_per_crate_minor && result <= qty * unit_price_minor + crate_count * freight_per_crate_minor
{
  let gross: i64 = qty * unit_price_minor;
  let mut net: i64 = gross;
  if qty >= tier_threshold {
    let disc: i64 = (gross * discount_bps) / 10000;
    net = gross - disc;
  }
  return net + (crate_count * freight_per_crate_minor);
}
"""

PACKING_Z_BUGGY = """module grid.packing_buggy

pub fn pack_crates(units: i64, units_per_crate: i64, unit_weight_kg: i64, max_crate_kg: i64) -> i64
  requires units >= 1 && units_per_crate >= 1 && unit_weight_kg >= 1 && max_crate_kg >= unit_weight_kg
  ensures result >= 1 && result <= units
{
  let weight_cap: i64 = max_crate_kg / unit_weight_kg;
  let mut eff_cap: i64 = units_per_crate;
  if weight_cap < eff_cap {
    eff_cap = weight_cap;
  }
  if eff_cap < 1 {
    eff_cap = 1;
  }
  // BUG: integer division rounds 1/4 down to 0 crates
  return units / eff_cap;
}
"""


def test_forge_kernels_verify_in_z3_and_execute_in_node_wasm():
    mod = parse_z_source(PACKING_Z_OK)
    report = verify_forge_module(mod)
    assert report.passed, [o.as_dict() for o in report.obligations if o.status != "unsat"]

    clay_src, wasm = compile_forge_to_wasm(mod)
    assert "fn pack_crates(" in clay_src
    assert "fn tier_quote_minor(" in clay_src
    b64 = base64.b64encode(wasm).decode("ascii")
    js = (
        f'const buf = Buffer.from("{b64}", "base64");'
        "if (!WebAssembly.validate(buf)) throw new Error('invalid wasm');"
        "const ex = new WebAssembly.Instance(new WebAssembly.Module(buf)).exports;"
        "const crates = Number(ex.pack_crates(25n, 8n, 45n, 200n));"
        "const total = Number(ex.tier_quote_minor(25n, 12000n, 20n, 1000n, BigInt(crates), 8500n));"
        "console.log(JSON.stringify({ crates, total }));"
    )
    proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout.strip())
    # 200 / 45 = 4 per crate -> ceil(25/4) = 7 crates
    assert out["crates"] == 7
    # gross = 25 * 12000 = 300000; 10% discount = 270000; + 7 * 8500 (59500) = 329500
    assert out["total"] == 329500


def test_forge_buggy_kernel_halts_compile_with_counterexample(tmp_path: Path):
    z_path = tmp_path / "packing.z"
    z_path.write_text(PACKING_Z_BUGGY, encoding="utf-8")
    lx_path = tmp_path / "main.lx"
    lx_path.write_text(
        """system Grid {
  entity Lot {
    id: UUID
    qty: Quantity
    invariant NonNeg: qty >= 0
  }
  store Db: Relational<Lot>
  forge Packing from "./packing.z" {
    fn pack_crates(units: Quantity, unitsPerCrate: Int, unitWeightKg: Int, maxCrateKg: Int) -> Quantity
      requires units >= 1 && unitsPerCrate >= 1 && unitWeightKg >= 1 && maxCrateKg >= unitWeightKg
      ensures result >= 1 && result <= units
  }
  contract PlanLot(requestId: UUID, lotId: UUID, units: Quantity) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(Lot, lotId) else reject("NOT_FOUND")
      ensure units >= 1 else reject("BAD_QTY")
      let crates = Packing.pack_crates(units, 8, 45, 200)
      lot.qty = crates
      Db.save(lot)
    }
  }
}
""",
        encoding="utf-8",
    )
    res = compile_path(lx_path)
    assert res.halted is True
    assert any(d["code"] == "LZF001" for d in res.diagnostics)
    assert any(o.status == "sat" and o.entity == "Packing" for o in res.verify.obligations)
    assert "forge_wasm" not in res.emissions


def test_loom_missing_precondition_halts_on_forge_requires(tmp_path: Path):
    z_path = tmp_path / "packing.z"
    z_path.write_text(PACKING_Z_OK, encoding="utf-8")
    lx_path = tmp_path / "main.lx"
    lx_path.write_text(
        """system Grid {
  entity Lot {
    id: UUID
    crates: Int
    invariant PosCrates: crates >= 1
  }
  store Db: Relational<Lot>
  forge Packing from "./packing.z" {
    fn pack_crates(units: Int, unitsPerCrate: Int, unitWeightKg: Int, maxCrateKg: Int) -> Int
      requires units >= 1 && unitsPerCrate >= 1 && unitWeightKg >= 1 && maxCrateKg >= unitWeightKg
      ensures result >= 1 && result <= units
  }
  contract PlanLot(requestId: UUID, lotId: UUID, units: Int) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(Lot, lotId) else reject("NOT_FOUND")
      // BUG: forgot ensure units >= 1
      let crates = Packing.pack_crates(units, 8, 45, 200)
      lot.crates = crates
      Db.save(lot)
    }
  }
}
""",
        encoding="utf-8",
    )
    res = compile_path(lx_path)
    assert res.halted is True
    assert any(
        o.status == "sat" and "forge_requires" in o.invariant for o in res.verify.obligations
    )


def test_loom_forge_joint_compiles_typechecks_and_runs_in_node(tmp_path: Path):
    z_path = tmp_path / "packing.z"
    z_path.write_text(PACKING_Z_OK, encoding="utf-8")
    lx_path = tmp_path / "main.lx"
    lx_path.write_text(
        """system Grid {
  entity Lot {
    id: UUID
    crates: Int
    quotedMinor: Int
    invariant PosCrates: crates >= 1
    invariant NonNegQuote: quotedMinor >= 0
  }
  store Db: Relational<Lot>
  forge Packing from "./packing.z" {
    fn pack_crates(units: Int, unitsPerCrate: Int, unitWeightKg: Int, maxCrateKg: Int) -> Int
      requires units >= 1 && unitsPerCrate >= 1 && unitWeightKg >= 1 && maxCrateKg >= unitWeightKg
      ensures result >= 1 && result <= units
    fn tier_quote_minor(qty: Int, unitPriceMinor: Int, tierThreshold: Int, discountBps: Int, crateCount: Int, freightPerCrateMinor: Int) -> Int
      requires qty >= 1 && qty <= 100000 && unitPriceMinor >= 0 && unitPriceMinor <= 10000000 && tierThreshold >= 1 && discountBps >= 0 && discountBps <= 2500 && crateCount >= 1 && crateCount <= 100000 && freightPerCrateMinor >= 0 && freightPerCrateMinor <= 10000000
      ensures result >= crateCount * freightPerCrateMinor && result <= qty * unitPriceMinor + crateCount * freightPerCrateMinor
  }
  contract PlanLot(requestId: UUID, lotId: UUID, units: Int) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(Lot, lotId) else reject("NOT_FOUND")
      ensure units >= 1 && units <= 100000 else reject("BAD_QTY")
      let crates = Packing.pack_crates(units, 8, 45, 200)
      let quote = Packing.tier_quote_minor(units, 12000, 20, 1000, crates, 8500)
      lot.crates = crates
      lot.quotedMinor = quote
      Db.save(lot)
    }
  }
}
""",
        encoding="utf-8",
    )
    res = compile_path(lx_path)
    assert not res.halted, (res.diagnostics, [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"])
    assert "Packing" in res.emissions["forge_wasm"]
    assert "Packing" in res.emissions["forge_clay"]

    gen_dir = TSCHECK / "generated" / "forge_joint_test"
    gen_dir.mkdir(parents=True, exist_ok=True)
    (gen_dir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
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
        'import { resetMemoryDb, seedTable, dumpTable } from "../../memory_runtime";\n'
        'import { planLotRouterExecute } from "./typescript";\n'
        "async function main() {\n"
        "  resetMemoryDb();\n"
        '  const lotId = "11111111-1111-4111-8111-111111111111";\n'
        '  seedTable("lots", [{ id: lotId, crates: 1, quoted_minor: 0 }]);\n'
        '  const out = await planLotRouterExecute({ requestId: "22222222-2222-4222-8222-222222222222", lotId, units: 25 });\n'
        '  console.log(JSON.stringify({ out, rows: dumpTable("lots") }));\n'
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
    payload = json.loads(run_proc.stdout.strip())
    assert payload["rows"][0]["crates"] == 7
    assert payload["rows"][0]["quoted_minor"] == 329500
