"""Exercise the UI membrane through the CLI."""

import json

import pytest

from skylang.cli import main
from skylang.loom.ir.ui_ir import SCHEMA


def _write(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


@pytest.fixture
def routed_build(tmp_path):
    build = tmp_path / "generated"
    _write(build / "ui_ir.json", json.dumps({
        "schema": SCHEMA,
        "screens": [
            {"name": "Unrouted", "route": None},
            {"name": "Console", "route": {"field": "page", "arms": {"Home": "/"}}},
        ],
    }))
    return build


def test_react_screen_and_history_binding_pass(tmp_path, routed_build, capsys):
    app = _write(tmp_path / "App.tsx", """
import { useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { bindHistory, createScreen } from './generated/screens/Console';
import { useScreen } from './generated/screens/react';

export function App({ screen }: { screen: ReturnType<typeof createScreen> }) {
    const { dispatch } = useScreen(screen);
    useEffect(() => bindHistory(screen, window), [screen]);
    return <button onClick={() => dispatch({ type: 'GoHome' })}>Home</button>;
}
""")
    assert main(["check-ui", str(app), "--build-dir", str(routed_build), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "ok": True, "checked_files": ["App.tsx"], "violations": [],
    }


@pytest.mark.parametrize("source", [
    "import { createClient } from '../generated/client';",
    'import "../generated/client.ts";',
    'import { createClient } from "../generated/client.js";',
    'const client = require(/* SDK */ "../generated/client");',
    'import client = require("../generated/client");',
    'const client = import("../generated/client");',
    'export * from "../generated/client.js";',
])
def test_direct_client_imports_report_json(tmp_path, capsys, source):
    app = _write(tmp_path / "App.ts", "// rendering code\n\n" + source)
    assert main(["check-ui", str(app), "--json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["checked_files"] == ["App.ts"]
    [violation] = report["violations"]
    assert set(violation) == {"code", "file", "line", "message", "hint"}
    assert violation["code"] == "LXU301"
    assert violation["file"] == "App.ts"
    assert violation["line"] == 3
    assert "client" in violation["message"]
    assert "dispatch" in violation["hint"]


@pytest.mark.parametrize("source", [
    "fetch('/api');",
    "globalThis.fetch('/api');",
    "window.fetch /* request */ ('/api');",
    "window['fetch']?.('/api');",
    "new XMLHttpRequest;",
    "axios('/api');",
    "axios.post('/api');",
    "navigator.sendBeacon('/api');",
])
def test_direct_network_calls_fail(tmp_path, capsys, source):
    app = _write(tmp_path / "App.js", source)
    assert main(["check-ui", str(app)]) == 2
    error = capsys.readouterr().err
    assert "App.js:1: LXU302" in error
    assert "`send` handler" in error


def test_history_checks_require_a_routed_build_and_respect_allow_file(tmp_path, routed_build, capsys):
    _write(tmp_path / "src" / "App.mjs", """history.pushState({}, '', '/');
history.replaceState({}, '', '/');
window.history.pushState({}, '', '/');
window.history.replaceState({}, '', '/');
location.hash = '/';
window.location.hash = '/';
""")
    unrouted = tmp_path / "non-routed"
    _write(unrouted / "ui_ir.json", json.dumps({"screens": [{"name": "Unrouted", "route": None}]}))
    args = ["check-ui", str(tmp_path), "--json"]
    assert main([*args, "--build-dir", str(routed_build)]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["checked_files"] == ["src/App.mjs"]
    assert [(v["code"], v["line"]) for v in report["violations"]] == [
        ("LXU303", line) for line in range(1, 7)
    ]
    assert "bindHistory(screen, window)" in report["violations"][0]["hint"]

    for options in ([], ["--build-dir", str(unrouted)], ["--build-dir", str(tmp_path / "missing")]):
        assert main([*args, *options]) == 0
        assert json.loads(capsys.readouterr().out)["violations"] == []

    assert main([*args, "--build-dir", str(routed_build), "--allow-file", "src/App.mjs"]) == 0
    assert json.loads(capsys.readouterr().out)["checked_files"] == []


def test_comments_strings_and_non_calls_are_ignored(tmp_path, routed_build, capsys):
    app = _write(tmp_path / "App.jsx", r"""
// require('../client.ts'); fetch('/'); history.pushState({}, '', '/');
/* import x from '../client';
   window.fetch('/'); window.history.pushState({}, '', '/'); */
const sample = "fetch('/'); import x from '../client.ts';";
const escaped = 'it\'s an example of fetch( and "../client.ts"';
const template = `history.pushState({}, '', '/'); ${"fetch('/')"}`;
const pattern = /fetch\(|history.pushState/;
const fetch = () => <span title="location.hash = '/';">fetch()</span>;
const text = { fetch() {}, axios: 'documentation' };
text.fetch();
console.log(location.hash === '/');
""")
    assert main(["check-ui", str(app), "--build-dir", str(routed_build), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["violations"] == []


def test_template_and_jsx_expressions_are_scanned(tmp_path, capsys):
    app = _write(tmp_path / "App.tsx", "const text = `example ${fetch('/')}`;\n"
                     "const element = <div>{window.fetch('/')}</div>;\n")
    assert main(["check-ui", str(app), "--json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert [(v["code"], v["line"]) for v in report["violations"]] == [("LXU302", 1), ("LXU302", 2)]


def test_directory_scan_skips_only_matching_files_and_directories(tmp_path, routed_build, capsys):
    for name in ("node_modules", "dist", "build", ".git"):
        _write(tmp_path / name / "skip.ts", "fetch('/');")
    _write(routed_build / "nested" / "skip.ts", "fetch('/');")
    _write(tmp_path / "other" / "ui_ir.json", '{"screens": []}')
    _write(tmp_path / "other" / "screens" / "Generated.ts", 'import "../client"; fetch("/");')
    _write(tmp_path / "screens" / "App.cjs", "fetch('/');")
    _write(tmp_path / "src" / "adapter.ts", "fetch('/');")
    _write(tmp_path / "src" / "second-adapter.ts", "fetch('/');")
    _write(tmp_path / "src" / "notes.txt", "fetch('/');")
    _write(tmp_path / "App.tsx", "export const App = () => <div />;")

    assert main([
        "check-ui", str(tmp_path), "--build-dir", str(routed_build), "--json",
        "--allow-file", "src/adapter.ts", "--allow-file", "src/second-adapter.ts",
    ]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["checked_files"] == ["App.tsx", "screens/App.cjs"]
    [violation] = report["violations"]
    assert (violation["code"], violation["file"]) == ("LXU302", "screens/App.cjs")
