"""Stable WorldDiff artifact (`language_x.worlddiff.v0.1`) serialization.

The document stores plain JSON payloads so that ``to_dict(from_dict(d)) == d``
holds exactly for every valid artifact. Construction helpers wrap the typed
compare/merge results; validation guards the schema envelope and the
kind-specific required keys.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from skylang.loom.worlds.model import (
    ProgramMergeResult,
    WorldCompareResult,
    WorldMergeResult,
)


SCHEMA = "language_x.worlddiff.v0.1"

_PAIRWISE_RESULT_KEYS = {
    "adjudicable",
    "relation",
    "profile",
    "scope",
    "measure_old",
    "measure_new",
    "signature_delta",
    "witnesses",
    "failures",
}

_THREE_WAY_KEYS = {
    "verdict",
    "adjudicable",
    "profile",
    "scope",
    "digests",
    "relation_ours",
    "relation_theirs",
    "reject_union",
    "signature_delta",
    "witnesses",
    "failures",
}

_THREE_WAY_PROGRAM_KEYS = {
    "verdict",
    "adjudicable",
    "profile",
    "system",
    "digests",
    "results",
    "contract_changes",
    "failures",
}


class WorldDiffSchemaError(ValueError):
    """Document does not satisfy the worlddiff.v0.1 schema."""


@dataclass(frozen=True)
class WorldDiffDocument:
    """Validated, round-trippable WorldDiff artifact."""

    kind: str  # "pairwise" | "three_way"
    payload: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": SCHEMA, "kind": self.kind, **self.payload}

    @staticmethod
    def from_dict(document: Mapping[str, Any]) -> "WorldDiffDocument":
        validate_worlddiff(document)
        payload = {
            key: value
            for key, value in document.items()
            if key not in {"schema", "kind"}
        }
        return WorldDiffDocument(kind=str(document["kind"]), payload=payload)


def validate_worlddiff(document: Mapping[str, Any]) -> None:
    if document.get("schema") != SCHEMA:
        raise WorldDiffSchemaError(
            f"expected schema {SCHEMA!r}, got {document.get('schema')!r}"
        )
    kind = document.get("kind")
    if kind == "pairwise":
        results = document.get("results")
        if not isinstance(results, Mapping):
            raise WorldDiffSchemaError("pairwise document requires a results map")
        for scope_key, result in results.items():
            if not isinstance(result, Mapping):
                raise WorldDiffSchemaError(
                    f"pairwise result {scope_key!r} must be an object"
                )
            missing = _PAIRWISE_RESULT_KEYS - set(result)
            if missing:
                raise WorldDiffSchemaError(
                    f"pairwise result {scope_key!r} missing keys {sorted(missing)}"
                )
    elif kind == "three_way":
        missing = _THREE_WAY_KEYS - set(document)
        if missing:
            raise WorldDiffSchemaError(
                f"three_way document missing keys {sorted(missing)}"
            )
        if document.get("verdict") not in {"clean", "exclusive", "non_adjudicable"}:
            raise WorldDiffSchemaError(
                f"unknown three_way verdict {document.get('verdict')!r}"
            )
    elif kind == "three_way_program":
        missing = _THREE_WAY_PROGRAM_KEYS - set(document)
        if missing:
            raise WorldDiffSchemaError(
                f"three_way_program document missing keys {sorted(missing)}"
            )
        if document.get("verdict") not in {"clean", "exclusive", "non_adjudicable"}:
            raise WorldDiffSchemaError(
                f"unknown three_way_program verdict {document.get('verdict')!r}"
            )
        if not isinstance(document.get("results"), Mapping):
            raise WorldDiffSchemaError(
                "three_way_program document requires a results map"
            )
    else:
        raise WorldDiffSchemaError(f"unknown worlddiff kind {kind!r}")


def pairwise_document(
    results: Mapping[str, WorldCompareResult],
) -> WorldDiffDocument:
    payload = {
        "results": {key: value.as_dict() for key, value in results.items()},
    }
    document = WorldDiffDocument(kind="pairwise", payload=payload)
    validate_worlddiff(document.to_dict())
    return document


def three_way_document(
    result: WorldMergeResult,
    *,
    digests: Optional[Mapping[str, str]] = None,
) -> WorldDiffDocument:
    payload = dict(result.as_dict())
    payload["digests"] = dict(digests or {})
    document = WorldDiffDocument(kind="three_way", payload=payload)
    validate_worlddiff(document.to_dict())
    return document


def three_way_program_document(
    result: ProgramMergeResult,
    *,
    digests: Optional[Mapping[str, str]] = None,
) -> WorldDiffDocument:
    payload = dict(result.as_dict())
    payload["digests"] = dict(digests or {})
    document = WorldDiffDocument(kind="three_way_program", payload=payload)
    validate_worlddiff(document.to_dict())
    return document
