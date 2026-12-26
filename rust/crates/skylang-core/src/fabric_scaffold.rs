//! Zero-dependency polyglot fabric scaffolder (`skylang fabric new`).
//!
//! Port of `src/skylang/fabrics/scaffold.py`, extended with Go support.
//! Template generation is pure Rust and 100% Wasm-safe; writing files to disk
//! is gated behind `#[cfg(not(target_arch = "wasm32"))]`.

use std::collections::BTreeMap;

use skylang_e3::json::JsonValue;

pub const SCAFFOLD_LANGUAGES: &[&str] = &["python", "typescript", "rust", "go"];

const PY_RESERVED: &[&str] = &[
    "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
    "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
    "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return",
    "try", "while", "with", "yield", "__debug__",
];

const TS_RESERVED: &[&str] = &[
    "arguments", "await", "break", "case", "catch", "class", "const", "continue", "debugger",
    "default", "delete", "do", "else", "enum", "eval", "export", "extends", "false", "finally",
    "for", "function", "if", "implements", "import", "in", "instanceof", "interface", "let",
    "new", "null", "package", "private", "protected", "public", "return", "static", "super",
    "switch", "this", "throw", "true", "try", "typeof", "var", "void", "while", "with", "yield",
];

const RUST_RESERVED: &[&str] = &[
    "Self", "abstract", "as", "async", "await", "become", "box", "break", "const", "continue",
    "crate", "do", "dyn", "else", "enum", "extern", "false", "final", "fn", "for", "if", "impl",
    "in", "let", "loop", "macro", "main", "match", "mod", "move", "mut", "override", "priv",
    "pub", "ref", "return", "self", "static", "struct", "super", "trait", "true", "try", "type",
    "typeof", "unsafe", "unsized", "use", "virtual", "where", "while", "yield",
];

const GO_RESERVED: &[&str] = &[
    "break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough",
    "for", "func", "go", "goto", "if", "import", "interface", "main", "map", "package", "range",
    "return", "select", "struct", "switch", "type", "var",
];

fn is_loom_ident(s: &str) -> bool {
    let mut chars = s.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if first == '_' {
        if s.len() < 2 {
            return false;
        }
    } else if !first.is_ascii_alphabetic() {
        return false;
    }
    chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FabricScaffoldPlan {
    pub files: BTreeMap<String, String>,
    pub lx_snippet: String,
    pub workflow_snippet: Option<String>,
}

impl FabricScaffoldPlan {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert(
            "files".to_string(),
            JsonValue::Array(self.files.keys().cloned().map(JsonValue::Str).collect()),
        );
        m.insert("lx_snippet".to_string(), JsonValue::Str(self.lx_snippet.clone()));
        m.insert(
            "workflow_snippet".to_string(),
            match &self.workflow_snippet {
                Some(w) => JsonValue::Str(w.clone()),
                None => JsonValue::Null,
            },
        );
        JsonValue::Object(m)
    }
}

const RUST_TEMPLATE: &str = r##"use std::io::{self, Read};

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
"##;

const GO_TEMPLATE: &str = r#"package main

import (
	"encoding/json"
	"fmt"
	"os"
)

type request struct {
	Args []int64 `json:"args"`
}

func __FUNCTION__(value int64) int64 {
__EFFECT_NOTE__	return value
}

func main() {
	if len(os.Args) < 2 || os.Args[1] != "__FUNCTION__" {
		fmt.Println(`{"ok":false,"error":"INVALID_REQUEST"}`)
		return
	}
	var req request
	if err := json.NewDecoder(os.Stdin).Decode(&req); err != nil || len(req.Args) != 1 {
		fmt.Println(`{"ok":false,"error":"INVALID_REQUEST"}`)
		return
	}
	fmt.Printf("{\"ok\":true,\"value\":%d}\n", __FUNCTION__(req.Args[0]))
}
"#;

