"""Resolved Semantic IR and capability matrix for Language X."""

from skylang.loom.semantics.capabilities import (
    CAPABILITY_MATRIX,
    Capability,
    capability_for,
)
from skylang.loom.semantics.resolution import (
    ResolvedProgram,
    ResolutionError,
    resolve_program,
)

__all__ = [
    "CAPABILITY_MATRIX",
    "Capability",
    "capability_for",
    "ResolvedProgram",
    "ResolutionError",
    "resolve_program",
]
