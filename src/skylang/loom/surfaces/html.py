"""HTML surface adapter with @lx:owned region round-trip."""

from __future__ import annotations

import hashlib
import html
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

# HTML comment markers (mirror CSS /* @lx:owned */).
# Optional trailing newline after @lx:end is part of the owned span so inserting
# regions before </body> does not perturb the craftsman fingerprint.
_OWNED_START = re.compile(r"<!--\s*@lx:owned\s+(\w+)\s*-->")
_OWNED_END = re.compile(r"<!--\s*@lx:end\s*-->\n?")
_ID_ATTR = re.compile(
    r"""\bid\s*=\s*["']([A-Za-z_][\w-]*)["']""",
    re.IGNORECASE,
)
_DATA_LX_ID = re.compile(
    r"""\bdata-lx-id\s*=\s*["']([A-Za-z_][\w-]*)["']""",
    re.IGNORECASE,
)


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
        symbols = _ID_ATTR.findall(body) + _DATA_LX_ID.findall(body)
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


def _index_ids(text: str, regions: List[OwnedRegion]) -> Dict[str, SurfaceSymbol]:
    owner_for: Dict[str, str] = {}
    for region in regions:
        for name in region.symbols:
            owner_for[name] = region.owner
    symbols: Dict[str, SurfaceSymbol] = {}
    for m in _ID_ATTR.finditer(text):
        name = m.group(1)
        symbols[name] = SurfaceSymbol(
            name=name,
            kind="id",
            owned_by=owner_for.get(name),
            payload=m.group(0),
        )
    for m in _DATA_LX_ID.finditer(text):
        name = m.group(1)
        if name in symbols:
            continue
        symbols[name] = SurfaceSymbol(
            name=name,
            kind="id",
            owned_by=owner_for.get(name),
            payload=m.group(0),
        )
    return symbols


def default_owned_html(
    view_name: str,
    *,
    layout: Optional[str] = None,
    css_class: Optional[str] = None,
    inputs: Optional[Sequence[Tuple[str, Mapping[str, object]]]] = None,
    actions: Optional[Sequence[Tuple[str, Mapping[str, object]]]] = None,
    errors: Optional[Sequence[Tuple[str, Mapping[str, object]]]] = None,
) -> str:
    """Deterministic HTML fragment projected into an @lx:owned region."""
    root_id = layout or view_name
    class_attr = f' class="{html.escape(css_class)}"' if css_class else ""
    lines: List[str] = [
        f'<section id="{html.escape(root_id)}" data-lx-id="{html.escape(root_id)}"'
        f' data-lx-view="{html.escape(view_name)}"{class_attr}>',
        f"  <h2>{html.escape(view_name)}</h2>",
    ]
    for name, props in inputs or ():
        label = str(props.get("label", name))
        lines.append(f'  <label data-lx-input="{html.escape(name)}">')
        lines.append(f"    <span>{html.escape(label)}</span>")
        attrs = []
        for key in ("min", "max", "step"):
            if key in props:
                attrs.append(f'{key}="{html.escape(str(props[key]))}"')
        attr_s = (" " + " ".join(attrs)) if attrs else ""
        lines.append(
            f'    <input type="number" name="{html.escape(name)}"{attr_s} />'
        )
        lines.append("  </label>")
    for name, props in actions or ():
        label = str(props.get("label", name))
        lines.append(
            f'  <button type="button" data-lx-action="{html.escape(name)}">'
            f"{html.escape(label)}</button>"
        )
    for code, props in errors or ():
        display = str(props.get("display", code))
        lines.append(
            f'  <p data-lx-error="{html.escape(code)}" hidden>'
            f"{html.escape(display)}</p>"
        )
    lines.append("</section>")
    return "\n".join(lines) + "\n"


def wrap_document(body_inner: str, *, title: str = "Language X") -> str:
    """Wrap owned fragments into a minimal, responsive HTML5 document if needed."""
    stripped = body_inner.strip()
    if stripped.lower().startswith("<!doctype") or stripped.lower().startswith("<html"):
        return body_inner if body_inner.endswith("\n") else body_inner + "\n"
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="en">\n'
        f"<head>\n"
        f'  <meta charset="utf-8" />\n'
        f'  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        f"  <title>{html.escape(title)}</title>\n"
        f'  <link rel="preconnect" href="https://fonts.googleapis.com">\n'
        f'  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
        f'  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">\n'
        f"</head>\n"
        f"<body>\n"
        f"{body_inner.rstrip()}\n"
        f"</body>\n"
        f"</html>\n"
    )


class HtmlAdapter(SurfaceAdapter):
    media = "Html"

    def parse(self, path: Path) -> SurfaceCatalog:
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Html surface file missing: {path}")
        raw = path.read_text(encoding="utf-8")
        regions, region_errors = _extract_regions(raw)
        if region_errors:
            raise ValueError("; ".join(region_errors))
        symbols = _index_ids(raw, regions)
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
            # Expect ids.<name> or just <name>
            if ref.path[0] == "ids":
                if len(ref.path) != 2:
                    report.errors.append(
                        f"{ref.raw}: Html handles must be Surface.ids.<name>"
                    )
                    report.missing.append(ref)
                    continue
                id_name = ref.path[1]
            elif len(ref.path) == 1:
                id_name = ref.path[0]
            else:
                report.errors.append(f"{ref.raw}: unsupported Html handle shape")
                report.missing.append(ref)
                continue
            symbol = catalog.symbols.get(id_name)
            if symbol is None or symbol.kind != "id":
                # Missing id is OK for Export projection — treat as soft miss
                # only when Import requires the symbol. Pipeline may still project.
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
            raise ValueError(
                "cannot project into Craftsman-authority Html without @unsafe"
            )
        text = catalog.raw_text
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

        existing_owners = {r.owner for r in catalog.regions}
        additions: List[str] = []
        for owner, body in owned_payloads.items():
            if owner in existing_owners:
                continue
            block = body.strip("\n")
            additions.append(
                f"<!-- @lx:owned {owner} -->\n{block}\n<!-- @lx:end -->\n"
            )
        if additions:
            # Insert before </body> when present; else append and wrap.
            # Join without interstitial craftsman gaps (each block ends with \n
            # consumed by _OWNED_END).
            lower = text.lower()
            body_close = lower.rfind("</body>")
            blob = "".join(additions)
            if body_close >= 0:
                text = text[:body_close] + blob + text[body_close:]
            elif not text.strip():
                text = wrap_document(blob, title=catalog.path.stem)
            else:
                text = text.rstrip() + "\n" + blob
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
                "craftsman Html regions changed during projection "
                f"(before={before.craftsman_fingerprint[:12]}… "
                f"after={after_fp[:12]}…)"
            )
        else:
            report.notes.append("craftsman fingerprint stable")
        starts = list(_OWNED_START.finditer(after_text))
        for start in starts:
            if not _OWNED_END.search(after_text, start.end()):
                report.passed = False
                report.errors.append(
                    f"unclosed @lx:owned after project ({start.group(1)})"
                )
        return report


register_adapter(HtmlAdapter())
