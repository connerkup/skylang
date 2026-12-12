"""Tests for v0.5 PR C: Pluggable polyglot fabrics (Python, Native/C++, Forge)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def _make_python_system(py_path: Path, *, timeout_clause: str = "timeout 3000", caller_guard: bool = True) -> str:
    guard_line = 'ensure qty > 0 else reject("BAD_QTY")' if caller_guard else ""
    return f"""
system PricingApp {{
  entity Order {{
    id: UUID
    qty: Quantity
    total: Currency(USD)
    invariant pos_total: total >= 0
  }}

  store Db: Relational<Order>

  fabric PyPricer (python) from "{py_path.as_posix()}" {timeout_clause} {{
    fn quote_total(qty: Quantity, unit_price: Currency(USD)) -> Currency(USD)
      requires qty > 0 && unit_price >= 0
      ensures result >= 0
  }}

  contract CreateOrder(orderId: UUID, qty: Quantity, unit_price: Currency(USD)) {{
    guarantee: Atomic
    onExecute {{
      {guard_line}
      ensure unit_price >= 0 else reject("BAD_PRICE")
      let computed = PyPricer.quote_total(qty, unit_price)
      o = Order(id: orderId, qty: qty, total: computed)
      Db.save(o)
    }}
  }}
}}
"""


def test_python_fabric_static_validation_lxf001(tmp_path: Path) -> None:
    # 1. Missing file -> LXF001
    missing = tmp_path / "nope.py"
    res_missing = compile_source(_make_python_system(missing), source_dir=tmp_path, run_surfaces=False)
    assert res_missing.halted
    assert any(d["code"] == "LXF001" for d in res_missing.diagnostics)

    # 2. Syntax error -> LXF001
    bad_syntax = tmp_path / "bad_syntax.py"
    bad_syntax.write_text("def quote_total(:\n  pass\n", encoding="utf-8")
    res_syn = compile_source(_make_python_system(bad_syntax), source_dir=tmp_path, run_surfaces=False)
    assert res_syn.halted
    assert any(d["code"] == "LXF001" for d in res_syn.diagnostics)

    # 3. Missing symbol -> LXF001
    no_fn = tmp_path / "no_fn.py"
    no_fn.write_text("def other(x: int) -> int:\n  return x\n", encoding="utf-8")
    res_nofn = compile_source(_make_python_system(no_fn), source_dir=tmp_path, run_surfaces=False)
    assert res_nofn.halted
    assert any(d["code"] == "LXF001" for d in res_nofn.diagnostics)

    # 4. Arity mismatch -> LXF001
    bad_arity = tmp_path / "bad_arity.py"
    bad_arity.write_text("def quote_total(qty: int) -> int:\n  return qty\n", encoding="utf-8")
    res_arity = compile_source(_make_python_system(bad_arity), source_dir=tmp_path, run_surfaces=False)
    assert res_arity.halted
    assert any(d["code"] == "LXF001" for d in res_arity.diagnostics)

    # 5. Incompatible type annotation -> LXF001
    bad_ann = tmp_path / "bad_ann.py"
    bad_ann.write_text("def quote_total(qty: str, unit_price: int) -> int:\n  return unit_price\n", encoding="utf-8")
    res_ann = compile_source(_make_python_system(bad_ann), source_dir=tmp_path, run_surfaces=False)
    assert res_ann.halted
    assert any(d["code"] == "LXF001" for d in res_ann.diagnostics)


def test_python_fabric_z3_rely_guarantee(tmp_path: Path) -> None:
    py_file = tmp_path / "pricer.py"
    py_file.write_text(
        "def quote_total(qty: int, unit_price: int) -> int:\n    return qty * unit_price\n",
        encoding="utf-8",
    )

    # Unguarded caller violates `requires qty > 0` -> LXV001
    res_bad = compile_source(
        _make_python_system(py_file, caller_guard=False),
        source_dir=tmp_path,
        run_surfaces=False,
    )
    assert res_bad.halted
    assert any(d["code"] == "LXV001" for d in res_bad.diagnostics)

    # Guarded caller proves `requires` and uses `ensures result >= 0` to prove Order.pos_total
    res_ok = compile_source(
        _make_python_system(py_file, caller_guard=True),
        source_dir=tmp_path,
        run_surfaces=False,
    )
    assert not res_ok.halted, f"expected clean compile, got {res_ok.diagnostics}"
    assert any(w.get("fabric") == "PyPricer" and w.get("lang") == "python" for w in res_ok.verify.waivers)


def test_forge_fabric_syntax_delegates_to_wasm(tmp_path: Path) -> None:
    z_file = tmp_path / "math.z"
    z_file.write_text(
        "pub fn double_val(x: i64) -> i64 {\n  return x * 2;\n}\n",
        encoding="utf-8",
    )
    src = f"""
    system ForgeViaFabric {{
      entity Box {{ id: UUID val: Int invariant nn: val >= 0 }}
      store Db: Relational<Box>
      fabric MathForge (forge) from "{z_file.as_posix()}" {{
        fn double_val(x: Int) -> Int
          requires x >= 0 && x <= 1000
          ensures result >= 0 && result <= 2000
      }}
      contract MakeBox(id: UUID, x: Int) {{
        guarantee: Atomic
        onExecute {{
          ensure x >= 0 && x <= 1000 else reject("RANGE")
          b = Box(id: id, val: MathForge.double_val(x))
          Db.save(b)
        }}
      }}
    }}
    """
    res = compile_source(src, source_dir=tmp_path, run_surfaces=False)
    assert not res.halted, res.diagnostics
    assert "MathForge" in res.emissions.get("forge_wasm", {})


@pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)
def test_python_fabric_end_to_end_execution_postcondition_and_timeout(tmp_path: Path) -> None:
    py_file = tmp_path / "pricer.py"
    py_file.write_text(
        "import time\n"
        "def quote_total(qty: int, unit_price: int) -> int:\n"
        "    if qty == 999:\n"
        "        return -5\n"  # violates ensures result >= 0
        "    if qty == 888:\n"
        "        time.sleep(2.0)\n"  # triggers timeout 200ms
        "    return qty * unit_price\n",
        encoding="utf-8",
    )
    lx_file = tmp_path / "pricing.lx"
    lx_file.write_text(_make_python_system(py_file, timeout_clause="timeout 250"), encoding="utf-8")

    dist_dir = tmp_path / "dist"
    brep = build_project(lx_file, dist_dir)
    assert not brep.halted, brep.diagnostics
    manifest = json.loads((dist_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["fabrics"][0]["name"] == "PyPricer"
    assert (dist_dir / "fabrics" / "PyPricer" / "pricer.py").is_file()

    # Copy emitted routers into tooling/tscheck/generated/polyglot_py for real tsc + tsx execution
    workdir = TSCHECK / "generated" / "polyglot_py"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / "infrastructure.ts").write_text(
        'export * from "../../memory_runtime";\n'
        'import * as mem from "../../memory_runtime";\n'
        "export const db = mem.db;\n"
        "export const eventQueue = mem.eventQueue;\n",
        encoding="utf-8",
    )
    (workdir / "routers.ts").write_text((dist_dir / "routers.ts").read_text(encoding="utf-8"), encoding="utf-8")
    (workdir / "tsconfig.json").write_text(
        '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
    assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

    driver = workdir / "run_test.ts"
    driver.write_text(
        """import { createOrderRouterExecute, HttpError } from "./routers";
