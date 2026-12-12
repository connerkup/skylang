#!/usr/bin/env python3
"""Classify transaction-scoped mutators against the six LX statement forms.

Emits shape-only records with blocking construct classes. Computes the
marginal unlock curve, near-miss distance histogram, and guard-shape split.
"""

from __future__ import annotations

import itertools
from collections import Counter
from typing import Dict, Iterable, List, Mapping, Sequence, Set

from paths import BLOCKING_CLASSES


def _counts(candidate: Mapping) -> dict:
    return dict(candidate.get("shape", {}).get("stmt_counts", {}))


def classify_blocking(candidate: Mapping) -> List[str]:
    """Return the set of blocking construct classes for one candidate.

    Heuristic and deliberately conservative: any construct outside the six LX
    statement forms is recorded. A candidate with an empty list is treated as
    *shape-compatible* with the current vocabulary (not claimed liftable —
    recon does not generate .lx).
    """
    c = _counts(candidate)
    blocking: Set[str] = set()
    call_attrs = {
        a.lower() for a in candidate.get("shape", {}).get("call_attrs", [])
    }
    write_methods = {m.lower() for m in candidate.get("write_methods", [])}

    # Branching: any if/ternary. Mid-body vs precondition is decided later.
    if c.get("if", 0) > 0 or c.get("ternary", 0) > 0:
        blocking.add("branching_divergent")

    if c.get("for", 0) > 0 or c.get("while", 0) > 0 or c.get("comprehension", 0) > 0:
        blocking.add("iteration")

    if c.get("filter_calls", 0) > 0:
        blocking.add("set_query")

    if any(
        a in call_attrs
        for a in {
            "annotate",
            "aggregate",
            "join",
            "outerjoin",
            "group_by",
            "groupby",
            "having",
            "select_related",
            "prefetch_related",
        }
    ):
        blocking.add("aggregate_join")

    if c.get("http_hints", 0) > 0:
        blocking.add("external_io")

    if c.get("try", 0) > 0 or c.get("raise", 0) > 0 or c.get("throw", 0) > 0:
        blocking.add("exception_control")

    if c.get("optional_hints", 0) > 0:
        blocking.add("optional_null")

    if c.get("time_hints", 0) > 0:
        blocking.add("time")

    if c.get("select_for_update", 0) > 0:
        blocking.add("locking")

    if c.get("await", 0) > 0 or c.get("promise_all", 0) > 0:
        blocking.add("async_concurrency")

    if c.get("raw_sql_hints", 0) > 0 or "raw_dml" in write_methods:
        blocking.add("raw_sql")

    if c.get("bulk_calls", 0) > 0 or any(m.startswith("bulk") or m.endswith("many") for m in write_methods):
        blocking.add("bulk_ops")

    if c.get("string_format", 0) > 0:
        blocking.add("string_manip")

    # Residual: very large bodies with no other flags still count as other.
    if not blocking and c.get("n_body_stmts", candidate.get("shape", {}).get("n_body_stmts", 0)) > 12:
        blocking.add("other")

    # Stable order matching BLOCKING_CLASSES.
    order = {name: i for i, name in enumerate(BLOCKING_CLASSES)}
    return sorted(blocking, key=lambda x: order.get(x, 999))


def guard_shape(candidate: Mapping) -> str:
    """Classify error-path shape relative to LX's ensure-guard assumption.

    - precondition: comparisons/raises appear, but no mid-body branching with
      divergent control (roughly: ifs only at the top, or only raises)
    - mid_body_branch: has if/ternary (conservative — any branch)
    - none: no branching and no raises
    """
    c = _counts(candidate)
    has_branch = c.get("if", 0) > 0 or c.get("ternary", 0) > 0
    has_raise = c.get("raise", 0) > 0 or c.get("throw", 0) > 0
    has_compare = c.get("compare", 0) > 0
    if has_branch:
        return "mid_body_branch"
    if has_raise or has_compare:
        return "precondition"
    return "none"


def annotate(candidate: Mapping) -> dict:
    blocks = classify_blocking(candidate)
    return {
        **{k: candidate[k] for k in candidate if k != "shape"},
        "shape_summary": {
            "n_body_stmts": candidate.get("shape", {}).get("n_body_stmts", 0),
            "stmt_counts": _counts(candidate),
            "call_attrs": candidate.get("shape", {}).get("call_attrs", [])[:20],
        },
        "blocking": blocks,
        "distance": len(blocks),
        "shape_compatible": len(blocks) == 0,
        "guard_shape": guard_shape(candidate),
    }


def near_miss_histogram(annotated: Sequence[Mapping]) -> Dict[str, int]:
    hist = Counter(str(a["distance"]) for a in annotated)
    return dict(sorted(hist.items(), key=lambda kv: int(kv[0])))


def guard_shape_split(annotated: Sequence[Mapping]) -> Dict[str, int]:
    return dict(Counter(a["guard_shape"] for a in annotated))


def _blocked_only_by(annotated: Sequence[Mapping], classes: Set[str]) -> int:
    """Candidates whose blocking set is a non-empty subset of ``classes``? No —

    For marginal unlock of exactly the set S, count candidates whose blocking
    set is non-empty andsubseteq S? The plan asks: share blocked *only* by X
    (distance-1 for singles), then best pairs/triples (blocking set == that set).
    """
    return sum(1 for a in annotated if set(a["blocking"]) == classes)


def marginal_unlock_curve(
    annotated: Sequence[Mapping], *, max_k: int = 3, top_n: int = 15
) -> List[dict]:
    """Rank construct sets by how many candidates they uniquely unlock.

    For k=1: candidates blocked only by that single class.
    For k=2,3: candidates whose exact blocking set equals that combination.
    Adding the set to the vocabulary would make those candidates
    shape-compatible (under this taxonomy).
    """
    n = len(annotated) or 1
    present = sorted({b for a in annotated for b in a["blocking"]})
    rows: List[dict] = []
    for k in range(1, max_k + 1):
        scored = []
        for combo in itertools.combinations(present, k):
            classes = set(combo)
            unlocks = _blocked_only_by(annotated, classes)
            if unlocks:
                scored.append((unlocks, combo))
        scored.sort(key=lambda t: (-t[0], t[1]))
        for unlocks, combo in scored[:top_n]:
            rows.append(
                {
                    "k": k,
                    "constructs": list(combo),
                    "unlocks": unlocks,
                    "share": round(unlocks / n, 4),
                }
            )
    return rows


def blocking_frequency(annotated: Sequence[Mapping]) -> Dict[str, int]:
    freq = Counter()
    for a in annotated:
        freq.update(a["blocking"])
    return dict(freq.most_common())


def summarize(annotated: Sequence[Mapping]) -> dict:
    n = len(annotated)
    compatible = sum(1 for a in annotated if a["shape_compatible"])
    return {
        "n_candidates": n,
        "shape_compatible": compatible,
        "shape_compatible_share": round(compatible / n, 4) if n else 0.0,
        "near_miss_histogram": near_miss_histogram(annotated),
        "guard_shape_split": guard_shape_split(annotated),
        "blocking_frequency": blocking_frequency(annotated),
        "marginal_unlock_curve": marginal_unlock_curve(annotated),
        "top5_singles": [
            row
            for row in marginal_unlock_curve(annotated, max_k=1, top_n=5)
            if row["k"] == 1
        ],
    }
