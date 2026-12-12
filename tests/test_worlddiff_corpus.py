"""Parametrized WorldDiff runner over the hand-authored corpus.

Every case is a directory under ``tests/corpus/{golden,poison,pairs,merges}``
with an ``expect.json`` (schema ``language_x.corpus.v0.1``). Each artifact the
runner produces must round-trip through the ``language_x.worlddiff.v0.1``
schema.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.worlds import (
    WorldDiffDocument,
    compare_contract_worlds,
    merge_contract_worlds,
    pairwise_document,
    three_way_document,
)

CORPUS = Path(__file__).parent / "corpus"
CORPUS_SCHEMA = "language_x.corpus.v0.1"

CASE_DIRS = sorted(
    expect.parent for expect in CORPUS.glob("*/*/expect.json")
)


def _load_case(case_dir: Path) -> dict:
    case = json.loads((case_dir / "expect.json").read_text(encoding="utf-8"))
    assert case["schema"] == CORPUS_SCHEMA, f"{case_dir}: unknown corpus schema"
    return case


def _read(case_dir: Path, name: str) -> str:
    return (case_dir / name).read_text(encoding="utf-8")


def _assert_roundtrip(document: WorldDiffDocument) -> None:
    payload = document.to_dict()
    # Must be plain JSON and survive schema validation + reconstruction.
    payload = json.loads(json.dumps(payload))
    assert WorldDiffDocument.from_dict(payload).to_dict() == payload


def _run_golden(case_dir: Path, case: dict) -> None:
    source = _read(case_dir, "program.lx")
    expect = case["expect"]
    if expect.get("compiles"):
        result = compile_source(
            source, source_dir=case_dir, out_dir=case_dir / "_out", run_surfaces=False
        )
        assert not result.halted, f"{case_dir}: golden program halted: {result.diagnostics}"
    program = parse_source(source)
    diff = compare_contract_worlds(
        program,
        program,
        system=case["system"],
        contract=case["contract"],
        profile=case["profile"],
    )
    assert diff.adjudicable, f"{case_dir}: self-diff not adjudicable: {diff.failures}"
    assert diff.relation.value == expect["self_relation"]
    _assert_roundtrip(pairwise_document({f"{case['system']}/{case['contract']}": diff}))


def _run_poison(case_dir: Path, case: dict) -> None:
    source = _read(case_dir, "program.lx")
    expect = case["expect"]
    result = compile_source(
        source, source_dir=case_dir, out_dir=case_dir / "_out", run_surfaces=False
    )
    assert result.halted is expect["halted"], f"{case_dir}: halted mismatch"
    seen = {d.get("code") for d in result.diagnostics}
    missing = set(expect["codes"]) - seen
    assert not missing, f"{case_dir}: missing diagnostics {sorted(missing)}; saw {sorted(seen)}"
    assert not result.emissions, f"{case_dir}: poison program produced emissions"


def _assert_signature_delta(case_dir: Path, expected: dict, actual) -> None:
    for axis in ("added", "removed", "reject_added", "reject_removed"):
        if axis in expected:
            assert getattr(actual, axis) == expected[axis], (
                f"{case_dir}: signature_delta.{axis} expected {expected[axis]}, "
                f"got {getattr(actual, axis)}"
            )


def _run_pair(case_dir: Path, case: dict) -> None:
    old = parse_source(_read(case_dir, "old.lx"))
    new = parse_source(_read(case_dir, "new.lx"))
    expect = case["expect"]
    result = compare_contract_worlds(
        old,
        new,
        system=case["system"],
        contract=case["contract"],
        profile=case["profile"],
    )
    assert result.adjudicable is expect["adjudicable"], (
        f"{case_dir}: adjudicable mismatch: {result.failures}"
    )
    if expect["adjudicable"]:
        assert result.relation.value == expect["relation"], (
            f"{case_dir}: expected {expect['relation']}, got {result.relation}"
        )
    else:
        seen = {f.code for f in result.failures}
        missing = set(expect["failure_codes"]) - seen
        assert not missing, f"{case_dir}: missing failure codes {sorted(missing)}"
    if "signature_delta" in expect:
        _assert_signature_delta(
            case_dir, expect["signature_delta"], result.signature_delta
        )
    _assert_roundtrip(
        pairwise_document({f"{case['system']}/{case['contract']}": result})
    )


def _run_merge(case_dir: Path, case: dict) -> None:
    base = parse_source(_read(case_dir, "base.lx"))
    ours = parse_source(_read(case_dir, "ours.lx"))
    theirs = parse_source(_read(case_dir, "theirs.lx"))
    expect = case["expect"]
    result = merge_contract_worlds(
        base,
        ours,
        theirs,
        system=case["system"],
        contract=case["contract"],
        profile=case["profile"],
    )
    assert result.verdict.value == expect["verdict"], (
        f"{case_dir}: expected {expect['verdict']}, got {result.verdict.value}: "
        f"{[f.as_dict() for f in result.failures]}"
    )
    if "failure_codes" in expect:
        seen = {f.code for f in result.failures}
        missing = set(expect["failure_codes"]) - seen
        assert not missing, f"{case_dir}: missing failure codes {sorted(missing)}"
    _assert_roundtrip(
        three_way_document(result, digests={"base": "-", "ours": "-", "theirs": "-"})
    )


_RUNNERS = {
    "golden": _run_golden,
    "poison": _run_poison,
    "pair": _run_pair,
    "merge": _run_merge,
}


def test_corpus_is_not_empty():
    assert CASE_DIRS, "synthetic corpus is missing"


def test_corpus_covers_all_relations_and_verdicts():
    relations = set()
    verdicts = set()
    non_adjudicable = 0
    refinements = 0
    failure_codes = set()
    for case_dir in CASE_DIRS:
        case = _load_case(case_dir)
        expect = case["expect"]
        delta = expect.get("signature_delta", {})
        if any(delta.get(axis) for axis in delta):
            refinements += 1
        failure_codes |= set(expect.get("failure_codes", []))
        if case["kind"] == "pair":
            if expect["adjudicable"]:
                relations.add(expect["relation"])
            else:
                non_adjudicable += 1
        elif case["kind"] == "merge":
            verdicts.add(expect["verdict"])
    assert relations >= {
        "equivalent",
        "narrowed",
        "expanded",
        "overlapping",
        "disjoint",
    }
    assert verdicts >= {"clean", "exclusive", "non_adjudicable"}
    assert non_adjudicable >= 1
    # The shapes real revisions are actually made of: signature refinement must
    # be covered, and unalignable input vocabulary must fail closed.
    assert refinements >= 2, "corpus must cover signature-refinement projection"
    assert "LXW006" in failure_codes, "corpus must cover fail-closed input alignment"


@pytest.mark.parametrize(
    "case_dir",
    CASE_DIRS,
    ids=lambda p: f"{p.parent.name}/{p.name}",
)
def test_corpus_case(case_dir: Path):
    case = _load_case(case_dir)
    _RUNNERS[case["kind"]](case_dir, case)
