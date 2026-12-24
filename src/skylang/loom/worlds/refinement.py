"""Spec-vs-Realization Z3 refinement prover (`LXD001`).

Proves that a realization system (`impl`) strictly refines a higher-DoF
specification system (`spec`):
  1. `impl.refines` matches `spec.name` (when declared);
  2. `impl` itself passes `verify_program`;
  3. DoF envelope does not widen (`impl.dof_spec <= spec.dof_spec`);
  4. Every spec entity exists in `impl` with compatible fields and `impl => spec`
     for all entity invariants and field refinements;
  5. Every concrete contract in `spec` exists in `impl` and its `WorldDiff` under
     `CONTRACT_BASELINE` is `EQUIVALENT` or `NARROWED`;
  6. Every `abstract contract` in `spec` has a matching concrete contract in
     `impl` whose accept-path premises entail every `requires` (over params +
     pre-state) and `ensures` (over params + post-state) clause.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import z3

from skylang.loom.ast.nodes import Program, System
from skylang.loom.ir.transition import expression_to_source, inline_defs_in_program, lower_program
from skylang.loom.verify.smt import _Z3_LOCK, verify_program
from skylang.loom.verify.symbolic import (
    SymbolicUnsupported,
    _enum_values,
    encode_contract_world,
    invariant_expr,
    model_assignment,
    symbolic_alloc,
    z3_expr,
)
from skylang.loom.worlds.compare import compare_encodings
from skylang.loom.worlds.model import RevisionRelation
from skylang.loom.worlds.profiles import CONTRACT_BASELINE


@dataclass
class RefinementFailure:
    code: str
    scope: str
    message: str
    counterexample: Dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "scope": self.scope,
            "message": self.message,
            "counterexample": dict(self.counterexample),
        }


@dataclass
class RefinementReport:
    spec_system: str
    impl_system: str
    passed: bool
    spec_dof: Any = None
    impl_dof: Any = None
    checks: List[Dict[str, Any]] = field(default_factory=list)
    failures: List[RefinementFailure] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "spec_system": self.spec_system,
            "impl_system": self.impl_system,
            "passed": self.passed,
            "spec_dof": self.spec_dof,
            "impl_dof": self.impl_dof,
            "checks": list(self.checks),
            "failures": [f.as_dict() for f in self.failures],
        }


def _select_system(program: Program, name: Optional[str], role: str) -> System:
    if name is not None:
        for sys in program.systems:
            if sys.name == name:
                return sys
        raise ValueError(f"{role} system {name!r} not found")
    if len(program.systems) != 1:
        raise ValueError(f"{role} program has {len(program.systems)} systems; specify system name")
    return program.systems[0]


def _base_type(type_name: str, refs: Dict[str, Any]) -> str:
    seen: set[str] = set()
    cur = type_name
    while cur in refs and cur not in seen:
        seen.add(cur)
        cur = refs[cur].base_type
    return cur


def _types_compatible(spec_t: str, spec_refs: Dict[str, Any], impl_t: str, impl_refs: Dict[str, Any]) -> bool:
    if spec_t == impl_t:
        return True
    return _base_type(spec_t, spec_refs) == _base_type(impl_t, impl_refs)


def _check_not_entailed(premises: List[z3.BoolRef], target: z3.BoolRef) -> tuple[str, Dict[str, str]]:
    solver = z3.Solver()
    solver.set(timeout=10_000)
    if premises:
        solver.add(*premises)
    solver.add(z3.Not(target))
    res = solver.check()
    if res == z3.unsat:
        return "unsat", {}
    if res == z3.sat:
        return "sat", model_assignment(solver.model())
    return "unknown", {"reason": solver.reason_unknown()}


def verify_refinement(
    spec_program: Program,
    impl_program: Program,
    *,
    spec_system: Optional[str] = None,
    impl_system: Optional[str] = None,
) -> RefinementReport:
    with _Z3_LOCK:
        return _verify_refinement_impl(
            spec_program,
            impl_program,
            spec_system=spec_system,
            impl_system=impl_system,
        )


def _verify_refinement_impl(
    spec_program: Program,
    impl_program: Program,
    *,
    spec_system: Optional[str] = None,
    impl_system: Optional[str] = None,
) -> RefinementReport:
    import copy

    spec_program = copy.deepcopy(spec_program)
    impl_program = copy.deepcopy(impl_program)
    inline_defs_in_program(spec_program)
    inline_defs_in_program(impl_program)
    spec_sys = _select_system(spec_program, spec_system, "spec")
    impl_sys = _select_system(impl_program, impl_system, "impl")

    report = RefinementReport(
        spec_system=spec_sys.name,
        impl_system=impl_sys.name,
        passed=True,
        spec_dof=getattr(spec_sys, "dof_spec", None),
        impl_dof=getattr(impl_sys, "dof_spec", None),
    )

    def _fail(scope: str, message: str, counterexample: Optional[Dict[str, str]] = None) -> None:
        report.passed = False
        report.failures.append(
            RefinementFailure(
                code="LXD001",
                scope=scope,
                message=message,
                counterexample=counterexample or {},
            )
        )

    # 1. refines header match
    declared_refines = getattr(impl_sys, "refines", None)
    if declared_refines is not None and declared_refines != spec_sys.name:
        _fail(
            "system.refines",
            f"system {impl_sys.name} declares refines {declared_refines!r}, expected {spec_sys.name!r}",
        )

    # 2. realization itself must verify cleanly
    impl_verify = verify_program(impl_program)
    if not impl_verify.passed:
        failed_obs = [o for o in impl_verify.obligations if o.status != "unsat"]
        summary = failed_obs[0].invariant if failed_obs else "verify_program failed"
        _fail(
            "impl.verify",
            f"realization {impl_sys.name} failed verification ({summary})",
            counterexample=failed_obs[0].counterexample if failed_obs else {},
        )
        return report

    # 3. DoF envelope monotonicity
    s_dof = getattr(spec_sys, "dof_spec", None)
    i_dof = getattr(impl_sys, "dof_spec", None)
    if isinstance(s_dof, int):
        if i_dof == "open" or (isinstance(i_dof, int) and i_dof > s_dof):
            _fail(
                "system.dof",
                f"realization dof {i_dof!r} widens spec dof envelope {s_dof!r}",
            )
    report.checks.append({"scope": "system.dof", "status": "passed" if report.passed else "failed"})

    spec_refs = {r.name: r for r in getattr(spec_sys, "refinements", [])}
    impl_refs = {r.name: r for r in getattr(impl_sys, "refinements", [])}
    spec_ents = {e.name: e for e in spec_sys.entities}
    impl_ents = {e.name: e for e in impl_sys.entities}
    impl_recs = {r.name: r for r in getattr(impl_sys, "records", [])}
    impl_princs = {p.name: p for p in getattr(impl_sys, "principals", [])}
    all_enums = _enum_values(spec_sys) | _enum_values(impl_sys)

    # 4. Entity invariant entailment (impl => spec)
    for ent_name, spec_ent in spec_ents.items():
        if ent_name not in impl_ents:
            _fail(f"entity.{ent_name}", f"realization omits spec entity {ent_name}")
            continue
        impl_ent = impl_ents[ent_name]
        impl_field_map = {f.name: f for f in impl_ent.fields}
        missing_or_incompat = False
        for sf in spec_ent.fields:
            if sf.name not in impl_field_map:
                _fail(f"entity.{ent_name}.{sf.name}", f"realization entity {ent_name} omits field {sf.name}")
                missing_or_incompat = True
            elif not _types_compatible(sf.type_name, spec_refs, impl_field_map[sf.name].type_name, impl_refs):
                _fail(
                    f"entity.{ent_name}.{sf.name}",
                    f"incompatible field type for {ent_name}.{sf.name}: spec {sf.type_name} vs impl {impl_field_map[sf.name].type_name}",
                )
                missing_or_incompat = True
        if missing_or_incompat:
            continue

        try:
            impl_syms: Dict[str, Any] = {}
            impl_prems: List[z3.BoolRef] = []
            for f in impl_ent.fields:
                sym, _fr, prems = symbolic_alloc(
                    f"ref_{ent_name}_{f.name}",
                    f.type_name,
                    records=impl_recs,
                    principals=impl_princs,
                    entities=impl_ents,
                    refinements=impl_refs,
                    type_args=f.type_args,
                )
                impl_syms[f.name] = sym
                impl_prems.extend(prems)
            for inv in impl_ent.invariants:
                if getattr(inv, "scope", None) == "pairwise":
                    continue
                impl_prems.append(
                    invariant_expr(inv.expression, ent_name, {}, {ent_name: impl_syms}, all_enums, {})
                )

            # Every spec invariant must be entailed
            spec_pairwise = [
                sinv for sinv in spec_ent.invariants if getattr(sinv, "scope", None) == "pairwise"
            ]
            for sinv in spec_ent.invariants:
                if getattr(sinv, "scope", None) == "pairwise":
                    continue
                target = invariant_expr(sinv.expression, ent_name, {}, {ent_name: impl_syms}, all_enums, {})
                status, witness = _check_not_entailed(impl_prems, target)
                if status != "unsat":
                    _fail(
                        f"entity.{ent_name}.{sinv.name}",
                        f"realization of {ent_name} does not entail spec invariant {sinv.name}",
                        counterexample=witness,
                    )
                else:
                    report.checks.append({"scope": f"entity.{ent_name}.{sinv.name}", "status": "passed"})
            if spec_pairwise:
                pair_rows: list[dict] = []
                pair_prems: list = []
                for idx_r in (0, 1):
                    r_syms: dict = {}
                    for f in impl_ent.fields:
                        sym, _fr, prems = symbolic_alloc(
                            f"ref_pair_{ent_name}_{idx_r}_{f.name}",
                            f.type_name,
                            records=impl_recs,
                            principals=impl_princs,
                            entities=impl_ents,
                            refinements=impl_refs,
                            type_args=f.type_args,
                        )
                        r_syms[f.name] = sym
                        pair_prems.extend(prems)
                    for inv in impl_ent.invariants:
                        if getattr(inv, "scope", None) is not None:
                            continue
                        pair_prems.append(
                            invariant_expr(inv.expression, ent_name, {}, {ent_name: r_syms}, all_enums, {})
                        )
                    pair_rows.append(r_syms)
                if "id" in pair_rows[0] and "id" in pair_rows[1]:
                    pair_prems.append(pair_rows[0]["id"] != pair_rows[1]["id"])
                for inv in impl_ent.invariants:
                    if getattr(inv, "scope", None) == "pairwise" and getattr(inv, "pairwise_vars", None):
                        va, vb = inv.pairwise_vars
                        pair_prems.append(
                            z3_expr(
                                inv.expression,
                                {va: pair_rows[0], vb: pair_rows[1]},
                                {va: pair_rows[0], vb: pair_rows[1]},
                                all_enums,
                                {},
                            )
                        )
                        pair_prems.append(
                            z3_expr(
                                inv.expression,
                                {va: pair_rows[1], vb: pair_rows[0]},
                                {va: pair_rows[1], vb: pair_rows[0]},
                                all_enums,
                                {},
                            )
                        )
                for sinv in spec_pairwise:
                    if not getattr(sinv, "pairwise_vars", None):
                        continue
                    va, vb = sinv.pairwise_vars
                    target = z3_expr(
                        sinv.expression,
                        {va: pair_rows[0], vb: pair_rows[1]},
                        {va: pair_rows[0], vb: pair_rows[1]},
                        all_enums,
                        {},
                    )
                    status, witness = _check_not_entailed(pair_prems, target)
                    if status != "unsat":
                        _fail(
                            f"entity.{ent_name}.{sinv.name}",
                            f"realization of {ent_name} does not entail spec pairwise invariant {sinv.name}",
                            counterexample=witness,
                        )
                    else:
                        report.checks.append({"scope": f"entity.{ent_name}.{sinv.name}", "status": "passed"})

            # Every spec field refinement predicate must be entailed
            for sf in spec_ent.fields:
                if sf.type_name in spec_refs:
                    ref_decl = spec_refs[sf.type_name]
                    if ref_decl.predicate is not None:
                        target = z3_expr(
                            ref_decl.predicate,
                            {"self": impl_syms[sf.name]},
                            {},
                            all_enums,
                            {},
                        )
                        status, witness = _check_not_entailed(impl_prems, target)
                        if status != "unsat":
                            _fail(
                                f"entity.{ent_name}.{sf.name}",
                                f"realization of {ent_name}.{sf.name} does not entail refinement {sf.type_name}",
                                counterexample=witness,
                            )
                        else:
                            report.checks.append({"scope": f"entity.{ent_name}.{sf.name}.refinement", "status": "passed"})
        except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception) as exc:
            _fail(f"entity.{ent_name}", f"cannot verify entity refinement for {ent_name}: {exc}")

    # 5. Concrete contract refinement via WorldDiff
    spec_ir = lower_program(spec_program)
    impl_ir = lower_program(impl_program)
    spec_trans = {t.contract: t for t in spec_ir.transitions if t.system == spec_sys.name}
    impl_trans = {t.contract: t for t in impl_ir.transitions if t.system == impl_sys.name}

    for cname, s_tr in spec_trans.items():
        if cname not in impl_trans:
            _fail(f"contract.{cname}", f"realization omits concrete spec contract {cname}")
            continue
        i_tr = impl_trans[cname]
        try:
            s_enc = encode_contract_world(spec_program, s_tr)
            i_enc = encode_contract_world(impl_program, i_tr)
            # Align system name on encoding so compare_encodings compares behavior across renamed systems
            s_enc.system = i_enc.system
            wres = compare_encodings(s_enc, i_enc, CONTRACT_BASELINE)
            if not wres.adjudicable or wres.relation not in {RevisionRelation.EQUIVALENT, RevisionRelation.NARROWED}:
                witness = wres.witnesses[0].assignment if wres.witnesses and isinstance(wres.witnesses[0].assignment, dict) else {}
                rel_s = wres.relation.value if wres.relation else "non_adjudicable"
                _fail(
                    f"contract.{cname}",
                    f"concrete contract {cname} is {rel_s}, expected EQUIVALENT or NARROWED",
                    counterexample={str(k): str(v) for k, v in witness.items()},
                )
            else:
                report.checks.append({"scope": f"contract.{cname}", "relation": wres.relation.value, "status": "passed"})
        except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception) as exc:
            _fail(f"contract.{cname}", f"cannot compare contract {cname}: {exc}")

    # 6. Abstract contract realization
    impl_contracts = {c.name: c for c in impl_sys.contracts}
    for abs_c in getattr(spec_sys, "abstract_contracts", []):
        if abs_c.name not in impl_contracts:
            _fail(f"abstract_contract.{abs_c.name}", f"realization omits abstract contract {abs_c.name}")
            continue
        impl_c = impl_contracts[abs_c.name]
        if [p.name for p in abs_c.params] != [p.name for p in impl_c.params]:
            _fail(
                f"abstract_contract.{abs_c.name}",
                f"parameter names mismatch for {abs_c.name}: spec {[p.name for p in abs_c.params]} vs impl {[p.name for p in impl_c.params]}",
            )
            continue
        bad_param = False
        for sp, ip in zip(abs_c.params, impl_c.params):
            if not _types_compatible(sp.type_name, spec_refs, ip.type_name, impl_refs):
                _fail(
                    f"abstract_contract.{abs_c.name}.{sp.name}",
                    f"incompatible parameter type for {sp.name}: spec {sp.type_name} vs impl {ip.type_name}",
                )
                bad_param = True
        if bad_param:
            continue

        i_tr = impl_trans.get(abs_c.name)
        if i_tr is None:
            _fail(f"abstract_contract.{abs_c.name}", f"missing lowered transition for {abs_c.name}")
            continue
        try:
            i_enc = encode_contract_world(impl_program, i_tr)

            def _eval_clause(expr, entity_field_lists: Dict[str, List[Dict[str, Any]]]) -> z3.BoolRef:
                local_names = dict(i_enc.param_symbols)
                fields_map: Dict[str, Dict[str, Any]] = {}
                for ename, flist in entity_field_lists.items():
                    if len(flist) == 1:
                        local_names[ename] = flist[0]
                        fields_map[ename] = flist[0]
                return z3_expr(expr, local_names, fields_map, all_enums, {}, records=impl_recs)

            for idx_r, req in enumerate(abs_c.requires):
                req_z3 = _eval_clause(req, i_enc.pre_entity_fields)
                status, witness = _check_not_entailed(i_enc.premises, req_z3)
                if status != "unsat":
                    _fail(
                        f"abstract_contract.{abs_c.name}.requires#{idx_r}",
                        f"realization {impl_c.name} does not guarantee spec requires: {expression_to_source(req)}",
                        counterexample=witness,
                    )
                else:
                    report.checks.append({"scope": f"abstract_contract.{abs_c.name}.requires#{idx_r}", "status": "passed"})

            for idx_e, ens in enumerate(abs_c.ensures):
                ens_z3 = _eval_clause(ens, i_enc.post_entity_fields)
                status, witness = _check_not_entailed(i_enc.premises, ens_z3)
                if status != "unsat":
                    _fail(
                        f"abstract_contract.{abs_c.name}.ensures#{idx_e}",
                        f"realization {impl_c.name} violates spec ensures: {expression_to_source(ens)}",
                        counterexample=witness,
                    )
                else:
                    report.checks.append({"scope": f"abstract_contract.{abs_c.name}.ensures#{idx_e}", "status": "passed"})
        except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception) as exc:
            _fail(f"abstract_contract.{abs_c.name}", f"cannot verify realization of {abs_c.name}: {exc}")

    # 7. Outcome preservation (concrete & abstract contracts)
    spec_contracts = {c.name: c for c in spec_sys.contracts}
    for sc_name, sc in list(spec_contracts.items()) + [(ac.name, ac) for ac in getattr(spec_sys, "abstract_contracts", [])]:
        s_outs = list(getattr(sc, "outcomes", []))
        if not s_outs or sc_name not in impl_contracts:
            continue
        i_outs = list(getattr(impl_contracts[sc_name], "outcomes", []))
        if not i_outs:
            _fail(
                f"outcomes.{sc_name}",
                f"realization contract {sc_name} omits spec outcomes {s_outs}",
            )
        elif not set(i_outs).issubset(set(s_outs)):
            extra = sorted(set(i_outs) - set(s_outs))
            _fail(
                f"outcomes.{sc_name}",
                f"realization contract {sc_name} introduces undeclared outcome(s) {extra} not in spec {s_outs}",
            )
        else:
            report.checks.append({"scope": f"outcomes.{sc_name}", "status": "passed"})

    # 8. Seam & Stitch membrane preservation
    impl_stitches = {st.name: st for st in getattr(impl_sys, "stitches", [])}
    for st in getattr(spec_sys, "stitches", []):
        if st.name not in impl_stitches:
            _fail(f"stitch.{st.name}", f"realization omits spec stitch {st.name}")
            continue
        ist = impl_stitches[st.name]
        i_items = {it.name: it for it in ist.items}
        for sit in st.items:
            if sit.name not in i_items:
                _fail(f"stitch.{st.name}.{sit.name}", f"realization stitch {st.name} omits variant {sit.name}")
            elif len(sit.params) != len(i_items[sit.name].params):
                _fail(
                    f"stitch.{st.name}.{sit.name}",
                    f"stitch variant {st.name}.{sit.name} param arity mismatch",
                )

    impl_seams = {sm.name: sm for sm in getattr(impl_sys, "seams", [])}
    for sm in getattr(spec_sys, "seams", []):
        if sm.name not in impl_seams:
            _fail(f"seam.{sm.name}", f"realization omits spec seam {sm.name}")
        elif sm.binds and impl_seams[sm.name].binds != sm.binds:
            _fail(
                f"seam.{sm.name}",
                f"realization seam {sm.name} binds {impl_seams[sm.name].binds!r}, expected {sm.binds!r}",
            )

    # 9. Fabric boundary preservation (fabric -> fabric or upgraded forge joint)
    impl_fabrics = {fd.name: fd for fd in getattr(impl_sys, "fabric_decls", [])}
    impl_forges = {fj.name: fj for fj in getattr(impl_sys, "forge_joints", [])}
    for fd in getattr(spec_sys, "fabric_decls", []):
        target_boundary = impl_fabrics.get(fd.name) or impl_forges.get(fd.name)
        if target_boundary is None:
            _fail(f"fabric.{fd.name}", f"realization omits spec fabric {fd.name}")
            continue
        i_fns = {fn.name: fn for fn in target_boundary.functions}
        for sfn in fd.functions:
            if sfn.name not in i_fns:
                _fail(f"fabric.{fd.name}.{sfn.name}", f"realization fabric {fd.name} omits function {sfn.name}")
            elif len(sfn.params) != len(i_fns[sfn.name].params):
                _fail(
                    f"fabric.{fd.name}.{sfn.name}",
                    f"fabric function {fd.name}.{sfn.name} arity mismatch",
                )

    # 10. Workflow preservation
    impl_wfs = {wf.name: wf for wf in getattr(impl_sys, "workflows", [])}
    for swf in getattr(spec_sys, "workflows", []):
        if swf.name not in impl_wfs:
            _fail(f"workflow.{swf.name}", f"realization omits spec workflow {swf.name}")
        elif [p.name for p in swf.params] != [p.name for p in impl_wfs[swf.name].params]:
            _fail(
                f"workflow.{swf.name}",
                f"workflow {swf.name} param mismatch: spec {[p.name for p in swf.params]} vs impl {[p.name for p in impl_wfs[swf.name].params]}",
            )

    # 11. Collapse declarations validation
    valid_targets = (
        {impl_sys.name}
        | set(impl_contracts.keys())
        | set(impl_ents.keys())
        | set(impl_fabrics.keys())
        | set(impl_forges.keys())
    )
    for col in getattr(impl_sys, "collapses", []):
        if col.spec_name == spec_sys.name and col.target_name not in valid_targets:
            _fail(
                f"collapse.{col.spec_name}",
                f"collapse {col.spec_name} references unknown target {col.target_name!r}",
            )

    return report
