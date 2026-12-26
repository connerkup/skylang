"""R1-C differential parity suite: complete Loom AST and full-corpus parity across
all examples/**/*.lx and remaining Loom constructs in zero-dependency Rust `skylang-core`.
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

ALL_EXAMPLES = sorted((ROOT / "examples").rglob("*.lx"))


def _ty(name: str, args: list[str] | None = None) -> str:
    text = f"{name}({','.join(args)})" if args and "<" not in name else name
    return "".join(text.split())


def _dof_json(val: Any) -> Any:
    if val is None:
        return None
    if val == "open":
        return "open"
    return int(val)


def _fn_sig_json(fn: Any) -> Dict[str, Any]:
    return {
        "name": fn.name,
        "params": [[p.name, _ty(p.type_name, p.type_args)] for p in fn.params],
        "return_type": _ty(fn.return_type),
        "is_unbounded": bool(getattr(fn, "is_unbounded", False)),
        "is_effect": bool(getattr(fn, "is_effect", False)),
        "requires_count": len(fn.requires),
        "ensures_count": len(fn.ensures),
    }


def _view_block_json(block: Any, name_attr: str) -> Dict[str, Any]:
    return {
        "name": getattr(block, name_attr),
        "prop_keys": sorted(block.props.keys()),
    }


def _migrate_stmt_json(stmt: Any) -> Dict[str, Any]:
    from skylang.loom.ast import nodes as ast

    if isinstance(stmt, ast.MigrateForEach):
        return {
            "kind": "for_each",
            "entity": stmt.entity,
            "binding": stmt.binding,
            "body": [_migrate_stmt_json(s) for s in stmt.body],
        }
    if isinstance(stmt, ast.MigrateAssign):
        return {
            "kind": "assign",
            "target": stmt.target,
            "field": stmt.field,
            "op": stmt.op,
        }
    if isinstance(stmt, ast.MigratePatch):
        return {
            "kind": "patch",
            "fabrics": [p.fabric for p in stmt.expr.patches],
        }
    raise AssertionError(f"unexpected migrate stmt: {type(stmt)}")


def _seam_stmt_json(stmt: Any) -> Dict[str, Any]:
    from skylang.loom.ast import nodes as ast

    if isinstance(stmt, ast.InvokeStatement):
        return {
            "kind": "invoke",
            "contract": stmt.contract,
            "arg_keys": sorted(stmt.args.keys()),
        }
    if isinstance(stmt, ast.SeamWhileStatement):
        return {
            "kind": "while",
            "body": [_seam_stmt_json(s) for s in stmt.body],
        }
    if isinstance(stmt, ast.SeamIfStatement):
        return {
            "kind": "if",
            "then_body": [_seam_stmt_json(s) for s in stmt.then_body],
            "else_body": [_seam_stmt_json(s) for s in stmt.else_body],
        }
    if isinstance(stmt, ast.SeamMatchStatement):
        return {
            "kind": "match",
            "arms": [
                {
                    "pattern_kind": arm.pattern_kind,
                    "name": arm.name,
                    "bindings": list(arm.bindings),
                    "body": [_seam_stmt_json(s) for s in arm.body],
                }
                for arm in stmt.arms
            ],
        }
    if isinstance(stmt, ast.SeamAssignStatement):
        return {
            "kind": "assign",
            "target": stmt.target,
            "op": stmt.op,
        }
    if isinstance(stmt, ast.SetStatement):
        return {
            "kind": "assign",
            "target": stmt.target,
            "op": stmt.op,
        }
    if isinstance(stmt, ast.SeamEnsureStatement):
        return {
            "kind": "ensure",
            "reject": stmt.reject_code,
            "reject_is_ident": bool(getattr(stmt, "reject_is_ident", False)),
        }
    if isinstance(stmt, ast.LetStatement):
        return {
            "kind": "let",
            "binding": stmt.binding,
            "type_ref": _ty(stmt.type_ref) if stmt.type_ref else None,
            "is_linear": bool(getattr(stmt, "is_linear", False)),
        }
    raise AssertionError(f"unexpected seam stmt: {type(stmt)}")


def python_full_summary(prog: Any) -> Dict[str, Any]:
    from skylang.loom.ast import nodes as ast

    transitions = [
        {
            "name": tr.name,
            "from_system": tr.from_system,
            "to_system": tr.to_system,
            "body": [_migrate_stmt_json(s) for s in tr.body],
        }
        for tr in prog.transitions
    ]
    systems = []
    for sys0 in prog.systems:
        entities_extra = [
            {
                "name": e.name,
                "uniques": [
                    {"fields": list(u.fields), "has_where": u.where is not None}
                    for u in e.uniques
                ],
                "pairwise": [
                    {"name": inv.name, "vars": list(inv.pairwise_vars)}
                    for inv in e.invariants
                    if inv.pairwise_vars is not None
                ],
            }
            for e in sys0.entities
        ]
        contracts_meta = [
            {
                "name": c.name,
                "idempotency": c.idempotency,
                "dof": _dof_json(c.dof_spec),
                "outcomes": list(c.outcomes),
                "modifiers": list(c.modifiers),
                "patch_bindings": [
                    s.target for s in c.body if isinstance(s, ast.PatchStatement)
                ],
                "linear_lets": [
                    s.binding
                    for s in c.body
                    if isinstance(s, ast.LetStatement) and getattr(s, "is_linear", False)
                ],
            }
            for c in sys0.contracts
        ]
        defs = []
        for d in sys0.defs:
            if isinstance(d.body, ast.MatchExpr):
                body_kind, match_arms = "match", len(d.body.arms)
            elif isinstance(d.body, ast.PatchExpr):
                body_kind, match_arms = "patch", 0
            elif d.body is not None:
                body_kind, match_arms = "expr", 0
            else:
                body_kind, match_arms = "none", 0
            defs.append(
                {
                    "name": d.name,
                    "params": [[p.name, _ty(p.type_name, p.type_args)] for p in d.params],
                    "return_type": _ty(d.return_type),
                    "body_kind": body_kind,
                    "match_arms": match_arms,
                }
            )
        fabrics = [
            {
                "name": fb.name,
                "lang": fb.lang,
                "path": fb.path,
                "timeout_ms": fb.timeout_ms,
                "manifest_path": fb.manifest_path,
                "pool_size": fb.pool_size,
                "memory_mb": fb.memory_mb,
                "max_payload_kb": fb.max_payload_kb,
                "breaker_failures": fb.breaker_failures,
                "breaker_cooldown_ms": fb.breaker_cooldown_ms,
                "functions": [_fn_sig_json(fn) for fn in fb.functions],
            }
            for fb in sys0.fabric_decls
        ]
        forges = [
            {
                "name": fg.name,
                "path": fg.path,
                "functions": [_fn_sig_json(fn) for fn in fg.functions],
            }
            for fg in sys0.forge_joints
        ]
        abstract_contracts = [
            {
                "name": ac.name,
                "params": [[p.name, _ty(p.type_name, p.type_args)] for p in ac.params],
                "requires_count": len(ac.requires),
                "ensures_count": len(ac.ensures),
                "dof": _dof_json(ac.dof_spec),
                "outcomes": list(ac.outcomes),
            }
            for ac in sys0.abstract_contracts
        ]
        views = [
            {
                "name": v.name,
                "binds": v.binds,
                "layout": v.layout,
                "style": v.style,
                "inputs": [_view_block_json(i, "name") for i in v.inputs],
                "actions": [_view_block_json(a, "name") for a in v.actions],
                "errors": [_view_block_json(e, "code") for e in v.errors],
                "outcomes": [_view_block_json(o, "name") for o in v.outcomes],
            }
            for v in sys0.views
        ]
        surfaces = [
            {
                "name": sf.name,
                "media": sf.media,
                "path": sf.path,
                "mode": sf.mode,
                "authority": sf.authority,
                "prop_keys": sorted(sf.props.keys()),
            }
            for sf in sys0.surfaces
        ]
        seams = [
            {
                "name": se.name,
                "params": [[p.name, _ty(p.type_name, p.type_args)] for p in se.params],
                "binds": se.binds,
                "guarantees": list(se.guarantees),
                "idempotency": se.idempotency,
                "decreases": se.decreases,
                "waivers": list(se.waivers),
                "stitch_param": se.stitch_param,
                "body": [_seam_stmt_json(s) for s in se.body],
                "on_stitch_body": [_seam_stmt_json(s) for s in se.on_stitch_body],
            }
            for se in sys0.seams
        ]
        import_patches = [
            {
                "name": ip.name,
                "patches": [
                    {
                        "fabric": p.fabric,
                        "has_code": bool(p.code),
                        "path": p.path,
                    }
                    for p in ip.patches
                ],
            }
            for ip in sys0.import_patches
        ]
        systems.append(
            {
                "name": sys0.name,
                "dof_open": sys0.dof_spec == "open",
                "entities_extra": entities_extra,
                "contracts_meta": contracts_meta,
                "defs": defs,
                "fabrics": fabrics,
                "forges": forges,
                "abstract_contracts": abstract_contracts,
                "views": views,
                "surfaces": surfaces,
                "seams": seams,
                "import_patches": import_patches,
            }
        )
    return {"transitions": transitions, "systems": systems}


def rust_full_summary(target: Path, *, project: bool = False, desugar: bool = False) -> tuple[int, Dict[str, Any]]:
    cmd = [str(NATIVE_BIN), "parse", str(target), "--json", "--full"]
    if project:
        cmd.append("--project")
    if desugar:
        cmd.append("--desugar")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=NATIVE_TIMEOUT_S)
    return proc.returncode, json.loads(proc.stdout)


def _python_parse_and_maybe_desugar(src: str, *, desugar: bool = False) -> Any:
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics

    prog = parse_source(src)
    if desugar:
        desugar_ergonomics(prog)
    return prog


@needs_native
@pytest.mark.parametrize("example_path", ALL_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r1c_full_corpus_parity_all_examples(example_path: Path) -> None:
    from skylang.loom.parser import parse_source

    py_prog = parse_source(example_path.read_text(encoding="utf-8"))
    rc, rust_out = rust_full_summary(example_path)
    assert rc == 0, rust_out
    assert rust_out == python_full_summary(py_prog)


ALL_CONSTRUCTS_SPEC = """
system CompleteSpec {
  dof: open
  error BAD_TICK = "INVALID_TICK"
  error BAD_MODE = "INVALID_MODE"

  type Mode = | Fast(weight: Int) | Safe(limit: Int) | Idle

  def mode_score(m: Mode) -> Int {
    match m {
      Fast(w) if w > 10 => w,
      Safe(l) => l,
      0 => 0,
      _ => 1,
    }
  }

  def inline_patch() -> Int {
    patch { py "return 1" }
  }

  import patch HelperPatch {
    py "def h(): return 2"
    ts from "./helper.ts"
  }

  entity Slot {
    id: UUID
    startSlot: Int
    endSlot: Int
    status: Enum(Active, Closed)
    unique (startSlot, endSlot) where status == Active
    invariant no_overlap pairwise (a, b): a.endSlot <= b.startSlot || b.endSlot <= a.startSlot
  }

  store Db: Relational<Slot>

  fabric Engine (python) from "./engine.py" manifest "./manifest.json" timeout 2500 pool_size 4 memory_mb 512 max_payload_kb 128 breaker_failures 3 breaker_cooldown_ms 5000 {
    unbounded fn step(n: Int) -> Int
      requires n >= 0
      ensures result >= 0
    effect fn notify(n: Int) -> Int
  }

  forge Math from "./math.z" {
    fn add_one(n: Int) -> Int
      ensures result == n + 1
  }

  abstract contract BaseOp(id: UUID, qty: Int) {
    requires qty > 0
    ensures qty >= 1
    dof: open
    outcomes: ok, skipped
  }

  stitch TickEvents {
    Tick(n: Int)
    Stop()
  }

  @override
  @target(Postgres)
  contract Apply(id: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: id
    dof: 2
    outcomes: ok, skipped
    onExecute {
      linear let held: Int = qty
      custom = patch {
        py "return qty + 1"
        ts from "./apply.ts"
      }
      outcome ok
    }
  }

  seam Driver(limit: Int) binds TickEvents {
    guarantee: Idempotent, Terminates
    idempotency: limit
    decreases limit
    @infinite
    @unchecked
    onRun {
      linear let rem: Int = limit
      ensure rem >= 0 else reject(BAD_TICK)
      while rem > 0 {
        set rem -= 1
      }
      if rem == 0 {
        invoke Apply(id: "x", qty: 1)
      } else {
        set rem = 0
      }
    }
    on stitch (ev) {
      match ev {
        Tick(n) => {
          ensure n > 0 else reject(BAD_MODE)
          invoke Apply(id: "x", qty: n)
        }
        Stop => {
          let stopped: Int = 1
        }
        _ => {
          let other: Int = 0
        }
      }
    }
  }

  surface Styles: CSS {
    path: "styles/app.css"
    mode: ImportExport
    authority: Shared
  }

  view ApplyCard binds Apply {
    layout: Card
    style: Styles.classes.card
    input QtyInput {
      label: "Quantity"
      type: Int
      min: 1
    }
    action RunBtn {
      label: "Apply"
      onTap: execute(Apply)
    }
    onError(BAD_TICK) {
      display: "Invalid tick"
    }
    onOutcome(ok) {
      display: "Applied"
    }
  }
}

