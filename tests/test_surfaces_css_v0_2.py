"""Tests for CSS surface adapter v0.2 and default owned CSS styling projection."""

from pathlib import Path
from skylang.loom.surfaces.css import CSSAdapter, default_owned_css


def test_default_owned_css_formatting():
    css = default_owned_css("cardPrimary")
    assert ".cardPrimary {" in css
    assert "font-family: 'Inter'" in css
    assert "backdrop-filter: blur(12px);" in css
    assert ".cardPrimary:hover {" in css
    assert ".cardPrimary button {" in css


def test_css_adapter_projection_and_verification(tmp_path: Path):
    css_file = tmp_path / "global.css"
    css_file.write_text(
        "/* craftsman header */\n"
        "/* @lx:owned CheckoutCard */\n"
        "/* @lx:end */\n"
        "/* craftsman footer */\n",
        encoding="utf-8",
    )
    adapter = CSSAdapter()
    catalog = adapter.parse(css_file)

    payload = default_owned_css("cardPrimary")
    projected = adapter.project(catalog, {"CheckoutCard": payload})
    assert ".cardPrimary {" in projected
    assert "/* craftsman header */" in projected
    assert "/* craftsman footer */" in projected

    v_report = adapter.verify(catalog, projected)
    assert v_report.passed
