"""The vocabulary envelope must stay exhaustive and internally consistent.

The recon taxonomy's weakness was that it could not report what it had missed.
The envelope fixes that by anchoring to Python's ASDL, so these tests guard the
property that makes it worth more than the thing it replaced: every node kind the
language can produce is accounted for, and no construct is admitted whose cost
the doctrine forbids.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENVELOPE = ROOT / "tooling" / "envelope"
sys.path.insert(0, str(ENVELOPE))

from taxonomy import (  # noqa: E402
    CONSTRUCTS,
    DECIDABILITY,
    OUTSIDE_MODEL_CLASS,
    SOLVER_FRAGMENT,
    TARGETS,
    TRANSFER,
    VERSION_DEPENDENT_NODES,
)

import run as envelope_run  # noqa: E402


@pytest.fixture(scope="module")
def report() -> dict:
    return envelope_run.build()


def test_every_python_statement_and_expression_kind_is_accounted_for(report: dict):
    coverage = report["coverage"]
    assert coverage["unassigned"] == [], (
        "unassigned Python node kinds mean the taxonomy has a blind spot: "
        f"{coverage['unassigned']}"
    )
    assert coverage["complete"]
    assert coverage["required_kinds"] == coverage["assigned_kinds"]


def test_mapped_node_names_are_real_ast_nodes(report: dict):
    """A mapping may name a node this interpreter lacks only if declared so.

    Python's ASDL grows between versions, so absence alone is not a defect. An
    undeclared absence is a typo, which would silently shrink coverage.
    """
    assert report["coverage"]["unknown_node_names"] == []
    for construct in CONSTRUCTS:
        for node in construct.python_nodes:
            assert hasattr(ast, node) or node in VERSION_DEPENDENT_NODES, (
                f"{construct.id} maps unknown node {node}"
            )


def test_no_python_node_kind_is_claimed_by_two_constructs(report: dict):
    """A kind owned twice means the classes overlap and the counts double-count."""
    assert report["coverage"]["shared_kinds"] == {}


def test_typescript_kinds_exist_in_the_vendored_compiler(report: dict):
    if not report["sources"]["typescript"].get("available"):
        pytest.skip("TypeScript compiler API unavailable")
    offenders = {
        construct["id"]: construct["ts_kinds_unrecognised"]
        for construct in report["constructs"]
        if construct["ts_kinds_unrecognised"]
    }
    assert offenders == {}


def test_every_construct_declares_a_known_decidability_class():
    for construct in CONSTRUCTS:
        assert construct.decidability in DECIDABILITY, construct.id


def test_every_construct_declares_transfer_for_every_target():
    for construct in CONSTRUCTS:
        assert set(construct.transfer) == set(TARGETS), construct.id
        for target, status in construct.transfer.items():
            assert status in TRANSFER, f"{construct.id}/{target}"


def test_admitted_constructs_honour_the_doctrine():
    """Totality and proof transfer are guarantees, so admission is constrained.

    Nothing may be admitted that needs induction or sits outside Language X's
    model class, and nothing admitted may be left with an unproven transfer claim.
    """
    forbidden = {"requires_induction"} | OUTSIDE_MODEL_CLASS
    for construct in CONSTRUCTS:
        if not construct.admitted:
            continue
        assert construct.decidability not in forbidden, (
            f"{construct.id} is admitted but its decidability class "
            f"{construct.decidability} breaks the doctrine"
        )
        for target, status in construct.transfer.items():
            assert status != "unproven", (
                f"{construct.id} is admitted but claims no transfer to {target}"
            )


def test_candidates_make_no_transfer_claim():
    for construct in CONSTRUCTS:
        if construct.admitted:
            continue
        assert set(construct.transfer.values()) == {"unproven"}, construct.id


def test_unbounded_iteration_is_recorded_as_permanently_inadmissible():
    """The one construct that forfeits both guarantees at once."""
    unbounded = next(item for item in CONSTRUCTS if item.id == "unbounded_iteration")
    assert not unbounded.admitted
    assert unbounded.decidability == "requires_induction"
    assert "totality" in unbounded.notes.lower()


def test_repetition_is_split_the_way_the_doctrine_splits_it():
    """Totality's line runs through the middle of the old `iteration` class.

    `docs/DOCTRINE_V0.1.md` permits a fold whose extent comes from a declaration
    and forbids repetition whose extent comes from control flow. A single
    construct covering both charged every fold at the price of a `while` loop,
    which made the totality stance look far more expensive than it is. The
    taxonomy must keep the two apart, and the fold must not be filed under
    induction.
    """

    fold = next(item for item in CONSTRUCTS if item.id == "bounded_fold")
    unbounded = next(item for item in CONSTRUCTS if item.id == "unbounded_iteration")

    assert fold.decidability != "requires_induction"
    assert fold.decidability in SOLVER_FRAGMENT
    assert unbounded.decidability == "requires_induction"

    # `while` is the marker of control-flow-driven extent and must never sit with
    # the fold. A C-style `for(;;)` is the same case in TypeScript.
    assert "While" in unbounded.python_nodes
    assert "While" not in fold.python_nodes
    assert "ForStatement" in unbounded.ts_kinds
    assert "ForOfStatement" in fold.ts_kinds

    # A fold needs something to fold over, so it cannot be cheaper than the
    # construct that introduces collections.
    set_query = next(item for item in CONSTRUCTS if item.id == "set_query")
    cost = list(DECIDABILITY).index
    assert cost(fold.decidability) >= cost(set_query.decidability)


def test_the_fold_records_its_declared_cardinality_condition():
    """The fold is only admissible with a declared bound, which must be stated.

    Unrolling is what keeps a fold out of `requires_induction`, and unrolling
    needs a maximum cardinality. Real code folds over unbounded query results, so
    the coverage this construct appears to unlock is contingent on the craftsman
    declaring a bound rather than free. Recording that stops the contingency
    being lost.
    """

    fold = next(item for item in CONSTRUCTS if item.id == "bounded_fold")
    notes = fold.notes.lower()
    assert "cardinality" in notes
    assert "induction" in notes


def test_the_iteration_refinement_partitions_the_recon_label(report: dict):
    """Splitting the class must not create or destroy candidates."""
    ceiling = report["liftability_ceiling"]
    if not ceiling.get("available"):
        pytest.skip("recon candidate cache not present")

    split = ceiling["refinements"]["iteration"]
    assert split["bounded_fold"] + split["unbounded_iteration"] == split["raw_candidates"]
    # The point of the exercise: nearly all of it was the admissible side.
    assert split["unbounded_iteration"] < split["bounded_fold"]


def test_totality_costs_less_than_the_merged_class_implied(report: dict):
    """The permanent price of the totality stance, measured rather than assumed.

    Pinned because the merged class implied a price around 37% of the corpus and
    the real figure is under 1%. A regression here would mean the refinement
    stopped being applied and the old misattribution had returned.
    """
    ceiling = report["liftability_ceiling"]
    if not ceiling.get("available"):
        pytest.skip("recon candidate cache not present")

    induction = ceiling["by_decidability"]["requires_induction"]
    assert induction["recon_classes"] == ["unbounded_iteration"]
    assert induction["blocks"] / ceiling["n_candidates"] < 0.05


def test_the_two_axes_are_reported_separately(report: dict):
    """Frequency must not be silently substituted for decidability cost.

    The orders genuinely disagree: async_concurrency leads the recon's unlock
    curve but needs a model class Language X does not have, so reporting one
    order alone would mislead.
    """
    by_cost = [row["id"] for row in report["candidate_order_by_decidability_cost"]]
    by_frequency = [row["id"] for row in report["candidate_order_by_recon_frequency"]]
    assert by_cost != by_frequency
    async_cost = next(
        row for row in report["candidate_order_by_decidability_cost"]
        if row["id"] == "async_concurrency"
    )
    assert async_cost["decidability"] == "requires_interleaving"


def test_no_construct_is_recorded_as_having_no_logical_model():
    """Guards against relapsing into an unmodelable label.

    Modelability is a property of a construct paired with a model class, never of
    a construct alone. An earlier revision of this taxonomy carried a blanket
    `unmodelable` class covering five constructs, which hid four genuinely
    different situations behind one word: a cheap construct nobody had costed, two
    needing a concurrent semantics, one needing a specification, and one excluded
    by policy. Each expensive class must now say which model would be needed.
    """
    assert "unmodelable" not in DECIDABILITY
    for description in DECIDABILITY.values():
        assert "no logical model" not in description.lower()
    for construct in CONSTRUCTS:
        if construct.decidability in OUTSIDE_MODEL_CLASS:
            assert construct.notes.strip(), (
                f"{construct.id} sits outside the model class, so it owes an "
                "explanation of what would be needed to reach it"
            )


def test_clock_reads_are_costed_inside_the_numeric_tower():
    """A clock read inside a transaction is a symbolic constant, nothing harder.

    A transaction occupies one point in the serialisation order, so `now` does not
    vary within it, and bounded epoch milliseconds need no theory the numeric
    tower does not already have. This makes time the cheapest unadmitted
    construct, which the previous classification obscured entirely.
    """
    time = next(item for item in CONSTRUCTS if item.id == "time")
    assert time.decidability == "finite_domain"
    assert time.decidability in SOLVER_FRAGMENT
    cheaper_and_measured = [
        construct
        for construct in CONSTRUCTS
        if not construct.admitted
        and construct.recon_class
        and list(DECIDABILITY).index(construct.decidability)
        < list(DECIDABILITY).index(time.decidability)
    ]
    assert cheaper_and_measured == [], (
        "time should be the cheapest measured candidate; something cheaper "
        f"appeared: {[c.id for c in cheaper_and_measured]}"
    )


def test_the_ceiling_is_a_union_not_a_sum_of_frequencies(report: dict):
    """The blocking classes overlap heavily, so frequencies must not be added.

    Summing the per-class recon frequencies counts a candidate once per blocker.
    The ceiling is computed from per-candidate blocking sets precisely to avoid
    that, and this pins the gap so nobody replaces it with the cheaper arithmetic.
    """
    ceiling = report["liftability_ceiling"]
    if not ceiling.get("available"):
        pytest.skip("recon candidate cache not present")

    hard = ceiling["needs_a_different_model_class"]
    summed = sum(
        construct["recon_frequency"] or 0
        for construct in report["constructs"]
        if construct["recon_class"] in hard["recon_classes"]
    )
    assert hard["blocks"] < summed
    assert hard["blocks"] <= ceiling["n_candidates"]
    assert hard["sole_blocker_for"] <= hard["blocks"]


def test_policy_exclusion_is_not_counted_as_a_modelling_ceiling(report: dict):
    """raw_sql is reachable in principle, so it must not inflate the ceiling."""
    ceiling = report["liftability_ceiling"]
    if not ceiling.get("available"):
        pytest.skip("recon candidate cache not present")

    hard = ceiling["needs_a_different_model_class"]
    assert "deliberately_unmodeled" not in hard["decidability_classes"]
    assert "raw_sql" not in hard["recon_classes"]
    assert ceiling["excluded_by_policy"]["recon_classes"] == ["raw_sql"]


def test_every_recon_blocking_class_maps_into_the_taxonomy(report: dict):
    """An unmapped blocking class would silently drop out of the ceiling."""
    ceiling = report["liftability_ceiling"]
    if not ceiling.get("available"):
        pytest.skip("recon candidate cache not present")
    assert ceiling["unmapped_blocking_classes"] == []


def test_report_is_deterministic():
    assert envelope_run.build() == envelope_run.build()