transition UpgradeV1V2(from: CompleteSpec, to: CompleteSpec) {
  onMigrate {
    for each Slot s {
      s.endSlot += 1
    }
    patch {
      py "def migrate(): pass"
    }
  }
}
"""


@needs_native
def test_r1c_all_constructs_and_seam_desugar_parity(tmp_path: Path) -> None:
    src_file = tmp_path / "complete.lx"
    src_file.write_text(ALL_CONSTRUCTS_SPEC, encoding="utf-8")

    raw_py = _python_parse_and_maybe_desugar(ALL_CONSTRUCTS_SPEC, desugar=False)
    rc, raw_rs = rust_full_summary(src_file, desugar=False)
    assert rc == 0, raw_rs
    assert raw_rs == python_full_summary(raw_py)

    des_py = _python_parse_and_maybe_desugar(ALL_CONSTRUCTS_SPEC, desugar=True)
    rc_d, des_rs = rust_full_summary(src_file, desugar=True)
    assert rc_d == 0, des_rs
    assert des_rs == python_full_summary(des_py)
    assert des_rs["systems"][0]["seams"][0]["body"][1]["reject"] == "INVALID_TICK"
    assert des_rs["systems"][0]["seams"][0]["body"][1]["reject_is_ident"] is False
    assert des_rs["systems"][0]["seams"][0]["on_stitch_body"][0]["arms"][0]["body"][0]["reject"] == "INVALID_MODE"


@needs_native
def test_r1c_pythonic_indent_view_surface_transition_and_seam(tmp_path: Path) -> None:
    src = """
