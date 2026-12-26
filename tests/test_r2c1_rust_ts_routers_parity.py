"""R2-C1 differential parity suite: byte-for-byte TypeScript/Express router,
query, workflow, seam, outbox dispatcher, and Terraform parity between
zero-dependency Rust `skylang-core` and Python `typescript.py`, plus real
`tsc --noEmit` verification via `tooling/tscheck`.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S  # noqa: E402

TSCHECK = ROOT / "tooling" / "tscheck"

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")
needs_tscheck = pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)

SINGLE_FILE_EXAMPLES = [
    ROOT / "examples" / "ecommerce" / "ECommerceStore.lx",
    ROOT / "examples" / "laser_forge" / "FulfillmentCore.lx",
    ROOT / "examples" / "proof_potent_v1" / "ProofPotentV1.lx",
    ROOT / "examples" / "web_surface_mvp" / "WebSurfaceMvp.lx",
    ROOT / "examples" / "golden_medusa" / "golden.lx",
]

PROJECT_EXAMPLES = [
    ROOT / "examples" / "grid_control_tower",
]

FEATURE_QUERIES_SRC = '''system QueryApp {
  principal Viewer {
    id: UUID
    orgId: UUID
  }
  entity Org {
    id: UUID
    name: String
  }
  entity Item {
    id: UUID
    org: ref<Org>
    title: String
    price: Currency(USD)
    stock: Int
    active: Bool
    note: Optional<String>
  }
  store Db: Relational<Item>
  policy org_read on read Org: actor.orgId == row.id
  policy item_read on read Item: actor.orgId == row.org
  query SearchItems(v: Viewer, term: String, minStock: Int) -> Page<Item, 20> {
    rows = Db.where(Item, r => (contains(r.title, term) || starts_with(r.title, term)) && r.stock >= minStock && r.active, limit: 10, include: [org], order_by: [id asc])
    return rows
  }
  query StockSummary(v: Viewer, minStock: Int) -> Quantity {
    total = Db.sum(Item, r => r.stock, r => r.stock >= minStock)
    return total
  }
}
'''

FEATURE_LOCKING_SRC = '''system BankApp {
  entity Account {
    id: UUID
    balance: Currency(USD)
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  contract Transfer2(aId: UUID, bId: UUID, amt: Currency(USD)) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, aId) else reject("NO_A")
      b = Db.get(Account, bId) else reject("NO_B")
      ensure amt > 0 else reject("BAD_AMT")
      ensure a.balance >= amt else reject("INSUFFICIENT")
      a.balance -= amt
      b.balance += amt
      Db.save(a, b)
    }
  }
  contract Transfer3(aId: UUID, bId: UUID, cId: UUID, amt: Currency(USD)) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, aId) else reject("NO_A")
      b = Db.get(Account, bId) else reject("NO_B")
      c = Db.get(Account, cId) else reject("NO_C")
      ensure amt > 0 else reject("BAD_AMT")
      ensure a.balance >= amt else reject("INSUFFICIENT")
      a.balance -= amt
      b.balance += amt
      c.balance += amt
      Db.save(a, b, c)
    }
  }
}
'''

FEATURE_WORKFLOW_SEAM_SRC = '''system OpsApp {
  entity Job {
    id: UUID
    done: Bool
  }
  store Db: Relational<Job>
  stream Events: EventQueue<Job>
  contract RunJob(reqId: UUID, jobId: UUID) {
    guarantee: Atomic, ExactlyOnce
    idempotency: reqId
    outcomes: Done, Skipped
    onExecute {
      j = Db.get(Job, jobId) else reject("NF")
      j.done = true
      Db.save(j)
      Events.emit(j)
      outcome Done
    }
  }
  contract RevertJob(jobId: UUID) {
    guarantee: Atomic
    onExecute {
      j = Db.get(Job, jobId) else reject("NF")
      j.done = false
      Db.save(j)
    }
  }
  contract DeleteJob(jobId: UUID) {
    guarantee: Atomic
    onExecute {
      j = Db.get(Job, jobId) else reject("NF")
      Db.delete(j)
    }
  }
  workflow JobSaga(reqId: UUID, jobId: UUID) {
    s1: invoke RunJob(reqId: reqId, jobId: jobId) compensate RevertJob(jobId: jobId) on outcome {
      Done => invoke RevertJob(jobId: jobId)
      Skipped => invoke DeleteJob(jobId: jobId)
    }
  }
  stitch JobUi {
    Start(reqId: UUID, jobId: UUID)
  }
  seam JobSeam(reqId: UUID, jobId: UUID) binds JobUi {
    onRun {
      invoke RunJob(reqId: reqId, jobId: jobId)
    }
  }
}
'''


def _run_native(args: list[str]) -> str:
    proc = subprocess.run(
        [str(NATIVE_BIN), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    return proc.stdout


def _py_emit_ts(path: Path, *, project: bool = False) -> tuple[str, str, str]:
    from skylang.loom.emitters.typescript import (
        emit_outbox_dispatcher,
        emit_terraform,
        emit_typescript_program,
    )
    from skylang.loom.ir.transition import lower_program
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.project import load_project

    prog = load_project(path).program if project else parse_source(path.read_text(encoding="utf-8"))
    desugar_ergonomics(prog)
    tr = lower_program(prog)
    ts = emit_typescript_program(prog.systems, tr)
    disp = ""
    for s in prog.systems:
        d = emit_outbox_dispatcher(s, tr)
        if d:
            disp = d
            break
    tf = "".join(emit_terraform(s) for s in prog.systems)
    return ts, disp, tf


@needs_native
@pytest.mark.parametrize("example_path", SINGLE_FILE_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2c1_ts_byte_parity_single_files(example_path: Path) -> None:
    py_ts, py_disp, py_tf = _py_emit_ts(example_path)
    assert _run_native(["emit-ts", str(example_path)]) == py_ts
    assert _run_native(["emit-ts", str(example_path), "--outbox"]) == py_disp
    assert _run_native(["emit-ts", str(example_path), "--terraform"]) == py_tf


@needs_native
@pytest.mark.parametrize("project_dir", PROJECT_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2c1_ts_byte_parity_projects(project_dir: Path) -> None:
    py_ts, py_disp, py_tf = _py_emit_ts(project_dir, project=True)
    assert _run_native(["emit-ts", str(project_dir), "--project"]) == py_ts
    assert _run_native(["emit-ts", str(project_dir), "--project", "--outbox"]) == py_disp
    assert _run_native(["emit-ts", str(project_dir), "--project", "--terraform"]) == py_tf


@needs_native
@pytest.mark.parametrize(
    "name,source",
    [
        ("queries", FEATURE_QUERIES_SRC),
        ("locking", FEATURE_LOCKING_SRC),
        ("workflow_seam", FEATURE_WORKFLOW_SEAM_SRC),
    ],
)
def test_r2c1_ts_byte_parity_feature_matrix(tmp_path: Path, name: str, source: str) -> None:
    lx_path = tmp_path / f"{name}.lx"
    lx_path.write_text(source, encoding="utf-8", newline="\n")
    py_ts, py_disp, py_tf = _py_emit_ts(lx_path)
    assert _run_native(["emit-ts", str(lx_path)]) == py_ts
    assert _run_native(["emit-ts", str(lx_path), "--outbox"]) == py_disp
    assert _run_native(["emit-ts", str(lx_path), "--terraform"]) == py_tf


@needs_native
@needs_tscheck
def test_r2c1_rust_emitted_ts_typechecks_with_tsc(tmp_path: Path) -> None:
    lx_path = tmp_path / "ops.lx"
    lx_path.write_text(FEATURE_WORKFLOW_SEAM_SRC, encoding="utf-8", newline="\n")
    ts = _run_native(["emit-ts", str(lx_path)])
    disp = _run_native(["emit-ts", str(lx_path), "--outbox"])

    workdir = TSCHECK / "generated" / "r2c1_rust_ops"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / "infrastructure.ts").write_text(
        'export { db, eventQueue } from "../../infrastructure";\n',
        encoding="utf-8",
    )
    (workdir / "typescript.ts").write_text(ts, encoding="utf-8")
    (workdir / "dispatcher.ts").write_text(disp, encoding="utf-8")
    (workdir / "tsconfig.json").write_text(
        '{\n  "compilerOptions": {\n    "target": "ES2022",\n    "module": "commonjs",\n    "moduleResolution": "node",\n    "strict": false,\n    "noEmit": true,\n    "esModuleInterop": true,\n    "skipLibCheck": true,\n    "types": ["node"]\n  },\n  "include": ["*.ts"]\n}\n',
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"tsc failed:\n{res.stdout}\n{res.stderr}"
