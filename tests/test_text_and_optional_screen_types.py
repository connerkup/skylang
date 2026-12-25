"""Tests for unbounded Text type, String->Text migration widening, and Optional<String|UUID|Text> in screens."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.project import diff_against_lock, write_lockfile


_TSCHECK = Path(__file__).resolve().parent.parent / "tooling" / "tscheck"


def test_text_emits_sql_text_while_string_stays_varchar255():
    src = """
system NotesApp {
    entity Note {
        id: UUID
        title: String
        body: Text
        summary: Optional<Text>
    }
    store Db: Relational<Note>

    contract CreateNote(id: UUID, title: String, body: Text, summary: Optional<Text>) {
        guarantee: Atomic
        onExecute {
            n = Note(id: id, title: title, body: body, summary: summary)
            Db.save(n)
        }
    }
}
"""
    res = compile_source(src)
    assert not res.halted, res.diagnostics
    sql = res.emissions["sql"]
    assert "title VARCHAR(255) NOT NULL" in sql
    assert "body TEXT NOT NULL" in sql
    assert "summary TEXT" in sql
    assert "summary VARCHAR(255)" not in sql


def test_migrate_widens_string_to_text_and_rejects_narrowing(tmp_path: Path):
    spec = tmp_path / "main.lx"
    spec.write_text(
        """
system Blog {
    entity Post {
        id: UUID
        body: String
    }
}
""",
        encoding="utf-8",
    )
    write_lockfile(tmp_path)

    # Widening String -> Text succeeds with ALTER COLUMN ... TYPE TEXT
    spec.write_text(
        """
system Blog {
    entity Post {
        id: UUID
        body: Text
    }
}
""",
        encoding="utf-8",
    )
    report = diff_against_lock(tmp_path)
    assert report.migration_safe, report.migration_diagnostics
    assert "ALTER TABLE posts ALTER COLUMN body TYPE TEXT;" in report.migration_sql
    write_lockfile(tmp_path)

    # Narrowing Text -> String fails closed with LXM001
    spec.write_text(
        """
system Blog {
    entity Post {
        id: UUID
        body: String
    }
}
""",
        encoding="utf-8",
    )
    narrow = diff_against_lock(tmp_path)
    assert not narrow.migration_safe
    assert any(d.get("code") == "LXM001" for d in narrow.migration_diagnostics), narrow.migration_diagnostics


def test_screen_optional_string_uuid_text_verifies_and_runs_in_node(tmp_path: Path):
    src = """
system Editor {
    entity Article {
        id: UUID
        body: Text
        note: Optional<String>
    }
    store Db: Relational<Article>

    contract SaveArticle(id: UUID, body: Text, note: Optional<String>) {
        guarantee: Atomic
        onExecute {
            a = Article(id: id, body: body, note: note)
            Db.save(a)
        }
    }

    stitch EditorEvents {
        Select(id: UUID)
        Clear()
        SetBody(text: Text)
        SetNote(note: String)
        ClearNote()
        Save()
    }

    screen EditorScreen via EditorEvents {
        state selected_id: Optional<UUID> = none
        state filter_note: Optional<String> = none mirrors Article.note
        state body: Text = "" mirrors Article.body
        state busy: Bool = false
        state has_selection: Bool = false

        invariant selection_sync: has_selection == selected_id.isSome

        on Select(id) {
            selected_id = some(id)
            has_selection = true
        }
        on Clear() {
            selected_id = none
            has_selection = false
        }
        on SetBody(text) {
            body = text
        }
        on SetNote(note) {
            filter_note = some(note)
        }
        on ClearNote() {
            filter_note = none
        }
        on Save() {
            ensure !busy else reject("BUSY")
            ensure selected_id.isSome else reject("NO_SELECTION")
            busy = true
            send SaveArticle(id: selected_id.unwrap, body: body, note: filter_note)
        }
        on accept SaveArticle() {
            busy = false
        }
        on reject SaveArticle(code) {
            busy = false
        }
    }
}
"""
    res = compile_source(src)
    assert not res.halted, res.diagnostics
    assert res.ui_ir["verification"]["status"] == "passed", res.ui_ir["verification"]

    spec = tmp_path / "editor.lx"
    spec.write_text(src, encoding="utf-8")
    generated = _TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="text-opt-screen-", dir=generated) as work:
        out_dir = Path(work)
        built = build_project(spec, out_dir)
        assert not built.halted, built.diagnostics
        tsc_bin = _TSCHECK / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
        cmd = [str(tsc_bin), "--noEmit", "-p", str(out_dir / "tsconfig.json")] if tsc_bin.exists() else [
            shutil.which("npx") or "npx.cmd", "tsc", "--noEmit", "-p", str(out_dir / "tsconfig.json")
        ]
        proc = subprocess.run(cmd, cwd=str(_TSCHECK), capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        screen_ts = (out_dir / "screens" / "EditorScreen.ts").read_text(encoding="utf-8")
        assert '"selected_id": string | null;' in screen_ts
        assert '"filter_note": string | null;' in screen_ts
        assert '"body": string;' in screen_ts
