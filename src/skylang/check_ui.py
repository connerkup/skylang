"""Check rendering source for calls that bypass the generated screen modules."""

from __future__ import annotations

import json
import os
from pathlib import Path

from tree_sitter import Language, Node, Parser
from tree_sitter_typescript import language_tsx, language_typescript

from skylang.repair import UI_MEMBRANE_HINTS

_SOURCE_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
_SKIP_DIRS = {"node_modules", "dist", "build", ".git"}
_MESSAGES = {
    "LXU301": "Rendering code imports the generated client directly.",
    "LXU302": "Rendering code makes a direct network call.",
    "LXU303": "Rendering code mutates browser history for a routed screen.",
}


def _generated_screens(path: Path) -> bool:
    return path.name == "screens" and (path.parent / "ui_ir.json").is_file()


def _raise_walk_error(error: OSError) -> None:
    raise error


def _source_files(target: Path, build_dir: Path | None) -> list[Path]:
    if build_dir is not None and target.is_relative_to(build_dir):
        return []
    if any(_generated_screens(path) for path in target.parents):
        return []
    if target.is_file():
        return [target]
    if _generated_screens(target):
        return []

    files = []
    for directory, dirs, names in os.walk(target, onerror=_raise_walk_error):
        parent = Path(directory)
        dirs[:] = [
            name for name in dirs
            if name not in _SKIP_DIRS and parent / name != build_dir and not _generated_screens(parent / name)
        ]
        files.extend(parent / name for name in names if Path(name).suffix.lower() in _SOURCE_SUFFIXES)
    return files


def _has_routed_screen(build_dir: Path | None) -> bool:
    if build_dir is None:
        return False
    path = build_dir / "ui_ir.json"
    try:
        source = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return False
    try:
        ir = json.loads(source)
        screens = ir.get("screens", []) if isinstance(ir, dict) else None
        if not isinstance(screens, list) or any(not isinstance(screen, dict) for screen in screens):
            raise ValueError("expected a list of screens")
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return any(screen.get("route") is not None for screen in screens)


def _static_string(node: Node | None) -> str | None:
    if node is not None and node.type in {"string", "template_string"}:
        if not any(child.type == "template_substitution" for child in node.named_children):
            return node.text[1:-1].decode()
    return None


def _client_specifier(node: Node | None) -> bool:
    specifier = _static_string(node)
    if specifier == "react-dom/client":
        return False
    return specifier is not None and specifier.rsplit("/", 1)[-1] in {"client", "client.ts", "client.js"}


def _access_path(node: Node | None) -> tuple[str, ...]:
    parts = []
    while node is not None:
        if node.type in {"identifier", "import"}:
            return (node.text.decode(), *reversed(parts))
        if node.type == "parenthesized_expression":
            node = next((child for child in node.named_children if child.type != "comment"), None)
            continue
        if node.type == "member_expression":
            prop = node.child_by_field_name("property")
            name = prop.text.decode() if prop is not None and prop.type == "property_identifier" else None
        elif node.type == "subscript_expression":
            name = _static_string(node.child_by_field_name("index"))
        else:
            break
        if name is None:
            break
        parts.append(name)
        node = node.child_by_field_name("object")
    return ()


def _browser_path(path: tuple[str, ...]) -> tuple[str, ...]:
    return path[1:] if path and path[0] in {"window", "globalThis"} else path


def _violation_code(node: Node, routed: bool) -> str | None:
    if node.type in {"import_statement", "import_require_clause", "export_statement"}:
        if _client_specifier(node.child_by_field_name("source")):
            return "LXU301"
    elif node.type == "call_expression":
        path = _access_path(node.child_by_field_name("function"))
        if path in {("require",), ("import",)}:
            args = node.child_by_field_name("arguments")
            if args is not None:
                specifier = next((child for child in args.named_children if child.type != "comment"), None)
                if _client_specifier(specifier):
                    return "LXU301"
        path = _browser_path(path)
        if path in {("fetch",), ("navigator", "sendBeacon")} or path[:1] == ("axios",):
            return "LXU302"
        if routed and path in {("history", "pushState"), ("history", "replaceState")}:
            return "LXU303"
    elif node.type == "new_expression":
        path = _access_path(node.child_by_field_name("constructor"))
        if _browser_path(path) == ("XMLHttpRequest",):
            return "LXU302"
    elif routed and node.type in {"assignment_expression", "augmented_assignment_expression"}:
        path = _access_path(node.child_by_field_name("left"))
        if _browser_path(path) == ("location", "hash"):
            return "LXU303"
    return None


def check_ui(
    ui_path: Path, *, build_dir: Path | None = None, allow_files: list[Path] | None = None,
) -> dict:
    target = ui_path.resolve()
    if not target.is_dir() and not target.is_file():
        raise ValueError(f"UI path is not a file or directory: {ui_path}")
    root = target if target.is_dir() else target.parent
    build_dir = build_dir.resolve() if build_dir is not None else None
    allowed = {(root / path).resolve() for path in allow_files or ()}
    routed = _has_routed_screen(build_dir)
    checked_files = []
    violations = []
    ts_parser = Parser(Language(language_typescript()))
    tsx_parser = Parser(Language(language_tsx()))
    for file in sorted(_source_files(target, build_dir), key=lambda path: path.as_posix()):
        if allowed and file.resolve() in allowed:
            continue
        relative = file.relative_to(root).as_posix()
        checked_files.append(relative)
        parser = ts_parser if file.suffix.lower() == ".ts" else tsx_parser
        tree = parser.parse(file.read_text(encoding="utf-8-sig").encode())
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            code = _violation_code(node, routed)
            if code is not None:
                violations.append({
                    "code": code,
                    "file": relative,
                    "line": node.start_point.row + 1,
                    "message": _MESSAGES[code],
                    "hint": UI_MEMBRANE_HINTS[code],
                })
            pending.extend(reversed(node.named_children))
    return {"ok": not violations, "checked_files": checked_files, "violations": violations}
