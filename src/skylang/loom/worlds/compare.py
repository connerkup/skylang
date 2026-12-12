"""Five-way set-relation comparison over contract observation worlds."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import z3

from skylang.loom.ast.nodes import Program
from skylang.loom.ir.transition import TransitionProgram, lower_program
from skylang.loom.verify.symbolic import (
    ContractWorldEncoding,
    SymbolicUnsupported,
    encode_contract_world,
    model_assignment,
    translate_assignment,
)
from skylang.loom.worlds.model import (
    AdjudicationFailure,
    DoFMeasure,
    ObservationProfile,
    RevisionRelation,
    SignatureDelta,
    WorldCompareResult,
    WorldWitness,
)
from skylang.loom.worlds.profiles import (
    CONTRACT_BASELINE,
    profile_named,
    profile_seam_failures,
)


def _measure(encoding: ContractWorldEncoding) -> DoFMeasure:
    # Accept-path observations are functions of free inputs/pre-state; without
    # finite domains the observable quotient is treated as unbounded along the
    # recorded dimensions. Reject-code vocabulary remains a finite label set.
    return DoFMeasure(
        status="unbounded" if encoding.observations else "finite",
        cardinality=None if encoding.observations else 1,
        dimensions=list(encoding.dimensions),
        notes=(
            "Contract accept-path observations are total functions of inputs and "
            "pre-state under guards; cardinality is unbounded when numeric or "
            "string domains are open."
        ),
    )


def input_alignment_failure(
    left: ContractWorldEncoding, right: ContractWorldEncoding, *, sides: str = "old/new"
) -> Optional[AdjudicationFailure]:
    """Fail closed when request-surface vocabularies cannot be aligned.

    Free variables *are* the quantification domain, so they cannot be projected
    the way observations can. Renamed, added, removed, or retyped parameters
    make the two world sets range over different domains; reporting any
    relation would be an artifact of independent variables rather than a claim
    about behaviour.
    """
    if left.inputs == right.inputs:
        return None
    left_names, right_names = set(left.inputs), set(right.inputs)
    details = []
    only_left = sorted(left_names - right_names)
    only_right = sorted(right_names - left_names)
    if only_left:
        details.append(f"only in {sides.split('/')[0]}={only_left}")
    if only_right:
        details.append(f"only in {sides.split('/')[1]}={only_right}")
    retyped = sorted(
        f"{name}: {left.inputs[name]}→{right.inputs[name]}"
        for name in left_names & right_names
        if left.inputs[name] != right.inputs[name]
    )
    if retyped:
        details.append(f"retyped={retyped}")
    return AdjudicationFailure(
        code="LXW006",
        message=(
            "input vocabulary cannot be aligned, so worlds range over different "
            f"domains ({'; '.join(details)}); declare an explicit parameter "
            "alignment or treat this as a request-surface change"
        ),
        span=None if right.span is None else right.span.as_dict(),
    )


def _align(
    left: ContractWorldEncoding, right: ContractWorldEncoding, *, sides: str = "old/new"
) -> Tuple[
    List[AdjudicationFailure],
    Dict[str, Tuple[z3.ExprRef, z3.ExprRef]],
    SignatureDelta,
]:
    """Project both worlds onto their shared observation axes.

    An added or removed axis is a *refinement*, not incompatibility: the
    relation is computed on the shared projection and the difference is
    reported as a signature delta for policy to judge.
    """
    left_keys = set(left.observations)
    right_keys = set(right.observations)
    shared = left_keys & right_keys
    left_rejects = set(left.reject_codes)
    right_rejects = set(right.reject_codes)
    delta = SignatureDelta(
        added=sorted(right_keys - left_keys),
        removed=sorted(left_keys - right_keys),
        reject_added=sorted(right_rejects - left_rejects),
        reject_removed=sorted(left_rejects - right_rejects),
        shared_axes=len(shared),
    )

    failure = input_alignment_failure(left, right, sides=sides)
    if failure is not None:
        return [failure], {}, delta

    if not shared and (left_keys or right_keys):
        # Nothing comparable remains; an "equivalent" verdict over an empty
        # projection would be vacuous, so refuse instead.
        return (
            [
                AdjudicationFailure(
                    code="LXW007",
                    message=(
                        "no shared observation axes; the projection is empty and "
                        "no relation can be claimed"
                    ),
                )
            ],
            {},
            delta,
        )

    paired = {
        key: (left.observations[key], right.observations[key])
        for key in sorted(shared)
    }
    return [], paired, delta


def _sat(
    constraints: List[z3.BoolRef],
) -> Tuple[str, Optional[Dict[str, str]]]:
    solver = z3.Solver()
    solver.add(*constraints)
    result = solver.check()
    if result == z3.sat:
        return "sat", model_assignment(solver.model())
    if result == z3.unsat:
        return "unsat", None
    return "unknown", {"reason": solver.reason_unknown()}


def _scope_for(
    old: ContractWorldEncoding, new: ContractWorldEncoding
) -> Dict[str, object]:
    scope: Dict[str, object] = {
        "system": old.system,
        "contract": old.contract,
        "domain": "contract",
    }
    if old.span is not None:
        scope["span_old"] = old.span.as_dict()
    if new.span is not None:
        scope["span_new"] = new.span.as_dict()
    return scope


def compare_encodings(
    old: ContractWorldEncoding,
    new: ContractWorldEncoding,
    profile: ObservationProfile,
    *,
    scope: Optional[dict] = None,
) -> WorldCompareResult:
    measure_old = _measure(old)
    measure_new = _measure(new)
    scope = scope or _scope_for(old, new)
    if old.system != new.system or old.contract != new.contract:
        return WorldCompareResult(
            relation=None,
            profile=profile,
            measure_old=measure_old,
            measure_new=measure_new,
            failures=[
                AdjudicationFailure(
                    code="LXW001",
                    message=(
                        f"cannot compare {old.system}/{old.contract} with "
                        f"{new.system}/{new.contract}"
                    ),
                )
            ],
            scope=scope,
        )

    align_failures, paired, delta = _align(old, new)
    if align_failures:
        return WorldCompareResult(
            relation=None,
            profile=profile,
            measure_old=measure_old,
            measure_new=measure_new,
            failures=align_failures,
            scope=scope,
            signature_delta=delta,
        )

    # Shared free variables: encodings use identical naming for the same contract
    # vocabulary when built from the same param/binding names. Premise conjunction
    # and observation equality define membership in each world set.
    old_ok = z3.And(*old.premises) if old.premises else z3.BoolVal(True)
    new_ok = z3.And(*new.premises) if new.premises else z3.BoolVal(True)
    same_obs = (
        z3.And(*[left == right for left, right in paired.values()])
        if paired
        else z3.BoolVal(True)
    )

    # Intersection: both accept and observations match.
    inter_status, inter_model = _sat([old_ok, new_ok, same_obs])
    # old \\ new: old accepts with an observation new does not admit.
    old_only_status, old_only_model = _sat(
        [old_ok, z3.Not(z3.And(new_ok, same_obs))]
    )
    # new \\ old
    new_only_status, new_only_model = _sat(
        [new_ok, z3.Not(z3.And(old_ok, same_obs))]
    )

    if "unknown" in {inter_status, old_only_status, new_only_status}:
        return WorldCompareResult(
            relation=None,
            profile=profile,
            measure_old=measure_old,
            measure_new=measure_new,
            failures=[
                AdjudicationFailure(
                    code="LXW002",
                    message="solver returned unknown; comparison is non-adjudicable",
                )
            ],
            scope=scope,
            signature_delta=delta,
        )

    # Witness assignments are reported in the source vocabulary of the side
    # that produced them; canonical solver names never leak.
    witnesses: List[WorldWitness] = []
    if not delta.is_empty:
        notes = []
        if delta.added:
            notes.append(f"axes added={delta.added}")
        if delta.removed:
            notes.append(f"axes removed={delta.removed}")
        if delta.reject_added:
            notes.append(f"reject codes added={delta.reject_added}")
        if delta.reject_removed:
            notes.append(f"reject codes removed={delta.reject_removed}")
        witnesses.append(
            WorldWitness(
                region="signature",
                notes=(
                    f"relation computed on {delta.shared_axes} shared axes; "
                    + "; ".join(notes)
                ),
                span=None if new.span is None else new.span.as_dict(),
            )
        )
    if inter_status == "sat" and inter_model:
        witnesses.append(
            WorldWitness(
                "intersection",
                translate_assignment(inter_model, new),
                span=None if new.span is None else new.span.as_dict(),
            )
        )
    if old_only_status == "sat" and old_only_model:
        witnesses.append(
            WorldWitness(
                "old_only",
                translate_assignment(old_only_model, old),
                span=None if old.span is None else old.span.as_dict(),
            )
        )
    if new_only_status == "sat" and new_only_model:
        witnesses.append(
            WorldWitness(
                "new_only",
                translate_assignment(new_only_model, new),
                span=None if new.span is None else new.span.as_dict(),
            )
        )

    has_inter = inter_status == "sat"
    has_old = old_only_status == "sat"
    has_new = new_only_status == "sat"

    if has_inter and not has_old and not has_new:
        relation = RevisionRelation.EQUIVALENT
    elif has_inter and has_old and not has_new:
        relation = RevisionRelation.NARROWED
    elif has_inter and has_new and not has_old:
        relation = RevisionRelation.EXPANDED
    elif has_inter and has_old and has_new:
        relation = RevisionRelation.OVERLAPPING
    elif not has_inter and (has_old or has_new or True):
        relation = RevisionRelation.DISJOINT
    else:
        relation = RevisionRelation.DISJOINT

    return WorldCompareResult(
        relation=relation,
        profile=profile,
        measure_old=measure_old,
        measure_new=measure_new,
        witnesses=witnesses,
        scope=scope,
        signature_delta=delta,
    )


def compare_contract_worlds(
    old_program: Program,
    new_program: Program,
    *,
    system: str,
    contract: str,
    profile: ObservationProfile | str = CONTRACT_BASELINE,
    old_transitions: TransitionProgram | None = None,
    new_transitions: TransitionProgram | None = None,
) -> WorldCompareResult:
    if isinstance(profile, str):
        profile = profile_named(profile)
    seam_failures = profile_seam_failures(profile)
    if seam_failures:
        return WorldCompareResult(
            relation=None,
            profile=profile,
            measure_old=DoFMeasure(status="unknown"),
            measure_new=DoFMeasure(status="unknown"),
            failures=seam_failures,
            scope={"system": system, "contract": contract, "domain": "contract"},
        )
    try:
        old_transitions = old_transitions or lower_program(old_program)
        new_transitions = new_transitions or lower_program(new_program)
        old_t = next(
            t
            for t in old_transitions.transitions
            if t.system == system and t.contract == contract
        )
        new_t = next(
            t
            for t in new_transitions.transitions
            if t.system == system and t.contract == contract
        )
        old_enc = encode_contract_world(old_program, old_t)
        new_enc = encode_contract_world(new_program, new_t)
    except StopIteration:
        return WorldCompareResult(
            relation=None,
            profile=profile if not isinstance(profile, str) else profile_named(profile),
            measure_old=DoFMeasure(status="unknown"),
            measure_new=DoFMeasure(status="unknown"),
            failures=[
                AdjudicationFailure(
                    code="LXW003",
                    message=f"contract {system}/{contract} missing in old or new program",
                )
            ],
            scope={"system": system, "contract": contract, "domain": "contract"},
        )
    except (SymbolicUnsupported, ValueError) as exc:
        return WorldCompareResult(
            relation=None,
            profile=profile if not isinstance(profile, str) else profile_named(profile),
            measure_old=DoFMeasure(status="unknown"),
            measure_new=DoFMeasure(status="unknown"),
            failures=[
                AdjudicationFailure(code="LXW004", message=str(exc)),
            ],
            scope={"system": system, "contract": contract, "domain": "contract"},
        )
    return compare_encodings(
        old_enc,
        new_enc,
        profile if not isinstance(profile, str) else profile_named(profile),
    )


def compare_programs(
    old_program: Program,
    new_program: Program,
    *,
    profile: ObservationProfile | str = CONTRACT_BASELINE,
) -> Dict[str, WorldCompareResult]:
    """Compare every contract that exists in both programs."""
    if isinstance(profile, str):
        profile = profile_named(profile)
    old_transitions = lower_program(old_program)
    new_transitions = lower_program(new_program)
    old_keys = {(t.system, t.contract) for t in old_transitions.transitions}
    new_keys = {(t.system, t.contract) for t in new_transitions.transitions}
    results: Dict[str, WorldCompareResult] = {}
    for system, contract in sorted(old_keys & new_keys):
        key = f"{system}/{contract}"
        results[key] = compare_contract_worlds(
            old_program,
            new_program,
            system=system,
            contract=contract,
            profile=profile,
            old_transitions=old_transitions,
            new_transitions=new_transitions,
        )
    return results


def _membrane_keys(program: Program, system: Optional[str] = None) -> set[str]:
    from skylang.loom.ast.nodes import InvokeStatement, SeamIfStatement, SeamMatchStatement, SeamWhileStatement

    keys: set[str] = set()
    for sys_item in program.systems:
        if system is not None and sys_item.name != system:
            continue
        for st in getattr(sys_item, "stitches", []):
            for it in st.items:
                sig = ",".join(f"{p.name}:{p.type_name}" for p in it.params)
                keys.add(f"stitch:{st.name}.{it.name}({sig})")
        for sm in getattr(sys_item, "seams", []):
            if sm.binds:
                keys.add(f"seam:{sm.name}.binds:{sm.binds}")
            if sm.decreases:
                keys.add(f"seam:{sm.name}.decreases:{sm.decreases}")
            for w in getattr(sm, "waivers", []):
                keys.add(f"seam:{sm.name}.waiver:{w}")

            def _walk(stmts) -> None:
                for s in stmts:
                    if isinstance(s, InvokeStatement):
                        keys.add(f"seam:{sm.name}.invokes:{s.contract}")
                    elif isinstance(s, SeamWhileStatement):
                        _walk(s.body)
                    elif isinstance(s, SeamIfStatement):
                        _walk(s.then_body)
                        _walk(s.else_body)
                    elif isinstance(s, SeamMatchStatement):
                        for arm in s.arms:
                            _walk(arm.body)

            _walk(sm.body)
            _walk(getattr(sm, "on_stitch_body", []))
    return keys


def compare_membrane(
    old_program: Program,
    new_program: Program,
    *,
    system: Optional[str] = None,
) -> Dict[str, object]:
    """Compare stitch & seam membrane keys between two program revisions."""
    old_keys = _membrane_keys(old_program, system=system)
    new_keys = _membrane_keys(new_program, system=system)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    shared = sorted(old_keys & new_keys)
    if not added and not removed:
        relation = RevisionRelation.EQUIVALENT
    elif added and not removed:
        relation = RevisionRelation.EXPANDED
    elif removed and not added:
        relation = RevisionRelation.NARROWED
    elif shared:
        relation = RevisionRelation.OVERLAPPING
    else:
        relation = RevisionRelation.DISJOINT
    return {
        "domain": "membrane",
        "relation": relation.value,
        "added": added,
        "removed": removed,
        "shared": shared,
    }
