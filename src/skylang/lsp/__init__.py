"""Stdlib-only JSON-RPC 2.0 Language Server Protocol implementation for SkyLang (.lx)."""

from __future__ import annotations

from skylang.lsp.handlers import (
    DocumentAnalysis,
    analyze_document,
    completions_at,
    definition_at,
    document_symbols,
    hover_at,
)
from skylang.lsp.server import LspServer, read_message, run_stdio_server, write_message

__all__ = [
    "DocumentAnalysis",
    "LspServer",
    "analyze_document",
    "completions_at",
    "definition_at",
    "document_symbols",
    "hover_at",
    "read_message",
    "run_stdio_server",
    "write_message",
]
