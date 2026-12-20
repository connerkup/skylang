"""Core types for admissible worlds and observation quotients."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class WorldDomain(str, Enum):
    CONTRACT = "contract"
    MEMBRANE = "membrane"
    VIEW = "view"
    INFRASTRUCTURE = "infrastructure"
    SURFACE = "surface"
    EMISSION = "emission"


class RevisionRelation(str, Enum):
    EQUIVALENT = "equivalent"
    NARROWED = "narrowed"  # new ⊆ old, proper
    EXPANDED = "expanded"  # old ⊆ new, proper
    OVERLAPPING = "overlapping"
    DISJOINT = "disjoint"


class MergeVerdict(str, Enum):
    CLEAN = "clean"
    EXCLUSIVE = "exclusive"
    NON_ADJUDICABLE = "non_adjudicable"


@dataclass(frozen=True)
class ObservationProfile:
    """Which differences between worlds are material."""

    name: str
    domains: List[WorldDomain]
    include_baseline_safety: bool = True
    declared_outcomes_only: bool = False
    notes: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "domains": [d.value for d in self.domains],
            "include_baseline_safety": self.include_baseline_safety,
            "declared_outcomes_only": self.declared_outcomes_only,
            "notes": self.notes,
        }


@dataclass
class DoFMeasure:
    """Structured freedom over W(S)/~O — not a single entropy scalar."""

    status: str  # "finite" | "unbounded" | "unknown" | "empty"
    cardinality: Optional[int] = None
    dimensions: List[str] = field(default_factory=list)
    notes: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "cardinality": self.cardinality,
            "dimensions": list(self.dimensions),
            "notes": self.notes,
        }


@dataclass
class WorldWitness:
    region: str  # "intersection" | "old_only" | "new_only" | "signature"
    assignment: Dict[str, str] = field(default_factory=dict)
    notes: str = ""
    span: Optional[Dict[str, int]] = None

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "region": self.region,
            "assignment": dict(self.assignment),
            "notes": self.notes,
        }
        if self.span is not None:
            payload["span"] = self.span
        return payload


@dataclass
class SignatureDelta:
    """How two observation signatures differ, when a relation was projected.

    A revision that adds an observation axis (new entity field, new reject
    code) is treated as a *refinement*: the relation is computed on the shared
    projection and the delta is reported here. Policy — not classification —
    decides whether a given extension is acceptable.
    """

    added: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    reject_added: List[str] = field(default_factory=list)
    reject_removed: List[str] = field(default_factory=list)
    shared_axes: int = 0

    @property
    def is_empty(self) -> bool:
        return not (
            self.added or self.removed or self.reject_added or self.reject_removed
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "added": list(self.added),
            "removed": list(self.removed),
            "reject_added": list(self.reject_added),
            "reject_removed": list(self.reject_removed),
            "shared_axes": self.shared_axes,
            "projected": not self.is_empty,
        }


@dataclass
class AdjudicationFailure:
    code: str
    message: str
    stage: str = "worlds"
    span: Optional[Dict[str, int]] = None

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "stage": self.stage,
            "code": self.code,
            "message": self.message,
        }
        if self.span is not None:
            payload["span"] = self.span
        return payload


@dataclass
class WorldCompareResult:
    relation: Optional[RevisionRelation]
    profile: ObservationProfile
    measure_old: DoFMeasure
    measure_new: DoFMeasure
    witnesses: List[WorldWitness] = field(default_factory=list)
    failures: List[AdjudicationFailure] = field(default_factory=list)
    scope: Dict[str, Any] = field(default_factory=dict)
    signature_delta: SignatureDelta = field(default_factory=SignatureDelta)

    @property
    def adjudicable(self) -> bool:
        return not self.failures and self.relation is not None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "adjudicable": self.adjudicable,
            "relation": None if self.relation is None else self.relation.value,
            "profile": self.profile.as_dict(),
            "scope": self.scope,
            "measure_old": self.measure_old.as_dict(),
            "measure_new": self.measure_new.as_dict(),
            "signature_delta": self.signature_delta.as_dict(),
            "witnesses": [w.as_dict() for w in self.witnesses],
            "failures": [f.as_dict() for f in self.failures],
        }


@dataclass
class WorldMergeResult:
    """Three-way world composition (base / ours / theirs) under one profile."""

    verdict: MergeVerdict
    profile: ObservationProfile
    relation_ours: Optional[RevisionRelation] = None
    relation_theirs: Optional[RevisionRelation] = None
    reject_union: List[str] = field(default_factory=list)
    witnesses: List[WorldWitness] = field(default_factory=list)
    failures: List[AdjudicationFailure] = field(default_factory=list)
    scope: Dict[str, Any] = field(default_factory=dict)
    signature_delta: SignatureDelta = field(default_factory=SignatureDelta)

    @property
    def adjudicable(self) -> bool:
        return self.verdict != MergeVerdict.NON_ADJUDICABLE

    def as_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "adjudicable": self.adjudicable,
            "profile": self.profile.as_dict(),
            "scope": self.scope,
            "relation_ours": (
                None if self.relation_ours is None else self.relation_ours.value
            ),
            "relation_theirs": (
                None if self.relation_theirs is None else self.relation_theirs.value
            ),
            "reject_union": list(self.reject_union),
            "signature_delta": self.signature_delta.as_dict(),
            "witnesses": [w.as_dict() for w in self.witnesses],
            "failures": [f.as_dict() for f in self.failures],
        }


@dataclass
class ProgramMergeResult:
    """Multi-contract three-way world composition result for a system."""

    verdict: MergeVerdict
    profile: ObservationProfile
    system: str
    results: Dict[str, WorldMergeResult] = field(default_factory=dict)
    contract_changes: Dict[str, List[str]] = field(default_factory=dict)
    failures: List[AdjudicationFailure] = field(default_factory=list)

    @property
    def adjudicable(self) -> bool:
        return self.verdict != MergeVerdict.NON_ADJUDICABLE and not self.failures

    def as_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "adjudicable": self.adjudicable,
            "profile": self.profile.as_dict(),
            "system": self.system,
            "results": {k: v.as_dict() for k, v in self.results.items()},
            "contract_changes": {k: list(v) for k, v in self.contract_changes.items()},
            "failures": [f.as_dict() for f in self.failures],
        }