system PyStyle:
  dof: 1
  error E_BAD = "BAD_INPUT"
  entity Item:
    id: UUID
    qty: Int
    unique (qty) where qty > 0
    invariant order_ok pairwise (a, b): a.qty <= b.qty
  type Ev = | Ping(n: Int) | Halt
  def score(e: Ev) -> Int:
    match e { Ping(n) => n, Halt => 0 }
  stitch S:
    Ping(n: Int)
    Halt()
  abstract contract AbsOp(x: Int):
    requires x >= 0
    dof: 1
    outcomes: done, fail
  contract Do(x: Int):
    guarantee: Atomic
    idempotency: x
    dof: open
    outcomes: done, fail
    onExecute:
      ensure x >= 0 else reject(E_BAD)
  seam Ingress(n: Int) binds S:
    on stitch (ev):
      match ev:
        Ping(k):
          ensure k >= 0 else reject(E_BAD)
          invoke Do(x: k)
        Halt():
          let done = 1
  surface Theme: CSS:
    path: "theme.css"
  view DoView binds Do:
    layout: Stack
    style: Theme.base
    input x:
      label: "X"
    onOutcome(done):
      label: "Done"

transition Up(from: PyStyle, to: PyStyle):
  onMigrate:
    for each Item i:
      i.qty = i.qty + 1
