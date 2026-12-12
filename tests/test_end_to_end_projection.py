"""End-to-end application projection tests (Floor 10: LX -> Complete Web App MVP)."""

from pathlib import Path
from skylang.loom.parser import parse_file
from skylang.loom.surfaces.pipeline import run_surface_pipeline

ROOT = Path(__file__).resolve().parents[1]
MVP_LX = ROOT / "examples" / "web_surface_mvp" / "WebSurfaceMvp.lx"


def test_end_to_end_web_surface_mvp_projection():
    """Verify parsing WebSurfaceMvp.lx and projecting multi-surface HTML/CSS/JS artifacts."""
    assert MVP_LX.exists()
    program = parse_file(MVP_LX)
    result = run_surface_pipeline(program, source_dir=MVP_LX.parent)

    assert not result.halted
    assert not result.errors
    assert len(result.runs) == 3

    surfaces_by_media = {r.decl.media: r for r in result.runs}
    assert "Html" in surfaces_by_media
    assert "CSS" in surfaces_by_media
    assert "Js" in surfaces_by_media

    html_run = surfaces_by_media["Html"]
    assert html_run.projected_text is not None
    assert "CheckoutCard" in html_run.projected_text
    assert "<section id=\"checkoutRoot\"" in html_run.projected_text

    css_run = surfaces_by_media["CSS"]
    assert css_run.projected_text is not None
    assert "cardPrimary" in css_run.projected_text

    js_run = surfaces_by_media["Js"]
    assert js_run.projected_text is not None
    assert "CheckoutCard" in js_run.projected_text
