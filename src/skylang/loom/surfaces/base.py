"""Surface adapter contract — foreign media without core-language assimilation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence


@dataclass
class SurfaceSymbol:
    name: str
    kind: str
    owned_by: Optional[str] = None
    payload: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OwnedRegion:
    owner: str
    start_marker_line: int
    end_marker_line: int
    body: str
    symbols: List[str] = field(default_factory=list)


@dataclass
class SurfaceCatalog:
    media: str
    path: Path
    symbols: Dict[str, SurfaceSymbol] = field(default_factory=dict)
    regions: List[OwnedRegion] = field(default_factory=list)
    craftsman_fingerprint: str = ""
    raw_text: str = ""

    def class_names(self) -> List[str]:
        return sorted(n for n, s in self.symbols.items() if s.kind == "class")


@dataclass
class BindingRef:
    surface: str
    path: Sequence[str]  # e.g. ("classes", "cardPrimary")
    view: str
    raw: str


@dataclass
class BindingHit:
    ref: BindingRef
    symbol: SurfaceSymbol


@dataclass
class BindingReport:
    hits: List[BindingHit] = field(default_factory=list)
    missing: List[BindingRef] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing and not self.errors


@dataclass
class VerifySurfaceReport:
    passed: bool
    errors: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "errors": list(self.errors),
            "notes": list(self.notes),
        }


class SurfaceAdapter(ABC):
    media: str

    @abstractmethod
    def parse(self, path: Path) -> SurfaceCatalog:
        raise NotImplementedError

    @abstractmethod
    def bind(
        self, catalog: SurfaceCatalog, refs: Sequence[BindingRef]
    ) -> BindingReport:
        raise NotImplementedError

    @abstractmethod
    def project(
        self,
        catalog: SurfaceCatalog,
        owned_payloads: Mapping[str, str],
        *,
        authority: str = "Shared",
    ) -> str:
        """Return full file text after projecting LX-owned regions."""

    @abstractmethod
    def verify(
        self,
        before: SurfaceCatalog,
        after_text: str,
        *,
        authority: str = "Shared",
        unsafe: bool = False,
    ) -> VerifySurfaceReport:
        raise NotImplementedError


_REGISTRY: Dict[str, SurfaceAdapter] = {}


def register_adapter(adapter: SurfaceAdapter) -> None:
    _REGISTRY[adapter.media] = adapter


def get_adapter(media: str) -> SurfaceAdapter:
    if media not in _REGISTRY:
        raise KeyError(f"no surface adapter registered for media {media!r}")
    return _REGISTRY[media]
