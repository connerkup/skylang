"""Three-way world composition (base / ours / theirs) for contract scopes.

This is Language X's analogue of a three-way merge: verdicts are computed on
admissible observable worlds, never on text. A textually clean merge can be
``exclusive`` here, and a textually conflicting one can be ``clean``.
"""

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
from skylang.loom.worlds.compare import (
    compare_contract_worlds,
    compare_encodings,
    input_alignment_failure,
)
from skylang.loom.worlds.model import (
    AdjudicationFailure,
    MergeVerdict,
    ObservationProfile,
    ProgramMergeResult,
    RevisionRelation,
    SignatureDelta,
    WorldMergeResult,
    WorldWitness,
)
from skylang.loom.worlds.profiles import (
    CONTRACT_BASELINE,
    profile_named,
    profile_seam_failures,
)


def _encode_side(
    program: Program, *, system: str, contract: str, side: str
) -> Tuple[Optional[ContractWorldEncoding], Optional[AdjudicationFailure]]:
    try:
        transitions: TransitionProgram = lower_program(program)
        transition = next(
            t
            for t in transitions.transitions
            if t.system == system and t.contract == contract
        )
        return encode_contract_world(program, transition), None
    except StopIteration:
        return None, AdjudicationFailure(
            code="LXW003",
            message=f"contract {system}/{contract} missing in {side} program",
        )
    except (SymbolicUnsupported, ValueError) as exc:
        return None, AdjudicationFailure(
            code="LXW004", message=f"{side}: {exc}"
        )


def _observation_keys(encoding: ContractWorldEncoding) -> set[str]:
    return set(encoding.observations)


def merge_contract_worlds(
    base_program: Program,
    ours_program: Program,
    theirs_program: Program,
    *,
    system: str,
    contract: str,
    profile: ObservationProfile | str = CONTRACT_BASELINE,
) -> WorldMergeResult:
    if isinstance(profile, str):
        profile = profile_named(profile)
    scope: Dict[str, object] = {
        "system": system,
        "contract": contract,
        "domain": "contract",
    }

    seam_failures = profile_seam_failures(profile)
    if seam_failures:
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            failures=seam_failures,
            scope=scope,
        )

    failures: List[AdjudicationFailure] = []
    base_enc, base_fail = _encode_side(
        base_program, system=system, contract=contract, side="base"
    )
    ours_enc, ours_fail = _encode_side(
        ours_program, system=system, contract=contract, side="ours"
    )
    theirs_enc, theirs_fail = _encode_side(
        theirs_program, system=system, contract=contract, side="theirs"
    )
    failures.extend(f for f in (base_fail, ours_fail, theirs_fail) if f)
    if failures or base_enc is None or ours_enc is None or theirs_enc is None:
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            failures=failures,
            scope=scope,
        )

    if base_enc.span is not None:
        scope["span_base"] = base_enc.span.as_dict()
    if ours_enc.span is not None:
        scope["span_ours"] = ours_enc.span.as_dict()
    if theirs_enc.span is not None:
        scope["span_theirs"] = theirs_enc.span.as_dict()

    relation_ours = compare_encodings(base_enc, ours_enc, profile)
    relation_theirs = compare_encodings(base_enc, theirs_enc, profile)
    if not relation_ours.adjudicable or not relation_theirs.adjudicable:
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            relation_ours=relation_ours.relation,
            relation_theirs=relation_theirs.relation,
            failures=relation_ours.failures + relation_theirs.failures,
            scope=scope,
        )

    reject_union = sorted(
        set(ours_enc.reject_codes) | set(theirs_enc.reject_codes)
    )

    # Observation axes compose by projection: each side may refine the base
    # with its own axes, so composition is judged on what both sides observe.
    # Input vocabularies still have to align, or the sides quantify over
    # different domains and nothing can be composed.
    ours_keys = _observation_keys(ours_enc)
    theirs_keys = _observation_keys(theirs_enc)
    shared_keys = ours_keys & theirs_keys
    delta = SignatureDelta(
        added=sorted(theirs_keys - ours_keys),
        removed=sorted(ours_keys - theirs_keys),
        reject_added=sorted(
            set(theirs_enc.reject_codes) - set(ours_enc.reject_codes)
        ),
        reject_removed=sorted(
            set(ours_enc.reject_codes) - set(theirs_enc.reject_codes)
        ),
        shared_axes=len(shared_keys),
    )

    input_failure = input_alignment_failure(
        ours_enc, theirs_enc, sides="ours/theirs"
    )
    if input_failure is not None:
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            relation_ours=relation_ours.relation,
            relation_theirs=relation_theirs.relation,
            reject_union=reject_union,
            failures=[input_failure],
            scope=scope,
            signature_delta=delta,
        )

    if not shared_keys and (ours_keys or theirs_keys):
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            relation_ours=relation_ours.relation,
            relation_theirs=relation_theirs.relation,
            reject_union=reject_union,
            failures=[
                AdjudicationFailure(
                    code="LXW007",
                    message=(
                        "ours and theirs share no observation axes; composition "
                        "would be vacuous"
                    ),
                )
            ],
            scope=scope,
            signature_delta=delta,
        )

    # Joint world = ours ∧ theirs ∧ equal observations on the shared projection.
    ours_ok = (
        z3.And(*ours_enc.premises) if ours_enc.premises else z3.BoolVal(True)
    )
    theirs_ok = (
        z3.And(*theirs_enc.premises) if theirs_enc.premises else z3.BoolVal(True)
    )
    same_obs = (
        z3.And(
            *[
                ours_enc.observations[key] == theirs_enc.observations[key]
                for key in sorted(shared_keys)
            ]
        )
        if shared_keys
        else z3.BoolVal(True)
    )
    solver = z3.Solver()
    solver.add(ours_ok, theirs_ok, same_obs)
    joint = solver.check()
    if joint == z3.unknown:
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            relation_ours=relation_ours.relation,
            relation_theirs=relation_theirs.relation,
            reject_union=reject_union,
            failures=[
                AdjudicationFailure(
                    code="LXW002",
                    message="solver returned unknown for joint composition",
                )
            ],
            scope=scope,
            signature_delta=delta,
        )
    if joint == z3.unsat:
        return WorldMergeResult(
            verdict=MergeVerdict.EXCLUSIVE,
            profile=profile,
            relation_ours=relation_ours.relation,
            relation_theirs=relation_theirs.relation,
            reject_union=reject_union,
            witnesses=[
                WorldWitness(
                    region="joint",
                    notes=(
                        "ours and theirs admit no common observable world; "
                        "constraints are mutually exclusive under the profile"
                    ),
                )
            ],
            scope=scope,
            signature_delta=delta,
        )

    witness = translate_assignment(model_assignment(solver.model()), ours_enc)
    return WorldMergeResult(
        verdict=MergeVerdict.CLEAN,
        profile=profile,
        relation_ours=relation_ours.relation,
        relation_theirs=relation_theirs.relation,
        reject_union=reject_union,
        witnesses=[
            WorldWitness(
                region="intersection",
                assignment=witness,
                notes=(
                    "joint observable world satisfying both sides on "
                    f"{delta.shared_axes} shared axes"
                ),
            )
        ],
        scope=scope,
        signature_delta=delta,
    )