/// Build the file map and pasteable Loom snippets without touching the filesystem.
pub fn plan_fabric_scaffold(
    name: &str,
    lang: &str,
    func: &str,
    effect: bool,
) -> Result<FabricScaffoldPlan, String> {
    if !SCAFFOLD_LANGUAGES.contains(&lang) {
        return Err(format!("lang must be one of {}", SCAFFOLD_LANGUAGES.join(", ")));
    }
    if !is_loom_ident(name) {
        return Err("name must be a Loom identifier".to_string());
    }
    if !is_loom_ident(func) {
        return Err("fn must be a Loom identifier".to_string());
    }
    let bad = match lang {
        "python" => PY_RESERVED.contains(&func),
        "typescript" => TS_RESERVED.contains(&func),
        "rust" => RUST_RESERVED.contains(&func),
        "go" => GO_RESERVED.contains(&func),
        _ => false,
    };
    if bad {
        return Err(format!("'{func}' cannot be used as a {lang} fabric function name"));
    }

    let mut files = BTreeMap::new();
    let source = match lang {
        "python" => {
            let src = format!("fabrics/{name}.py");
            let note = if effect {
                "    # Use SKYLANG_IDEMPOTENCY_KEY to deduplicate workflow effects.\n"
            } else {
                ""
            };
            files.insert(
                src.clone(),
                format!("def {func}(value: int) -> int:\n{note}    return value\n"),
            );
            src
        }
        "typescript" => {
            let src = format!("fabrics/{name}.ts");
            let ctx = if effect {
                ", _context?: { idempotencyKey: string }"
            } else {
                ""
            };
            let note = if effect {
                "  // Use _context?.idempotencyKey to deduplicate workflow effects.\n"
            } else {
                ""
            };
            files.insert(
                src.clone(),
                format!(
                    "export async function {func}(value: number{ctx}): Promise<number> {{\n{note}  return value;\n}}\n"
                ),
            );
            src
        }
        "rust" => {
            let krate = format!("fabrics/{name}");
            let src = format!("{krate}/src/main.rs");
            let note = if effect {
                "    // Deduplicate effects using \"idempotency_key\" from the request.\n"
            } else {
                ""
            };
            files.insert(
                format!("{krate}/Cargo.toml"),
                format!(
                    "[package]\nname = \"skylang_fabric_{}\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
                    name.to_lowercase()
                ),
            );
            files.insert(
                src.clone(),
                RUST_TEMPLATE
                    .replace("__EFFECT_NOTE__", note)
                    .replace("__FUNCTION__", func),
            );
            src
        }
        "go" => {
            let mod_dir = format!("fabrics/{name}");
            let src = format!("{mod_dir}/main.go");
            let note = if effect {
                "\t// Deduplicate effects using idempotency key from the environment.\n"
            } else {
                ""
            };
            files.insert(
                format!("{mod_dir}/go.mod"),
                format!("module skylang_fabric_{}\n\ngo 1.22\n", name.to_lowercase()),
            );
            files.insert(
                src.clone(),
                GO_TEMPLATE
                    .replace("__EFFECT_NOTE__", note)
                    .replace("__FUNCTION__", func),
            );
            src
        }
        _ => unreachable!(),
    };

    let modifier = if effect { "effect " } else { "" };
    let lx_snippet = format!(
        "  fabric {name} ({lang}) from \"./{source}\":\n    {modifier}fn {func}(value: Int) -> Int"
    );
    let workflow_snippet = if effect {
        Some(format!(
            "  workflow {name}Workflow(value: Int):\n    run_fabric: call {name}.{func}(value: value) -> result"
        ))
    } else {
        None
    };

    Ok(FabricScaffoldPlan {
        files,
        lx_snippet,
        workflow_snippet,
    })
}

#[cfg(not(target_arch = "wasm32"))]
pub mod native {
    use std::fs::{self, OpenOptions};
    use std::io::Write;
    use std::path::{Path, PathBuf};

    use super::{plan_fabric_scaffold, FabricScaffoldPlan};

    /// Create scaffold files inside `project_dir`, refusing path escapes and overwrites.
    pub fn scaffold_fabric(
        project_dir: &Path,
        name: &str,
        lang: &str,
        func: &str,
        effect: bool,
    ) -> Result<FabricScaffoldPlan, String> {
        let root = project_dir
            .canonicalize()
            .map_err(|_| format!("project directory does not exist: {}", project_dir.display()))?;
        if !root.is_dir() {
            return Err(format!("project directory does not exist: {}", root.display()));
        }
        let plan = plan_fabric_scaffold(name, lang, func, effect)?;

        for rel in plan.files.keys() {
            let full = root.join(rel);
            let parent = full.parent().unwrap_or(&root);
            // Walk up to existing ancestor to verify confinement.
            let mut ancestor = parent;
            while !ancestor.exists() {
                let Some(next) = ancestor.parent() else {
                    break;
                };
                ancestor = next;
            }
            let anc_canon = ancestor
                .canonicalize()
                .map_err(|e| format!("failed to canonicalize {}: {e}", ancestor.display()))?;
            if !anc_canon.starts_with(&root) {
                return Err(format!("fabric output path escapes project directory: {rel}"));
            }
            if full.exists() || full.symlink_metadata().is_ok() {
                return Err(format!("refusing to overwrite existing file {}", full.display()));
            }
        }

        let mut written: Vec<PathBuf> = Vec::new();
        for (rel, content) in &plan.files {
            let full = root.join(rel);
            if let Some(parent) = full.parent() {
                if let Err(e) = fs::create_dir_all(parent) {
                    for w in written {
                        let _ = fs::remove_file(w);
                    }
                    return Err(format!("failed to create directory {}: {e}", parent.display()));
                }
            }
            match OpenOptions::new().write(true).create_new(true).open(&full) {
                Ok(mut f) => {
                    written.push(full.clone());
                    if let Err(e) = f.write_all(content.as_bytes()) {
                        for w in written {
                            let _ = fs::remove_file(w);
                        }
                        return Err(format!("failed to write {}: {e}", full.display()));
                    }
                }
                Err(e) => {
                    for w in written {
                        let _ = fs::remove_file(w);
                    }
                    return Err(format!("failed to create {}: {e}", full.display()));
                }
            }
        }

        Ok(plan)
    }
}
