"""Type-check emitted TypeScript with the real compiler, express, and knex.

Substring assertions cannot catch duplicate module-scope declarations or
invalid query-builder calls. These tests compile the emissions for real.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source


ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples" / "ecommerce" / "ECommerceStore.lx"
TSCHECK = ROOT / "tooling" / "tscheck"

pytestmark = pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)

TWO_CONTRACT_SOURCE = """
system Inventory {
  entity Item {
    id: UUID
    stock: Int
    invariant NonNegativeStock: stock >= 0
    invariant StockCeiling: stock <= 1000000
  }
  store Db: Relational<Item>
  contract Reserve(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      ensure qty > 0 else reject("INVALID_QUANTITY")
      ensure item.stock >= qty else reject("FULL")
      item.stock -= qty
      Db.save(item)
    }
  }
  contract Restock(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      ensure qty > 0 else reject("INVALID_QUANTITY")
      ensure qty <= 1000000 else reject("QUANTITY_TOO_LARGE")
      ensure item.stock + qty <= 1000000 else reject("STOCK_CEILING")
      item.stock += qty
      Db.save(item)
    }
  }
}
"""


def _typecheck(case: str, emissions: dict[str, str]) -> None:
    workdir = TSCHECK / "generated" / case
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    # Emitted modules import the craftsman-owned boundary by relative path.
    (workdir / "infrastructure.ts").write_text(
        'export { db, eventQueue } from "../../infrastructure";\n',
        encoding="utf-8",
    )
    files = ["infrastructure.ts"]
    for name, body in emissions.items():
        if name in {"typescript", "dispatcher"}:
            filename = f"{name}.ts"
            (workdir / filename).write_text(body, encoding="utf-8")
            files.append(filename)

    (workdir / "tsconfig.json").write_text(
        '{\n  "compilerOptions": {\n    "target": "ES2022",\n    "module": "commonjs",\n    "moduleResolution": "node",\n    "strict": false,\n    "noEmit": true,\n    "esModuleInterop": true,\n    "skipLibCheck": true,\n    "types": ["node"]\n  },\n  "include": ["*.ts"]\n}\n',
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    result = subprocess.run(
        [
            npx_bin, "tsc", "-p", ".",
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_reference_emissions_typecheck():
    result = compile_source(
        REF.read_text(encoding="utf-8"), source_dir=REF.parent, run_surfaces=False
    )
    assert not result.halted, result.diagnostics
    _typecheck("reference", result.emissions)


def test_multi_contract_emission_typechecks():
    result = compile_source(TWO_CONTRACT_SOURCE, run_surfaces=False)
    assert not result.halted, result.diagnostics
    _typecheck("multi_contract", result.emissions)


def test_seam_and_stitch_emission_typechecks():
    source = """
    system InventorySeam {
      entity Item {
        id: UUID
        stock: Int
        invariant NonNegativeStock: stock >= 0
      }
      store Db: Relational<Item>
      contract Reserve(requestId: UUID, itemId: UUID, qty: Int) {
        guarantee: Atomic, ExactlyOnce
        idempotency: requestId
        onExecute {
          item = Db.get(Item, itemId) else reject("MISSING")
          ensure qty > 0 else reject("BAD_QTY")
          ensure item.stock >= qty else reject("FULL")
          item.stock -= qty
          Db.save(item)
        }
      }
      stitch PumpEvents {
        Tick(requestId: UUID, itemId: UUID, qty: Int)
      }
      seam ReservePump(requestId: UUID, itemId: UUID, qty: Int, budget: Int) binds PumpEvents {
        guarantee: Atomic
        idempotency: requestId
        decreases budget
        onRun {
          ensure budget > 0 else reject("NO_BUDGET")
          while budget > 0 {
            invoke Reserve(requestId: requestId, itemId: itemId, qty: qty)
            budget = budget - 1
          }
        }
      }
    }
    """
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    assert "reserveRouterExecute" in result.emissions["typescript"]
    _typecheck("seam_stitch", result.emissions)