import { db } from "./infrastructure";

async function main() {
  // 1. Happy path
  await createOrderRouterExecute({
    orderId: "11111111-1111-4111-8111-111111111111",
    qty: 4,
    unit_price: 250,
  });
  const rows = await db("orders");
  if (rows.length !== 1 || rows[0].total !== "10.00") {
    throw new Error("Unexpected order row: " + JSON.stringify(rows));
  }

  // 2. Postcondition failure (qty == 999 returns -5)
  let postCode = "";
  try {
    await createOrderRouterExecute({
      orderId: "22222222-2222-4222-8222-222222222222",
      qty: 999,
      unit_price: 10,
    });
  } catch (e: any) {
    postCode = e instanceof HttpError ? e.code : String(e);
  }
  if (postCode !== "FABRIC_POSTCONDITION_FAILED") {
    throw new Error("Expected FABRIC_POSTCONDITION_FAILED, got " + postCode);
  }

  // 3. Timeout failure (qty == 888 sleeps 2s > 250ms)
  let timeoutStatus = 0;
  let timeoutCode = "";
  try {
    await createOrderRouterExecute({
      orderId: "33333333-3333-4333-8333-333333333333",
      qty: 888,
      unit_price: 10,
    });
  } catch (e: any) {
    if (e instanceof HttpError) {
      timeoutStatus = e.status;
      timeoutCode = e.code;
    }
  }
  if (timeoutStatus !== 504 || timeoutCode !== "FABRIC_TIMEOUT") {
    throw new Error("Expected 504 FABRIC_TIMEOUT, got " + timeoutStatus + " " + timeoutCode);
  }
  console.log("POLYGLOT_PY_OK");
}
main().catch((e) => { console.error(e); process.exit(1); });
""",
        encoding="utf-8",
    )
    env = {"SKYLANG_PYTHON_BIN": sys.executable}
    import os

    full_env = dict(os.environ)
    full_env.update(env)
    run_res = subprocess.run(
        [npx_bin, "tsx", "run_test.ts"],
        cwd=workdir,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run_res.returncode == 0, run_res.stdout + run_res.stderr
    assert "POLYGLOT_PY_OK" in run_res.stdout
