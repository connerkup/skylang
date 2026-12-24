"""Z3 transition-system proofs for the supported Language X expression set.

Obligations come in two families. Invariant obligations ask whether the declared
entity invariants survive the transition. Side-condition obligations ask whether
the arithmetic itself is well defined in the mechanistic numeric tower, which is
what lets a discharged proof transfer to Postgres and TypeScript rather than
holding only over idealised integers and rationals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import itertools
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from skylang.kernel_e3.certificate import (
    TIER_CERTIFICATE,
    TIER_CONSTRUCTION,
    TIER_Z3_ORACLE,
    build_proof_certificate,
    check_ir_farkas,
    check_ir_sec,
    derive_cases,
    derive_obligations,
    verify_witness,
)
from skylang.kernel_e3.constructive import classify_constructive_obligations
from skylang.loom.ir.contract_ir import contract_ir

import z3

_ORIGINAL_Z3_SOLVER = z3.Solver

from skylang.forge.ast.z_nodes import ZFnDecl, ZStructDecl
from skylang.forge.verify import (
    verify_forge_against_loom_sig,
    verify_forge_module,
)
from skylang.loom.verify.cache import (
    DEFAULT_PROOF_CACHE,
    ProofCache,
    _MISSING as _WITNESS_MISSING,
    canonical_hash,
    compute_forge_key,
    compute_system_context_digest,
    compute_transition_key,
)
from skylang.loom.ast.nodes import (
    AggregateStatement,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructStatement,
    EnsureStatement,
    Expression,
    FieldExpr,
    ForStatement,
    IfStatement,
    InvokeStatement,
    LetStatement,
    LiteralExpr,
    LookupStatement,
    MigrateAssign,
    MigrateForEach,
    MigratePatch,
    NameExpr,
    OutcomeStatement,
    Program,
    QuantifierExpr,
    WhileStatement,
    RelationDecl,
    ReturnStatement,
    SeamAssignStatement,
    SeamDecl,
    SeamEnsureStatement,
    SeamWhileStatement,
    SetStatement,
    Statement,
    TransitionDecl,
    UnaryExpr,
    WhereStatement,
)
from skylang.loom.ir.transition import (
    TransitionProgram,
    _expression_type,
    _unwrap_list,
    _unwrap_optional,
    _widen_zero,
    collect_system_enum_values,
    expression_to_source,
    expression_type_resolver,
    lower_program,
)
from skylang.loom.verify.symbolic import (
    SideCondition,
    SymbolicUnsupported,
    Z3List,
    Z3Optional,
    _sym_equal,
    coerce_optional,
    invariant_expr,
    ite_sym,
    range_premises,
    symbol_for,
    symbolic_alloc,
    z3_expr,
)

# Bounded search keeps an undecidable-in-general fragment from hanging the
# compiler. A timeout is an adjudication failure, never a pass.
SOLVER_TIMEOUT_MS = 10_000


from skylang.loom.verify.report import Obligation, VerifyReport


def _discharge(
    premises: List[z3.BoolRef], goal: z3.BoolRef
) -> Tuple[str, Dict[str, str]]:
    """Prove ``goal`` follows from ``premises``, failing closed on anything else."""
    solver = z3.Solver()
    solver.set("timeout", SOLVER_TIMEOUT_MS)
    solver.add(*premises)
    solver.add(z3.Not(goal))
    result = solver.check()
    if result == z3.unsat:
        return "unsat", {}
    if result == z3.sat:
        model = solver.model()
        return "sat", {
            declaration.name(): str(model[declaration])
            for declaration in model.decls()
        }
    reason = solver.reason_unknown()
    status = "timeout" if "timeout" in reason or "canceled" in reason else "unknown"
    return status, {"reason": reason}


_WITNESS_CACHE: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}


def _farkas_multipliers(rows: List[Tuple[Dict[str, int], int, Optional[str]]]) -> Optional[List[int]]:
    """Non-negative integer multipliers refuting `rows`, preferring rows no callee contract produced."""
    passes = (False, True) if any(callee for _c, _r, callee in rows) else (False,)
    for allow_callees in passes:
        solver = z3.Solver()
        solver.set("timeout", 2000)
        lams = [z3.Int(f"__fl_{i}") for i in range(len(rows))]
        cols: Dict[str, List[Any]] = {}
        for lam, (coeffs, _rhs, callee) in zip(lams, rows):
            solver.add(lam >= 0)
            if callee and not allow_callees:
                solver.add(lam == 0)
            for v, c in coeffs.items():
                cols.setdefault(v, []).append(lam * c)
        for terms in cols.values():
            solver.add(z3.Sum(terms) == 0)
        solver.add(z3.Sum([lam * rhs for lam, (_c, rhs, _t) in zip(lams, rows)] or [z3.IntVal(0)]) < 0)
        if solver.check() == z3.sat:
            model = solver.model()
            return [model.eval(lam, model_completion=True).as_long() for lam in lams]
    return None


def _ir_farkas_witness(
    ir: Dict[str, Any],
    contract: str,
    entity: str,
    invariant: str,
    *,
    ir_digest: Optional[str] = None,
    use_cache: bool = True,
    cache: Optional[ProofCache] = None,
) -> Optional[Tuple[Dict[str, Any], List[str]]]:
    """Search (with Z3) for an `ir_farkas` witness over the rows the E3 checker derives from the IR."""
    active_cache = cache or DEFAULT_PROOF_CACHE
    wkey = None
    if use_cache:
        wkey = canonical_hash(
            {
                "kind": "ir_farkas",
                "ir": ir_digest if ir_digest is not None else canonical_hash(ir),
                "contract": contract,
                "entity": entity,
                "invariant": invariant,
            }
        )
        cached = active_cache.get_witness(wkey)
        if cached is not _WITNESS_MISSING:
            if cached is None:
                return None
            cand_witness, _cand_used = cached
            check_entry = {
                "contract": contract,
                "entity": entity,
                "invariant": invariant,
                "witness": cand_witness,
            }
            try:
                ok, _reason, used = check_ir_farkas(ir, check_entry)
            except (KeyError, IndexError, TypeError, AttributeError, ValueError, StopIteration):
                ok, used = False, []
            if ok:
                return (cand_witness, used)
    try:
        cases = derive_cases(ir, contract, entity, invariant)
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, StopIteration):
        if wkey is not None:
            active_cache.put_witness(wkey, None)
        return None
    lams = []
    for rows in cases:
        lam = _farkas_multipliers(rows)
        if lam is None:
            if wkey is not None:
                active_cache.put_witness(wkey, None)
            return None
        lams.append(lam)
    witness = {"kind": "ir_farkas", "cases": lams}
    entry = {"contract": contract, "entity": entity, "invariant": invariant, "witness": witness}
    ok, _reason, used = check_ir_farkas(ir, entry)
    result = (witness, used) if ok else None
    if wkey is not None:
        active_cache.put_witness(wkey, result)
    return result


def _check_satisfiable_tracked(
    tracked: List[Tuple[str, z3.BoolRef]],
) -> Tuple[str, List[str]]:
    """Check whether tracked premises are jointly satisfiable; return unsat_core labels if empty."""
    if not tracked:
        return "sat", []
    solver = z3.Solver()
    solver.set("timeout", SOLVER_TIMEOUT_MS)
    id_to_label: Dict[str, str] = {}
    for idx, (label, formula) in enumerate(tracked):
        tid = f"__trk_{idx}"
        id_to_label[tid] = label
        solver.assert_and_track(formula, tid)
    res = solver.check()
    if res == z3.unsat:
        core = [id_to_label.get(str(c), str(c)) for c in solver.unsat_core()]
        return "unsat", core
    if res == z3.sat:
        return "sat", []
    return "unknown", []


_Z3_LOCK = threading.RLock()


def verify_program(
    program: Program,
    transitions: TransitionProgram | None = None,
    *,
    use_cache: bool = True,
    cache: Optional[ProofCache] = None,
    source_ir: Optional[Dict[str, Any]] = None,
) -> VerifyReport:
    with _Z3_LOCK:
        return _verify_program_impl(
            program,
            transitions,
            use_cache=use_cache,
            cache=cache,
            source_ir=source_ir,
        )


def _verify_program_impl(
    program: Program,
    transitions: TransitionProgram | None = None,
    *,
    use_cache: bool = True,
    cache: Optional[ProofCache] = None,
    source_ir: Optional[Dict[str, Any]] = None,
) -> VerifyReport:
    t0 = time.perf_counter()
    report = VerifyReport()
    transitions = transitions or lower_program(program)
    systems = {system.name: system for system in program.systems}

    # --- DoF = 0 Entity & System Relation Realizability Checks ----------------
    for system in program.systems:
        refs = {r.name: r for r in getattr(system, "refinements", [])}
        ents = {e.name: e for e in system.entities}
        recs = {r.name: r for r in getattr(system, "records", [])}
        princs = {p.name: p for p in getattr(system, "principals", [])}
        s_enums = {
            v
            for e in system.entities
            for f in e.fields
            if f.type_name == "Enum"
            for v in f.type_args
        }
        for ent in system.entities:
            has_ref = any(f.type_name in refs for f in ent.fields)
            if not ent.invariants and not has_ref:
                continue
            try:
                efields: Dict[str, Any] = {}
                tracked: List[Tuple[str, z3.BoolRef]] = []
                for f in ent.fields:
                    sym, _fr, fprems = symbolic_alloc(
                        f"ent_{ent.name}_{f.name}",
                        f.type_name,
                        records=recs,
                        principals=princs,
                        entities=ents,
                        refinements=refs,
                        type_args=f.type_args,
                    )
                    efields[f.name] = sym
                    for pi, p in enumerate(fprems):
                        tracked.append((f"domain:{ent.name}.{f.name}#{pi}", p))
                for inv in ent.invariants:
                    if getattr(inv, "scope", None) is not None:
                        continue
                    inv_z3 = invariant_expr(
                        inv.expression, ent.name, {}, {ent.name: efields}, s_enums, {}
                    )
                    tracked.append((f"invariant:{ent.name}.{inv.name}", inv_z3))
                sat_res, core = _check_satisfiable_tracked(tracked)
                if sat_res == "unsat":
                    report.passed = False
                    report.semantic_dof[f"{system.name}.{ent.name}"] = {
                        "status": "empty",
                        "cardinality": 0,
                        "dimensions": core,
                        "notes": "overspecified entity invariants (DoF = 0)",
                    }
                    report.obligations.append(
                        Obligation(
                            contract=ent.name,
                            entity=ent.name,
                            invariant="dof.entity_realizable",
                            formula=f"Entity {ent.name} invariants are contradictory (DoF = 0)",
                            status="sat",
                            counterexample={"dof": "0", "unsat_core": ", ".join(core)},
                        )
                    )
            except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception):
                pass

        for rel in getattr(system, "relations", []):
            if getattr(rel, "scope", None) is not None:
                continue
            src_ent = ents.get(rel.entity)
            if src_ent is None:
                continue
            try:
                tracked_rel: List[Tuple[str, z3.BoolRef]] = []
                all_ent_fields: Dict[str, Dict[str, Any]] = {}
                needed_ents = [("row", src_ent)] + [
                    (rb.fk_field, ents[rb.target_entity])
                    for rb in rel.bindings
                    if rb.target_entity in ents
                ]
                for bname, bent in needed_ents:
                    bmap: Dict[str, Any] = {}
                    for f in bent.fields:
                        sym, _fr, fprems = symbolic_alloc(
                            f"rel_{rel.name}_{bname}_{f.name}",
                            f.type_name,
                            records=recs,
                            principals=princs,
                            entities=ents,
                            refinements=refs,
                            type_args=f.type_args,
                        )
                        bmap[f.name] = sym
                        for pi, p in enumerate(fprems):
                            tracked_rel.append((f"domain:{bent.name}.{f.name}#{pi}", p))
                    all_ent_fields[bname] = bmap
                    for inv in bent.invariants:
                        if getattr(inv, "scope", None) is not None:
                            continue
                        inv_z3 = invariant_expr(
                            inv.expression, bname, {}, all_ent_fields, s_enums, {}
                        )
                        tracked_rel.append((f"invariant:{bent.name}.{inv.name}", inv_z3))
                for rb in rel.bindings:
                    fk_val = all_ent_fields["row"][rb.fk_field]
                    fk_uuid = fk_val.value if isinstance(fk_val, Z3Optional) else fk_val
                    if rb.fk_field in all_ent_fields:
                        tracked_rel.append(
                            (
                                f"fk:{rel.entity}.{rb.fk_field}",
                                fk_uuid == all_ent_fields[rb.fk_field]["id"],
                            )
                        )
                rel_names = {
                    **all_ent_fields["row"],
                    "row": all_ent_fields["row"],
                    **{rb.fk_field: all_ent_fields[rb.fk_field] for rb in rel.bindings if rb.fk_field in all_ent_fields},
                }
                rel_z3 = z3_expr(
                    rel.expression,
                    rel_names,
                    all_ent_fields,
                    s_enums,
                    {},
                )
                tracked_rel.append((f"relation:{rel.name}", rel_z3))
                sat_res, core = _check_satisfiable_tracked(tracked_rel)
                if sat_res == "unsat":
                    report.passed = False
                    report.semantic_dof[f"{system.name}.relation.{rel.name}"] = {
                        "status": "empty",
                        "cardinality": 0,
                        "dimensions": core,
                        "notes": "overspecified cross-entity relation (DoF = 0)",
                    }
                    report.obligations.append(
                        Obligation(
                            contract=rel.name,
                            entity=rel.entity,
                            invariant="dof.system_realizable",
                            formula=f"Relation {rel.name} is unsatisfiable with entity invariants (DoF = 0)",
                            status="sat",
                            counterexample={"dof": "0", "unsat_core": ", ".join(core)},
                        )
                    )
            except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception):
                pass

        for abs_c in getattr(system, "abstract_contracts", []):
            if not abs_c.requires and not abs_c.ensures:
                report.semantic_dof[f"{system.name}/{abs_c.name}"] = {
                    "status": "non_empty",
                    "cardinality": None,
                    "dimensions": [p.name for p in abs_c.params],
                    "notes": "unconstrained abstract contract",
                }
                continue
            try:
                tracked_abs: List[Tuple[str, z3.BoolRef]] = []
                abs_names: Dict[str, Any] = {}
                for p in abs_c.params:
                    psym, _fr, pprems = symbolic_alloc(
                        f"abs_{abs_c.name}_{p.name}",
                        p.type_name,
                        records=recs,
                        principals=princs,
                        entities=ents,
                        refinements=refs,
                        type_args=getattr(p, "type_args", None),
                    )
                    abs_names[p.name] = psym
                    for pi, pr in enumerate(pprems):
                        tracked_abs.append((f"domain:param.{p.name}#{pi}", pr))
                abs_fields: Dict[str, Dict[str, Any]] = {}
                for ent in system.entities:
                    efmap: Dict[str, Any] = {}
                    for f in ent.fields:
                        fsym, _fr, fprems = symbolic_alloc(
                            f"abs_{abs_c.name}_{ent.name}_{f.name}",
                            f.type_name,
                            records=recs,
                            principals=princs,
                            entities=ents,
                            refinements=refs,
                            type_args=f.type_args,
                        )
                        efmap[f.name] = fsym
                        for pi, pr in enumerate(fprems):
                            tracked_abs.append((f"domain:{ent.name}.{f.name}#{pi}", pr))
                    abs_fields[ent.name] = efmap
                    for inv in ent.invariants:
                        if getattr(inv, "scope", None) is not None:
                            continue
                        inv_z3 = invariant_expr(
                            inv.expression, ent.name, {}, abs_fields, s_enums, {}
                        )
                        tracked_abs.append((f"invariant:{ent.name}.{inv.name}", inv_z3))
                abs_names.update(abs_fields)
                for idx_c, req in enumerate(abs_c.requires):
                    req_z3 = z3_expr(req, abs_names, abs_fields, s_enums, {}, records=recs)
                    tracked_abs.append((f"requires:{abs_c.name}#{idx_c}", req_z3))
                for idx_c, ens in enumerate(abs_c.ensures):
                    ens_z3 = z3_expr(ens, abs_names, abs_fields, s_enums, {}, records=recs)
                    tracked_abs.append((f"ensures:{abs_c.name}#{idx_c}", ens_z3))
                sat_res, core = _check_satisfiable_tracked(tracked_abs)
                if sat_res == "unsat":
                    report.passed = False
                    report.semantic_dof[f"{system.name}/{abs_c.name}"] = {
                        "status": "empty",
                        "cardinality": 0,
                        "dimensions": core,
                        "notes": "contradictory abstract contract clauses (DoF = 0)",
                    }
                    report.obligations.append(
                        Obligation(
                            contract=abs_c.name,
                            entity=system.name,
                            invariant="dof.abstract_contract_realizable",
                            formula=f"Abstract contract {abs_c.name} has contradictory clauses (DoF = 0)",
                            status="sat",
                            counterexample={"dof": "0", "unsat_core": ", ".join(core)},
                        )
                    )
                elif sat_res == "sat":
                    report.semantic_dof[f"{system.name}/{abs_c.name}"] = {
                        "status": "non_empty",
                        "cardinality": None,
                        "dimensions": [p.name for p in abs_c.params],
                        "notes": "satisfiable abstract contract",
                    }
            except (SymbolicUnsupported, ValueError, TypeError, z3.Z3Exception):
                pass
    active_cache = cache or DEFAULT_PROOF_CACHE
    cache_enabled = bool(use_cache and z3.Solver is _ORIGINAL_Z3_SOLVER)
    for system in program.systems:
        for joint in getattr(system, "forge_joints", []):
            z_mod = getattr(joint, "resolved_z_module", None)
            if z_mod is None:
                continue
            f_key = compute_forge_key(z_mod, joint.functions) if cache_enabled else ""
            if cache_enabled:
                cached = active_cache.get(f_key)
                if cached is not None:
                    report.cache_hits += 1
                    for item in cached:
                        ob = Obligation(**item)
                        if ob.status != "unsat":
                            report.passed = False
                        report.obligations.append(ob)
                    continue
                report.cache_misses += 1
            start_idx = len(report.obligations)
            f_report = verify_forge_module(z_mod)
            for fo in f_report.obligations:
                if fo.status != "unsat":
                    report.passed = False
                ob = Obligation(
                    contract=f"{joint.name}.{fo.function}",
                    entity=joint.name,
                    invariant=f"forge.{fo.kind}",
                    formula=fo.formula,
                    status=fo.status,
                    counterexample=fo.counterexample,
                    proof_tier=getattr(fo, "proof_tier", TIER_Z3_ORACLE),
                )
                fw = getattr(fo, "witness", None)
                if fw is not None and ob.status == "unsat":
                    _WITNESS_CACHE[(ob.contract, ob.entity, ob.invariant, ob.formula)] = fw
                report.obligations.append(ob)
            fn_map = {
                item.name: item for item in z_mod.items if isinstance(item, ZFnDecl)
            }
            seen_keys = {
                (fo.function, fo.kind, fo.formula) for fo in f_report.obligations
            }
            for sig in joint.functions:
                z_fn = fn_map.get(sig.name)
                if z_fn is None:
                    continue
                sig_obs = verify_forge_against_loom_sig(
                    z_fn,
                    sig,
                    module_name=joint.name,
                    fn_map=fn_map,
                    struct_map={item.name: item for item in z_mod.items if isinstance(item, ZStructDecl)},
                )
                for fo in sig_obs:
                    key = (fo.function, fo.kind, fo.formula)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    if fo.status != "unsat":
                        report.passed = False
                    ob = Obligation(
                        contract=f"{joint.name}.{fo.function}",
                        entity=joint.name,
                        invariant=f"forge_sig.{fo.kind}",
                        formula=fo.formula,
                        status=fo.status,
                        counterexample=fo.counterexample,
                        proof_tier=getattr(fo, "proof_tier", TIER_Z3_ORACLE),
                    )
                    fw = getattr(fo, "witness", None)
                    if fw is not None and ob.status == "unsat":
                        _WITNESS_CACHE[(ob.contract, ob.entity, ob.invariant, ob.formula)] = fw
                    report.obligations.append(ob)
            if cache_enabled:
                active_cache.put(f_key, report.obligations[start_idx:])
    sys_digests = (
        {s.name: compute_system_context_digest(s) for s in program.systems}
        if cache_enabled
        else {}
    )
    for transition in list(transitions.transitions) + list(getattr(transitions, "queries", [])):
        t_key = ""
        if cache_enabled:
            t_key = compute_transition_key(sys_digests[transition.system], transition)
            cached = active_cache.get(t_key)
            if cached is not None:
                report.cache_hits += 1
                for item in cached:
                    ob = Obligation(**item)
                    if ob.status != "unsat":
                        report.passed = False
                    report.obligations.append(ob)
                continue
            report.cache_misses += 1
        t_obs_start = len(report.obligations)
        system = systems[transition.system]
        entities = {entity.name: entity for entity in system.entities}
        records = {record.name: record for record in getattr(system, "records", [])}
        principals = {p.name: p for p in getattr(system, "principals", [])}
        refinements = {r.name: r for r in getattr(system, "refinements", [])}
        adts = {a.name: a for a in getattr(system, "adts", [])}
        policies_by_entity: Dict[str, List[Any]] = {}
        for pol in getattr(system, "policies", []):
            policies_by_entity.setdefault(pol.entity, []).append(pol)
        relations_by_entity: Dict[str, List[RelationDecl]] = {}
        for rel in getattr(system, "relations", []):
            relations_by_entity.setdefault(rel.entity, []).append(rel)
        forge_sigs = {
            f"{joint.name}.{fn.name}": fn
            for joint in getattr(system, "forge_joints", [])
            for fn in joint.functions
        }
        for fd in getattr(system, "fabric_decls", []):
            for fn in fd.functions:
                forge_sigs.setdefault(f"{fd.name}.{fn.name}", fn)
            if fd.lang != "forge":
                report.waivers.append(
                    {
                        "system": system.name,
                        "fabric": fd.name,
                        "lang": fd.lang,
                        "kind": "rely_guarantee_runtime_checked",
                    }
                )
        enum_values = collect_system_enum_values(system)
        names: Dict[str, Any] = {}
        live_types: Dict[str, str] = dict(transition.params)
        premises: List[z3.BoolRef] = []
        tracked_premises: List[Tuple[str, z3.BoolRef]] = []
        fields: Dict[str, Dict[str, Any]] = {}
        fresh: Dict[str, z3.ExprRef] = {}
        changed: set[str] = set()
        write_guards: Dict[str, List[Any]] = {}
        construct_guards: Dict[str, List[Any]] = {}
        constructed: set[str] = set()
        ret_state: Dict[str, Any] = {"has_returned": z3.BoolVal(False), "value": None}
        executed_wheres: List[Tuple[WhereStatement, Any, Optional[z3.BoolRef], Dict[str, Any], Dict[str, str], Dict[str, Dict[str, Any]]]] = []
        # Side conditions are discharged against the premises in force where the
        # expression appears, so a later guard cannot retroactively justify
        # arithmetic that already happened.
        pending: List[Tuple[SideCondition, List[z3.BoolRef]]] = []
        unsupported: str | None = None

        def collect(
            expr,
            binding: str | None = None,
            *,
            guard: Optional[z3.BoolRef] = None,
            active_names: Optional[Dict[str, Any]] = None,
            active_types: Optional[Dict[str, str]] = None,
            active_fields: Optional[Dict[str, Dict[str, Any]]] = None,
            pre_names: Optional[Dict[str, Any]] = None,
            pre_fields: Optional[Dict[str, Dict[str, Any]]] = None,
            allow_old: bool = False,
        ) -> Any:
            side: List[SideCondition] = []
            cur_names = names if active_names is None else active_names
            cur_types = live_types if active_types is None else active_types
            cur_fields = fields if active_fields is None else active_fields
            type_of = expression_type_resolver(
                transition, system, binding, extra_scope=cur_types, allow_old=allow_old
            )
            assumptions: List[z3.BoolRef] = []
            if binding is None:
                value = z3_expr(
                    expr,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    type_of,
                    side,
                    forge_sigs=forge_sigs,
                    assumptions=assumptions,
                    records=records,
                    adts=adts,
                    pre_names=pre_names,
                    pre_fields=pre_fields,
                )
            else:
                value = invariant_expr(
                    expr,
                    binding,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    type_of,
                    side,
                    pre_fields=pre_fields,
                )
            scope = list(premises) + ([guard] if guard is not None else [])
            for condition in side:
                pending.append((condition, scope))
            for assumption in assumptions:
                premises.append(
                    z3.Implies(guard, assumption) if guard is not None else assumption
                )
            return value

        def require_range(
            value: Any,
            type_name: str,
            detail: str,
            *,
            guard: Optional[z3.BoolRef] = None,
        ) -> None:
            constraints = range_premises(value, type_name)
            if not constraints:
                return
            scope = list(premises) + ([guard] if guard is not None else [])
            pending.append(
                (
                    SideCondition("overflow", z3.And(*constraints), detail),
                    scope,
                )
            )

        phantom_targets: List[Tuple[str, str, Optional[z3.BoolRef]]] = []
        phantom_fields: Dict[str, Dict[str, Any]] = {}

        def _all_target_cands(target_entity: str) -> List[Tuple[str, Dict[str, Any], Optional[z3.BoolRef]]]:
            out_cands: List[Tuple[str, Dict[str, Any], Optional[z3.BoolRef]]] = [
                (c, pre_fields[c], None) for c, ce in read_lookups if ce == target_entity
            ]
            out_cands.extend(
                (pname, phantom_fields[pname], pguard)
                for pname, pent, pguard in phantom_targets
                if pent == target_entity
            )
            return out_cands

        def _pre_relations_for_row(ent_name: str, row_map: Dict[str, Any]) -> List[z3.BoolRef]:
            out: List[z3.BoolRef] = []
            for rel in relations_by_entity.get(ent_name, []):
                if getattr(rel, "scope", None) is not None:
                    continue
                cands_per_binding = [
                    _all_target_cands(rb.target_entity)
                    for rb in rel.bindings
                ]
                if not cands_per_binding or not all(cands_per_binding):
                    continue
                for combo in itertools.product(*cands_per_binding):
                    id_matches: List[z3.BoolRef] = []
                    opt_guards: List[z3.BoolRef] = []
                    bound_maps: Dict[str, Dict[str, Any]] = {}
                    for rb, (_cname, cmap, cguard) in zip(rel.bindings, combo):
                        if cguard is not None:
                            opt_guards.append(cguard)
                        fk_val = row_map[rb.fk_field]
                        if isinstance(fk_val, Z3Optional):
                            opt_guards.append(fk_val.is_some)
                            fk_uuid = fk_val.value
                        else:
                            fk_uuid = fk_val
                        id_matches.append(fk_uuid == cmap["id"])
                        bound_maps[rb.fk_field] = cmap
                    rel_names = {
                        **names,
                        **row_map,
                        "row": row_map,
                        **bound_maps,
                    }
                    rel_fields = {
                        **pre_fields,
                        "row": row_map,
                        **bound_maps,
                    }
                    rel_z3 = z3_expr(
                        rel.expression,
                        rel_names,
                        rel_fields,
                        enum_values,
                        fresh,
                        side=None,
                        forge_sigs=forge_sigs,
                        records=records,
                        adts=adts,
                    )
                    out.append(z3.Implies(z3.And(*id_matches, *opt_guards), rel_z3))
            return out

        def prove_read_policies(operation, cur_names, cur_types, cur_fields, guard):
            entity = entities[operation.entity]
            method = operation.method if isinstance(operation, AggregateStatement) else "where"
            ent_policies = [
                pol
                for pol in policies_by_entity.get(operation.entity, [])
                if pol.field_name is None and getattr(pol, "action", None) in (None, "read")
            ]
            if ent_policies:
                # Witness row to check policy holds for EVERY matching row
                rw_map: Dict[str, Any] = {}
                rw_prems: List[z3.BoolRef] = []
                for fld in entity.fields:
                    sym, _f, pr = symbolic_alloc(
                        f"where_witness_{operation.binding}_{fld.name}",
                        fld.type_name,
                        records=records,
                        principals=principals,
                        entities=entities,
                        type_args=fld.type_args,
                    )
                    rw_map[fld.name] = sym
                    rw_prems.extend(pr)
                w_names = dict(cur_names)
                w_names[operation.row_var] = rw_map
                w_types = dict(cur_types)
                w_types[operation.row_var] = operation.entity
                w_fields = dict(cur_fields)
                w_fields[operation.row_var] = rw_map
                for inv in entity.invariants:
                    if getattr(inv, "scope", None) is not None:
                        continue
                    rw_inv_names = {**cur_names, **rw_map}
                    rw_prems.append(
                        z3_expr(
                            inv.expression,
                            rw_inv_names,
                            w_fields,
                            enum_values,
                            fresh,
                            side=None,
                        )
                    )
                rw_prems.extend(_pre_relations_for_row(operation.entity, rw_map))
                rw_prems.append(
                    collect(
                        operation.predicate,
                        guard=guard,
                        active_names=w_names,
                        active_types=w_types,
                        active_fields=w_fields,
                    )
                )
                scope = list(premises) + rw_prems + ([guard] if guard is not None else [])
                for pol in ent_policies:
                    if transition.principal_param is None:
                        pending.append(
                            (
                                SideCondition(
                                    f"policy.{pol.name}",
                                    z3.BoolVal(False),
                                    f"{pol.name}: Db.{method}({operation.entity}) requires a principal parameter",
                                    entity=operation.entity,
                                ),
                                scope,
                            )
                        )
                    else:
                        actor_name, actor_t = transition.principal_param
                        p_names = dict(w_names)
                        p_names["actor"] = cur_names[actor_name]
                        p_names["row"] = rw_map
                        p_types = dict(w_types)
                        p_types["actor"] = actor_t
                        p_types["row"] = operation.entity
                        p_fields = {k: v for k, v in w_fields.items() if k not in ("row", "actor")}
                        pol_z3 = collect(
                            pol.expression,
                            guard=guard,
                            active_names=p_names,
                            active_types=p_types,
                            active_fields=p_fields,
                        )
                        pending.append(
                            (
                                SideCondition(
                                    f"policy.{pol.name}",
                                    pol_z3,
                                    f"{pol.name} across Db.{method}({operation.entity})",
                                    entity=operation.entity,
                                ),
                                scope,
                            )
                        )

        def exec_smt_block(
            ops: List[Statement],
            cur_names: Dict[str, Any],
            cur_types: Dict[str, str],
            cur_fields: Dict[str, Dict[str, Any]],
            guard: Optional[z3.BoolRef],
        ) -> None:
            def guard_f(cond_f: z3.BoolRef) -> z3.BoolRef:
                return z3.Implies(guard, cond_f) if guard is not None else cond_f

            for operation in ops:
                hr = ret_state["has_returned"]
                if transition.is_query and not z3.is_false(hr):
                    eff_guard: Optional[z3.BoolRef] = (
                        z3.Not(hr) if guard is None else z3.And(guard, z3.Not(hr))
                    )
                else:
                    eff_guard = guard
                if isinstance(operation, AssignmentStatement):
                    if not isinstance(operation.target.target, NameExpr):
                        raise SymbolicUnsupported(
                            "assignment target must be a named binding"
                        )
                    binding = operation.target.target.name
                    entity = entities[transition.bindings[binding]]
                    declared_type = next(
                        declared.type_name
                        for declared in entity.fields
                        if declared.name == operation.target.field
                    )
                    old = cur_fields[binding][operation.target.field]
                    value = collect(
                        operation.value,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    if operation.op == "-=":
                        updated = old - value
                    elif operation.op == "+=":
                        updated = old + value
                    elif operation.op == "=":
                        opt_inner = _unwrap_optional(declared_type)
                        updated = (
                            coerce_optional(value, opt_inner)
                            if opt_inner is not None
                            else value
                        )
                    else:
                        raise SymbolicUnsupported(
                            f"unsupported assignment {operation.op}"
                        )
                    require_range(
                        updated,
                        declared_type,
                        f"{binding}.{operation.target.field} stays inside "
                        f"{declared_type} after {operation.op}"
                        f"{expression_to_source(operation.value)}",
                        guard=guard,
                    )
                    cur_fields[binding] = dict(cur_fields[binding])
                    cur_fields[binding][operation.target.field] = updated
                    changed.add(binding)
                    write_guards.setdefault(binding, []).append(guard if guard is not None else z3.BoolVal(True))
                    if declared_type in refinements and refinements[declared_type].predicate is not None:
                        ref = refinements[declared_type]
                        ref_z3 = z3_expr(ref.predicate, {"self": updated}, {}, set(), {})
                        pending.append(
                            (
                                SideCondition(
                                    "refinement",
                                    ref_z3,
                                    f"{binding}.{operation.target.field} satisfies refinement {ref.name}",
                                ),
                                list(premises) + ([guard] if guard is not None else []),
                            )
                        )
                    field_policies = [
                        pol
                        for pol in policies_by_entity.get(entity.name, [])
                        if pol.field_name == operation.target.field
                        and getattr(pol, "action", None) in (None, "update")
                        and (getattr(pol, "action", None) != "update" or binding in pre_fields)
                    ]
                    if field_policies:
                        scope = list(premises) + ([guard] if guard is not None else [])
                        for pol in field_policies:
                            if transition.principal_param is None:
                                pending.append(
                                    (
                                        SideCondition(
                                            f"policy.{pol.name}",
                                            z3.BoolVal(False),
                                            f"{pol.name}: {entity.name}.{operation.target.field} requires a principal parameter",
                                            entity=entity.name,
                                        ),
                                        scope,
                                    )
                                )
                            else:
                                actor_name, actor_t = transition.principal_param
                                p_names = dict(cur_names)
                                p_names["actor"] = cur_names[actor_name]
                                p_names["row"] = cur_fields[binding]
                                p_types = dict(cur_types)
                                p_types["actor"] = actor_t
                                p_types["row"] = entity.name
                                p_fields = {k: v for k, v in cur_fields.items() if k not in ("row", "actor")}
                                p_pre_names: Optional[Dict[str, Any]] = None
                                p_pre_fields: Optional[Dict[str, Dict[str, Any]]] = None
                                if getattr(pol, "action", None) == "update" and binding in pre_fields:
                                    p_pre_names = dict(pre_names_snap)
                                    p_pre_names["actor"] = cur_names[actor_name]
                                    p_pre_names["row"] = pre_fields[binding]
                                    p_pre_fields = {k: v for k, v in pre_fields.items() if k not in ("row", "actor")}
                                pol_z3 = collect(
                                    pol.expression,
                                    guard=guard,
                                    active_names=p_names,
                                    active_types=p_types,
                                    active_fields=p_fields,
                                    pre_names=p_pre_names,
                                    pre_fields=p_pre_fields,
                                    allow_old=(getattr(pol, "action", None) == "update"),
                                )
                                pending.append(
                                    (
                                        SideCondition(
                                            f"policy.{pol.name}",
                                            pol_z3,
                                            f"{pol.name} on {entity.name}.{operation.target.field}",
                                            entity=entity.name,
                                        ),
                                        scope,
                                    )
                                )
                elif isinstance(operation, LetStatement):
                    val = collect(
                        operation.value,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    if operation.type_ref is not None:
                        bound_type = operation.type_ref
                        opt_inner = _unwrap_optional(bound_type)
                        if opt_inner is not None:
                            val = coerce_optional(val, opt_inner)
                    else:
                        val_t = _expression_type(
                            operation.value,
                            cur_types,
                            transition.bindings,
                            entities,
                            enum_values,
                            records,
                            forge_sigs,
                            principals,
                            refinements,
                            adts,
                        )
                        bound_type = val_t
                    require_range(
                        val,
                        bound_type,
                        f"{operation.binding} stays inside {bound_type}",
                        guard=guard,
                    )
                    cur_names[operation.binding] = val
                    cur_types[operation.binding] = bound_type
                elif isinstance(operation, SetStatement):
                    old = cur_names[operation.target]
                    target_type = cur_types[operation.target]
                    val = collect(
                        operation.value,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    if operation.op == "=":
                        opt_inner = _unwrap_optional(target_type)
                        updated = (
                            coerce_optional(val, opt_inner)
                            if opt_inner is not None
                            else val
                        )
                    elif operation.op == "+=":
                        updated = old + val
                    elif operation.op == "-=":
                        updated = old - val
                    else:
                        raise SymbolicUnsupported(
                            f"unsupported set operator {operation.op}"
                        )
                    require_range(
                        updated,
                        target_type,
                        f"{operation.target} stays inside {target_type} after "
                        f"{operation.op} {expression_to_source(operation.value)}",
                        guard=guard,
                    )
                    cur_names[operation.target] = updated
                elif isinstance(operation, IfStatement):
                    cond_z3 = collect(
                        operation.condition,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    pre_name_keys = list(cur_names.keys())
                    pre_field_keys = {
                        b: list(fmap.keys()) for b, fmap in cur_fields.items()
                    }
                    then_names = dict(cur_names)
                    then_types = dict(cur_types)
                    then_fields = {b: dict(fmap) for b, fmap in cur_fields.items()}
                    else_names = dict(cur_names)
                    else_types = dict(cur_types)
                    else_fields = {b: dict(fmap) for b, fmap in cur_fields.items()}
                    then_guard = (
                        cond_z3 if guard is None else z3.And(guard, cond_z3)
                    )
                    else_guard = (
                        z3.Not(cond_z3)
                        if guard is None
                        else z3.And(guard, z3.Not(cond_z3))
                    )
                    exec_smt_block(
                        operation.then_body,
                        then_names,
                        then_types,
                        then_fields,
                        then_guard,
                    )
                    exec_smt_block(
                        operation.else_body,
                        else_names,
                        else_types,
                        else_fields,
                        else_guard,
                    )
                    for k in pre_name_keys:
                        if (
                            then_names[k] is not cur_names[k]
                            or else_names[k] is not cur_names[k]
                        ):
                            cur_names[k] = ite_sym(
                                cond_z3, then_names[k], else_names[k]
                            )
                    for b, fkeys in pre_field_keys.items():
                        new_map = dict(cur_fields[b])
                        mutated = False
                        for fk in fkeys:
                            if (
                                then_fields[b][fk] is not cur_fields[b][fk]
                                or else_fields[b][fk] is not cur_fields[b][fk]
                            ):
                                new_map[fk] = ite_sym(
                                    cond_z3,
                                    then_fields[b][fk],
                                    else_fields[b][fk],
                                )
                                mutated = True
                        if mutated:
                            cur_fields[b] = new_map
                elif isinstance(operation, ForStatement):
                    iter_val = collect(
                        operation.iterable,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    if not isinstance(iter_val, Z3List):
                        raise SymbolicUnsupported("for loop requires bounded List<T, N>")
                    pre_name_keys = list(cur_names.keys())
                    pre_field_keys = {
                        b: list(fmap.keys()) for b, fmap in cur_fields.items()
                    }
                    for idx in range(iter_val.bound):
                        step_cond = idx < iter_val.length
                        step_guard = (
                            step_cond if guard is None else z3.And(guard, step_cond)
                        )
                        loop_names = dict(cur_names)
                        loop_types = dict(cur_types)
                        loop_names[operation.binding] = iter_val.elements[idx]
                        loop_types[operation.binding] = iter_val.elem_type
                        loop_fields = {
                            b: dict(fmap) for b, fmap in cur_fields.items()
                        }
                        exec_smt_block(
                            operation.body,
                            loop_names,
                            loop_types,
                            loop_fields,
                            step_guard,
                        )
                        for k in pre_name_keys:
                            if loop_names[k] is not cur_names[k]:
                                cur_names[k] = ite_sym(
                                    step_cond, loop_names[k], cur_names[k]
                                )
                        for b, fkeys in pre_field_keys.items():
                            new_map = dict(cur_fields[b])
                            mutated = False
                            for fk in fkeys:
                                if loop_fields[b][fk] is not cur_fields[b][fk]:
                                    new_map[fk] = ite_sym(
                                        step_cond,
                                        loop_fields[b][fk],
                                        cur_fields[b][fk],
                                    )
                                    mutated = True
                            if mutated:
                                cur_fields[b] = new_map
                elif isinstance(operation, WhileStatement):
                    if not operation.invariants or operation.decreases is None:
                        raise SymbolicUnsupported(
                            "contract while-loop requires explicit invariant and decreases clauses"
                        )
                    def _collect_set_targets(stmts):
                        tgts: list[str] = []
                        for st in stmts:
                            if isinstance(st, SetStatement) and st.target not in tgts:
                                tgts.append(st.target)
                            elif isinstance(st, IfStatement):
                                for t in _collect_set_targets(st.then_body) + _collect_set_targets(st.else_body):
                                    if t not in tgts:
                                        tgts.append(t)
                            elif isinstance(st, (ForStatement, WhileStatement)):
                                for t in _collect_set_targets(st.body):
                                    if t not in tgts:
                                        tgts.append(t)
                        return tgts

                    mod_vars = _collect_set_targets(operation.body)
                    # 1. Base case: invariants hold on entry & decreases >= 0 when condition holds
                    for idx_iv, iv in enumerate(operation.invariants):
                        iv_base = collect(
                            iv,
                            guard=guard,
                            active_names=cur_names,
                            active_types=cur_types,
                            active_fields=cur_fields,
                        )
                        pending.append(
                            (
                                SideCondition(
                                    kind=f"while_invariant_base#{idx_iv}",
                                    detail=f"loop entry invariant: {expression_to_source(iv)}",
                                    formula=guard_f(iv_base),
                                ),
                                list(premises),
                            )
                        )
                    cond_base = collect(
                        operation.condition,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    dec_base = collect(
                        operation.decreases,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    pending.append(
                        (
                            SideCondition(
                                kind="while_decreases_base",
                                detail=f"loop entry decreases >= 0: {expression_to_source(operation.decreases)}",
                                formula=guard_f(z3.Implies(cond_base, dec_base >= 0)),
                            ),
                            list(premises),
                        )
                    )

                    # 2. Inductive step over fresh arbitrary state satisfying invariants & condition
                    step_names = dict(cur_names)
                    step_types = dict(cur_types)
                    step_fields = {b: dict(fmap) for b, fmap in cur_fields.items()}
                    step_premises = list(premises)
                    for mv in mod_vars:
                        m_type = step_types.get(mv, "Int")
                        fid = fresh.get("while_step", 0) + 1
                        fresh["while_step"] = fid
                        step_sym, _fr, step_prems = symbolic_alloc(
                            f"_ws_{mv}_{fid}",
                            m_type,
                            records=records,
                            principals=principals,
                            entities=entities,
                            refinements=refinements,
                            adts=adts,
                        )
                        step_names[mv] = step_sym
                        step_premises.extend(step_prems)

                    step_cond = collect(
                        operation.condition,
                        guard=guard,
                        active_names=step_names,
                        active_types=step_types,
                        active_fields=step_fields,
                    )
                    for iv in operation.invariants:
                        iv_pre = collect(
                            iv,
                            guard=guard,
                            active_names=step_names,
                            active_types=step_types,
                            active_fields=step_fields,
                        )
                        step_premises.append(iv_pre)
                    step_premises.append(step_cond)
                    pending_step_start = len(pending)
                    dec_before = collect(
                        operation.decreases,
                        guard=guard,
                        active_names=step_names,
                        active_types=step_types,
                        active_fields=step_fields,
                    )
                    step_guard = step_cond if guard is None else z3.And(guard, step_cond)
                    exec_smt_block(
                        operation.body,
                        step_names,
                        step_types,
                        step_fields,
                        step_guard,
                    )
                    for idx_iv, iv in enumerate(operation.invariants):
                        iv_post = collect(
                            iv,
                            guard=guard,
                            active_names=step_names,
                            active_types=step_types,
                            active_fields=step_fields,
                        )
                        pending.append(
                            (
                                SideCondition(
                                    kind=f"while_invariant_step#{idx_iv}",
                                    detail=f"inductive invariant: {expression_to_source(iv)}",
                                    formula=guard_f(iv_post),
                                ),
                                list(step_premises),
                            )
                        )
                    dec_after = collect(
                        operation.decreases,
                        guard=guard,
                        active_names=step_names,
                        active_types=step_types,
                        active_fields=step_fields,
                    )
                    pending.append(
                        (
                            SideCondition(
                                kind="while_decreases_step",
                                detail=f"loop decreases strictly & stays >= 0: {expression_to_source(operation.decreases)}",
                                formula=guard_f(z3.And(dec_after >= 0, dec_after < dec_before)),
                            ),
                            list(step_premises),
                        )
                    )
                    for _pi in range(pending_step_start, len(pending)):
                        pending[_pi] = (pending[_pi][0], list(step_premises))

                    # 3. Havoc modified variables after loop exit & assume invariants + !condition
                    for mv in mod_vars:
                        m_type = cur_types.get(mv, "Int")
                        fid = fresh.get("while_exit", 0) + 1
                        fresh["while_exit"] = fid
                        exit_sym, _fr, exit_prems = symbolic_alloc(
                            f"_we_{mv}_{fid}",
                            m_type,
                            records=records,
                            principals=principals,
                            entities=entities,
                            refinements=refinements,
                            adts=adts,
                        )
                        cur_names[mv] = exit_sym
                        for ep in exit_prems:
                            premises.append(guard_f(ep))
                    for iv in operation.invariants:
                        iv_exit = collect(
                            iv,
                            guard=guard,
                            active_names=cur_names,
                            active_types=cur_types,
                            active_fields=cur_fields,
                        )
                        premises.append(guard_f(iv_exit))
                    cond_exit = collect(
                        operation.condition,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    premises.append(guard_f(z3.Not(cond_exit)))
                elif isinstance(operation, ConstructStatement):
                    entity = entities[operation.entity]
                    declared_types = {
                        declared.name: declared.type_name
                        for declared in entity.fields
                    }
                    encoded = {}
                    for name, value_expr in operation.fields.items():
                        val = collect(
                            value_expr,
                            guard=guard,
                            active_names=cur_names,
                            active_types=cur_types,
                            active_fields=cur_fields,
                        )
                        opt_inner = _unwrap_optional(declared_types[name])
                        if opt_inner is not None:
                            val = coerce_optional(val, opt_inner)
                        encoded[name] = val
                        require_range(
                            encoded[name],
                            declared_types[name],
                            f"{operation.binding}.{name} stays inside "
                            f"{declared_types[name]}",
                            guard=guard,
                        )
                        if declared_types[name] in refinements and refinements[declared_types[name]].predicate is not None:
                            ref = refinements[declared_types[name]]
                            ref_z3 = z3_expr(ref.predicate, {"self": encoded[name]}, {}, set(), {})
                            pending.append(
                                (
                                    SideCondition(
                                        "refinement",
                                        ref_z3,
                                        f"{operation.binding}.{name} satisfies refinement {ref.name}",
                                    ),
                                    list(premises) + ([guard] if guard is not None else []),
                                )
                            )
                    cur_fields[operation.binding] = encoded
                    constructed.add(operation.binding)
                    construct_guards.setdefault(operation.binding, []).append(
                        guard if guard is not None else z3.BoolVal(True)
                    )
                elif isinstance(operation, AggregateStatement):
                    prove_read_policies(operation, cur_names, cur_types, cur_fields, eff_guard)
                    result_type = transition.local_types[operation.binding]
                    # SQL computes the value. Only results that fit their Loom type continue.
                    value, _, result_prems = symbolic_alloc(
                        f"aggregate_{operation.binding}", result_type, records=records,
                        refinements=refinements,
                    )
                    if operation.method == "count":
                        result_prems.append(value >= 0)
                    premises.extend(result_prems)
                    cur_names[operation.binding] = value
                    cur_types[operation.binding] = result_type
                elif isinstance(operation, WhereStatement):
                    list_type = transition.local_types[operation.binding]
                    page_list_info = _unwrap_list(list_type)
                    needs_elements = True
                    if (
                        operation.binding == transition.query_page_binding
                        and page_list_info is not None
                        and page_list_info[1] > 32
                    ):
                        def _expr_uses_page_elements(node: Any) -> bool:
                            if node is None:
                                return False
                            if isinstance(node, (ArrayAccess, QuantifierExpr)):
                                target = node.array if isinstance(node, ArrayAccess) else node.collection
                                if isinstance(target, NameExpr) and target.name == operation.binding:
                                    return True
                                if (
                                    isinstance(target, FieldExpr)
                                    and isinstance(target.target, NameExpr)
                                    and target.target.name == "result"
                                    and target.field == "items"
                                ):
                                    return True
                            if isinstance(node, (list, tuple)):
                                return any(_expr_uses_page_elements(c) for c in node)
                            if hasattr(node, "__dataclass_fields__"):
                                return any(
                                    _expr_uses_page_elements(getattr(node, fn))
                                    for fn in node.__dataclass_fields__
                                    if fn != "span"
                                )
                            return False

                        def _ops_use_page_elements(ops: List[Statement]) -> bool:
                            for op in ops:
                                if isinstance(op, ForStatement):
                                    it = op.iterable
                                    if isinstance(it, NameExpr) and it.name == operation.binding:
                                        return True
                                    if (
                                        isinstance(it, FieldExpr)
                                        and isinstance(it.target, NameExpr)
                                        and it.target.name == "result"
                                        and it.field == "items"
                                    ):
                                        return True
                                if _expr_uses_page_elements(op):
                                    return True
                            return False

                        needs_elements = _ops_use_page_elements(transition.operations) or any(
                            _expr_uses_page_elements(ens) for ens in transition.ensures_exprs
                        )
                    if not needs_elements and page_list_info is not None:
                        _elem_type, p_bound = page_list_info
                        len_sym = z3.Int(f"where_{operation.binding}$len")
                        w_val = Z3List(elem_type=operation.entity, bound=p_bound, length=len_sym, elements=[])
                        w_prems = [len_sym >= 0, len_sym <= p_bound]
                    else:
                        w_val, _w_free, w_prems = symbolic_alloc(
                            f"where_{operation.binding}",
                            list_type,
                            records=records,
                            principals=principals,
                            entities=entities,
                        )
                    premises.extend(w_prems)
                    w_ent = entities[operation.entity]
                    w_ent_field_types = {f.name: f.type_name for f in w_ent.fields}
                    for idx_row, elem_map in enumerate(w_val.elements):
                        elem_names = dict(cur_names)
                        elem_names[operation.row_var] = elem_map
                        elem_types = dict(cur_types)
                        elem_types[operation.row_var] = operation.entity
                        for inv in w_ent.invariants:
                            if getattr(inv, "scope", None) is not None:
                                continue
                            inv_names = {**cur_names, **elem_map}
                            inv_fields = dict(cur_fields)
                            inv_fields[operation.row_var] = elem_map
                            inv_z3 = z3_expr(
                                inv.expression,
                                inv_names,
                                inv_fields,
                                enum_values,
                                fresh,
                                side=None,
                            )
                            premises.append(z3.Implies(idx_row < w_val.length, inv_z3))
                        pred_z3 = collect(
                            operation.predicate,
                            guard=guard,
                            active_names=elem_names,
                            active_types=elem_types,
                            active_fields=cur_fields,
                        )
                        premises.append(z3.Implies(idx_row < w_val.length, pred_z3))
                    cur_names[operation.binding] = w_val
                    cur_types[operation.binding] = list_type
                    prove_read_policies(operation, cur_names, cur_types, cur_fields, guard)
                    for join_index, include in enumerate(transition.query_includes.get(operation.binding, [])):
                        if not include.policies:
                            continue
                        assert transition.principal_param is not None
                        actor_name, actor_type = transition.principal_param
                        label = f"where_join_{operation.binding}_{join_index}"
                        target_row = {}
                        target_prems = []
                        for fld in entities[include.target].fields:
                            target_row[fld.name], _, fld_prems = symbolic_alloc(
                                f"{label}_{fld.name}", fld.type_name, records=records,
                                principals=principals, entities=entities, type_args=fld.type_args,
                            )
                            target_prems.extend(fld_prems)
                        matched = z3.Bool(f"{label}_matched")
                        present = z3.Bool(f"{label}_present")
                        predicates = []
                        for policy in include.policies:
                            predicates.append(
                                collect(
                                    policy.expression,
                                    guard=z3.And(*([guard] if guard is not None else []), matched, *target_prems, *predicates),
                                    active_names={"actor": cur_names[actor_name], "row": target_row},
                                    active_types={"actor": actor_type, "row": include.target},
                                    active_fields={},
                                )
                            )
                        # A LEFT JOIN projection is present exactly when a matching
                        # target exists and passes the generated policy condition.
                        projection = present == z3.And(matched, *predicates)
                        scope = list(premises) + target_prems + [projection, present]
                        if guard is not None:
                            scope.append(guard)
                        for policy, predicate in zip(include.policies, predicates):
                            pending.append(
                                (
                                    SideCondition(
                                        f"policy.{policy.name}", predicate,
                                        f"{policy.name} on included {operation.entity}.{include.field}",
                                        entity=include.target,
                                    ),
                                    scope,
                                )
                            )
                    executed_wheres.append(
                        (
                            operation,
                            w_val,
                            guard,
                            dict(cur_names),
                            dict(cur_types),
                            {k: dict(v) for k, v in cur_fields.items()},
                        )
                    )
                elif isinstance(operation, LookupStatement):
                    key_val = collect(
                        operation.key,
                        guard=guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    if operation.binding in cur_fields and "id" in cur_fields[operation.binding]:
                        eq_f = guard_f(cur_fields[operation.binding]["id"] == key_val)
                        premises.append(eq_f)
                        tracked_premises.append((f"lookup:{operation.binding}", eq_f))
                elif isinstance(operation, OutcomeStatement):
                    continue
                elif isinstance(operation, ReturnStatement):
                    val = collect(
                        operation.value,
                        guard=eff_guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    opt_inner = _unwrap_optional(transition.return_type) if transition.is_query else None
                    if opt_inner is not None:
                        val = coerce_optional(val, opt_inner)
                    if transition.is_query and transition.return_type:
                        return_type = (
                            transition.local_types[transition.query_page_binding]
                            if transition.query_page_binding else transition.return_type
                        )
                        require_range(
                            val,
                            return_type,
                            f"return value stays inside {return_type}",
                            guard=eff_guard,
                        )
                        if (
                            transition.return_type in refinements
                            and refinements[transition.return_type].predicate is not None
                        ):
                            ref = refinements[transition.return_type]
                            ref_z3 = z3_expr(ref.predicate, {"self": val}, {}, set(), {})
                            pending.append(
                                (
                                    SideCondition(
                                        "refinement",
                                        ref_z3,
                                        f"return value satisfies refinement {ref.name}",
                                    ),
                                    list(premises) + ([eff_guard] if eff_guard is not None else []),
                                )
                            )
                        ret_cond = eff_guard if eff_guard is not None else z3.BoolVal(True)
                        ret_state["value"] = (
                            val
                            if ret_state["value"] is None
                            else ite_sym(ret_cond, val, ret_state["value"])
                        )
                        ret_state["has_returned"] = (
                            z3.BoolVal(True)
                            if eff_guard is None
                            else z3.Or(ret_state["has_returned"], eff_guard)
                        )
                elif isinstance(operation, EnsureStatement):
                    cond_val = collect(
                        operation.condition,
                        guard=eff_guard,
                        active_names=cur_names,
                        active_types=cur_types,
                        active_fields=cur_fields,
                    )
                    gf = (
                        z3.Implies(eff_guard, cond_val)
                        if eff_guard is not None
                        else cond_val
                    )
                    premises.append(gf)
                    tracked_premises.append((f"ensure:{operation.reject_code}", gf))

        try:
            for param_name, type_name in transition.params.items():
                symbol, _free, prems = symbolic_alloc(
                    f"param_{param_name}",
                    type_name,
                    records=records,
                    principals=principals,
                    entities=entities,
                    refinements=refinements,
                    adts=adts,
                    type_args=getattr(transition, "param_type_args", {}).get(param_name),
                )
                names[param_name] = symbol
                premises.extend(prems)
                for pi, p in enumerate(prems):
                    tracked_premises.append((f"param:{param_name}#{pi}", p))

            pre_fields: Dict[str, Dict[str, Any]] = {}
            pre_names_snap: Dict[str, Any] = dict(names)
            read_lookups: List[Tuple[str, str]] = []
            for access in transition.reads:
                if access.field in {"__where__", "__aggregate__"}:
                    continue
                read_lookups.append((access.binding, access.entity))
                entity = entities[access.entity]
                fields[access.binding] = {}
                for declared in entity.fields:
                    symbol, _free, prems = symbolic_alloc(
                        f"{access.binding}_{declared.name}_pre",
                        declared.type_name,
                        records=records,
                        principals=principals,
                        entities=entities,
                        refinements=refinements,
                        adts=adts,
                        type_args=declared.type_args,
                    )
                    fields[access.binding][declared.name] = symbol
                    premises.extend(prems)
                    for pi, p in enumerate(prems):
                        tracked_premises.append((f"field:{access.binding}.{declared.name}#{pi}", p))
                pre_fields[access.binding] = dict(fields[access.binding])
                for invariant in entity.invariants:
                    if getattr(invariant, "scope", None) is not None:
                        continue
                    inv_f = collect(invariant.expression, access.binding)
                    premises.append(inv_f)
                    tracked_premises.append((f"pre_invariant:{entity.name}.{invariant.name}", inv_f))

            # PK -> Row functional congruence: two lookups of the same entity with equal primary
            # keys must observe identical pre-state field values.
            for i in range(len(read_lookups)):
                b1, e1 = read_lookups[i]
                if "id" not in pre_fields.get(b1, {}):
                    continue
                for j in range(i + 1, len(read_lookups)):
                    b2, e2 = read_lookups[j]
                    if e1 != e2 or "id" not in pre_fields.get(b2, {}):
                        continue
                    eq_fields = [
                        _sym_equal(pre_fields[b1][fname], pre_fields[b2][fname])
                        for fname in pre_fields[b1]
                        if fname != "id" and fname in pre_fields[b2]
                    ]
                    if eq_fields:
                        cong_f = z3.Implies(
                            pre_fields[b1]["id"] == pre_fields[b2]["id"],
                            z3.And(*eq_fields),
                        )
                        premises.append(cong_f)
                        tracked_premises.append((f"pk_congruence:{b1}={b2}", cong_f))

            seen_phantom_keys: set[Tuple[str, str, str]] = set()
            for read_b, read_ent_name in read_lookups:
                for rel in relations_by_entity.get(read_ent_name, []):
                    if getattr(rel, "scope", None) is not None:
                        continue
                    for rb in rel.bindings:
                        if rb.target_entity not in entities:
                            continue
                        if any(ce == rb.target_entity for _, ce in read_lookups):
                            continue
                        pkey = (read_b, rb.fk_field, rb.target_entity)
                        if pkey in seen_phantom_keys:
                            continue
                        seen_phantom_keys.add(pkey)
                        target_ent = entities[rb.target_entity]
                        phantom_name = f"__fk_{read_b}_{rb.fk_field}"
                        p_map: Dict[str, Any] = {}
                        p_prems: List[z3.BoolRef] = []
                        for declared in target_ent.fields:
                            sym, _fr, fprems = symbolic_alloc(
                                f"{phantom_name}_{declared.name}",
                                declared.type_name,
                                records=records,
                                principals=principals,
                                entities=entities,
                                refinements=refinements,
                                adts=adts,
                                type_args=declared.type_args,
                            )
                            p_map[declared.name] = sym
                            p_prems.extend(fprems)
                        fk_val = pre_fields[read_b][rb.fk_field]
                        if isinstance(fk_val, Z3Optional):
                            fk_guard: Optional[z3.BoolRef] = fk_val.is_some
                            fk_uuid = fk_val.value
                        else:
                            fk_guard = None
                            fk_uuid = fk_val
                        if "id" in p_map:
                            p_prems.append(p_map["id"] == fk_uuid)
                        for inv in target_ent.invariants:
                            if getattr(inv, "scope", None) is not None:
                                continue
                            p_inv = z3_expr(
                                inv.expression,
                                {**names, **p_map, "row": p_map},
                                {**pre_fields, "row": p_map},
                                enum_values,
                                fresh,
                                side=None,
                                forge_sigs=forge_sigs,
                                records=records,
                                adts=adts,
                            )
                            p_prems.append(p_inv)
                        if fk_guard is not None:
                            premises.extend(z3.Implies(fk_guard, p) for p in p_prems)
                        else:
                            premises.extend(p_prems)
                        phantom_targets.append((phantom_name, rb.target_entity, fk_guard))
                        phantom_fields[phantom_name] = p_map

            for read_b, read_ent_name in read_lookups:
                for rel in relations_by_entity.get(read_ent_name, []):
                    if getattr(rel, "scope", None) is not None:
                        continue
                    cands_per_binding = [
                        _all_target_cands(rb.target_entity)
                        for rb in rel.bindings
                    ]
                    if not cands_per_binding or not all(cands_per_binding):
                        continue
                    for combo in itertools.product(*cands_per_binding):
                        id_matches: List[z3.BoolRef] = []
                        opt_guards: List[z3.BoolRef] = []
                        bound_maps: Dict[str, Dict[str, Any]] = {}
                        for rb, (_cname, cmap, cguard) in zip(rel.bindings, combo):
                            if cguard is not None:
                                opt_guards.append(cguard)
                            fk_val = pre_fields[read_b][rb.fk_field]
                            if isinstance(fk_val, Z3Optional):
                                opt_guards.append(fk_val.is_some)
                                fk_uuid = fk_val.value
                            else:
                                fk_uuid = fk_val
                            id_matches.append(fk_uuid == cmap["id"])
                            bound_maps[rb.fk_field] = cmap
                        rel_names = {
                            **names,
                            **pre_fields[read_b],
                            "row": pre_fields[read_b],
                            **bound_maps,
                        }
                        rel_fields = {
                            **pre_fields,
                            **bound_maps,
                        }
                        rel_pre_z3 = collect(
                            rel.expression,
                            active_names=rel_names,
                            active_types=live_types,
                            active_fields=rel_fields,
                        )
                        premises.append(z3.Implies(z3.And(*id_matches, *opt_guards), rel_pre_z3))

            exec_smt_block(transition.operations, names, live_types, fields, None)
            if transition.is_query and ret_state["value"] is not None:
                result = ret_state["value"]
                if transition.query_page_binding:
                    result = {"items": result}
                names["result"] = result
                live_types["result"] = transition.return_type
                if isinstance(result, dict):
                    fields["result"] = result

            # Universal co-mutation non-aliasing premise: matches the emitted runtime's
            # HTTP 409 ALIASED_ROW_MUTATION check across all same-entity lookup bindings.
            for i in range(len(read_lookups)):
                b1, e1 = read_lookups[i]
                if b1 not in changed or "id" not in pre_fields.get(b1, {}):
                    continue
                for j in range(i + 1, len(read_lookups)):
                    b2, e2 = read_lookups[j]
                    if e1 != e2 or b2 not in changed or "id" not in pre_fields.get(b2, {}):
                        continue
                    w1 = z3.Or(*write_guards.get(b1, [z3.BoolVal(True)]))
                    w2 = z3.Or(*write_guards.get(b2, [z3.BoolVal(True)]))
                    distinct_f = z3.Implies(
                        z3.And(w1, w2),
                        pre_fields[b1]["id"] != pre_fields[b2]["id"],
                    )
                    premises.append(distinct_f)
                    tracked_premises.append((f"distinct_mut:{b1}!={b2}", distinct_f))

            read_or_create = [(b, e, "read", None) for b, e in read_lookups]
            read_or_create.extend(
                (b, transition.bindings[b], "create", z3.Or(*construct_guards[b]))
                for b in sorted(constructed)
            )
            for binding_name, entity_name, action, guard in read_or_create:
                ent_policies = [
                    pol
                    for pol in policies_by_entity.get(entity_name, [])
                    if getattr(pol, "action", None) in (None, action)
                    and (action == "create" or pol.field_name is None)
                ]
                for pol in ent_policies:
                    scope = list(premises) + ([guard] if guard is not None else [])
                    if transition.principal_param is None:
                        operation = "constructing" if action == "create" else "reading"
                        pending.append(
                            (
                                SideCondition(
                                    f"policy.{pol.name}",
                                    z3.BoolVal(False),
                                    f"{pol.name}: {operation} {entity_name} requires a principal parameter",
                                    entity=entity_name,
                                ),
                                scope,
                            )
                        )
                    else:
                        actor_name, actor_t = transition.principal_param
                        p_names = dict(names)
                        p_names["actor"] = names[actor_name]
                        p_names["row"] = fields[binding_name]
                        p_types = dict(live_types)
                        p_types["actor"] = actor_t
                        p_types["row"] = entity_name
                        p_fields = {k: v for k, v in fields.items() if k not in ("row", "actor")}
                        pol_z3 = collect(
                            pol.expression,
                            guard=guard,
                            active_names=p_names,
                            active_types=p_types,
                            active_fields=p_fields,
                        )
                        pending.append(
                            (
                                SideCondition(
                                    f"policy.{pol.name}",
                                    pol_z3,
                                    f"{pol.name} on {entity_name} ({binding_name})",
                                    entity=entity_name,
                                ),
                                scope,
                            )
                        )
            for binding_name in sorted(changed):
                if binding_name not in pre_fields:
                    continue
                entity_name = transition.bindings[binding_name]
                upd_policies = [
                    pol
                    for pol in policies_by_entity.get(entity_name, [])
                    if pol.field_name is None and getattr(pol, "action", None) == "update"
                ]
                for pol in upd_policies:
                    scope = list(premises) + [z3.Or(*write_guards[binding_name])]
                    if transition.principal_param is None:
                        pending.append(
                            (
                                SideCondition(
                                    f"policy.{pol.name}",
                                    z3.BoolVal(False),
                                    f"{pol.name}: updating {entity_name} requires a principal parameter",
                                    entity=entity_name,
                                ),
                                scope,
                            )
                        )
                    else:
                        actor_name, actor_t = transition.principal_param
                        p_names = dict(names)
                        p_names["actor"] = names[actor_name]
                        p_names["row"] = fields[binding_name]
                        p_types = dict(live_types)
                        p_types["actor"] = actor_t
                        p_types["row"] = entity_name
                        p_fields = {k: v for k, v in fields.items() if k not in ("row", "actor")}
                        p_pre_names = dict(pre_names_snap)
                        p_pre_names["actor"] = names[actor_name]
                        p_pre_names["row"] = pre_fields[binding_name]
                        p_pre_fields = {k: v for k, v in pre_fields.items() if k not in ("row", "actor")}
                        pol_z3 = collect(
                            pol.expression,
                            guard=z3.Or(*write_guards[binding_name]),
                            active_names=p_names,
                            active_types=p_types,
                            active_fields=p_fields,
                            pre_names=p_pre_names,
                            pre_fields=p_pre_fields,
                            allow_old=True,
                        )
                        pending.append(
                            (
                                SideCondition(
                                    f"policy.{pol.name}",
                                    pol_z3,
                                    f"{pol.name} on update {entity_name} ({binding_name})",
                                    entity=entity_name,
                                ),
                                scope,
                            )
                        )
        except (
            SymbolicUnsupported,
            ValueError,
            TypeError,
            z3.Z3Exception,
            KeyError,
        ) as exc:
            unsupported = str(exc)

        if "Clock.now" in fresh:
            clock_prems = range_premises(fresh["Clock.now"], "Timestamp")
            premises.extend(clock_prems)
            for _cond, sc_scope in pending:
                sc_scope.extend(clock_prems)

        if unsupported:
            report.obligations.append(
                Obligation(
                    contract=transition.contract,
                    entity="transition",
                    invariant="supported_semantics",
                    formula=unsupported,
                    status="unsupported",
                )
            )
            report.passed = False
            continue

        reach_status, reach_core = _check_satisfiable_tracked(tracked_premises)
        if reach_status == "unsat":
            report.passed = False
            report.semantic_dof[f"{system.name}.{transition.contract}"] = {
                "status": "empty",
                "cardinality": 0,
                "dimensions": reach_core,
                "notes": "unreachable accept path (DoF = 0)",
            }
            report.obligations.append(
                Obligation(
                    contract=transition.contract,
                    entity=system.name,
                    invariant="dof.contract_reachable",
                    formula=f"Contract {transition.contract} accept path is unreachable (DoF = 0)",
                    status="sat",
                    counterexample={"dof": "0", "unsat_core": ", ".join(reach_core)},
                )
            )
        else:
            report.semantic_dof[f"{system.name}.{transition.contract}"] = {
                "status": "finite",
                "cardinality": 1,
                "dimensions": ["accept_path"],
                "notes": "satisfiable contract accept path",
            }

        for condition, scope in pending:
            status, counterexample = _discharge(scope, condition.formula)
            if status != "unsat":
                report.passed = False
            ob = Obligation(
                contract=transition.contract,
                entity=condition.entity,
                invariant=condition.kind,
                formula=condition.detail,
                status=status,
                counterexample=counterexample,
                proof_tier=TIER_Z3_ORACLE,
            )
            report.obligations.append(ob)

        for binding in sorted(changed | constructed):
            entity = entities[transition.bindings[binding]]
            for invariant in entity.invariants:
                sc = getattr(invariant, "scope", None)
                if sc == "pairwise":
                    continue
                if sc == "create" and binding not in constructed:
                    continue
                if sc == "update" and (binding not in changed or binding not in pre_fields):
                    continue
                binding_type_of = expression_type_resolver(
                    transition, system, binding, allow_old=(sc == "update")
                )
                try:
                    post = invariant_expr(
                        invariant.expression,
                        binding,
                        names,
                        fields,
                        enum_values,
                        fresh,
                        binding_type_of,
                        pre_fields=pre_fields if sc == "update" else None,
                    )
                    status, counterexample = _discharge(premises, post)
                    if status != "unsat":
                        report.passed = False
                    ob = Obligation(
                        contract=transition.contract,
                        entity=entity.name,
                        invariant=invariant.name,
                        formula=(
                            f"{' and '.join(map(str, premises))} => "
                            f"{expression_to_source(invariant.expression)}"
                        ),
                        status=status,
                        counterexample=counterexample,
                        proof_tier=TIER_Z3_ORACLE,
                    )
                    report.obligations.append(ob)
                except (
                    SymbolicUnsupported,
                    ValueError,
                    TypeError,
                    z3.Z3Exception,
                ) as exc:
                    report.obligations.append(
                        Obligation(
                            contract=transition.contract,
                            entity=entity.name,
                            invariant=invariant.name,
                            formula=str(exc),
                            status="unsupported",
                        )
                    )
                    report.passed = False

        # --- Pairwise Entity Invariants & Partial Unique Indexes -------------
        def _pw_sym_eq(a: Any, b: Any) -> z3.BoolRef:
            if isinstance(a, Z3Optional) and isinstance(b, Z3Optional):
                return z3.And(a.is_some == b.is_some, z3.Implies(a.is_some, _pw_sym_eq(a.value, b.value)))
            if isinstance(a, dict) and isinstance(b, dict):
                common = set(a.keys()) & set(b.keys())
                return z3.And(*[_pw_sym_eq(a[k], b[k]) for k in sorted(common)]) if common else z3.BoolVal(True)
            if isinstance(a, Z3List) and isinstance(b, Z3List):
                n = min(len(a.elements), len(b.elements))
                return z3.And(
                    a.length == b.length,
                    *[z3.Implies(k < a.length, _pw_sym_eq(a.elements[k], b.elements[k])) for k in range(n)],
                )
            return a == b

        def _pw_eval_inv(inv_expr: Any, va: str, vb: str, row_a: Dict[str, Any], row_b: Dict[str, Any]) -> z3.BoolRef:
            p_names = dict(names)
            p_names[va] = row_a
            p_names[vb] = row_b
            p_fields = dict(fields)
            p_fields[va] = row_a
            p_fields[vb] = row_b
            return z3_expr(
                inv_expr,
                p_names,
                p_fields,
                enum_values,
                fresh,
                side=None,
                forge_sigs=forge_sigs,
                records=records,
                adts=adts,
            )

        def _pw_eval_uq(uq_fields: List[str], uq_where: Any, row_a: Dict[str, Any], row_b: Dict[str, Any]) -> z3.BoolRef:
            wa_names = {**names, **row_a, "row": row_a}
            wb_names = {**names, **row_b, "row": row_b}
            where_a = z3_expr(uq_where, wa_names, {**fields, "row": row_a}, enum_values, fresh, side=None, forge_sigs=forge_sigs, records=records, adts=adts)
            where_b = z3_expr(uq_where, wb_names, {**fields, "row": row_b}, enum_values, fresh, side=None, forge_sigs=forge_sigs, records=records, adts=adts)
            cols_eq = z3.And(*[_pw_sym_eq(row_a[fn], row_b[fn]) for fn in uq_fields])
            return z3.Implies(z3.And(where_a, where_b), z3.Not(cols_eq))

        for binding in sorted(changed | constructed):
            entity = entities[transition.bindings[binding]]
            pw_invs = [
                inv
                for inv in entity.invariants
                if getattr(inv, "scope", None) == "pairwise" and getattr(inv, "pairwise_vars", None)
            ]
            partial_uqs = [
                uq for uq in getattr(entity, "uniques", []) if getattr(uq, "where", None) is not None
            ]
            if not pw_invs and not partial_uqs:
                continue
            try:
                sib_map: Dict[str, Any] = {}
                sib_prems: List[z3.BoolRef] = []
                for fld in entity.fields:
                    sym, _fr, fprems = symbolic_alloc(
                        f"sib_{binding}_{fld.name}",
                        fld.type_name,
                        records=records,
                        principals=principals,
                        entities=entities,
                        refinements=refinements,
                        adts=adts,
                        type_args=fld.type_args,
                    )
                    sib_map[fld.name] = sym
                    sib_prems.extend(fprems)
                for inv in entity.invariants:
                    if getattr(inv, "scope", None) is not None:
                        continue
                    sib_inv = z3_expr(
                        inv.expression,
                        {**names, **sib_map, "row": sib_map},
                        {**fields, "row": sib_map},
                        enum_values,
                        fresh,
                        side=None,
                        forge_sigs=forge_sigs,
                        records=records,
                        adts=adts,
                    )
                    sib_prems.append(sib_inv)
                sib_prems.extend(_pre_relations_for_row(entity.name, sib_map))
                if "id" in sib_map:
                    if binding in pre_fields and "id" in pre_fields[binding]:
                        sib_prems.append(sib_map["id"] != pre_fields[binding]["id"])
                        for inv in pw_invs:
                            va, vb = inv.pairwise_vars
                            sib_prems.append(_pw_eval_inv(inv.expression, va, vb, pre_fields[binding], sib_map))
                            sib_prems.append(_pw_eval_inv(inv.expression, va, vb, sib_map, pre_fields[binding]))
                        for uq in partial_uqs:
                            sib_prems.append(_pw_eval_uq(uq.fields, uq.where, pre_fields[binding], sib_map))
                    if "id" in fields[binding]:
                        sib_prems.append(sib_map["id"] != fields[binding]["id"])
                    for other_b, other_ent in read_lookups:
                        if other_b == binding or other_ent != entity.name:
                            continue
                        if other_b in changed:
                            sib_prems.append(sib_map["id"] != pre_fields[other_b]["id"])
                        else:
                            eq_fields = [_pw_sym_eq(sib_map[fn], pre_fields[other_b][fn]) for fn in sib_map if fn in pre_fields[other_b]]
                            if eq_fields:
                                sib_prems.append(z3.Implies(sib_map["id"] == pre_fields[other_b]["id"], z3.And(*eq_fields)))
                for w_op, w_val, w_guard, w_names, _w_types, w_fields in executed_wheres:
                    if w_op.entity != entity.name:
                        continue
                    pw_w_names = dict(w_names)
                    pw_w_names[w_op.row_var] = sib_map
                    pw_w_fields = dict(w_fields)
                    pw_w_fields[w_op.row_var] = sib_map
                    pred_on_sib = z3_expr(
                        w_op.predicate,
                        pw_w_names,
                        pw_w_fields,
                        enum_values,
                        fresh,
                        side=None,
                        forge_sigs=forge_sigs,
                        records=records,
                        adts=adts,
                    )
                    elem_matches = [
                        z3.And(
                            k < w_val.length,
                            *[_pw_sym_eq(sib_map[fn], w_val.elements[k][fn]) for fn in sib_map if isinstance(w_val.elements[k], dict) and fn in w_val.elements[k]],
                        )
                        for k in range(w_val.bound)
                    ]
                    in_returned = z3.Or(*elem_matches) if elem_matches else z3.BoolVal(False)
                    guard_clause = w_guard if w_guard is not None else z3.BoolVal(True)
                    sib_prems.append(
                        z3.Implies(
                            z3.And(guard_clause, w_val.length < w_op.limit, pred_on_sib),
                            in_returned,
                        )
                    )
                co_writes = [
                    b2
                    for b2 in sorted(changed | constructed)
                    if b2 != binding and transition.bindings.get(b2) == entity.name
                ]
                all_prems = premises + sib_prems
                for inv in pw_invs:
                    va, vb = inv.pairwise_vars
                    conj = [
                        _pw_eval_inv(inv.expression, va, vb, fields[binding], sib_map),
                        _pw_eval_inv(inv.expression, va, vb, sib_map, fields[binding]),
                    ]
                    for b2 in co_writes:
                        cow_f = _pw_eval_inv(inv.expression, va, vb, fields[binding], fields[b2])
                        if "id" in fields[binding] and "id" in fields[b2]:
                            conj.append(z3.Implies(fields[binding]["id"] != fields[b2]["id"], cow_f))
                        else:
                            conj.append(cow_f)
                    status, counterexample = _discharge(all_prems, z3.And(*conj))
                    if status != "unsat":
                        report.passed = False
                    report.obligations.append(
                        Obligation(
                            contract=transition.contract,
                            entity=entity.name,
                            invariant=inv.name,
                            formula=f"pairwise ({va}, {vb}): {expression_to_source(inv.expression)}",
                            status=status,
                            counterexample=counterexample,
                            proof_tier=TIER_Z3_ORACLE,
                        )
                    )
                for uq in partial_uqs:
                    uq_name = f"unique_{'_'.join(uq.fields)}_where"
                    conj = [_pw_eval_uq(uq.fields, uq.where, fields[binding], sib_map)]
                    for b2 in co_writes:
                        cow_f = _pw_eval_uq(uq.fields, uq.where, fields[binding], fields[b2])
                        if "id" in fields[binding] and "id" in fields[b2]:
                            conj.append(z3.Implies(fields[binding]["id"] != fields[b2]["id"], cow_f))
                        else:
                            conj.append(cow_f)
                    status, counterexample = _discharge(all_prems, z3.And(*conj))
                    if status != "unsat":
                        report.passed = False
                    report.obligations.append(
                        Obligation(
                            contract=transition.contract,
                            entity=entity.name,
                            invariant=uq_name,
                            formula=f"unique ({', '.join(uq.fields)}) where {expression_to_source(uq.where)}",
                            status=status,
                            counterexample=counterexample,
                            proof_tier=TIER_Z3_ORACLE,
                        )
                    )
            except (
                SymbolicUnsupported,
                ValueError,
                TypeError,
                z3.Z3Exception,
            ) as exc:
                for inv in pw_invs:
                    report.obligations.append(
                        Obligation(
                            contract=transition.contract,
                            entity=entity.name,
                            invariant=inv.name,
                            formula=str(exc),
                            status="unsupported",
                        )
                    )
                for uq in partial_uqs:
                    report.obligations.append(
                        Obligation(
                            contract=transition.contract,
                            entity=entity.name,
                            invariant=f"unique_{'_'.join(uq.fields)}_where",
                            formula=str(exc),
                            status="unsupported",
                        )
                    )
                report.passed = False

        # --- Lifecycle Enum Transitions Proofs -------------------------------
        for binding in sorted(changed):
            if binding not in pre_fields:
                continue
            entity = entities[transition.bindings[binding]]
            for tdecl in getattr(entity, "transitions", []):
                pre_val = pre_fields[binding][tdecl.field_name]
                post_val = fields[binding][tdecl.field_name]
                if pre_val is post_val:
                    continue
                rule_clauses = [
                    z3.And(
                        pre_val == z3.StringVal(r.from_state),
                        z3.Or(*[post_val == z3.StringVal(s) for s in r.to_states]),
                    )
                    for r in tdecl.rules
                    if r.to_states
                ]
                allowed = z3.Or(post_val == pre_val, *rule_clauses)
                status, counterexample = _discharge(premises, allowed)
                if status != "unsat":
                    report.passed = False
                rules_desc = ", ".join(
                    f"{r.from_state} -> {' | '.join(r.to_states)}" for r in tdecl.rules
                )
                ob = Obligation(
                    contract=transition.contract,
                    entity=entity.name,
                    invariant=f"transitions.{tdecl.field_name}",
                    formula=f"{tdecl.field_name} in {{{rules_desc}}}",
                    status=status,
                    counterexample=counterexample,
                    proof_tier=TIER_Z3_ORACLE,
                )
                report.obligations.append(ob)

        # --- Cross-Entity Relation Proofs ------------------------------------
        def _rel_touched_entity_fields(rel: RelationDecl, ent: Any) -> set[str]:
            ent_fnames = {f.name for f in ent.fields}
            touched = {rb.fk_field for rb in rel.bindings}

            def walk(expr: Any) -> None:
                if expr is None:
                    return
                if isinstance(expr, NameExpr):
                    if expr.name in ent_fnames:
                        touched.add(expr.name)
                elif isinstance(expr, FieldExpr):
                    if isinstance(expr.target, NameExpr) and expr.target.name == "row":
                        if expr.field in ent_fnames:
                            touched.add(expr.field)
                    else:
                        walk(expr.target)
                elif isinstance(expr, UnaryExpr):
                    walk(expr.operand)
                elif isinstance(expr, BinaryExpr):
                    walk(expr.left)
                    walk(expr.right)
                elif isinstance(expr, CallExpr):
                    for a in expr.args:
                        walk(a)

            walk(rel.expression)
            return touched

        for binding in sorted(changed | constructed):
            entity = entities[transition.bindings[binding]]
            for rel in relations_by_entity.get(entity.name, []):
                rsc = getattr(rel, "scope", None)
                if rsc == "create" and binding not in constructed:
                    continue
                if rsc == "update" and (binding not in changed or binding not in pre_fields):
                    continue
                if rsc is None and binding not in constructed and binding in pre_fields:
                    touched = _rel_touched_entity_fields(rel, entity)
                    if all(
                        fields[binding][f] is pre_fields[binding][f]
                        for f in touched
                        if f in fields[binding]
                    ):
                        continue
                try:
                    cands_per_binding = [
                        [
                            cand
                            for cand in sorted(fields.keys())
                            if transition.bindings.get(cand) == rb.target_entity
                        ]
                        for rb in rel.bindings
                    ]
                    opt_guards = []
                    for rb in rel.bindings:
                        fk_val = fields[binding][rb.fk_field]
                        if isinstance(fk_val, Z3Optional):
                            opt_guards.append(fk_val.is_some)
                    combo_clauses = []
                    if cands_per_binding and all(cands_per_binding):
                        for combo in itertools.product(*cands_per_binding):
                            id_matches = []
                            for rb, cand in zip(rel.bindings, combo):
                                fk_val = fields[binding][rb.fk_field]
                                fk_uuid = fk_val.value if isinstance(fk_val, Z3Optional) else fk_val
                                id_matches.append(fk_uuid == fields[cand]["id"])
                            rel_names = {
                                **names,
                                **fields[binding],
                                "row": fields[binding],
                                **{rb.fk_field: fields[c] for rb, c in zip(rel.bindings, combo)},
                            }
                            if transition.principal_param is not None:
                                rel_names["actor"] = names[transition.principal_param[0]]
                            rel_fields = {
                                **fields,
                                **{rb.fk_field: fields[c] for rb, c in zip(rel.bindings, combo)},
                            }
                            rel_pre_names: Optional[Dict[str, Any]] = None
                            rel_pre_fields: Optional[Dict[str, Dict[str, Any]]] = None
                            if rsc in ("create", "update"):
                                rel_pre_names = dict(pre_names_snap)
                                if transition.principal_param is not None:
                                    rel_pre_names["actor"] = names[transition.principal_param[0]]
                                rel_pre_fields = dict(pre_fields)
                                if binding in pre_fields:
                                    rel_pre_names.update(pre_fields[binding])
                                    rel_pre_names["row"] = pre_fields[binding]
                                for rb, c in zip(rel.bindings, combo):
                                    if c in pre_fields:
                                        rel_pre_names[rb.fk_field] = pre_fields[c]
                                        rel_pre_fields[rb.fk_field] = pre_fields[c]
                            rel_z3 = z3_expr(
                                rel.expression,
                                rel_names,
                                rel_fields,
                                enum_values,
                                fresh,
                                side=None,
                                forge_sigs=forge_sigs,
                                records=records,
                                adts=adts,
                                pre_names=rel_pre_names,
                                pre_fields=rel_pre_fields,
                            )
                            combo_clauses.append(z3.And(*id_matches, rel_z3))
                    body = z3.Or(*combo_clauses) if combo_clauses else z3.BoolVal(False)
                    formula = z3.Implies(z3.And(*opt_guards), body) if opt_guards else body
                    status, counterexample = _discharge(premises, formula)
                    if status != "unsat":
                        report.passed = False
                    ob = Obligation(
                        contract=transition.contract,
                        entity=entity.name,
                        invariant=f"relation.{rel.name}",
                        formula=expression_to_source(rel.expression),
                        status=status,
                        counterexample=counterexample,
                        proof_tier=TIER_Z3_ORACLE,
                    )
                    report.obligations.append(ob)
                except (
                    SymbolicUnsupported,
                    ValueError,
                    TypeError,
                    z3.Z3Exception,
                ) as exc:
                    report.obligations.append(
                        Obligation(
                            contract=transition.contract,
                            entity=entity.name,
                            invariant=f"relation.{rel.name}",
                            formula=str(exc),
                            status="unsupported",
                        )
                    )
                    report.passed = False

        for idx, ens in enumerate(getattr(transition, "ensures_exprs", [])):
            try:
                ens_z3 = z3_expr(
                    ens,
                    names,
                    fields,
                    enum_values,
                    fresh,
                    side=None,
                    forge_sigs=forge_sigs,
                    records=records,
                    adts=adts,
                    pre_names=pre_names_snap,
                    pre_fields=pre_fields,
                )
                status, counterexample = _discharge(premises, ens_z3)
                if status != "unsat":
                    report.passed = False
                report.obligations.append(
                    Obligation(
                        contract=transition.contract,
                        entity=transition.contract,
                        invariant=f"ensures.{idx}",
                        formula=expression_to_source(ens),
                        status=status,
                        counterexample=counterexample,
                        proof_tier=TIER_Z3_ORACLE,
                    )
                )
            except (
                SymbolicUnsupported,
                ValueError,
                TypeError,
                z3.Z3Exception,
            ) as exc:
                report.obligations.append(
                    Obligation(
                        contract=transition.contract,
                        entity=transition.contract,
                        invariant=f"ensures.{idx}",
                        formula=str(exc),
                        status="unsupported",
                    )
                )
                report.passed = False

        if cache_enabled:
            active_cache.put(t_key, report.obligations[t_obs_start:])

    # --- Seam Loop Verification (Phase 2) ------------------------------------
    for system in program.systems:
        for seam in system.seams:
            from skylang.loom.ast.nodes import SeamIfStatement, SeamMatchStatement

            def _has_while(stmts: List[Any]) -> bool:
                for st in stmts:
                    if isinstance(st, SeamWhileStatement):
                        return True
                    if isinstance(st, SeamIfStatement):
                        if _has_while(st.then_body) or _has_while(st.else_body):
                            return True
                    if isinstance(st, SeamMatchStatement):
                        if any(_has_while(arm.body) for arm in st.arms):
                            return True
                return False

            if (_has_while(seam.body) or _has_while(getattr(seam, "on_stitch_body", []))) and not seam.decreases:
                seam_waivers = list(getattr(seam, "waivers", []))
                if "@infinite" in seam_waivers or "@unchecked" in seam_waivers:
                    report.waivers.append(
                        {"system": system.name, "seam": seam.name, "waivers": seam_waivers}
                    )
                else:
                    report.passed = False
                    report.obligations.append(
                        Obligation(
                            contract=seam.name,
                            entity="seam",
                            invariant="seam.ambiguity_gate",
                            formula=f"Seam {seam.name} has a while loop without 'decreases' or '@infinite'/'@unchecked' waiver",
                            status="sat",
                            counterexample={"code": "LXV003"},
                        )
                    )
                continue
            if not seam.decreases:
                continue

            var_name = seam.decreases
            seam_type_of = seam_type_resolver(seam)
            names: Dict[str, z3.ExprRef] = {}
            premises: List[z3.BoolRef] = []

            for param in seam.params:
                symbol = symbol_for(param.name, param.type_name)
                names[param.name] = symbol
                premises.extend(range_premises(symbol, param.type_name))

            if var_name not in names:
                report.obligations.append(
                    Obligation(
                        contract=seam.name,
                        entity="seam",
                        invariant="decreases_variable_defined",
                        formula=f"decreases variable {var_name!r} is not defined in parameters",
                        status="failed",
                    )
                )
                report.passed = False
                continue

            for stmt in seam.body:
                def verify_loop(s):
                    if isinstance(s, SeamWhileStatement):
                        enum_values = set()
                        fresh = {}
                        side = []
                        try:
                            z3_cond = z3_expr(
                                s.condition,
                                names,
                                {},
                                enum_values,
                                fresh,
                                seam_type_of,
                                side,
                            )
                            loop_premises = list(premises) + [z3_cond]
                            initial_val = names[var_name]

                            loop_names = dict(names)
                            for body_stmt in s.body:
                                if isinstance(body_stmt, SeamAssignStatement):
                                    val_expr = z3_expr(
                                        body_stmt.value,
                                        loop_names,
                                        {},
                                        enum_values,
                                        fresh,
                                        seam_type_of,
                                        side,
                                    )
                                    old = loop_names[body_stmt.target]
                                    if body_stmt.op == "-=":
                                        updated = old - val_expr
                                    elif body_stmt.op == "+=":
                                        updated = old + val_expr
                                    elif body_stmt.op == "=":
                                        updated = val_expr
                                    loop_names[body_stmt.target] = updated
                                elif isinstance(body_stmt, SeamEnsureStatement):
                                    cond_val = z3_expr(
                                        body_stmt.condition,
                                        loop_names,
                                        {},
                                        enum_values,
                                        fresh,
                                        seam_type_of,
                                        side,
                                    )
                                    loop_premises.append(cond_val)

                            final_val = loop_names[var_name]

                            # 1. Progress: final_val < initial_val
                            progress_goal = final_val < initial_val
                            status_progress, ce_progress = _discharge(
                                loop_premises, progress_goal
                            )
                            if status_progress != "unsat":
                                report.passed = False
                            report.obligations.append(
                                Obligation(
                                    contract=seam.name,
                                    entity="loop_termination",
                                    invariant="progress",
                                    formula=f"{initial_val} -> {final_val} strictly decreases",
                                    status=status_progress,
                                    counterexample=ce_progress,
                                )
                            )

                            # 2. Boundedness: initial_val >= 0
                            boundedness_goal = initial_val >= 0
                            status_bound, ce_bound = _discharge(
                                loop_premises, boundedness_goal
                            )
                            if status_bound != "unsat":
                                report.passed = False
                            report.obligations.append(
                                Obligation(
                                    contract=seam.name,
                                    entity="loop_termination",
                                    invariant="boundedness",
                                    formula=f"{initial_val} >= 0",
                                    status=status_bound,
                                    counterexample=ce_bound,
                                )
                            )

                        except Exception as exc:
                            report.obligations.append(
                                Obligation(
                                    contract=seam.name,
                                    entity="loop_termination",
                                    invariant="supported_semantics",
                                    formula=str(exc),
                                    status="unsupported",
                                )
                            )
                            report.passed = False

                    elif hasattr(s, "body"):
                        for child in s.body:
                            verify_loop(child)

                verify_loop(stmt)

    # Phase 5: Verified Migrations
    for transition in program.transitions:
        from_sys = next((sys for sys in program.systems if sys.name == transition.from_system), None)
        to_sys = next((sys for sys in program.systems if sys.name == transition.to_system), None)
        if not from_sys or not to_sys:
            continue

        entities_from = {e.name: e for e in from_sys.entities}
        entities_to = {e.name: e for e in to_sys.entities}

        enum_values = {
            value
            for system in (from_sys, to_sys)
            for entity in system.entities
            for declared in entity.fields
            if declared.type_name == "Enum"
            for value in declared.type_args
        }

        for stmt in transition.body:
            if isinstance(stmt, MigrateForEach):
                entity_name = stmt.entity
                binding = stmt.binding

                if entity_name not in entities_from or entity_name not in entities_to:
                    continue

                entity_from = entities_from[entity_name]
                entity_to = entities_to[entity_name]

                names: Dict[str, z3.ExprRef] = {}
                fields: Dict[str, Dict[str, z3.ExprRef]] = {}
                fresh: Dict[str, z3.ExprRef] = {}
                premises: List[z3.BoolRef] = []

                fields[binding] = {}
                for declared in entity_from.fields:
                    symbol, _free, prems = symbolic_alloc(
                        f"{binding}_{declared.name}_pre",
                        declared.type_name,
                        type_args=declared.type_args,
                    )
                    fields[binding][declared.name] = symbol
                    premises.extend(prems)

                type_of_from = make_entity_type_resolver(entity_from)
                for invariant in entity_from.invariants:
                    if getattr(invariant, "scope", None) is not None:
                        continue
                    try:
                        val = invariant_expr(
                            invariant.expression,
                            binding,
                            names,
                            fields,
                            enum_values,
                            fresh,
                            type_of_from,
                        )
                        premises.append(val)
                    except Exception:
                        pass

                type_of_to = make_entity_type_resolver(entity_to)

                def collect(expr) -> z3.ExprRef:
                    side = []
                    val = z3_expr(
                        expr, names, fields, enum_values, fresh, type_of_to, side
                    )
                    return val

                try:
                    for body_stmt in stmt.body:
                        if isinstance(body_stmt, MigrateAssign):
                            val_z3 = collect(body_stmt.value)
                            target_declared = next(
                                f for f in entity_to.fields if f.name == body_stmt.field
                            )
                            opt_inner = _unwrap_optional(target_declared.type_name)
                            if opt_inner is not None:
                                val_z3 = coerce_optional(val_z3, opt_inner)
                            fields[binding] = dict(fields[binding])
                            fields[binding][body_stmt.field] = val_z3
                            premises.extend(range_premises(val_z3, target_declared.type_name))
                except Exception as exc:
                    report.obligations.append(
                        Obligation(
                            contract=transition.name,
                            entity=entity_name,
                            invariant="supported_semantics",
                            formula=str(exc),
                            status="unsupported",
                        )
                    )
                    report.passed = False
                    continue

                for invariant in entity_to.invariants:
                    if getattr(invariant, "scope", None) is not None:
                        continue
                    try:
                        post = invariant_expr(
                            invariant.expression,
                            binding,
                            names,
                            fields,
                            enum_values,
                            fresh,
                            type_of_to,
                        )
                        status, counterexample = _discharge(premises, post)
                        if status != "unsat":
                            report.passed = False
                        ob = Obligation(
                            contract=transition.name,
                            entity=entity_name,
                            invariant=invariant.name,
                            formula=f"satisfies target invariant: {expression_to_source(invariant.expression)}",
                            status=status,
                            counterexample=counterexample,
                            proof_tier=TIER_Z3_ORACLE,
                        )
                        report.obligations.append(ob)
                    except Exception as exc:
                        report.obligations.append(
                            Obligation(
                                contract=transition.name,
                                entity=entity_name,
                                invariant=invariant.name,
                                formula=str(exc),
                                status="unsupported",
                            )
                        )
                        report.passed = False

    try:
        constructive_map = classify_constructive_obligations(program, transitions)
    except Exception:
        constructive_map = {}
    cert_entries: List[Dict[str, Any]] = []
    ir = source_ir if source_ir is not None else contract_ir(program)
    # Only obligations the checker can derive from the contract IR may carry a non-oracle
    # witness (E3 v2 source binding); the rest are reported as Z3 oracle proofs.
    bindable = derive_obligations(ir)[1] if ir is not None else set()
    ir_digest = canonical_hash(ir) if ir is not None else None
    overflow_cache: Dict[str, Optional[Tuple[Dict[str, Any], List[str]]]] = {}

    def _ir_sec_ok(ob: Obligation, is_policy: bool) -> bool:
        try:
            return check_ir_sec(
                ir,
                {"contract": ob.contract, "entity": ob.entity, "invariant": ob.invariant},
                is_policy,
            )[0]
        except (KeyError, IndexError, TypeError, ValueError, StopIteration):
            return False

    for ob in report.obligations:
        tier_key = f"{ob.contract}/{ob.entity}/{ob.invariant}"
        if ob.status == "unsat":
            ckey = (ob.contract, ob.entity, ob.invariant)
            assumes: List[str] = []
            w_cand = constructive_map.get(ckey)
            if ckey not in bindable:
                ob.proof_tier = TIER_Z3_ORACLE
                witness = {"kind": "z3_oracle"}
            elif ob.invariant.startswith("policy.") and _ir_sec_ok(ob, True):
                ob.proof_tier = TIER_CONSTRUCTION
                witness = {"kind": "ir_policy"}
            elif ob.invariant.startswith("transitions.") and _ir_sec_ok(ob, False):
                ob.proof_tier = TIER_CONSTRUCTION
                witness = {"kind": "ir_transitions"}
            elif w_cand is not None and verify_witness(w_cand)[0]:
                ob.proof_tier = TIER_CONSTRUCTION
                witness = w_cand
            elif ob.entity == "arithmetic" and ob.invariant == "overflow":
                if ob.contract not in overflow_cache:
                    overflow_cache[ob.contract] = _ir_farkas_witness(
                        ir, ob.contract, "arithmetic", "overflow",
                        ir_digest=ir_digest, use_cache=use_cache, cache=cache,
                    )
                bound = overflow_cache[ob.contract]
                if bound is not None:
                    ob.proof_tier = TIER_CERTIFICATE
                    witness, assumes = bound
                else:
                    ob.proof_tier = TIER_Z3_ORACLE
                    witness = {"kind": "z3_oracle"}
            elif ob.entity != "arithmetic" and (
                bound := _ir_farkas_witness(
                    ir, *ckey, ir_digest=ir_digest, use_cache=use_cache, cache=cache,
                )
            ) is not None:
                ob.proof_tier = TIER_CERTIFICATE
                witness, assumes = bound
            else:
                ob.proof_tier = TIER_Z3_ORACLE
                witness = {"kind": "z3_oracle"}
            report.proof_tiers[tier_key] = ob.proof_tier
            cert_entries.append(
                {
                    "contract": ob.contract,
                    "entity": ob.entity,
                    "invariant": ob.invariant,
                    "formula": ob.formula,
                    "status": ob.status,
                    "proof_tier": ob.proof_tier,
                    "witness": witness,
                    "assumes": assumes,
                }
            )
        else:
            report.proof_tiers[tier_key] = ob.proof_tier
    if report.passed and cert_entries and ir is not None:
        report.proof_certificate = build_proof_certificate(ir["system"], cert_entries, ir)

    report.solve_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return report


def seam_type_resolver(seam: SeamDecl):
    scope = {param.name: param.type_name for param in seam.params}

    def resolve(expr: Expression) -> str:
        if isinstance(expr, NameExpr):
            return scope.get(expr.name, "Int")
        if isinstance(expr, LiteralExpr):
            if isinstance(expr.value, bool):
                return "Bool"
            if expr.value is None:
                return "Optional<None>"
            if isinstance(expr.value, int):
                return "Int"
            if isinstance(expr.value, str):
                return "String"
            return "Currency"
        if isinstance(expr, BinaryExpr):
            return resolve(expr.left)
        return "Int"

    return resolve


def make_entity_type_resolver(entity):
    scope = {f.name: f.type_name for f in entity.fields}

    def resolve(expr: Expression) -> str:
        if isinstance(expr, NameExpr):
            return scope.get(expr.name, "Int")
        if isinstance(expr, LiteralExpr):
            if isinstance(expr.value, bool):
                return "Bool"
            if expr.value is None:
                return "Optional<None>"
            if isinstance(expr.value, int):
                return "Int"
            if isinstance(expr.value, str):
                return "String"
            return "Currency"
        if isinstance(expr, BinaryExpr):
            return resolve(expr.left)
        return "Int"

    return resolve