def _system_contracts(program: Program, system: str) -> set[str]:
    return {
        c.name
        for s in program.systems
        if s.name == system
        for c in s.contracts
    }


def _resolve_merge_system(
    base_program: Program,
    ours_program: Program,
    theirs_program: Program,
    system: Optional[str],
) -> Tuple[Optional[str], Optional[AdjudicationFailure]]:
    if system is not None:
        return system, None
    base_names = sorted({s.name for s in base_program.systems})
    if len(base_names) == 1:
        return base_names[0], None
    if len(base_names) > 1:
        return None, AdjudicationFailure(
            code="LXW003",
            message=(
                f"base program declares {len(base_names)} systems ({', '.join(base_names)}); "
                "pass --system to disambiguate"
            ),
        )
    ours_names = sorted({s.name for s in ours_program.systems})
    if len(ours_names) == 1:
        return ours_names[0], None
    theirs_names = sorted({s.name for s in theirs_program.systems})
    if len(theirs_names) == 1:
        return theirs_names[0], None
    return None, AdjudicationFailure(
        code="LXW003",
        message="no single system found across base, ours, and theirs programs",
    )


def _pair_equivalence_merge_result(
    left_program: Program,
    right_program: Program,
    *,
    system: str,
    contract: str,
    profile: ObservationProfile,
    conflict_note: str,
) -> Optional[WorldMergeResult]:
    cmp = compare_contract_worlds(
        left_program,
        right_program,
        system=system,
        contract=contract,
        profile=profile,
    )
    scope: Dict[str, object] = {
        "system": system,
        "contract": contract,
        "domain": "contract",
    }
    if not cmp.adjudicable:
        return WorldMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            failures=list(cmp.failures),
            scope=scope,
            signature_delta=cmp.signature_delta,
        )
    if cmp.relation == RevisionRelation.EQUIVALENT and cmp.signature_delta.is_empty:
        return WorldMergeResult(
            verdict=MergeVerdict.CLEAN,
            profile=profile,
            relation_ours=cmp.relation,
            relation_theirs=cmp.relation,
            witnesses=list(cmp.witnesses),
            scope=scope,
            signature_delta=cmp.signature_delta,
        )
    return WorldMergeResult(
        verdict=MergeVerdict.EXCLUSIVE,
        profile=profile,
        relation_ours=cmp.relation,
        witnesses=[
            WorldWitness(
                region="joint",
                notes=conflict_note,
            )
        ],
        scope=scope,
        signature_delta=cmp.signature_delta,
    )


