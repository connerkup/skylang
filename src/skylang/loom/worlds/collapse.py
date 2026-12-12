"""Deterministic world-collapse protocol (`skylang collapse`, `v1.0-2`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from skylang.loom.ast.nodes import (
    AssignmentStatement,
    ConstructStatement,
    EnsureStatement,
    IfStatement,
    LetStatement,
    LookupStatement,
    OutcomeStatement,
    Program,
    ReturnStatement,
    SaveStatement,
    SetStatement,
    Statement,
    WhereStatement,
    WhileStatement,
)
from skylang.loom.compile import compile_source
from skylang.loom.ir.transition import expression_to_source
from skylang.loom.parser import parse_source
from skylang.loom.worlds.enumerate import WorldEnumerationReport, enumerate_system_worlds
from skylang.loom.worlds.refinement import RefinementReport, verify_refinement


@dataclass
class CollapsePlan:
    spec_system: str
    dof_spec: Any
    has_empty: bool
    open_scopes: List[Dict[str, Any]] = field(default_factory=list)
    conflicts: List[Dict[str, Any]] = field(default_factory=list)
    suggested_defaults: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "spec_system": self.spec_system,
            "dof_spec": self.dof_spec,
            "has_empty": self.has_empty,
            "open_scopes": list(self.open_scopes),
            "conflicts": list(self.conflicts),
            "suggested_defaults": dict(self.suggested_defaults),
        }


@dataclass
class CollapseResult:
    ok: bool
    spec_system: str
    impl_system: str
    mode: str
    source_lx: str
    compile_halted: bool = False
    refinement_passed: bool = False
    diagnostics: List[Dict[str, Any]] = field(default_factory=list)
    refinement_failures: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "spec_system": self.spec_system,
            "impl_system": self.impl_system,
            "mode": self.mode,
            "source_lx": self.source_lx,
            "compile_halted": self.compile_halted,
            "refinement_passed": self.refinement_passed,
            "diagnostics": list(self.diagnostics),
            "refinement_failures": list(self.refinement_failures),
        }


def build_collapse_plan(program: Program, max_worlds: int = 8) -> CollapsePlan:
    enum_rep: WorldEnumerationReport = enumerate_system_worlds(program, max_worlds=max_worlds)
    sys0 = program.first_system() if program.systems else None
    sys_name = sys0.name if sys0 else enum_rep.system
    sys_dof = getattr(sys0, "dof_spec", None) if sys0 else None

    open_scopes: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    suggested_pins: Dict[str, Dict[str, Any]] = {}
    suggested_abs: Dict[str, Dict[str, Any]] = {}

    for sc in enum_rep.scopes:
        if sc.status == "empty":
            conflicts.append(sc.as_dict())
            continue
        is_open = (
            sc.declared_dof == "open"
            or sc.witness_count > 1
            or sc.kind == "abstract_contract"
            or sc.status in {"open", "finite"}
        )
        if is_open:
            open_scopes.append(sc.as_dict())
        if sc.witnesses:
            short = sc.scope.split("/")[-1]
            if sc.kind == "contract":
                w0 = sc.witnesses[0]
                pins = {k[len("param_"):]: v for k, v in w0.items() if k.startswith("param_") and not k.endswith("_pre")}
                if pins:
                    suggested_pins[short] = pins
            elif sc.kind == "abstract_contract":
                suggested_abs[short] = {"strategy": "default"}

    return CollapsePlan(
        spec_system=sys_name,
        dof_spec=sys_dof if sys_dof is not None else 1,
        has_empty=enum_rep.has_empty,
        open_scopes=open_scopes,
        conflicts=conflicts,
        suggested_defaults={"pins": suggested_pins, "abstract_contracts": suggested_abs},
    )


def _render_stmt(stmt: Statement, indent: str = "      ") -> List[str]:
    if isinstance(stmt, LookupStatement):
        return [f'{indent}{stmt.binding} = {stmt.store}.get({stmt.entity}, {expression_to_source(stmt.key)}) else reject("{stmt.reject_code}")']
    if isinstance(stmt, EnsureStatement):
        return [f'{indent}ensure {expression_to_source(stmt.condition)} else reject("{stmt.reject_code}")']
    if isinstance(stmt, LetStatement):
        tann = f": {stmt.type_ref}" if stmt.type_ref else ""
        return [f"{indent}let {stmt.binding}{tann} = {expression_to_source(stmt.value)}"]
    if isinstance(stmt, AssignmentStatement):
        return [f"{indent}{expression_to_source(stmt.target)} {stmt.op} {expression_to_source(stmt.value)}"]
    if isinstance(stmt, SetStatement):
        return [f"{indent}set {stmt.target} {stmt.op} {expression_to_source(stmt.value)}"]
    if isinstance(stmt, ConstructStatement):
        f_str = ", ".join(f"{k}: {expression_to_source(v)}" for k, v in stmt.fields.items())
        return [f"{indent}{stmt.binding} = {stmt.entity}({f_str})"]
    if isinstance(stmt, SaveStatement):
        return [f"{indent}{stmt.store}.save({', '.join(expression_to_source(v) for v in stmt.values)})"]
    if isinstance(stmt, OutcomeStatement):
        return [f"{indent}outcome {stmt.name}"]
    if isinstance(stmt, ReturnStatement):
        return [f"{indent}return {expression_to_source(stmt.value)}" if stmt.value is not None else f"{indent}return"]
    if isinstance(stmt, IfStatement):
        out = [f"{indent}if {expression_to_source(stmt.condition)} {{"]
        for s in stmt.then_body:
            out.extend(_render_stmt(s, indent + "  "))
        if stmt.else_body:
            out.append(f"{indent}}} else {{")
            for s in stmt.else_body:
                out.extend(_render_stmt(s, indent + "  "))
        out.append(f"{indent}}}")
        return out
    if isinstance(stmt, WhileStatement):
        inv = " && ".join(expression_to_source(i) for i in stmt.invariants)
        dec = f" decreases {expression_to_source(stmt.decreases)}" if stmt.decreases is not None else ""
        out = [f"{indent}while {expression_to_source(stmt.condition)} invariant {inv}{dec} {{"]
        for s in stmt.body:
            out.extend(_render_stmt(s, indent + "  "))
        out.append(f"{indent}}}")
        return out
    raise ValueError(f"collapse cannot render statement {type(stmt).__name__}")


def _format_type(tname: str, args: List[str]) -> str:
    if not args:
        return tname
    return f"{tname}({', '.join(args)})"


def collapse_program(
    program: Program,
    *,
    mode: str = "defaults",
    choices: Optional[Dict[str, Any]] = None,
    impl_name: Optional[str] = None,
) -> CollapseResult:
    if not program.systems:
        return CollapseResult(ok=False, spec_system="", impl_system="", mode=mode, source_lx="", diagnostics=[{"code": "LXD002", "message": "no system found"}])
    spec = program.first_system()
    target_impl = impl_name or f"{spec.name}Collapsed"
    choices = choices or {}
    pins_map: Dict[str, Dict[str, Any]] = dict(choices.get("pins") or {})
    abs_map: Dict[str, Dict[str, Any]] = dict(choices.get("abstract_contracts") or {})

    lines: List[str] = [f"system {target_impl} refines {spec.name} {{", "  dof: 1"]
    for rf in getattr(spec, "refinements", []):
        lines.append(f"  refine {rf.name}: {rf.base_type} where {expression_to_source(rf.predicate)}")
    for e in spec.entities:
        lines.append(f"  entity {e.name} {{")
        for f in e.fields:
            lines.append(f"    {f.name}: {_format_type(f.type_name, list(f.type_args))}")
        for u in getattr(e, "uniques", []):
            lines.append(f"    unique({', '.join(u.fields)})")
        for inv in e.invariants:
            lines.append(f"    invariant {inv.name}: {expression_to_source(inv.expression)}")
        lines.append("  }")
    for st in getattr(spec, "stores", []):
        lines.append(f"  store {st.name}: {st.kind}<{', '.join(st.entities)}>")
    for pol in getattr(spec, "policies", []):
        lines.append(f"  policy {pol.name} on {pol.entity}: {expression_to_source(pol.expression)}")

    for c in spec.contracts:
        pstr = ", ".join(f"{p.name}: {_format_type(p.type_name, list(p.type_args))}" for p in c.params)
        lines.append(f"  contract {c.name}({pstr}) {{")
        c_dof = getattr(c, "dof_spec", None)
        c_outs = list(getattr(c, "outcomes", []))
        if isinstance(c_dof, int) and c_dof >= 1 and c_outs:
            lines.append(f"    dof: {c_dof}")
            lines.append(f"    outcomes: {', '.join(c_outs)}")
        else:
            lines.append("    dof: 1")
        for g in c.guarantees:
            lines.append(f"    guarantee: {g}")
        if c.idempotency:
            lines.append(f"    idempotency: {c.idempotency}")
        lines.append("    onExecute {")
        for k, v in pins_map.get(c.name, {}).items():
            v_lit = f'"{v}"' if isinstance(v, str) and not v.lstrip("-").isdigit() and v not in {"true", "false"} else str(v)
            lines.append(f'      ensure {k} == {v_lit} else reject("COLLAPSE_PIN")')
        for stmt in c.body:
            lines.extend(_render_stmt(stmt))
        lines.append("    }")
        lines.append("  }")

    for ac in getattr(spec, "abstract_contracts", []):
        pstr = ", ".join(f"{p.name}: {_format_type(p.type_name, list(p.type_args))}" for p in ac.params)
        lines.append(f"  contract {ac.name}({pstr}) {{")
        lines.append("    dof: 1")
        lines.append("    guarantee: Atomic")
        lines.append("    onExecute {")
        for req in getattr(ac, "requires", []):
            lines.append(f'      ensure {expression_to_source(req)} else reject("REQ_FAIL")')
        for k, v in abs_map.get(ac.name, {}).get("pins", {}).items():
            v_lit = f'"{v}"' if isinstance(v, str) and not v.lstrip("-").isdigit() and v not in {"true", "false"} else str(v)
            lines.append(f'      ensure {k} == {v_lit} else reject("COLLAPSE_PIN")')
        for raw_ln in abs_map.get(ac.name, {}).get("body_lines", []):
            lines.append(f"      {raw_ln}")
        lines.append("    }")
        lines.append("  }")

    lines.append("}")
    src = "\n".join(lines) + "\n"

    comp = compile_source(src, run_surfaces=False, use_cache=False)
    if comp.halted:
        return CollapseResult(
            ok=False,
            spec_system=spec.name,
            impl_system=target_impl,
            mode=mode,
            source_lx=src,
            compile_halted=True,
            refinement_passed=False,
            diagnostics=list(comp.diagnostics),
        )
    impl_prog = parse_source(src)
    ref: RefinementReport = verify_refinement(program, impl_prog)
    return CollapseResult(
        ok=ref.passed,
        spec_system=spec.name,
        impl_system=target_impl,
        mode=mode,
        source_lx=src,
        compile_halted=False,
        refinement_passed=ref.passed,
        diagnostics=[],
        refinement_failures=[f.as_dict() for f in ref.failures],
    )
