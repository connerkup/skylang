"""Run parse → bind → project → verify for all surfaces in a program."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from skylang.loom.ast.nodes import Program, SurfaceDecl, View
from skylang.loom.surfaces.base import (
    BindingRef,
    BindingReport,
    SurfaceCatalog,
    VerifySurfaceReport,
    get_adapter,
)


# Ensure built-in adapters register.
from skylang.loom.surfaces import css as _css  # noqa: F401
from skylang.loom.surfaces import html as _html  # noqa: F401
from skylang.loom.surfaces import js as _js  # noqa: F401
from skylang.loom.surfaces.html import default_owned_html
from skylang.loom.surfaces.js import default_owned_js


@dataclass
class SurfaceRun:
    decl: SurfaceDecl
    catalog: SurfaceCatalog
    binding: BindingReport
    projected_text: Optional[str] = None
    verify: Optional[VerifySurfaceReport] = None
    write_path: Optional[Path] = None


@dataclass
class SurfacePipelineResult:
    runs: List[SurfaceRun] = field(default_factory=list)
    lxmap: Dict[str, Any] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    halted: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "halted": self.halted,
            "errors": list(self.errors),
            "lxmap": self.lxmap,
            "surfaces": [
                {
                    "name": r.decl.name,
                    "media": r.decl.media,
                    "path": str(r.catalog.path),
                    "classes": r.catalog.class_names(),
                    "binding_ok": r.binding.ok,
                    "missing": [ref.raw for ref in r.binding.missing],
                    "verify": None if r.verify is None else r.verify.as_dict(),
                    "write_path": None if r.write_path is None else str(r.write_path),
                }
                for r in self.runs
            ],
        }


def _parse_handle(raw: str, view: str) -> BindingRef:
    parts = [p for p in raw.split(".") if p]
    if len(parts) < 2:
        raise ValueError(f"style handle must be Surface.path…, got {raw!r}")
    return BindingRef(surface=parts[0], path=tuple(parts[1:]), view=view, raw=raw)


def _default_owned_css(view: View, class_name: str) -> str:
    """Deterministic projection payload for a view's primary class."""
    return (
        f".{class_name} {{\n"
        f"  /* projected from Language X view {view.name} */\n"
        f"  display: flex;\n"
        f"  flex-direction: column;\n"
        f"  gap: 0.75rem;\n"
        f"}}\n"
    )


def _css_class_from_style(style: Optional[str]) -> Optional[str]:
    if not style:
        return None
    parts = [p for p in style.split(".") if p]
    return parts[-1] if parts else None


def _default_owned_html_for_view(view: View) -> str:
    return default_owned_html(
        view.name,
        layout=view.layout,
        css_class=_css_class_from_style(view.style),
        inputs=[(inp.name, inp.props) for inp in view.inputs],
        actions=[(act.name, act.props) for act in view.actions],
        errors=[(err.code, err.props) for err in view.errors],
    )


def _default_owned_js_for_view(view: View) -> str:
    return default_owned_js(
        view.name,
        actions=[(act.name, act.props) for act in view.actions],
        errors=[(err.code, err.props) for err in view.errors],
    )


def _ensure_html_seed(path: Path) -> None:
    """Create a minimal Html seed file so Export can project into a new surface."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8" />\n'
        "  <title>Language X</title>\n"
        "</head>\n"
        "<body>\n"
        "  <!-- craftsman shell — compiler projects @lx:owned regions only -->\n"
        "</body>\n"
        "</html>\n",
        encoding="utf-8",
    )


def _ensure_js_seed(path: Path) -> None:
    """Create a minimal Js seed file so Export can project into a new surface."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "// craftsman shell — compiler projects @lx:owned regions only\n",
        encoding="utf-8",
    )


def _soft_export_media(media: str, mode: str) -> bool:
    return media in {"Html", "Js"} and mode in {"Export", "ImportExport"}