"""
    src_file = tmp_path / "pystyle.lx"
    src_file.write_text(src, encoding="utf-8")
    py_prog = _python_parse_and_maybe_desugar(src, desugar=True)
    rc, rs_out = rust_full_summary(src_file, desugar=True)
    assert rc == 0, rs_out
    assert rs_out == python_full_summary(py_prog)


@needs_native
def test_r1c_guard_forbids_patch_and_pairwise_rejects_dup_var(tmp_path: Path) -> None:
    guard_patch = """
system S {
  guard Bad() {
    p = patch { py "return 1" }
  }
  contract Run() {
    guarantee: Atomic
    onExecute {
      ensure true else reject("OK")
    }
  }
}
"""
    gp_file = tmp_path / "guard_patch.lx"
    gp_file.write_text(guard_patch, encoding="utf-8")
    rc, rs_err = rust_full_summary(gp_file, desugar=True)
    assert rc == 2
    assert rs_err["error"]["code"] == "LXR006"

    dup_pair = """
system S {
  entity E {
    id: UUID
    x: Int
    invariant bad pairwise (a, a): a.x >= 0
  }
}
"""
    dp_file = tmp_path / "dup_pair.lx"
    dp_file.write_text(dup_pair, encoding="utf-8")
    rc2, rs_err2 = rust_full_summary(dp_file)
    assert rc2 == 2
    assert rs_err2["error"]["code"] == "LXP001"


@needs_native
def test_r1c_multifile_project_merges_full_declarations(tmp_path: Path) -> None:
    (tmp_path / "part.lx").write_text(
        """