def merge_program_worlds(
    base_program: Program,
    ours_program: Program,
    theirs_program: Program,
    *,
    system: Optional[str] = None,
    profile: ObservationProfile | str = CONTRACT_BASELINE,
) -> ProgramMergeResult:
    """Three-way WorldDiff composition across every contract in a system."""
    if isinstance(profile, str):
        profile = profile_named(profile)

    resolved_sys, sys_fail = _resolve_merge_system(
        base_program, ours_program, theirs_program, system
    )
    if sys_fail is not None or resolved_sys is None:
        return ProgramMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            system=system or "",
            failures=[sys_fail] if sys_fail is not None else [],
        )

    seam_failures = profile_seam_failures(profile)
    if seam_failures:
        return ProgramMergeResult(
            verdict=MergeVerdict.NON_ADJUDICABLE,
            profile=profile,
            system=resolved_sys,
            failures=seam_failures,
        )

    base_c = _system_contracts(base_program, resolved_sys)
    ours_c = _system_contracts(ours_program, resolved_sys)
    theirs_c = _system_contracts(theirs_program, resolved_sys)

    shared = sorted(base_c & ours_c & theirs_c)
    added_ours = sorted((ours_c - base_c) - theirs_c)
    added_theirs = sorted((theirs_c - base_c) - ours_c)
    added_both = sorted((ours_c & theirs_c) - base_c)
    removed_both = sorted(base_c - ours_c - theirs_c)
    removed_ours = sorted((base_c & theirs_c) - ours_c)
    removed_theirs = sorted((base_c & ours_c) - theirs_c)

    contract_changes: Dict[str, List[str]] = {
        "added_ours": added_ours,
        "added_theirs": added_theirs,
        "added_both": added_both,
        "removed_both": removed_both,
        "removed_ours": removed_ours,
        "removed_theirs": removed_theirs,
    }
    results: Dict[str, WorldMergeResult] = {}

    for contract in shared:
        results[f"{resolved_sys}/{contract}"] = merge_contract_worlds(
            base_program,
            ours_program,
            theirs_program,
            system=resolved_sys,
            contract=contract,
            profile=profile,
        )

    for contract in added_both:
        res = _pair_equivalence_merge_result(
            ours_program,
            theirs_program,
            system=resolved_sys,
            contract=contract,
            profile=profile,
            conflict_note=(
                "contract independently added in ours and theirs with non-equivalent semantics"
            ),
        )
        if res is not None:
            results[f"{resolved_sys}/{contract}"] = res

    for contract in removed_ours:
        res = _pair_equivalence_merge_result(
            base_program,
            theirs_program,
            system=resolved_sys,
            contract=contract,
            profile=profile,
            conflict_note="contract deleted in ours while modified in theirs",
        )
        if res is not None and res.verdict != MergeVerdict.CLEAN:
            results[f"{resolved_sys}/{contract}"] = res

    for contract in removed_theirs:
        res = _pair_equivalence_merge_result(
            base_program,
            ours_program,
            system=resolved_sys,
            contract=contract,
            profile=profile,
            conflict_note="contract deleted in theirs while modified in ours",
        )
        if res is not None and res.verdict != MergeVerdict.CLEAN:
            results[f"{resolved_sys}/{contract}"] = res

    if any(r.verdict == MergeVerdict.NON_ADJUDICABLE for r in results.values()):
        verdict = MergeVerdict.NON_ADJUDICABLE
    elif any(r.verdict == MergeVerdict.EXCLUSIVE for r in results.values()):
        verdict = MergeVerdict.EXCLUSIVE
    else:
        verdict = MergeVerdict.CLEAN

    return ProgramMergeResult(
        verdict=verdict,
        profile=profile,
        system=resolved_sys,
        results=results,
        contract_changes=contract_changes,
    )
