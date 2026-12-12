"""Unit tests for Language X Web Application Emitter."""

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program
from skylang.loom.emitters.web_app_emitter import emit_web_application


def test_emit_full_web_app_from_brief_lx_spec():
    """Verify that WebAppEmitter generates valid HTML5/CSS3/JS from a brief Language X spec."""
    lx_src = """
    system SimpleApp {
        entity User {
            username: String
            age: Int
        }
        store UserDb: Relational<User>
        contract CreateUser(username: String, age: Int) {
            guarantee: Atomic
            onExecute {
                ensure age >= 18 else reject("UNDERAGE")
            }
        }
    }
    """
    program = parse_source(lx_src)
    resolved = resolve_program(program)

    html = emit_web_application(resolved)

    assert "<!DOCTYPE html>" in html
    assert "SimpleApp Web Application" in html
    assert "Create User" in html
    assert "Username (String)" in html
    assert "Age (Int)" in html
    assert "handleCreateUser" in html


def test_web_app_emitter_escapes_dom_xss_sinks():
    """Verify both table rendering and execution log avoid raw DOM XSS sinks."""
    lx_src = """
    system SecureApp {
        entity Note {
            title: String
        }
        store Db: Relational<Note>
    }
    """
    resolved = resolve_program(parse_source(lx_src))
    html = emit_web_application(resolved)

    assert "function escapeHtml(unsafe)" in html
    assert "escapeHtml(item['title'])" in html
    assert "el.textContent +=" in html
    assert "el.innerHTML +=" not in html
