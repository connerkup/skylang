"""R2-B differential parity suite: byte-for-byte screen emission (`screens/*.ts`,
`*.hooks.json`, `react.ts`, `index.ts`), `LXU101`-`LXU108` negative diagnostics,
`skylang.lock.json` generation, and additive / fail-closed schema-diff migrations
between zero-dependency Rust `skylang-core` and Python.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S  # noqa: E402

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")

RICH_SCREEN_SRC = '''system PayoutConsole {
  entity Payout {
    id: UUID
    status: Enum(Pending, Approved, Paid)
    budget: Currency(USD)
    note: Optional<String>
  }
  store Db: Relational<Payout>
  contract ApprovePayout(payoutId: UUID, amount: Currency(USD)) {
    guarantee: Atomic
    onExecute {
      p = Db.get(Payout, payoutId) else reject("NOT_FOUND")
      ensure amount > 0 else reject("BAD_AMOUNT")
      p.status = Approved
      Db.save(p)
    }
  }
  stitch ConsoleStitch {
    SelectTab(tab: Enum(Queue, Detail))
    Submit(id: UUID, amt: Currency(USD))
    ClearNote()
  }
  screen ConsoleScreen via ConsoleStitch {
    state tab: Enum(Queue, Detail) = Queue
    state activeId: Optional<UUID> = none
    state draftStatus: Optional<Enum(Pending, Approved, Paid)> = none
    state cap: Optional<Currency(USD)> = none
    state mirroredStatus: Enum(Pending, Approved, Paid) = Pending mirrors Payout.status
    derive isDetail: Bool = tab == Detail
    invariant validTab: tab == Queue || tab == Detail
    route tab {
      Queue => "#/queue"
      Detail => "#/detail"
    }
    on SelectTab(next) {
      tab = next
    }
    on navigate(target) {
      tab = target
    }
    on Submit(pid, amt) {
      activeId = some(pid)
      send ApprovePayout(payoutId: pid, amount: amt)
    }
    on ClearNote() {
      activeId = none
    }
    on accept ApprovePayout(res) {
      tab = Detail
    }
    on reject ApprovePayout(code) {
      ensure code != "" else reject("BAD_CODE")
    }
  }
}
'''

SCOPED_COLLECTION_SRC = '''system WorkspaceApp {
  entity Task {
    id: UUID
    title: String
  }
  store Db: Relational<Task>
  stitch BoardStitch {
    SwitchOrg(orgId: UUID)
    ToggleFilter()
  }
  screen BoardScreen via BoardStitch {
    scope currentOrg
    state currentOrg: UUID = UUID.generate()
    scoped state filterOn: Bool = false
    collection tasks: Task
    on SwitchOrg(orgId) {
      currentOrg = orgId
    }
    on ToggleFilter() {
      filterOn = !filterOn
    }
  }
}
'''

WORKFLOW_OUTCOMES_SRC = '''system FlowApp {
  entity Item {
    id: UUID
    flag: Bool
  }
  store Db: Relational<Item>
  contract CheckItem(itemId: UUID) {
    guarantee: Atomic
    outcomes: Ok, Flagged
    onExecute {
      it = Db.get(Item, itemId) else reject("NF")
      it.flag = true
      Db.save(it)
      outcome Ok
    }
  }
  contract MarkFlag(itemId: UUID) {
    guarantee: Atomic
    onExecute {
      it = Db.get(Item, itemId) else reject("NF")
      it.flag = true
      Db.save(it)
    }
  }
  workflow RunCheck(itemId: UUID) {
    s1: invoke CheckItem(itemId: itemId) on outcome {
      Ok => invoke MarkFlag(itemId: itemId)
      Flagged => invoke MarkFlag(itemId: itemId)
    }
  }
  stitch FlowStitch {
    Start(id: UUID)
  }
  screen FlowScreen via FlowStitch {
    state busy: Bool = false
    on Start(id) {
      busy = true
      send RunCheck(itemId: id)
    }
    on accept RunCheck(res) {
      busy = false
    }
    on reject RunCheck(code) {
      busy = false
    }
  }
}
'''

WHEN_PRINCIPAL_SRC = '''system AuthUiApp {
  principal Operator {
    id: UUID
    orgId: UUID
  }
  entity Ticket {
    id: UUID
    orgId: UUID
    closed: Bool
  }
  store Db: Relational<Ticket>
  policy tenant on Ticket: actor.orgId == row.orgId
  contract CloseTicket(op: Operator, ticketId: UUID) {
    guarantee: Atomic
    onExecute {
      t = Db.get(Ticket, ticketId) else reject("NOT_FOUND")
      ensure t.orgId == op.orgId else reject("FORBIDDEN")
      t.closed = true
      Db.save(t)
    }
  }
  stitch TicketStitch {
    Close(id: UUID)
  }
  screen TicketScreen via TicketStitch {
    state ready: Bool = true
    state errCode: String = ""
    when ready {
      on Close(id) {
        ready = false
        send CloseTicket(ticketId: id)
      }
    }
    on accept CloseTicket(res) {
      ready = true
    }
    on reject CloseTicket.NOT_FOUND {
      ready = true
      errCode = "missing"
    }
    on reject CloseTicket.FORBIDDEN {
      ready = true
      errCode = "denied"
    }
  }
}
'''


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


def _py_emit_screens(source: str) -> dict[str, str]:
    from skylang.loom.ir.transition import lower_program
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.loom.semantics.resolution import resolve_system
    from skylang.screen_emitter import emit_screen_files

    prog = parse_source(source)
    desugar_ergonomics(prog)
    sys_node = prog.systems[0]
    resolved = resolve_system(sys_node)
    tr = lower_program(prog)
    return emit_screen_files(resolved, tr)


@needs_native
@pytest.mark.parametrize(
    "name,source",
    [
        ("rich_screen", RICH_SCREEN_SRC),
        ("scoped_collection", SCOPED_COLLECTION_SRC),
        ("workflow_outcomes", WORKFLOW_OUTCOMES_SRC),
        ("when_principal", WHEN_PRINCIPAL_SRC),
    ],
)
def test_r2b_emit_screens_byte_parity(tmp_path: Path, name: str, source: str) -> None:
    lx_path = tmp_path / f"{name}.lx"
    lx_path.write_text(source, encoding="utf-8")
    rust_files = json.loads(_run_native(["emit-screens", str(lx_path)]).stdout)
    py_files = _py_emit_screens(source)
    assert sorted(rust_files.keys()) == sorted(py_files.keys())
    for rel_path in sorted(py_files.keys()):
        assert rust_files[rel_path] == py_files[rel_path], f"mismatch in {name}/{rel_path}"


@needs_native
def test_r2b_emit_screens_writes_out_dir(tmp_path: Path) -> None:
    lx_path = tmp_path / "rich.lx"
    out_dir = tmp_path / "out"
    lx_path.write_text(RICH_SCREEN_SRC, encoding="utf-8")
    _run_native(["emit-screens", str(lx_path), "--out", str(out_dir)])
    assert (out_dir / "screens" / "ConsoleScreen.ts").is_file()
    assert (out_dir / "screens" / "ConsoleScreen.hooks.json").is_file()
    assert (out_dir / "screens" / "react.ts").is_file()
    assert (out_dir / "screens" / "index.ts").is_file()


@needs_native
@pytest.mark.parametrize(
    "code,mutated",
    [
        ("LXU101", RICH_SCREEN_SRC.replace("via ConsoleStitch", "via GhostStitch")),
        ("LXU102", RICH_SCREEN_SRC.replace("on SelectTab(next)", "on UnknownEvt(next)")),
        (
            "LXU103",
            RICH_SCREEN_SRC.replace(
                'on reject ApprovePayout(code) {\n      ensure code != "" else reject("BAD_CODE")\n    }',
                "",
            ),
        ),
        (
            "LXU104",
            RICH_SCREEN_SRC.replace(
                "derive isDetail: Bool = tab == Detail",
                "derive isDetail: Bool = Db.count(Payout) == 0",
            ),
        ),
        ("LXU106", RICH_SCREEN_SRC.replace("mirrors Payout.status", "mirrors Payout.budget")),
        (
            "LXU107",
            SCOPED_COLLECTION_SRC.replace("scope currentOrg", ""),
        ),
        (
            "LXU108",
            SCOPED_COLLECTION_SRC.replace("collection tasks: Task", "collection tasks: Missing"),
        ),
    ],
)
def test_r2b_emit_screens_negative_diagnostics(tmp_path: Path, code: str, mutated: str) -> None:
    lx_path = tmp_path / f"{code}.lx"
    lx_path.write_text(mutated, encoding="utf-8")
    proc = _run_native(["emit-screens", str(lx_path)], expect_rc=2)
    payload = json.loads(proc.stderr)
    assert payload["error"]["code"] == code


@needs_native
def test_r2b_lock_and_additive_diff_schema_byte_parity(tmp_path: Path) -> None:
    old_src = '''system App {
  entity Order {
    id: UUID
    status: Enum(Open, Closed)
    note: String
  }
  store Db: Relational<Order>
}
'''
    new_src = '''system App {
  entity Order {
    id: UUID
    status: Enum(Open, Closed, Archived)
    note: Text
    memo: Optional<String>
    index(status)
  }
  entity Tag {
    id: UUID
    label: String
  }
  store Db: Relational<Order>
}
'''
    old_lx = tmp_path / "old.lx"
    new_lx = tmp_path / "new.lx"
    lock_path = tmp_path / "skylang.lock.json"
    old_lx.write_text(old_src, encoding="utf-8", newline="\n")
    new_lx.write_text(new_src, encoding="utf-8", newline="\n")

    # Lock generation
    _run_native(["lock", str(old_lx), "--revision", "2", "--out", str(lock_path)])
    lock_doc = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_doc["schema"] == "skylang.lock.v0.2"
    assert lock_doc["revision"] == 2
    assert lock_doc["canonical_lx"] == old_src

    # Rust diff-schema from lockfile
    rust_diff = json.loads(_run_native(["diff-schema", str(lock_path), str(new_lx)]).stdout)
    assert rust_diff["migration_safe"] is True
    assert rust_diff["migration_name"] == "0003_schema_evolution.sql"

    # Python diff_against_lock parity
    from skylang.project import diff_against_lock

    py_dir = tmp_path / "pyproj"
    py_dir.mkdir()
    (py_dir / "main.lx").write_text(new_src, encoding="utf-8")
    (py_dir / "skylang.lock.json").write_text(lock_path.read_text(encoding="utf-8"), encoding="utf-8")
    py_rep = diff_against_lock(py_dir)
    assert py_rep.migration_safe is True
    assert py_rep.migration_name == rust_diff["migration_name"]
    assert rust_diff["migration_sql"] == py_rep.migration_sql


@needs_native
def test_r2b_diff_schema_narrowing_fails_closed_lxm001(tmp_path: Path) -> None:
    old_src = '''system App {
  entity Order {
    id: UUID
    status: Enum(Open, Closed)
    note: Text
  }
}
'''
    narrow_enum = '''system App {
  entity Order {
    id: UUID
    status: Enum(Open)
    note: Text
  }
}
'''
    narrow_text = '''system App {
  entity Order {
    id: UUID
    status: Enum(Open, Closed)
    note: String
  }
}
'''
    old_lx = tmp_path / "old.lx"
    old_lx.write_text(old_src, encoding="utf-8")
    for label, src in [("enum", narrow_enum), ("text", narrow_text)]:
        np = tmp_path / f"narrow_{label}.lx"
        np.write_text(src, encoding="utf-8")
        proc = _run_native(["diff-schema", str(old_lx), str(np)], expect_rc=2)
        rep = json.loads(proc.stdout)
        assert rep["migration_safe"] is False
        assert any(d["code"] == "LXM001" for d in rep["migration_diagnostics"])
