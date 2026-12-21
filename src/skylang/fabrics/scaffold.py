"""Source and Loom snippets for `skylang fabric new` and MCP."""

from __future__ import annotations

import keyword
import re
from pathlib import Path
from typing import TypedDict


SCAFFOLD_LANGUAGES = ("python", "typescript", "rust")
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_]*|_[A-Za-z0-9_]+")
_TS_RESERVED = frozenset("""
arguments await break case catch class const continue debugger default delete do else enum
eval export extends false finally for function if implements import in instanceof interface
let new null package private protected public return static super switch this throw true
try typeof var void while with yield
""".split())
_RUST_RESERVED = frozenset("""
Self abstract as async await become box break const continue crate do dyn else enum extern
false final fn for if impl in let loop macro main match mod move mut override priv pub ref
return self static struct super trait true try type typeof unsafe unsized use virtual where
while yield
""".split())

_RUST_SOURCE = '''use std::io::{self, Read};

mod fabric {
    pub fn __FUNCTION__(value: i64) -> i64 {
        value
    }
}

fn main() -> io::Result<()> {
    let mut request = String::new();
    io::stdin().read_to_string(&mut request)?;
__EFFECT_NOTE__
    // The SkyLang adapter passes the function on argv and writes compact JSON
    // with the single integer argument in the final "args" field.
    let value = request.trim().rsplit_once(r#","args":["#)
        .and_then(|(_, args)| args.strip_suffix("]}"))
        .and_then(|arg| arg.parse::<i64>().ok());

    match (std::env::args().nth(1).as_deref(), value) {
        (Some("__FUNCTION__"), Some(value)) => {
            println!(r#"{{"ok":true,"value":{}}}"#, fabric::__FUNCTION__(value));
        }
        _ => println!(r#"{{"ok":false,"error":"INVALID_REQUEST"}}"#),
    }
    Ok(())
}
'''


class FabricScaffold(TypedDict):
    files: list[str]
    lx_snippet: str
    workflow_snippet: str | None


def scaffold_fabric(
    project_dir: Path, *, name: str, lang: str, fn: str = "run", effect: bool = False,
) -> FabricScaffold:
    """Create source files and return project-relative paths and pasteable snippets."""
    if lang not in SCAFFOLD_LANGUAGES:
        raise ValueError(f"lang must be one of {', '.join(SCAFFOLD_LANGUAGES)}")
    if not isinstance(effect, bool):
        raise ValueError("effect must be a boolean")
    if not isinstance(name, str) or not _IDENT.fullmatch(name):
        raise ValueError("name must be a Loom identifier")
    if not isinstance(fn, str) or not _IDENT.fullmatch(fn):
        raise ValueError("fn must be a Loom identifier")
    if (
        (lang == "python" and (keyword.iskeyword(fn) or fn == "__debug__"))
        or (lang == "typescript" and fn in _TS_RESERVED)
        or (lang == "rust" and fn in _RUST_RESERVED)
    ):
        raise ValueError(f"{fn!r} cannot be used as a {lang} fabric function name")

    root = project_dir.resolve()
    if not root.is_dir():
        raise ValueError(f"project directory does not exist: {root}")

    if lang == "python":
        source = f"fabrics/{name}.py"
        note = "    # Use SKYLANG_IDEMPOTENCY_KEY to deduplicate workflow effects.\n" if effect else ""
        files = {source: f"def {fn}(value: int) -> int:\n{note}    return value\n"}
    elif lang == "typescript":
        source = f"fabrics/{name}.ts"
        context = ", _context?: { idempotencyKey: string }" if effect else ""
        note = "  // Use _context?.idempotencyKey to deduplicate workflow effects.\n" if effect else ""
        files = {
            source: f"export async function {fn}(value: number{context}): Promise<number> {{\n"
                    f"{note}  return value;\n}}\n",
        }
    else:
        crate = f"fabrics/{name}"
        source = f"{crate}/src/main.rs"
        note = '    // Deduplicate effects using "idempotency_key" from the request.\n' if effect else ""
        files = {
            f"{crate}/Cargo.toml": (
                f'[package]\nname = "skylang_fabric_{name.lower()}"\n'
                'version = "0.1.0"\nedition = "2021"\n'
            ),
            source: _RUST_SOURCE.replace("__EFFECT_NOTE__", note).replace("__FUNCTION__", fn),
        }

    for rel in files:
        path = root / rel
        if not path.parent.resolve().is_relative_to(root):
            raise ValueError(f"fabric output path escapes project directory: {rel}")
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing file {path}")

    written = []
    try:
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as output:
                written.append(path)
                output.write(content)
    except OSError:
        for path in written:
            path.unlink()
        raise

    modifier = "effect " if effect else ""
    return {
        "files": list(files),
        "lx_snippet": f'  fabric {name} ({lang}) from "./{source}":\n'
                      f"    {modifier}fn {fn}(value: Int) -> Int",
        "workflow_snippet": (
            f"  workflow {name}Workflow(value: Int):\n"
            f"    run_fabric: call {name}.{fn}(value: value) -> result"
            if effect else None
        ),
    }
