import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program
from skylang.loom.emitters.web_app_emitter import emit_web_application

VERTICAL_DOMAINS = pytest.importorskip("demos.vertical_domain_gallery").VERTICAL_DOMAINS


def test_vertical_domain_gallery_emission():
    """Verify that all 4 vertical industry domain specs parse, resolve, and emit web apps cleanly."""
    for domain_title, lx_spec in VERTICAL_DOMAINS.items():
        ast = parse_source(lx_spec)
        resolved = resolve_program(ast)
        assert len(resolved.systems) == 1

        html = emit_web_application(resolved)
        assert "<!DOCTYPE html>" in html
        assert "Web Application" in html
