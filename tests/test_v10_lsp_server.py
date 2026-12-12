"""Tests for v1.0-5 stdlib JSON-RPC 2.0 `skylang lsp` server & VS Code extension package."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]

VALID_SPEC = """\
import "helper.lx"

system LspDemo:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    require amount <= 1000 else "BIG_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amount
    Db.save(w)
"""

BROKEN_SPEC = """\
system LspDemo:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract UnsafeDebit(id: UUID, amount: Quantity):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    w.balance = w.balance - amount
    Db.save(w)
"""


def _frame(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


def _read_msg(stream: Any) -> dict[str, Any]:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            raise EOFError("unexpected EOF reading LSP header")
        s = line.decode("ascii", errors="replace").strip()
        if s == "":
            break
        if ":" in s:
            k, v = s.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    length = int(headers["content-length"])
    body = stream.read(length)
    assert len(body) == length
    return json.loads(body.decode("utf-8"))


def _read_until_id(stream: Any, req_id: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    notifications: list[dict[str, Any]] = []
    while True:
        msg = _read_msg(stream)
        if msg.get("id") == req_id:
            return msg, notifications
        notifications.append(msg)


def _read_notification(stream: Any, method: str) -> dict[str, Any]:
    while True:
        msg = _read_msg(stream)
        if msg.get("method") == method:
            return msg


@pytest.mark.parametrize("extra_args", [[], ["--no-z3"]])
def test_lsp_stdio_lifecycle_and_features(tmp_path: Path, extra_args: list[str]):
    helper = tmp_path / "helper.lx"
    helper.write_text("# helper module\n", encoding="utf-8")
    main_lx = tmp_path / "main.lx"
    main_lx.write_text(VALID_SPEC, encoding="utf-8")
    uri = main_lx.resolve().as_uri()

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )

    proc = subprocess.Popen(
        [sys.executable, "-m", "skylang", "lsp", *extra_args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        # 1. initialize
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"processId": None, "rootUri": tmp_path.resolve().as_uri(), "capabilities": {}},
                }
            )
        )
        proc.stdin.flush()
        init_resp, _ = _read_until_id(proc.stdout, 1)
        caps = init_resp["result"]["capabilities"]
        assert caps["hoverProvider"] is True
        assert caps["definitionProvider"] is True
        assert caps["documentSymbolProvider"] is True

        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "initialized", "params": {}}))

        # 2. didOpen valid spec -> 0 error diagnostics
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": uri, "languageId": "loom", "version": 1, "text": VALID_SPEC}},
                }
            )
        )
        proc.stdin.flush()
        diag_note = _read_notification(proc.stdout, "textDocument/publishDiagnostics")
        errors = [d for d in diag_note["params"]["diagnostics"] if d.get("severity") == 1]
        assert errors == [], diag_note

        # 3. hover on contract `Credit` (line 10, col 12) and entity `Wallet` (line 4, col 10)
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/hover",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 12}},
                }
            )
        )
        proc.stdin.flush()
        hover_resp, _ = _read_until_id(proc.stdout, 2)
        assert "Credit" in hover_resp["result"]["contents"]["value"]
        assert "Atomic" in hover_resp["result"]["contents"]["value"]

        # 4. definition on import line (line 0, col 10) -> helper.lx
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "textDocument/definition",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 0, "character": 10}},
                }
            )
        )
        proc.stdin.flush()
        def_import, _ = _read_until_id(proc.stdout, 3)
        assert def_import["result"]
        assert def_import["result"][0]["uri"] == helper.resolve().as_uri()

        # 5. definition on `Wallet` usage in `Db.get(Wallet, id)` (line 14, col 16)
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "textDocument/definition",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 14, "character": 16}},
                }
            )
        )
        proc.stdin.flush()
        def_ent, _ = _read_until_id(proc.stdout, 4)
        assert def_ent["result"]
        assert def_ent["result"][0]["range"]["start"]["line"] in {3, 4}

        # 6. documentSymbol -> LspDemo -> Wallet, Db, Credit
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "textDocument/documentSymbol",
                    "params": {"textDocument": {"uri": uri}},
                }
            )
        )
        proc.stdin.flush()
        sym_resp, _ = _read_until_id(proc.stdout, 5)
        assert sym_resp["result"][0]["name"] == "LspDemo"
        child_names = {c["name"] for c in sym_resp["result"][0]["children"]}
        assert {"Wallet", "Db", "Credit"} <= child_names

        # 7. completion -> Loom keywords + Wallet
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "textDocument/completion",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 0}},
                }
            )
        )
        proc.stdin.flush()
        comp_resp, _ = _read_until_id(proc.stdout, 6)
        labels = {item["label"] for item in comp_resp["result"]}
        assert {"contract", "invariant", "Atomic", "Wallet", "Credit"} <= labels

        # 8. didChange with broken invariant -> diagnostic published
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didChange",
                    "params": {
                        "textDocument": {"uri": uri, "version": 2},
                        "contentChanges": [{"text": BROKEN_SPEC}],
                    },
                }
            )
        )
        proc.stdin.flush()
        bad_note = _read_notification(proc.stdout, "textDocument/publishDiagnostics")
        bad_diags = bad_note["params"]["diagnostics"]
        assert len(bad_diags) >= 1
        assert any(d.get("severity") == 1 for d in bad_diags)

        # 9. shutdown + exit -> clean code 0
        proc.stdin.write(_frame({"jsonrpc": "2.0", "id": 7, "method": "shutdown", "params": None}))
        proc.stdin.flush()
        shut_resp, _ = _read_until_id(proc.stdout, 7)
        assert shut_resp["result"] is None

        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "exit", "params": None}))
        proc.stdin.flush()
        rc = proc.wait(timeout=10)
        assert rc == 0, proc.stderr.read().decode("utf-8", errors="replace")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_vscode_extension_manifest_and_grammars():
    vsc = ROOT / "editors" / "vscode"
    pkg = json.loads((vsc / "package.json").read_text(encoding="utf-8"))
    assert pkg["name"] == "skylang-vscode"
    langs = {l["id"]: l for l in pkg["contributes"]["languages"]}
    assert ".lx" in langs["loom"]["extensions"]
    assert ".z" in langs["forge"]["extensions"]

    loom_tm = json.loads((vsc / "syntaxes" / "loom.tmLanguage.json").read_text(encoding="utf-8"))
    forge_tm = json.loads((vsc / "syntaxes" / "forge.tmLanguage.json").read_text(encoding="utf-8"))
    assert loom_tm["scopeName"] == "source.loom"
    assert forge_tm["scopeName"] == "source.forge"
    assert (vsc / "src" / "extension.ts").is_file()
