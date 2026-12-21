"""Rust Fabric Adapter (`lang = "rust"`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from skylang.fabrics.base import (
    FabricAdapter,
    FabricFunctionMeta,
    FabricResolvedMeta,
    FabricValidationError,
    base_loom_type,
    emit_ts_contract_wrapper,
)

_RUST_FN_RE = re.compile(
    r"(?:^|\n)\s*(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*(?:->\s*([^{]+?))?\s*\{"
)


def _rust_type_compat(loom_type: str, rust_type: str, refinements: Dict[str, Any]) -> bool:
    base = base_loom_type(loom_type, refinements)
    rt = rust_type.strip().lstrip("&").replace("mut ", "").strip()
    if base in {"Int", "Quantity", "Currency", "Timestamp"}:
        return rt in {"i64", "i32", "isize", "u64", "u32", "usize"}
    if base == "Bool":
        return rt == "bool"
    if base in {"String", "UUID", "Email", "Enum"}:
        return rt in {"String", "str", "&str"}
    return True


def _rust_arg_extract(rust_type: str, idx: int) -> str:
    rt = rust_type.strip()
    if rt == "bool":
        return f"_j_bool(&_args[{idx}])"
    if rt == "String":
        return f"_j_str(&_args[{idx}])"
    if rt in {"&str", "str"}:
        return f"&_j_str(&_args[{idx}])"
    return f"_j_i64(&_args[{idx}]) as {rt}"


def _rust_ret_json(rust_type: str, call_expr: str) -> str:
    rt = rust_type.strip()
    if rt == "bool":
        return f'(if {call_expr} {{ "true".to_string() }} else {{ "false".to_string() }})'
    if rt in {"String", "&str"}:
        return f"_j_quote(&{call_expr})"
    return f"format!(\"{{}}\", {call_expr})"


def _generate_rust_wrapper(src_path: Path, decl: Any, parsed_fns: Dict[str, Tuple[str, List[str]]]) -> str:
    arms: List[str] = []
    for sig in decl.functions:
        ret_t, ptypes = parsed_fns[sig.name]
        arg_exprs = ", ".join(_rust_arg_extract(pt, i) for i, pt in enumerate(ptypes))
        res_expr = _rust_ret_json(ret_t, f"user_fabric::{sig.name}({arg_exprs})")
        arms.append(
            f'            ({json.dumps(sig.name)}, {len(ptypes)}) => {{\n'
            f'                let v = {res_expr};\n'
            f'                println!("{{{{\\"ok\\":true,\\"value\\":{{}}}}}}", v);\n'
            f'            }}'
        )
    arms_block = "\n".join(arms)
    return f'''#![allow(unused)]
use std::io::{{self, BufRead, Write}};

#[path = "{src_path.as_posix()}"]
mod user_fabric;

std::thread_local! {{
    static IDEMPOTENCY_KEY: std::cell::RefCell<Option<String>> = const {{ std::cell::RefCell::new(None) }};
}}

pub fn skylang_idempotency_key() -> Option<String> {{
    IDEMPOTENCY_KEY.with(|key| key.borrow().clone())
}}

fn _j_unescape(s: &str) -> String {{
    let mut out = String::new();
    let mut chars = s.chars();
    while let Some(c) = chars.next() {{
        if c == '\\\\' {{
            if let Some(n) = chars.next() {{
                match n {{
                    'n' => out.push('\\n'),
                    'r' => out.push('\\r'),
                    't' => out.push('\\t'),
                    _ => out.push(n),
                }}
            }}
        }} else {{
            out.push(c);
        }}
    }}
    out
}}

fn _j_quote(s: &str) -> String {{
    let mut out = String::from("\\"");
    for c in s.chars() {{
        match c {{
            '"' => out.push_str("\\\\\\""),
            '\\\\' => out.push_str("\\\\\\\\"),
            '\\n' => out.push_str("\\\\n"),
            _ => out.push(c),
        }}
    }}
    out.push('"');
    out
}}

fn _j_split_top(arr: &str) -> Vec<String> {{
    let mut out = Vec::new();
    let Some(start_b) = arr.find('[') else {{ return out; }};
    let bytes = arr.as_bytes();
    let mut i = start_b + 1;
    let mut start = i;
    let mut depth = 0i32;
    let mut in_s = false;
    while i < bytes.len() {{
        let c = bytes[i] as char;
        if in_s {{
            if c == '\\\\' {{ i += 2; continue; }}
            if c == '"' {{ in_s = false; }}
            i += 1;
            continue;
        }}
        if c == '"' {{ in_s = true; }}
        else if c == '[' || c == '{{' {{ depth += 1; }}
        else if c == ']' || c == '}}' {{
            if depth == 0 {{
                let tok = arr[start..i].trim();
                if !tok.is_empty() {{ out.push(tok.to_string()); }}
                break;
            }}
            depth -= 1;
        }} else if c == ',' && depth == 0 {{
            out.push(arr[start..i].trim().to_string());
            start = i + 1;
        }}
        i += 1;
    }}
    out
}}

fn _j_i64(tok: &str) -> i64 {{ tok.trim().parse::<i64>().unwrap_or(0) }}
fn _j_bool(tok: &str) -> bool {{ matches!(tok.trim(), "true" | "1") }}
fn _j_str(tok: &str) -> String {{
    let t = tok.trim();
    if t.len() >= 2 && t.starts_with('"') && t.ends_with('"') {{
        _j_unescape(&t[1..t.len()-1])
    }} else {{
        t.to_string()
    }}
}}

fn _j_extract_fn(line: &str) -> String {{
    let Some(k) = line.find("\\"fn\\"") else {{ return String::new(); }};
    let rest = &line[k + 4..];
    let Some(c) = rest.find(':') else {{ return String::new(); }};
    let r2 = &rest[c + 1..];
    let Some(q1) = r2.find('"') else {{ return String::new(); }};
    let r3 = &r2[q1 + 1..];
    let Some(q2) = r3.find('"') else {{ return String::new(); }};
    r3[..q2].to_string()
}}

fn _j_extract_args(line: &str) -> String {{
    let Some(k) = line.find("\\"args\\"") else {{ return "[]".to_string(); }};
    let rest = &line[k..];
    let Some(b) = rest.find('[') else {{ return "[]".to_string(); }};
    rest[b..].to_string()
}}

fn main() {{
    println!("{{{{\\"ready\\":true}}}}");
    let _ = io::stdout().flush();
    let stdin = io::stdin();
    for line_res in stdin.lock().lines() {{
        let Ok(line) = line_res else {{ break; }};
        if line.trim().is_empty() {{ continue; }}
        let fn_name = _j_extract_fn(&line);
        let _args = _j_split_top(&_j_extract_args(&line));
        let key = line.strip_prefix(r#"{{"idempotency_key":""#)
            .and_then(|rest| rest.split_once('"'))
            .map(|(key, _)| key.to_owned());
        IDEMPOTENCY_KEY.with(|slot| slot.replace(key));
        match (fn_name.as_str(), _args.len()) {{
{arms_block}
            _ => {{
                println!("{{{{\\"ok\\":false,\\"error\\":\\"UNKNOWN_FN\\"}}}}");
            }}
        }}
        IDEMPOTENCY_KEY.with(|slot| slot.replace(None));
        let _ = io::stdout().flush();
    }}
}}
'''


class RustFabricAdapter(FabricAdapter):
    lang = "rust"

    def validate(
        self,
        decl: Any,
        base_dir: Path,
        resolved_system: Any,
    ) -> FabricResolvedMeta:
        fp = Path(decl.path)
        if not fp.is_absolute():
            fp = (base_dir / fp).resolve()
        if not fp.is_file():
            raise FabricValidationError(
                f"rust fabric {decl.name} missing source at {decl.path}"
            )
        src = fp.read_text(encoding="utf-8")
        sha = hashlib.sha256(src.encode("utf-8")).hexdigest()
        has_main = bool(re.search(r"\bfn\s+main\s*\(", src))
        refinements = getattr(resolved_system, "refinements", {})

        parsed_fns: Dict[str, Tuple[str, List[str]]] = {}
        for m in _RUST_FN_RE.finditer(src):
            fname = m.group(1).strip()
            raw_params = m.group(2).strip()
            ret_t = (m.group(3) or "()").strip()
            if fname == "main":
                continue
            ptypes: List[str] = []
            if raw_params:
                for p in raw_params.split(","):
                    if ":" in p:
                        ptypes.append(p.split(":", 1)[1].strip())
            parsed_fns[fname] = (ret_t, ptypes)

        for sig in decl.functions:
            if sig.name not in parsed_fns:
                raise FabricValidationError(
                    f"rust fabric {decl.name} missing function {sig.name!r} in {fp.name}"
                )
            ret_t, ptypes = parsed_fns[sig.name]
            if len(sig.params) != len(ptypes):
                raise FabricValidationError(
                    f"rust fabric {decl.name}.{sig.name} arity mismatch: Loom expects {len(sig.params)}, Rust has {len(ptypes)}"
                )
            for p, rt in zip(sig.params, ptypes):
                if not _rust_type_compat(p.type_name, rt, refinements):
                    raise FabricValidationError(
                        f"rust fabric {decl.name}.{sig.name} param {p.name!r} type {p.type_name} incompatible with Rust type {rt!r}"
                    )
            if not _rust_type_compat(sig.return_type, ret_t, refinements):
                raise FabricValidationError(
                    f"rust fabric {decl.name}.{sig.name} return type {sig.return_type} incompatible with Rust type {ret_t!r}"
                )

        bin_path: Optional[str] = None
        rustc = shutil.which("rustc")
        if rustc is not None:
            cache_dir = Path(tempfile.gettempdir()) / "skylang_rust_fabrics"
            cache_dir.mkdir(parents=True, exist_ok=True)
            sig_hash = hashlib.sha256(
                (sha + ":workflow-envelope:" + ",".join(f"{s.name}/{len(s.params)}" for s in decl.functions)).encode("utf-8")
            ).hexdigest()[:16]
            exe_name = f"{decl.name}_{sig_hash}.exe" if os.name == "nt" else f"{decl.name}_{sig_hash}"
            out_bin = cache_dir / exe_name
            if not out_bin.is_file():
                if has_main:
                    compile_src = fp
                else:
                    wrapper_path = cache_dir / f"{decl.name}_{sig_hash}_main.rs"
                    wrapper_path.write_text(_generate_rust_wrapper(fp, decl, parsed_fns), encoding="utf-8")
                    compile_src = wrapper_path
                proc = subprocess.run(
                    [rustc, "-O", str(compile_src), "-o", str(out_bin)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if proc.returncode != 0:
                    raise FabricValidationError(
                        f"rust fabric {decl.name} failed compilation: {proc.stderr.strip()}"
                    )
            bin_path = str(out_bin)

        fn_metas = {
            sig.name: FabricFunctionMeta(
                name=sig.name,
                param_names=[p.name for p in sig.params],
                return_annotation=parsed_fns[sig.name][0],
            )
            for sig in decl.functions
        }
        return FabricResolvedMeta(
            lang="rust",
            source_path=str(fp),
            source_sha256=sha,
            functions=fn_metas,
            binary_path=bin_path,
            extra={"persistent": not has_main},
        )

    def emit_ts_bridge(
        self,
        decl: Any,
        meta: FabricResolvedMeta,
        records: Dict[str, Any],
        refinements: Dict[str, Any],
    ) -> str:
        env_override = f"SKYLANG_FABRIC_{decl.name.upper()}_BIN"
        target = meta.binary_path or meta.source_path
        persistent = bool(meta.extra.get("persistent", False))
        lines: List[str] = [
            f"const _fabric_{decl.name}_bin = process.env.{env_override} || {json.dumps(target)};"
        ]
        for sig in decl.functions:
            sig._fabric_name = decl.name
            args_list = ", ".join(p.name for p in sig.params)
            if persistent:
                invoke_expr = (
                    f"_invokePooledFabric({json.dumps(f'rust:{decl.name}:' + target)}, _fabric_{decl.name}_bin, [], {{ idempotency_key: $fabricCall?.idempotencyKey, fn: {json.dumps(sig.name)}, args: [{args_list}] }}, $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, true, undefined, undefined, _fabricOptions_{decl.name})"
                )
            else:
                invoke_expr = (
                    f"_invokeOneShotFabric(_fabric_{decl.name}_bin, {json.dumps(sig.name)}, [{args_list}], $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, $fabricCall?.idempotencyKey, _fabricOptions_{decl.name})"
                )
            lines.append(emit_ts_contract_wrapper(sig, invoke_expr, records, refinements))
        return "\n".join(lines)
