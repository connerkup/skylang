"""CSS surface adapter with @lx:owned region round-trip."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from skylang.loom.surfaces.base import (
    BindingHit,
    BindingRef,
    BindingReport,
    OwnedRegion,
    SurfaceAdapter,
    SurfaceCatalog,
    SurfaceSymbol,
    VerifySurfaceReport,
    register_adapter,
)

_OWNED_START = re.compile(r"/\*\s*@lx:owned\s+(\w+)\s*\*/")
_OWNED_END = re.compile(r"/\*\s*@lx:end\s*\*/")
_CLASS = re.compile(r"\.([A-Za-z_][\w-]*)\s*\{")


def _fingerprint_craftsman(text: str) -> str:
    """Hash everything outside @lx:owned regions (markers excluded from hash body)."""
    parts: List[str] = []
    pos = 0
    for m in _OWNED_START.finditer(text):
        parts.append(text[pos : m.start()])
        end = _OWNED_END.search(text, m.end())
        if not end:
            parts.append(text[m.start() :])
            pos = len(text)
            break
        pos = end.end()
    parts.append(text[pos:])
    blob = "".join(parts)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _extract_regions(text: str) -> Tuple[List[OwnedRegion], List[str]]:
    lines = text.splitlines(keepends=True)
    # Work on full text with line indexing for markers
    regions: List[OwnedRegion] = []
    errors: List[str] = []
    for start in _OWNED_START.finditer(text):
        owner = start.group(1)
        end = _OWNED_END.search(text, start.end())
        if not end:
            errors.append(f"unclosed @lx:owned region for {owner}")
            continue
        body = text[start.end() : end.start()]
        if body.startswith("\n"):
            body = body[1:]
        if body.endswith("\n"):
            body = body[:-1]
        start_line = text[: start.start()].count("\n")
        end_line = text[: end.start()].count("\n")
        symbols = _CLASS.findall(body)
        regions.append(
            OwnedRegion(
                owner=owner,
                start_marker_line=start_line,
                end_marker_line=end_line,
                body=body,
                symbols=symbols,
            )
        )
    return regions, errors


def _index_classes(text: str, regions: List[OwnedRegion]) -> Dict[str, SurfaceSymbol]:
    owner_for: Dict[str, str] = {}
    for region in regions:
        for name in region.symbols:
            owner_for[name] = region.owner
    symbols: Dict[str, SurfaceSymbol] = {}
    for m in _CLASS.finditer(text):
        name = m.group(1)
        # Capture rule body roughly
        brace = text.find("{", m.end() - 1)
        if brace < 0:
            continue
        depth = 0
        end = brace
        for i in range(brace, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        payload = text[m.start() : end + 1].strip()
        symbols[name] = SurfaceSymbol(
            name=name,
            kind="class",
            owned_by=owner_for.get(name),
            payload=payload,
        )
    return symbols


def default_owned_css(
    class_name: str,
    *,
    accent_color: str = "#38bdf8",
    bg_gradient: str = "linear-gradient(135deg, #0f172a 0%, #1e293b 100%)",
) -> str:
    """Deterministic, modern CSS styling projected into an @lx:owned region.

    Includes dark mode glassmorphic card styling, Inter font family,
    smooth hover transitions, and micro-animations.
    """
    return (
        f".{class_name} {{\n"
        f"  font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;\n"
        f"  background: {bg_gradient};\n"
        f"  color: #f8fafc;\n"
        f"  border-radius: 16px;\n"
        f"  padding: 2rem;\n"
        f"  box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.4), 0 8px 10px -6px rgba(0, 0, 0, 0.3);\n"
        f"  border: 1px solid rgba(255, 255, 255, 0.1);\n"
        f"  backdrop-filter: blur(12px);\n"
        f"  transition: transform 0.25s ease, box-shadow 0.25s ease;\n"
        f"}}\n\n"
        f".{class_name}:hover {{\n"
        f"  transform: translateY(-2px);\n"
        f"  box-shadow: 0 20px 35px -5px rgba(0, 0, 0, 0.5), 0 10px 15px -5px rgba(56, 189, 248, 0.2);\n"
        f"}}\n\n"
        f".{class_name} button {{\n"
        f"  background: linear-gradient(135deg, {accent_color} 0%, #818cf8 100%);\n"
        f"  color: #ffffff;\n"
        f"  font-weight: 600;\n"
        f"  border: none;\n"
        f"  border-radius: 8px;\n"
        f"  padding: 0.75rem 1.5rem;\n"
        f"  cursor: pointer;\n"
        f"  transition: all 0.2s ease-in-out;\n"
        f"  box-shadow: 0 4px 12px rgba(56, 189, 248, 0.3);\n"
        f"}}\n\n"
        f".{class_name} button:hover {{\n"
        f"  transform: scale(1.03);\n"
        f"  box-shadow: 0 6px 18px rgba(56, 189, 248, 0.45);\n"
        f"}}\n\n"
        f".{class_name} input {{\n"
        f"  background: rgba(15, 23, 42, 0.6);\n"
        f"  color: #f8fafc;\n"
        f"  border: 1px solid rgba(255, 255, 255, 0.15);\n"
        f"  border-radius: 8px;\n"
        f"  padding: 0.6rem 1rem;\n"
        f"  font-size: 1rem;\n"
        f"  outline: none;\n"
        f"  transition: border-color 0.2s ease;\n"
        f"}}\n\n"
        f".{class_name} input:focus {{\n"
        f"  border-color: {accent_color};\n"
        f"  box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.25);\n"
        f"}}\n"
    )


class CSSAdapter(SurfaceAdapter):
    media = "CSS"

    def parse(self, path: Path) -> SurfaceCatalog:
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"CSS surface file missing: {path}")
        raw = path.read_text(encoding="utf-8")
        regions, region_errors = _extract_regions(raw)
        if region_errors:
            raise ValueError("; ".join(region_errors))
        symbols = _index_classes(raw, regions)
        return SurfaceCatalog(
            media=self.media,
            path=path,
            symbols=symbols,
            regions=regions,
            craftsman_fingerprint=_fingerprint_craftsman(raw),
            raw_text=raw,
        )

    def bind(
        self, catalog: SurfaceCatalog, refs: Sequence[BindingRef]
    ) -> BindingReport:
        report = BindingReport()
        for ref in refs:
            if not ref.path:
                report.errors.append(f"{ref.raw}: empty handle path")
                continue
            # Expect classes.<name> or just <name>
            if ref.path[0] == "classes":
                if len(ref.path) != 2:
                    report.errors.append(
                        f"{ref.raw}: CSS handles must be Surface.classes.<name>"
                    )
                    report.missing.append(ref)
                    continue
                class_name = ref.path[1]
            elif len(ref.path) == 1:
                class_name = ref.path[0]
            else:
                report.errors.append(f"{ref.raw}: unsupported CSS handle shape")
                report.missing.append(ref)
                continue
            symbol = catalog.symbols.get(class_name)
            if symbol is None or symbol.kind != "class":
                report.missing.append(ref)
                continue
            report.hits.append(BindingHit(ref=ref, symbol=symbol))
        return report

    def project(
        self,
        catalog: SurfaceCatalog,
        owned_payloads: Mapping[str, str],
        *,
        authority: str = "Shared",
    ) -> str:
        if authority == "Craftsman" and owned_payloads:
            raise ValueError("cannot project into Craftsman-authority CSS without @unsafe")
        text = catalog.raw_text
        # Replace each owned region body if payload provided for that owner.
        # Process from end to start to keep offsets stable.
        spans: List[Tuple[int, int, str, str]] = []
        for start in _OWNED_START.finditer(text):
            owner = start.group(1)
            end = _OWNED_END.search(text, start.end())
            if not end:
                continue
            spans.append((start.end(), end.start(), owner, start.group(0)))
        for start_i, end_i, owner, _marker in reversed(spans):
            if owner not in owned_payloads:
                continue
            body = owned_payloads[owner]
            if not body.endswith("\n") and body:
                body = body + "\n"
            if not body.startswith("\n") and body:
                body = "\n" + body
            text = text[:start_i] + body + text[end_i:]
        # If Compiler/Shared and owner payload exists but region missing, append.
        existing_owners = {r.owner for r in catalog.regions}
        for owner, body in owned_payloads.items():
            if owner in existing_owners:
                continue
            block = body.strip("\n")
            addition = f"\n/* @lx:owned {owner} */\n{block}\n/* @lx:end */\n"
            text = text.rstrip() + "\n" + addition
        return text

    def verify(
        self,
        before: SurfaceCatalog,
        after_text: str,
        *,
        authority: str = "Shared",
        unsafe: bool = False,
    ) -> VerifySurfaceReport:
        report = VerifySurfaceReport(passed=True)
        after_fp = _fingerprint_craftsman(after_text)
        if not unsafe and after_fp != before.craftsman_fingerprint:
            report.passed = False
            report.errors.append(
                "craftsman CSS regions changed during projection "
                f"(before={before.craftsman_fingerprint[:12]}… "
                f"after={after_fp[:12]}…)"
            )
        else:
            report.notes.append("craftsman fingerprint stable")
        # Owned markers must remain balanced
        starts = list(_OWNED_START.finditer(after_text))
        for start in starts:
            if not _OWNED_END.search(after_text, start.end()):
                report.passed = False
                report.errors.append(f"unclosed @lx:owned after project ({start.group(1)})")
        return report


register_adapter(CSSAdapter())
