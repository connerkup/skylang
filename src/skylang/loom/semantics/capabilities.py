"""Explicit capability matrix for guarantees, stores, streams, and emitters.

Claims fall into categories by how they are enforced (see
``docs/CLAIM_CATEGORIES_V0.1.md``):

- ``proof`` — discharged by Z3 (or enforced by grammar construction)
- ``execution`` — capability gates + emission shape + execution tests
- ``infrastructure`` — store/stream/emitter facts that enable execution claims
- ``modifier`` / ``emitter`` — tooling marks, not contract ``guarantee:`` names
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional


# How a capability's advertised meaning is backed. Decorative names are forbidden.
ENFORCEMENT = {
    "proof": "Discharged by the solver or enforced by grammar construction",
    "execution": "Capability gate + emission shape + execution tests against a real target",
    "infrastructure": "Named resource kind the emitters know how to lower",
    "structural": "Affects hints or packaging only; does not waive proof or execution gates",
    "unsupported": "Parsed or named historically; not executable — must fail closed if used",
}


@dataclass(frozen=True)
class Capability:
    """Executable meaning for a named language construct."""

    name: str
    kind: str
    status: str  # "supported" | "partial" | "unsupported"
    meaning: str
    enforcement: str  # key of ENFORCEMENT
    requires: FrozenSet[str] = frozenset()
    emitters: FrozenSet[str] = frozenset()


CAPABILITY_MATRIX: Dict[str, Capability] = {
    "Atomic": Capability(
        name="Atomic",
        kind="execution_guarantee",
        status="supported",
        enforcement="execution",
        meaning=(
            "PostgreSQL mutations and durable outbox intent commit in one "
            "transaction; no network effect occurs inside that transaction. "
            "Bound is the Relational store plus emission shape; enforcement is "
            "capability gates and Postgres execution tests — not by Z3. "
            "Non-claims: no Z3 theorem about row locks, interleaving, or "
            "serializability beyond the single Postgres transaction."
        ),
        requires=frozenset({"store:Relational"}),
        emitters=frozenset({"sql", "typescript"}),
    ),
    "ExactlyOnce": Capability(
        name="ExactlyOnce",
        kind="execution_guarantee",
        status="supported",
        enforcement="execution",
        meaning=(
            "One logical durable transition and outbox effect per explicit UUID "
            "idempotency key; identical retries replay the stored response; key "
            "reuse with a different payload is rejected. Bound is the declared "
            "idempotency parameter; enforcement is the claim/replay tables and "
            "execution tests — not Z3."
        ),
        requires=frozenset({"Atomic"}),
        emitters=frozenset({"typescript"}),
    ),
    "store:Relational": Capability(
        name="store:Relational",
        kind="store",
        status="supported",
        enforcement="infrastructure",
        meaning="PostgreSQL relational tables with transaction boundaries",
        emitters=frozenset({"sql", "typescript", "terraform"}),
    ),
    "store:Document": Capability(
        name="store:Document",
        kind="store",
        status="unsupported",
        enforcement="unsupported",
        meaning=(
            "Banned (P0): Document stores are not admitted. Declaring one is a "
            "resolution error (LXR003); reintroduce only with a real Atomic path"
        ),
    ),
    "store:KeyValue": Capability(
        name="store:KeyValue",
        kind="store",
        status="unsupported",
        enforcement="unsupported",
        meaning=(
            "Banned (P0): Key-value stores are not admitted. Declaring one is a "
            "resolution error (LXR003); reintroduce only with a real Atomic path"
        ),
    ),
    "store:Graph": Capability(
        name="store:Graph",
        kind="store",
        status="unsupported",
        enforcement="unsupported",
        meaning=(
            "Banned (P0): Graph stores are not admitted. Declaring one is a "
            "resolution error (LXR003); reintroduce only with a real Atomic path"
        ),
    ),
    "stream:EventQueue": Capability(
        name="stream:EventQueue",
        kind="stream",
        status="supported",
        enforcement="infrastructure",
        meaning="Durable outbox intent with at-least-once broker dispatch",
        emitters=frozenset({"typescript", "dispatcher", "terraform"}),
    ),
    "@target(TypeScript)": Capability(
        name="@target(TypeScript)",
        kind="modifier",
        status="supported",
        enforcement="structural",
        meaning="Contract emits Express/Knex TypeScript router",
        emitters=frozenset({"typescript"}),
    ),
    "@override": Capability(
        name="@override",
        kind="modifier",
        status="partial",
        enforcement="structural",
        meaning=(
            "Hand-crafted replacement disables compiler proofs for Atomic/"
            "ExactlyOnce; currently rejected when those guarantees are declared"
        ),
    ),
    "@unsafe": Capability(
        name="@unsafe",
        kind="modifier",
        status="supported",
        enforcement="structural",
        meaning=(
            "Suppresses selected structural DoF hints (e.g. missing Atomic) and "
            "permits craftsman-authority surface projection; does not waive "
            "capability or proof gates for stateful transitions"
        ),
    ),
    "emitter:typescript": Capability(
        name="emitter:typescript",
        kind="emitter",
        status="supported",
        enforcement="infrastructure",
        meaning=(
            "Transactional Express router; ExactlyOnce adds claim/replay; "
            "Atomic-only contracts emit without idempotency claims"
        ),
    ),
    "emitter:sql": Capability(
        name="emitter:sql",
        kind="emitter",
        status="supported",
        enforcement="infrastructure",
        meaning="PostgreSQL DDL with CHECK constraints from entity invariants",
    ),
    "emitter:dispatcher": Capability(
        name="emitter:dispatcher",
        kind="emitter",
        status="supported",
        enforcement="infrastructure",
        meaning="At-least-once outbox dispatcher with stable eventId",
    ),
    "emitter:terraform": Capability(
        name="emitter:terraform",
        kind="emitter",
        status="partial",
        enforcement="infrastructure",
        meaning="Reference AWS RDS/SQS sketch derived from declared stores/streams",
    ),
}


def capability_for(name: str) -> Optional[Capability]:
    return CAPABILITY_MATRIX.get(name)


def store_capability(kind: str) -> Optional[Capability]:
    return CAPABILITY_MATRIX.get(f"store:{kind}")


def stream_capability(kind: str) -> Optional[Capability]:
    return CAPABILITY_MATRIX.get(f"stream:{kind}")


def execution_guarantees() -> Dict[str, Capability]:
    return {
        name: cap
        for name, cap in CAPABILITY_MATRIX.items()
        if cap.kind == "execution_guarantee"
    }
