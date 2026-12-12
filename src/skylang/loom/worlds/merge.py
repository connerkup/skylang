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
from skylang.loom.worlds.compare import compare_encodings, input_alignment_failure
from skylang.loom.worlds.model import (
    AdjudicationFailure,
    MergeVerdict,
    ObservationProfile,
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