def run_surface_pipeline(
    program: Program,
    *,
    source_dir: Path,
    out_dir: Optional[Path] = None,
    write_projections: bool = True,
) -> SurfacePipelineResult:
    result = SurfacePipelineResult()
    lxmap_systems: List[Dict[str, Any]] = []

    for system in program.systems:
        surfaces = {s.name: s for s in system.surfaces}
        if not surfaces:
            continue

        html_decls = [s for s in system.surfaces if s.media == "Html"]
        if len(html_decls) > 1:
            result.errors.append(
                f"system {system.name}: at most one Html surface allowed (MVP)"
            )
            result.halted = True
            continue

        js_decls = [s for s in system.surfaces if s.media == "Js"]
        if len(js_decls) > 1:
            result.errors.append(
                f"system {system.name}: at most one Js surface allowed (MVP)"
            )
            result.halted = True
            continue

        refs_by_surface: Dict[str, List[BindingRef]] = {name: [] for name in surfaces}

        # CSS: explicit style: Surface.classes.* handles from views.
        for view in system.views:
            if not view.style:
                continue
            try:
                ref = _parse_handle(view.style, view.name)
            except ValueError as exc:
                result.errors.append(str(exc))
                result.halted = True
                continue
            if ref.surface not in surfaces:
                result.errors.append(
                    f"view {view.name} style references unknown surface {ref.surface}"
                )
                result.halted = True
                continue
            refs_by_surface[ref.surface].append(ref)

        # Html: every view projects into the single Html surface (owned region = view name).
        if html_decls:
            html_name = html_decls[0].name
            for view in system.views:
                root = view.layout or view.name
                refs_by_surface[html_name].append(
                    BindingRef(
                        surface=html_name,
                        path=("ids", root),
                        view=view.name,
                        raw=f"{html_name}.ids.{root}",
                    )
                )

        # Js: every view projects into the single Js surface (owned region = view name).
        if js_decls:
            js_name = js_decls[0].name
            for view in system.views:
                refs_by_surface[js_name].append(
                    BindingRef(
                        surface=js_name,
                        path=("views", view.name),
                        view=view.name,
                        raw=f"{js_name}.views.{view.name}",
                    )
                )

        lxmap_surfaces: List[Dict[str, Any]] = []

        for name, decl in surfaces.items():
            rel = decl.path
            if not rel:
                result.errors.append(f"surface {name} missing path")
                result.halted = True
                continue
            path = Path(rel)
            if not path.is_absolute():
                path = (source_dir / path).resolve()
            try:
                adapter = get_adapter(decl.media)
            except KeyError as exc:
                result.errors.append(str(exc))
                result.halted = True
                continue

            if decl.media == "Html" and decl.mode in {"Export", "ImportExport"}:
                _ensure_html_seed(path)
            if decl.media == "Js" and decl.mode in {"Export", "ImportExport"}:
                _ensure_js_seed(path)

            try:
                catalog = adapter.parse(path)
            except (OSError, ValueError) as exc:
                result.errors.append(f"surface {name}: {exc}")
                result.halted = True
                continue

            binding = adapter.bind(catalog, refs_by_surface.get(name, []))
            run = SurfaceRun(decl=decl, catalog=catalog, binding=binding)

            # CSS: missing symbols halt. Html/Js Export: soft-miss → project fresh.
            if not binding.ok:
                if _soft_export_media(decl.media, decl.mode):
                    pass
                else:
                    result.halted = True
                    for miss in binding.missing:
                        result.errors.append(f"missing surface symbol: {miss.raw}")
                    for err in binding.errors:
                        result.errors.append(err)

            owned_payloads: Dict[str, str] = {}
            if decl.media == "Html":
                for view in system.views:
                    existing = next(
                        (r.body for r in catalog.regions if r.owner == view.name), None
                    )
                    if existing and existing.strip():
                        owned_payloads[view.name] = existing
                    else:
                        owned_payloads[view.name] = _default_owned_html_for_view(view)
            elif decl.media == "Js":
                for view in system.views:
                    existing = next(
                        (r.body for r in catalog.regions if r.owner == view.name), None
                    )
                    if existing and existing.strip():
                        owned_payloads[view.name] = existing
                    else:
                        owned_payloads[view.name] = _default_owned_js_for_view(view)
            else:
                for hit in binding.hits:
                    view = next(v for v in system.views if v.name == hit.ref.view)
                    existing = next(
                        (r.body for r in catalog.regions if r.owner == view.name), None
                    )
                    if existing and existing.strip():
                        owned_payloads[view.name] = existing
                    else:
                        owned_payloads[view.name] = _default_owned_css(
                            view, hit.symbol.name
                        )

            projected = None
            verify = None
            write_path = None
            if (
                write_projections
                and decl.mode in {"Export", "ImportExport"}
                and not result.halted
            ):
                projected = adapter.project(
                    catalog, owned_payloads, authority=decl.authority
                )
                verify = adapter.verify(
                    catalog, projected, authority=decl.authority, unsafe=False
                )
                if not verify.passed:
                    result.halted = True
                    result.errors.extend(verify.errors)
                elif out_dir is not None:
                    write_path = Path(out_dir) / "surfaces" / path.name
                run.projected_text = projected
                run.verify = verify
                run.write_path = write_path

            result.runs.append(run)
            lxmap_surfaces.append(
                {
                    "name": name,
                    "media": decl.media,
                    "path": str(path),
                    "mode": decl.mode,
                    "authority": decl.authority,
                    "checksum_craftsman": catalog.craftsman_fingerprint,
                    "bindings": [
                        {
                            "view": hit.ref.view,
                            "handle": hit.ref.raw,
                            "symbol": hit.symbol.name,
                            "owned_by": hit.symbol.owned_by,
                        }
                        for hit in binding.hits
                    ],
                    "views_projected": sorted(owned_payloads.keys())
                    if decl.media in {"Html", "Js"}
                    else [],
                }
            )

        lxmap_systems.append(
            {
                "system": system.name,
                "surfaces": lxmap_surfaces,
            }
        )

    result.lxmap = {
        "schema": "language_x.lxmap.v0.2",
        "systems": lxmap_systems,
        # Back-compat single-system projection when exactly one system is present.
        "system": program.systems[0].name if len(program.systems) == 1 else None,
        "surfaces": lxmap_systems[0]["surfaces"] if len(lxmap_systems) == 1 else [],
    }
    if out_dir is not None and write_projections and not result.halted:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        for run in result.runs:
            if run.write_path is not None and run.projected_text is not None:
                run.write_path.parent.mkdir(parents=True, exist_ok=True)
                run.write_path.write_text(run.projected_text, encoding="utf-8")
        (out / "bindings.lxmap.json").write_text(
            json.dumps(result.lxmap, indent=2) + "\n", encoding="utf-8"
        )
    return result
