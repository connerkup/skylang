"""R2-C2 differential parity suite: byte-for-byte full-stack `build` bundle parity
(`server.ts`, `client.ts`, `routers.ts`, `infrastructure.ts`, `auth.ts`,
`migrate.ts`, `outbox_worker.ts`, `workflow_worker.ts`, `package.json`,
`tsconfig.json`, `Dockerfile`, `docker-compose.yml`, `schema.sql`, `openapi.json`,
and `screens/*`) between zero-dependency Rust `skylang-core` and Python
`skylang.build.build_project`, plus full-bundle `tsc --noEmit`.
"""

from __future__ import annotations

import json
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

FULLSTACK_SRC = '''system TicketTower {
  principal Operator {
    id: UUID
    orgId: UUID
  }
  entity Ticket {
    id: UUID
    orgId: UUID
    title: String
    closed: Bool
  }
  store Db: Relational<Ticket>
  contract CloseTicket(reqId: UUID, tid: UUID) {
    guarantee: Atomic, ExactlyOnce
    idempotency: reqId
    outcomes: Closed, AlreadyClosed
    onExecute {
      t = Db.get(Ticket, tid) else reject("NO_TICKET")
      t.closed = true
      Db.save(t)
      outcome Closed
    }
  }
  contract Sweep() {
    guarantee: Atomic
    onExecute {
      ensure true else reject("OK")
    }
  }
  query ListTickets(op: Operator) -> Page<Ticket, 10> {
    rows = Db.where(Ticket, r => r.orgId == op.orgId, limit: 10, order_by: [id asc])
    return rows
  }
  workflow CloseFlow(reqId: UUID, tid: UUID) {
    s1: invoke CloseTicket(reqId: reqId, tid: tid) on outcome {
      Closed => invoke Sweep()
      AlreadyClosed => invoke Sweep()
    }
  }
  cron Nightly "0 3 * * *" {
    invoke Sweep()
  }
  stitch TicketUi {
    Close(reqId: UUID, tid: UUID)
  }
  screen TicketScreen via TicketUi {
    state busy: Bool = false
    on Close(reqId, tid) {
      ensure !busy else reject("BUSY")
      busy = true
      send CloseTicket(reqId: reqId, tid: tid)
    }
    on accept CloseTicket(res) {
      busy = false
    }
    on reject CloseTicket(code) {
      busy = false
    }
  }
}
'''

BUNDLE_FILES_EXACT = [
    "schema.sql",
    "infrastructure.ts",
    "routers.ts",
    "auth.ts",
    "migrate.ts",
    "outbox_worker.ts",
    "server.ts",
    "client.ts",
    "package.json",
    "tsconfig.json",
    "Dockerfile",
    "docker-compose.yml",
]


def _run_native(args: list[str], *, expect_rc: int = 0) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [str(NATIVE_BIN), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )
    return proc


def _normalize_server_ts(text: str) -> str:
    """Normalize `OPENAPI_SPEC = {...};` JSON key order (BTreeMap vs dict)."""
    marker = "export const OPENAPI_SPEC = "
    idx = text.find(marker)
    if idx < 0:
        return text
    start = idx + len(marker)
    end = text.find(";\n", start)
    if end < 0:
        return text
    spec = json.loads(text[start:end])
    return text[:start] + json.dumps(spec, sort_keys=True, indent=2) + text[end:]


@needs_native
@pytest.mark.parametrize(
    "example_path",
    [
        ROOT / "examples" / "ecommerce" / "ECommerceStore.lx",
        ROOT / "examples" / "proof_potent_v1" / "ProofPotentV1.lx",
    ],
    ids=lambda p: str(p.relative_to(ROOT)),
)
def test_r2c2_build_bundle_byte_parity_examples(tmp_path: Path, example_path: Path) -> None:
    from skylang.build import build_project

    py_out = tmp_path / "py"
    rs_out = tmp_path / "rs"
    py_res = build_project(example_path, py_out, use_cache=False)
    assert not py_res.halted, py_res.diagnostics

    proc = _run_native(["build", str(example_path), "--out", str(rs_out), "--skip-verify", "--json"])
    rs_meta = json.loads(proc.stdout)
    assert rs_meta["halted"] is False

    for rel in BUNDLE_FILES_EXACT:
        rs_txt = (rs_out / rel).read_text(encoding="utf-8")
        py_txt = (py_out / rel).read_text(encoding="utf-8")
        if rel == "server.ts":
            assert _normalize_server_ts(rs_txt) == _normalize_server_ts(py_txt)
        else:
            assert rs_txt == py_txt, f"mismatch in {example_path.name}/{rel}"
    assert json.loads((rs_out / "openapi.json").read_text(encoding="utf-8")) == json.loads(
        (py_out / "openapi.json").read_text(encoding="utf-8")
    )


@needs_native
def test_r2c2_build_bundle_byte_parity_fullstack(tmp_path: Path) -> None:
    from skylang.build import build_project

    src_lx = tmp_path / "ticket_tower.lx"
    src_lx.write_text(FULLSTACK_SRC, encoding="utf-8", newline="\n")
    py_out = tmp_path / "py"
    rs_out = tmp_path / "rs"

    py_res = build_project(src_lx, py_out, use_cache=False)
    assert not py_res.halted, py_res.diagnostics

    _run_native(["build", str(src_lx), "--out", str(rs_out), "--skip-verify"])

    for rel in [
        *BUNDLE_FILES_EXACT,
        "workflow_worker.ts",
        "migrations/skylang_workflow_step_results.sql",
        "screens/TicketScreen.ts",
        "screens/TicketScreen.hooks.json",
        "screens/react.ts",
        "screens/index.ts",
    ]:
        rs_txt = (rs_out / rel).read_text(encoding="utf-8")
        py_txt = (py_out / rel).read_text(encoding="utf-8")
        if rel == "server.ts":
            assert _normalize_server_ts(rs_txt) == _normalize_server_ts(py_txt)
        else:
            assert rs_txt == py_txt, f"mismatch in fullstack/{rel}"


@needs_native
def test_r2c2_build_dof_open_fails_closed_lxd002(tmp_path: Path) -> None:
    open_lx = tmp_path / "open.lx"
    open_lx.write_text("system OpenSys {\n  dof: open\n  entity Item {\n    id: UUID\n  }\n}\n", encoding="utf-8")
    proc = _run_native(["build", str(open_lx), "--out", str(tmp_path / "out"), "--skip-verify", "--json"], expect_rc=2)
    payload = json.loads(proc.stdout)
    assert payload["halted"] is True
    assert any(d["code"] == "LXD002" for d in payload["diagnostics"])


@needs_native
@needs_tscheck
def test_r2c2_rust_build_bundle_typechecks_with_tsc(tmp_path: Path) -> None:
    src_lx = tmp_path / "ticket_tower.lx"
    src_lx.write_text(FULLSTACK_SRC, encoding="utf-8", newline="\n")
    workdir = TSCHECK / "generated" / "r2c2_rust_fullstack"
    if workdir.exists():
        shutil.rmtree(workdir)
    _run_native(["build", str(src_lx), "--out", str(workdir), "--skip-verify"])
    (workdir / "tsconfig.json").write_text(
        '{\n  "compilerOptions": {\n    "target": "ES2022",\n    "module": "commonjs",\n    "moduleResolution": "node",\n    "strict": false,\n    "noEmit": true,\n    "esModuleInterop": true,\n    "skipLibCheck": true,\n    "types": ["node"]\n  },\n  "include": ["*.ts", "screens/*.ts"]\n}\n',
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"tsc failed:\n{res.stdout}\n{res.stderr}"
