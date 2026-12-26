"""R1-B differential parity suite: full structured AST and ergonomics desugaring for
`query`, `workflow`, and `screen` in zero-dependency Rust `skylang-core` vs Python Loom.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S  # noqa: E402

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")


def _ty(name: str, args: list[str] | None = None) -> str:
    text = f"{name}({','.join(args)})" if args and "<" not in name else name
    return "".join(text.split())


def _stmt_kind(stmt: Any) -> str:
    from skylang.loom.ast import nodes as ast

    mapping = (
        (ast.LookupStatement, "lookup"),
        (ast.EnsureStatement, "ensure"),
        (ast.LetStatement, "let"),
        (ast.AssignmentStatement, "assign"),
        (ast.SetStatement, "assign"),
        (ast.ConstructStatement, "construct"),
        (ast.IfStatement, "if"),
        (ast.ForStatement, "for"),
        (ast.WhileStatement, "while"),
        (ast.EmitStatement, "emit"),
        (ast.SaveStatement, "save"),
        (ast.DeleteStatement, "delete"),
        (ast.WhereStatement, "where"),
        (ast.AggregateStatement, "aggregate"),
        (ast.ReturnStatement, "return"),
        (ast.OutcomeStatement, "outcome"),
    )
    for cls, name in mapping:
        if isinstance(stmt, cls):
            return name
    return "other"


def _screen_stmt_kind(stmt: Any) -> str:
    from skylang.loom.ast import nodes as ast

    if isinstance(stmt, ast.SeamAssignStatement):
        return "assign"
    if isinstance(stmt, ast.SeamEnsureStatement):
        return "ensure"
    if isinstance(stmt, ast.ScreenIf):
        return "if"
    if isinstance(stmt, ast.ScreenSend):
        return "send"
    return "other"


def _wf_step_detail(step: Any) -> Dict[str, Any]:
    from skylang.loom.ast import nodes as ast

    if isinstance(step, ast.WorkflowStep):
        return {
            "kind": "invoke",
            "name": step.name,
            "contract": step.contract,
            "arg_keys": sorted(step.args.keys()),
            "compensate": step.compensate_contract,
            "outcomes": [
                {
                    "outcome": r.outcome,
                    "contract": r.contract,
                    "arg_keys": sorted(r.args.keys()),
                }
                for r in step.outcome_routes
            ],
        }
    if isinstance(step, ast.WorkflowCallStep):
        return {
            "kind": "call",
            "name": step.name,
            "function": step.function,
            "arg_keys": sorted(k for k, _v in step.args),
            "result": step.result,
            "policy": step.policy,
            "retries": step.retries,
            "timeout_ms": step.timeout_ms,
            "compensate": step.compensate_contract,
        }
    if isinstance(step, ast.WorkflowIfStep):
        return {
            "kind": "if",
            "then_steps": [_wf_step_detail(s) for s in step.then_steps],
            "else_steps": [_wf_step_detail(s) for s in step.else_steps],
        }
    raise AssertionError(f"unexpected workflow step: {type(step)}")


def python_detail_summary(prog: Any) -> Dict[str, Any]:
    systems = []
    for sys0 in prog.systems:
        queries = [
            {
                "name": q.name,
                "params": [[p.name, _ty(p.type_name, p.type_args)] for p in q.params],
                "return_type": _ty(q.return_type),
                "guards": [g.name for g in getattr(q, "guards", [])],
                "ensures_count": len(q.ensures),
                "stmt_kinds": [_stmt_kind(s) for s in q.body],
            }
            for q in sys0.queries
        ]
        workflows = [
            {
                "name": w.name,
                "params": [[p.name, _ty(p.type_name, p.type_args)] for p in w.params],
                "steps": [_wf_step_detail(s) for s in w.steps],
            }
            for w in sys0.workflows
        ]
        screens = [
            {
                "name": sc.name,
                "stitch": sc.stitch,
                "scopes": [x.field for x in sc.scopes],
                "state": [
                    {
                        "name": v.name,
                        "type": _ty(v.type_name, v.type_args),
                        "scoped": bool(v.scoped),
                        "mirrors": list(v.mirrors) if v.mirrors else None,
                    }
                    for v in sc.state
                ],
                "collections": [[c.name, c.item_type] for c in sc.collections],
                "derives": [[d.name, _ty(d.type_name, d.type_args)] for d in sc.derives],
                "invariants": [i.name for i in sc.invariants],
                "routes": [{"field": r.field, "arms": [list(a) for a in r.arms]} for r in sc.routes],
                "handlers": [
                    {
                        "kind": h.kind,
                        "name": h.name,
                        "params": list(h.params),
                        "stmt_kinds": [_screen_stmt_kind(s) for s in h.body],
                    }
                    for h in sc.handlers
                ],
                "when_blocks_count": len(sc.when_blocks),
                "reject_cases_count": len(sc.reject_cases),
            }
            for sc in sc_list(sys0)
        ]
        systems.append(
            {
                "name": sys0.name,
                "queries": queries,
                "workflows": workflows,
                "screens": screens,
            }
        )
    return {"systems": systems}


def sc_list(sys0: Any) -> list[Any]:
    return list(getattr(sys0, "screens", []))


def rust_detail_summary(target: Path, *, project: bool = False, desugar: bool = False) -> Dict[str, Any]:
    cmd = [str(NATIVE_BIN), "parse", str(target), "--json", "--detail"]
    if project:
        cmd.append("--project")
    if desugar:
        cmd.append("--desugar")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=NATIVE_TIMEOUT_S)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


FULL_APP_SPEC = """
system BillingDesk {
  default principal User
  error NF = "NOT_FOUND"
  error LOW = "LOW_FUNDS"
  retry_policy Fast { retries 3 timeout 4000 }

  principal User {
    id: UUID
    orgId: UUID
  }

  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    title: String
    body: Text
    invariant nonneg: balance >= 0
  }

  store Db: Relational<Account>

  guard OrgMember(aid: UUID) {
    a = Db.get(Account, aid) else reject(NF)
    ensure a.orgId == caller.orgId else reject("FORBIDDEN")
  }

  contract Debit(id: UUID, amt: Quantity) uses OrgMember(id) {
    guarantee: Atomic
    onExecute {
      ensure amt >= 1 else reject(LOW)
      a = Db.get(Account, id) else reject(NF)
      ensure a.balance >= amt else reject(LOW)
      a.balance -= amt
      Db.save(a)
    }
  }

  contract Refund(id: UUID, amt: Quantity) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject(NF)
      a.balance += amt
      Db.save(a)
    }
  }

  query SearchAccounts(q: String, prefix: String, statuses: List<String, 10>) -> Page<Account, 100> uses OrgMember(caller.id) ensures true {
    rows = Db.where(
      Account,
      r => r.orgId == caller.orgId && (contains(r.title, q) || starts_with(r.body, prefix)) && in_list(r.title, statuses),
      limit: 100,
      order_by: [balance desc]
    )
    return rows
  }

  query AccountTotals() -> Int {
    total = Db.sum(Account, r => r.balance, r => r.balance >= 0)
    low = Db.min(Account, r => r.balance, r => r.balance >= 0)
    high = Db.max(Account, r => r.balance, r => r.balance >= 0)
    cnt = Db.count(Account, r => r.balance >= 0)
    groups = Db.group(Account, r => r.balance >= 0, by: r.orgId, limit: 4, count: true, sum: r.balance)
    return cnt
  }

  workflow Transfer(id: UUID, amt: Quantity, paid: Bool) {
    if paid {
      debit: invoke Debit(id: id, amt: amt)
        compensate Refund(id: id, amt: amt)
        on outcome {
          settled => invoke Refund(id: id, amt: amt)
        }
      notify: call Mail.send(to: id) -> receipt policy Fast
    } else {
      fallback: invoke Refund(id: id, amt: amt)
    }
  }

  stitch DeskEvents {
    Submit(paid: Bool)
    Reset()
  }

  screen DeskScreen via DeskEvents {
    scope orgId
    state status: Enum(Idle, Busy, Done) = Idle
    state amt: Int = 10
    scoped state note: Optional<String> = none mirrors Account.id
    collection rows: Account
    derive ready: Bool = status == Idle && amt >= 1
    invariant safe: amt >= 1
    route status {
      Idle => "/"
      Busy => "/busy"
      Done => "/done"
    }

    when status == Idle {
      when amt >= 1 {
        on Submit(paid) {
          status = Busy
          send Transfer(id: "a1", amt: amt, paid: paid)
        }
      }
    }
    on Submit(p) {
      status = Idle
    }
    on Reset() {
      send = true
      status = Idle
    }
    on accept Transfer() {
      status = Done
    }
    on reject Transfer.LOW {
      status = Idle
    }
    on reject Transfer(code) {
      status = Idle
    }
  }
}
"""

EXHAUSTIVE_REJECT_SPEC = """
system Exhaustive {
  error BAD_AMT = "BAD_AMOUNT"
  entity Wallet { id: String balance: Int }
  store Db: Relational<Wallet>
  contract Pay(w: String, amt: Int) {
    guarantee: Atomic
    onExecute {
      ensure amt >= 1 else reject(BAD_AMT)
      row = Db.get(Wallet, w) else reject("MISSING")
      row.balance += amt
      Db.save(row)
    }
  }
  stitch Ev { Go() }
  screen PayScreen via Ev {
    state err: String = ""
    on reject Pay.BAD_AMT {
      err = "bad"
    }
    on reject Pay."MISSING" {
      err = "missing"
    }
  }
}
"""


@needs_native
@pytest.mark.parametrize("desugar", [False, True])
@pytest.mark.parametrize("src", [FULL_APP_SPEC, EXHAUSTIVE_REJECT_SPEC])
def test_r1b_detail_ast_parity_raw_and_desugared(tmp_path: Path, src: str, desugar: bool):
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics

    f = tmp_path / "spec.lx"
    f.write_text(src, encoding="utf-8")
    prog = parse_source(src)
    if desugar:
        desugar_ergonomics(prog)
    assert rust_detail_summary(f, desugar=desugar) == python_detail_summary(prog)


@needs_native
@pytest.mark.parametrize(
    "rel",
    [
        "examples/grid_control_tower",
        "examples/polyglot_control_plane",
        "examples/multi_fabric_showcase/main.lx",
    ],
)
def test_r1b_detail_ast_parity_on_existing_examples(rel: str):
    from skylang.project import load_project

    target = ROOT / rel
    lp = load_project(target)
    assert rust_detail_summary(target, project=True) == python_detail_summary(lp.program)


@needs_native
@pytest.mark.parametrize(
    ("src", "code"),
    [
        (
            """system S { stitch E { Go(a: Int) }
               screen Sc via E { state ok: Bool = true\n when ok { on Go(a) { ok = false } }\n on Go() { ok = true } } }""",
            "LXU101",
        ),
        (
            """system S { stitch E { Go() }
               screen Sc via E { state ok: Bool = true\n on reject NoSuch."ERR" { ok = false } } }""",
            "LXU103",
        ),
        (
            """system S { contract C() { guarantee: Atomic\n onExecute { ensure false else reject("DUP") } }
               stitch E { Go() }
               screen Sc via E { state ok: Bool = true\n on reject C."DUP" { ok = false }\n on reject C."DUP" { ok = true } } }""",
            "LXU103",
        ),
        (
            """system S { contract C() { guarantee: Atomic\n onExecute { ensure false else reject("REAL") } }
               stitch E { Go() }
               screen Sc via E { state ok: Bool = true\n on reject C."FAKE" { ok = false } } }""",
            "LXU109",
        ),
        (
            """system S { contract C(x: Int) { guarantee: Atomic\n onExecute { ensure x >= 1 else reject("A")\n ensure x <= 2 else reject("B") } }
               stitch E { Go() }
               screen Sc via E { state ok: Bool = true\n on reject C."A" { ok = false } } }""",
            "LXU110",
        ),
        (
            """system S { contract C() { guarantee: Atomic\n onExecute { ensure false else reject("A") } }
               stitch E { Go() }
               screen Sc via E { scope orgId\n state ok: Bool = true\n on reject C."A" { ok = false } } }""",
            "LXU110",
        ),
        (
            """system S { workflow W() { s1: call Ext.run(x: 1) policy Missing } }""",
            "LXR002",
        ),
        (
            """system S { default principal P\n principal P { id: UUID }\n entity E { id: UUID }\n store Db: Relational<E>
               query Q(a: P) -> List<E, 1> { rows = Db.where(E, r => r.id == caller.id, limit: 1)\n return rows } }""",
            "LXR007",
        ),
        (
            """system S { default principal P\n principal P { id: UUID }
               contract C() { guarantee: Atomic\n onExecute { ensure caller.id == "x" else reject("F") } }
               workflow W(a: P) { s1: invoke C() } }""",
            "LXR007",
        ),
        (
            """system S { principal Admin { id: UUID }
               contract Ping() { guarantee: Atomic\n onExecute { ensure true else reject("OK") } }
               workflow W(a: Admin) { s1: invoke Ping() }
               cron Job "0 * * * *" { workflow W(a: "x") } }""",
            "LXR008",
        ),
        (
            """system S { contract Ping() { guarantee: Atomic\n onExecute { ensure true else reject("OK") } }
               workflow W(n: Int) { s1: invoke Ping() }
               cron Job "0 * * * *" { workflow W(wrong: 1) } }""",
            "LXR008",
        ),
    ],
)
def test_r1b_diagnostic_codes_match_python(tmp_path: Path, src: str, code: str):
    f = tmp_path / "bad.lx"
    f.write_text(src, encoding="utf-8")
    rs = subprocess.run(
        [str(NATIVE_BIN), "check", str(f), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    rs_data = json.loads(rs.stdout)
    assert rs_data["passed"] is False and rs_data["halted"] is True
    assert any(d["code"] == code for d in rs_data["diagnostics"]), rs_data

    from skylang.loom.compile import compile_source

    py_res = compile_source(src)
    assert py_res.halted
    assert any(d.get("code") == code for d in py_res.diagnostics), py_res.diagnostics
