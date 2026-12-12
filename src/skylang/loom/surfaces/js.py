"""Js surface adapter with @lx:owned region round-trip."""

from __future__ import annotations

import hashlib
import json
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

# Mirror CSS markers; optional trailing newline after @lx:end keeps inserts
# fingerprint-stable (same approach as Html).
_OWNED_START = re.compile(r"/\*\s*@lx:owned\s+(\w+)\s*\*/")
_OWNED_END = re.compile(r"/\*\s*@lx:end\s*\*/\n?")
_FUNCTION = re.compile(
    r"\bfunction\s+([A-Za-z_][\w]*)\s*\(",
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
        symbols = _FUNCTION.findall(body)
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


def _index_symbols(text: str, regions: List[OwnedRegion]) -> Dict[str, SurfaceSymbol]:
    owner_for_fn: Dict[str, str] = {}
    for region in regions:
        for name in region.symbols:
            owner_for_fn[name] = region.owner

    symbols: Dict[str, SurfaceSymbol] = {}
    for m in _FUNCTION.finditer(text):
        name = m.group(1)
        symbols[name] = SurfaceSymbol(
            name=name,
            kind="fn",
            owned_by=owner_for_fn.get(name),
            payload=m.group(0),
        )

    # View handles resolve by owner name even before fn symbols exist.
    for region in regions:
        if region.owner not in symbols:
            fn_name = f"lx_{region.owner}"
            symbols[region.owner] = SurfaceSymbol(
                name=region.owner,
                kind="view",
                owned_by=region.owner,
                payload=fn_name,
            )
        else:
            # Prefer explicit view alias alongside fn
            symbols[region.owner] = SurfaceSymbol(
                name=region.owner,
                kind="view",
                owned_by=region.owner,
                payload=region.owner,
            )
    return symbols


def default_owned_js(
    view_name: str,
    *,
    actions: Optional[Sequence[Tuple[str, Mapping[str, object]]]] = None,
    errors: Optional[Sequence[Tuple[str, Mapping[str, object]]]] = None,
) -> str:
    """Deterministic JS fragment projected into an @lx:owned region."""
    fn = f"lx_{view_name}"
    action_ontap: Dict[str, str] = {}
    for name, props in actions or ():
        if "onTap" in props:
            action_ontap[name] = str(props["onTap"])
    error_codes = [code for code, _props in (errors or ())]
    ontap_json = json.dumps(action_ontap, sort_keys=True)
    errors_json = json.dumps(error_codes, sort_keys=True)
    view_json = json.dumps(view_name)

    return (
        f"function {fn}() {{\n"
        f"  const root = document.querySelector('[data-lx-view={view_json}]');\n"
        f"  if (!root) return;\n"
        f"  const onTapByAction = {ontap_json};\n"
        f"  const errorCodes = {errors_json};\n"
        f"  root.addEventListener('click', (ev) => {{\n"
        f"    const btn = ev.target.closest('[data-lx-action]');\n"
        f"    if (!btn || !root.contains(btn)) return;\n"
        f"    const action = btn.getAttribute('data-lx-action');\n"
        f"    const inputs = {{}};\n"
        f"    root.querySelectorAll('[data-lx-input]').forEach((label) => {{\n"
        f"      const key = label.getAttribute('data-lx-input');\n"
        f"      const input = label.querySelector('input');\n"
        f"      if (key && input) inputs[key] = input.value;\n"
        f"    }});\n"
        f"    const onTap = onTapByAction[action] || null;\n"
        f"    console.info('lx:action', {{ view: {view_json}, action, inputs, onTap }});\n"
        f"    // Structural demo only — not a proved contract call.\n"
        f"    errorCodes.forEach((code) => {{\n"
        f"      const el = root.querySelector('[data-lx-error=\"' + code + '\"]');\n"
        f"      if (el) el.hidden = true;\n"
        f"    }});\n"
        f"  }});\n"
        f"}}\n"
        f"if (document.readyState === 'loading') {{\n"
        f"  document.addEventListener('DOMContentLoaded', {fn});\n"
        f"}} else {{\n"
        f"  {fn}();\n"
        f"}}\n"
    )


class JsAdapter(SurfaceAdapter):
    media = "Js"

    def parse(self, path: Path) -> SurfaceCatalog:
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Js surface file missing: {path}")
        raw = path.read_text(encoding="utf-8")
        regions, region_errors = _extract_regions(raw)
        if region_errors:
            raise ValueError("; ".join(region_errors))
        symbols = _index_symbols(raw, regions)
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
            if ref.path[0] in {"fns", "views"}:
                if len(ref.path) != 2:
                    report.errors.append(
                        f"{ref.raw}: Js handles must be Surface.fns.<name> "
                        "or Surface.views.<ViewName>"
                    )
                    report.missing.append(ref)
                    continue
                kind = "fn" if ref.path[0] == "fns" else "view"
                sym_name = ref.path[1]
            elif len(ref.path) == 1:
                kind = None
                sym_name = ref.path[0]
            else:
                report.errors.append(f"{ref.raw}: unsupported Js handle shape")
                report.missing.append(ref)
                continue

            symbol = catalog.symbols.get(sym_name)
            if symbol is None:
                report.missing.append(ref)
                continue
            if kind is not None and symbol.kind != kind:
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
                "cannot project into Craftsman-authority Js without @unsafe"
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
                f"/* @lx:owned {owner} */\n{block}\n/* @lx:end */\n"
            )
        if additions:
            blob = "".join(additions)
            if text.strip():
                text = text.rstrip() + "\n" + blob
            else:
                text = blob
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
                "craftsman Js regions changed during projection "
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


register_adapter(JsAdapter())
