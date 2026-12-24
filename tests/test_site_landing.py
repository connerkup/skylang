"""Checks for the static `https://skylang.dev` landing site (`site/`)."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"


class _TagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        for k, v in attrs:
            if k == "href" and v:
                self.links.append(v)


def test_site_assets_exist():
    for rel in ("index.html", "styles.css", "demo.js", "favicon.svg", "og-card.png", "README.md"):
        assert (SITE / rel).is_file(), f"missing site/{rel}"


def test_site_landing_aligns_with_public_repo_and_academy():
    html = (SITE / "index.html").read_text(encoding="utf-8")
    parser = _TagCollector()
    parser.feed(html)

    assert "https://skylang.dev/" in parser.links
    assert "https://github.com/connerkup/skylang" in parser.links
    assert "https://learn.skylang.dev" in parser.links
    for required_term in ("Loom", "Forge", "Clay", "E3", "DoF", "World Collapse", "WorldDiff"):
        assert required_term in html, f"missing core concept {required_term!r} in site/index.html"

    lowered = html.lower()
    for banned in ("invite-only", "closed alpha", "join waitlist", "request access", "private beta", "coming soon"):
        assert banned not in lowered, f"stale closed-alpha phrase {banned!r} found in site/index.html"
    assert "\u2014" not in html, "marketing landing HTML must not contain em dashes"
    assert "header" in parser.tags and "main" in parser.tags and "footer" in parser.tags
