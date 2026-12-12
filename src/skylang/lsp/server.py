"""Stdlib JSON-RPC 2.0 stdio transport for `skylang lsp`."""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO, Optional

from skylang import __version__
from skylang.lsp.handlers import (
    DocumentAnalysis,
    analyze_document,
    completions_at,
    definition_at,
    document_symbols,
    hover_at,
)


def read_message(stream: BinaryIO) -> Optional[dict[str, Any]]:
    """Read one Content-Length framed JSON-RPC 2.0 message from a binary stream."""
    headers: dict[str, str] = {}
    while True:
        line_bytes = stream.readline()
        if not line_bytes:
            return None
        line = line_bytes.decode("ascii", errors="replace").strip()
        if line == "":
            break
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    length_str = headers.get("content-length")
    if not length_str:
        return None
    length = int(length_str)
    body = stream.read(length)
    if not body or len(body) < length:
        return None
    return json.loads(body.decode("utf-8"))


def write_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    """Write one Content-Length framed JSON-RPC 2.0 message to a binary stream."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
    stream.write(header + raw)
    stream.flush()


class LspServer:
    """Stateful deterministic LSP server for SkyLang (.lx)."""

    def __init__(self, out_stream: BinaryIO, *, use_z3: bool = True) -> None:
        self._out = out_stream
        self._use_z3 = use_z3
        self._docs: dict[str, DocumentAnalysis] = {}
        self._shutdown = False
        self._exit_code: Optional[int] = None

    def _send_response(self, req_id: Any, result: Any = None, error: Optional[dict[str, Any]] = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id}
        if error is not None:
            msg["error"] = error
        else:
            msg["result"] = result
        write_message(self._out, msg)

    def _send_notification(self, method: str, params: dict[str, Any]) -> None:
        write_message(self._out, {"jsonrpc": "2.0", "method": method, "params": params})

    def _analyze_and_publish(self, uri: str, text: str) -> None:
        analysis = analyze_document(uri, text, use_z3=self._use_z3)
        self._docs[uri] = analysis
        self._send_notification(
            "textDocument/publishDiagnostics",
            {"uri": uri, "diagnostics": analysis.diagnostics},
        )

    def handle_message(self, msg: dict[str, Any]) -> bool:
        """Process one JSON-RPC message. Returns False when server should exit."""
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        try:
            return self._dispatch_message(method, req_id, params)
        except Exception as exc:  # noqa: BLE001
            if req_id is not None:
                self._send_response(req_id, error={"code": -32603, "message": str(exc)})
            return True

    def _dispatch_message(self, method: Any, req_id: Any, params: dict[str, Any]) -> bool:

        if method == "initialize":
            self._send_response(
                req_id,
                {
                    "capabilities": {
                        "textDocumentSync": 1,
                        "hoverProvider": True,
                        "definitionProvider": True,
                        "documentSymbolProvider": True,
                        "completionProvider": {"triggerCharacters": [".", ":"]},
                    },
                    "serverInfo": {"name": "skylang-lsp", "version": __version__},
                },
            )
            return True

        if method == "initialized":
            return True

        if method == "shutdown":
            self._shutdown = True
            self._send_response(req_id, None)
            return True

        if method == "exit":
            self._exit_code = 0 if self._shutdown else 1
            return False

        if method == "textDocument/didOpen":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            text = str(td.get("text") or "")
            if uri:
                self._analyze_and_publish(uri, text)
            return True

        if method == "textDocument/didChange":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            changes = params.get("contentChanges") or []
            if uri and changes:
                text = str(changes[-1].get("text") or "")
                self._analyze_and_publish(uri, text)
            return True

        if method == "textDocument/didSave":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            text = params.get("text")
            if uri and text is not None:
                self._analyze_and_publish(uri, str(text))
            elif uri and uri in self._docs:
                self._analyze_and_publish(uri, self._docs[uri].text)
            return True

        if method == "textDocument/didClose":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            self._docs.pop(uri, None)
            if uri:
                self._send_notification("textDocument/publishDiagnostics", {"uri": uri, "diagnostics": []})
            return True

        if method == "textDocument/hover":
            td = params.get("textDocument") or {}
            pos = params.get("position") or {}
            uri = str(td.get("uri") or "")
            analysis = self._docs.get(uri)
            res = hover_at(analysis, int(pos.get("line", 0)), int(pos.get("character", 0))) if analysis else None
            self._send_response(req_id, res)
            return True

        if method == "textDocument/definition":
            td = params.get("textDocument") or {}
            pos = params.get("position") or {}
            uri = str(td.get("uri") or "")
            analysis = self._docs.get(uri)
            res = definition_at(analysis, int(pos.get("line", 0)), int(pos.get("character", 0))) if analysis else []
            self._send_response(req_id, res)
            return True

        if method == "textDocument/documentSymbol":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            analysis = self._docs.get(uri)
            res = document_symbols(analysis) if analysis else []
            self._send_response(req_id, res)
            return True

        if method == "textDocument/completion":
            td = params.get("textDocument") or {}
            pos = params.get("position") or {}
            uri = str(td.get("uri") or "")
            analysis = self._docs.get(uri)
            res = completions_at(analysis, int(pos.get("line", 0)), int(pos.get("character", 0))) if analysis else []
            self._send_response(req_id, res)
            return True

        if req_id is not None:
            self._send_response(
                req_id,
                error={"code": -32601, "message": f"Method not found: {method}"},
            )
        return True

    @property
    def exit_code(self) -> int:
        return self._exit_code if self._exit_code is not None else 0


def run_stdio_server(
    stdin: Optional[BinaryIO] = None,
    stdout: Optional[BinaryIO] = None,
    *,
    use_z3: bool = True,
) -> int:
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    server = LspServer(out_stream, use_z3=use_z3)
    while True:
        msg = read_message(in_stream)
        if msg is None:
            break
        if not server.handle_message(msg):
            break
    return server.exit_code
