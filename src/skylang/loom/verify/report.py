"""Solver-independent verification report types for Loom and Kernel E3."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Obligation:
    contract: str
    entity: str
    invariant: str
    formula: str
    status: str
    counterexample: Dict[str, str] = field(default_factory=dict)
    proof_tier: str = "proved_by_z3_oracle"


@dataclass
class VerifyReport:
    obligations: List[Obligation] = field(default_factory=list)
    passed: bool = True
    notes: str = (
        "Z3 proves each negated post-invariant and arithmetic side condition "
        "unsatisfiable over bounded machine integers"
    )
    cache_hits: int = 0
    cache_misses: int = 0
    solve_ms: float = 0.0
    semantic_dof: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    waivers: List[Dict[str, Any]] = field(default_factory=list)
    proof_tiers: Dict[str, str] = field(default_factory=dict)
    proof_certificate: Optional[Dict[str, Any]] = None

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "passed": self.passed,
            "notes": self.notes,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "solve_ms": self.solve_ms,
            "semantic_dof": self.semantic_dof,
            "waivers": self.waivers,
            "proof_tiers": self.proof_tiers,
            "obligations": [
                {
                    "contract": o.contract,
                    "entity": o.entity,
                    "invariant": o.invariant,
                    "formula": o.formula,
                    "status": o.status,
                    "proof_tier": o.proof_tier,
                    "counterexample": o.counterexample,
                }
                for o in self.obligations
            ],
        }
        if self.proof_certificate is not None:
            payload["proof_certificate"] = self.proof_certificate
        return payload
