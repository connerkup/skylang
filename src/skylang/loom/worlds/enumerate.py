"""Z3 AllSAT logical-world witness enumeration (`skylang worlds`, `v0.7`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import z3

from skylang.loom.ast.nodes import Program, System
from skylang.loom.ir.transition import inline_defs_in_program, lower_program
from skylang.loom.verify.smt import _Z3_LOCK
from skylang.loom.verify.symbolic import (
    SymbolicUnsupported,
    _enum_values,
    encode_contract_world,
    invariant_expr,
    symbolic_alloc,
    z3_expr,
)


@dataclass
class WorldScopeSummary:
    scope: str
    kind: str  # "entity" | "contract" | "abstract_contract"
    status: str  # "empty" | "singleton" | "finite" | "open" | "unsupported"
    witness_count: int
    declared_dof: Any = None
    declared_outcomes: List[str] = field(default_factory=list)
    free_dimensions: List[str] = field(default_factory=list)
    witnesses: List[Dict[str, str]] = field(default_factory=list)
    notes: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "scope": self.scope,
            "kind": self.kind,
            "status": self.status,
            "witness_count": self.witness_count,
            "declared_dof": self.declared_dof,
            "declared_outcomes": list(self.declared_outcomes),
            "free_dimensions": list(self.free_dimensions),
            "witnesses": list(self.witnesses),
            "notes": self.notes,
        }


@dataclass
class WorldEnumerationReport:
    system: str
    max_worlds: int
    scopes: List[WorldScopeSummary] = field(default_factory=list)
    has_empty: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "system": self.system,
            "max_worlds": self.max_worlds,
            "has_empty": self.has_empty,
            "scopes": [s.as_dict() for s in self.scopes],
        }


def _collect_scalar_syms(val: Any, prefix: str, out: Dict[str, z3.ExprRef]) -> None:
    if isinstance(val, z3.ExprRef):
        out[prefix] = val
    elif isinstance(val, dict):
        for k in sorted(val.keys()):
            _collect_scalar_syms(val[k], f"{prefix}.{k}", out)


def _allsat_enumerate(
    premises: List[z3.BoolRef],
    tracked: Dict[str, z3.ExprRef],
    max_worlds: int,
) -> tuple[str, List[Dict[str, str]], List[str]]:
    solver = z3.Solver()
    solver.set(timeout=10_000)
    if premises:
        solver.add(*premises)

    witnesses: List[Dict[str, str]] = []
    seen_values: Dict[str, set[str]] = {k: set() for k in tracked}

    limit = max(1, max_worlds)
    while len(witnesses) <= limit:
        res = solver.check()
        if res == z3.unsat:
            break
        if res != z3.sat:
            return "open", witnesses, []
        model = solver.model()
        w: Dict[str, str] = {}
        block_terms: List[z3.BoolRef] = []
        for name, sym in tracked.items():
            ev = model.eval(sym, model_completion=True)
            sval = str(ev)
            w[name] = sval
            seen_values[name].add(sval)
            block_terms.append(sym != ev)
        if len(witnesses) < limit:
            witnesses.append(w)
        else:
            # Witness #(limit+1) proves more than max_worlds exist -> open
            free_dims = [k for k, vals in seen_values.items() if len(vals) > 1]
            return "open", witnesses, free_dims
        if not block_terms:
            break
        solver.add(z3.Or(block_terms))

    if not witnesses:
        return "empty", [], []
    if len(witnesses) == 1:
        return "singleton", witnesses, []
    free_dims = [k for k, vals in seen_values.items() if len(vals) > 1]
    return "finite", witnesses, free_dims


def enumerate_system_worlds(
    program: Program,
    *,
    system_name: Optional[str] = None,
    max_worlds: int = 8,
) -> WorldEnumerationReport:
    with _Z3_LOCK:
        return _enumerate_system_worlds_impl(
            program, system_name=system_name, max_worlds=max_worlds
        )


def _enumerate_system_worlds_impl(
    program: Program,
    *,
    system_name: Optional[str] = None,
    max_worlds: int = 8,
) -> WorldEnumerationReport:
    import copy

    program = copy.deepcopy(program)
    inline_defs_in_program(program)
    sys0: System = (
        next((s for s in program.systems if s.name == system_name), program.systems[0])
        if system_name
        else program.first_system()
    )
    report = WorldEnumerationReport(system=sys0.name, max_worlds=max_worlds)
    all_enums = _enum_values(sys0)
    recs = {r.name: r for r in getattr(sys0, "records", [])}
    princs = {p.name: p for p in getattr(sys0, "principals", [])}
    ents = {e.name: e for e in sys0.entities}
    refs = {r.name: r for r in getattr(sys0, "refinements", [])}

    # 1. Entities
    for ent in sys0.entities:
        try:
            esyms: Dict[str, Any] = {}
            prems: List[z3.BoolRef] = []
            for f in ent.fields:
                sym, _fr, fprems = symbolic_alloc(
                    f.name,
                    f.type_name,
                    records=recs,
                    principals=princs,
                    entities=ents,
                    refinements=refs,
                    type_args=f.type_args,
                )
                esyms[f.name] = sym
                prems.extend(fprems)
            for inv in ent.invariants:
                if getattr(inv, "scope", None) == "pairwise":
                    continue
                prems.append(invariant_expr(inv.expression, ent.name, {}, {ent.name: esyms}, all_enums, {}))
            tracked: Dict[str, z3.ExprRef] = {}
            for fn, sv in esyms.items():
                _collect_scalar_syms(sv, fn, tracked)
            status, witnesses, free_dims = _allsat_enumerate(prems, tracked, max_worlds)
            if status == "empty":
                report.has_empty = True
            report.scopes.append(
                WorldScopeSummary(
                    scope=f"{sys0.name}.{ent.name}",
                    kind="entity",
                    status=status,
                    witness_count=len(witnesses),
                    declared_dof=getattr(sys0, "dof_spec", None),
                    free_dimensions=free_dims,
                    witnesses=witnesses,
                )
            )
        except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception) as exc:
            report.scopes.append(
                WorldScopeSummary(
                    scope=f"{sys0.name}.{ent.name}",
                    kind="entity",
                    status="unsupported",
                    witness_count=0,
                    notes=str(exc),
                )
            )

    # 2. Concrete contracts
    ir_prog = lower_program(program)
    c_by_name = {c.name: c for c in sys0.contracts}
    for tr in ir_prog.transitions:
        if tr.system != sys0.name:
            continue
        c = c_by_name.get(tr.contract)
        try:
            enc = encode_contract_world(program, tr)
            tracked = {}
            for pname, psym in enc.param_symbols.items():
                _collect_scalar_syms(psym, pname, tracked)
            status, witnesses, free_dims = _allsat_enumerate(enc.premises, tracked, max_worlds)
            if status == "empty":
                report.has_empty = True
            report.scopes.append(
                WorldScopeSummary(
                    scope=f"{sys0.name}/{tr.contract}",
                    kind="contract",
                    status=status,
                    witness_count=len(witnesses),
                    declared_dof=getattr(c, "dof_spec", None) if c else None,
                    declared_outcomes=list(getattr(c, "outcomes", [])) if c else [],
                    free_dimensions=free_dims,
                    witnesses=witnesses,
                )
            )
        except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception) as exc:
            report.scopes.append(
                WorldScopeSummary(
                    scope=f"{sys0.name}/{tr.contract}",
                    kind="contract",
                    status="unsupported",
                    witness_count=0,
                    notes=str(exc),
                )
            )

    # 3. Abstract contracts
    for ac in getattr(sys0, "abstract_contracts", []):
        try:
            psyms: Dict[str, Any] = {}
            prems = []
            for p in ac.params:
                sym, _fr, pprems = symbolic_alloc(
                    p.name,
                    p.type_name,
                    records=recs,
                    principals=princs,
                    entities=ents,
                    refinements=refs,
                    type_args=getattr(p, "type_args", None),
                )
                psyms[p.name] = sym
                prems.extend(pprems)
            for req in ac.requires:
                prems.append(z3_expr(req, psyms, {}, all_enums, {}, records=recs))
            for ens in ac.ensures:
                prems.append(z3_expr(ens, psyms, {}, all_enums, {}, records=recs))
            tracked = {}
            for pname, psym in psyms.items():
                _collect_scalar_syms(psym, pname, tracked)
            status, witnesses, free_dims = _allsat_enumerate(prems, tracked, max_worlds)
            if status == "empty":
                report.has_empty = True
            report.scopes.append(
                WorldScopeSummary(
                    scope=f"{sys0.name}/{ac.name}",
                    kind="abstract_contract",
                    status=status,
                    witness_count=len(witnesses),
                    declared_dof=getattr(ac, "dof_spec", None),
                    declared_outcomes=list(getattr(ac, "outcomes", [])),
                    free_dimensions=free_dims,
                    witnesses=witnesses,
                )
            )
        except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception) as exc:
            report.scopes.append(
                WorldScopeSummary(
                    scope=f"{sys0.name}/{ac.name}",
                    kind="abstract_contract",
                    status="unsupported",
                    witness_count=0,
                    notes=str(exc),
                )
            )

    return report