system App {
  surface Theme: CSS {
    path: "a.css"
  }
  fabric Worker (python) from "./w.py" timeout 1500 {
    fn work(x: Int) -> Int
  }
  import patch Fix {
    py "def f(): return 1"
  }
}
""",
        encoding="utf-8",
    )
    (tmp_path / "main.lx").write_text(
        """
import "./part.lx"
system App {
  dof: open
  abstract contract Abs(x: Int) {
    requires x >= 0
    dof: 1
    outcomes: ok
  }
  entity Item { id: UUID }
  contract Run(x: Int) {
    guarantee: Atomic
    idempotency: x
    onExecute {
      ensure x >= 0 else reject("NEG")
    }
  }
  view ItemView binds Run {
    layout: Card
    action Go {
      label: "Go"
    }
  }
}
""",
        encoding="utf-8",
    )
    from skylang.project import load_project

    py_proj = load_project(tmp_path)
    rc, rs_out = rust_full_summary(tmp_path, project=True)
    assert rc == 0, rs_out
    py_out = python_full_summary(py_proj.program)
    # Python load_project resolves fabric.path to an absolute path while Rust preserves
    # the module-declared relative path.
    assert Path(py_out["systems"][0]["fabrics"][0]["path"]) == (tmp_path / "w.py").resolve()
    assert rs_out["systems"][0]["fabrics"][0]["path"] == "./w.py"
    py_out["systems"][0]["fabrics"][0]["path"] = rs_out["systems"][0]["fabrics"][0]["path"]
    assert rs_out == py_out
