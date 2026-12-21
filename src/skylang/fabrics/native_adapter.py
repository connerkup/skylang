"""Native & C++ CLI Fabric Adapters (`lang = "native"` and `lang = "cpp"`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from skylang.fabrics.base import (
    FabricAdapter,
    FabricFunctionMeta,
    FabricResolvedMeta,
    FabricValidationError,
    base_loom_type,
    emit_ts_contract_wrapper,
)

NATIVE_BRIDGE_HELPER = '''
function _invokeNativeFabric(binPath: string, fnName: string, args: unknown[], timeoutMs: number, idempotencyKey: string | undefined, options: _FabricTransportOptions): Promise<any> {
  return _invokeOneShotFabric(binPath, fnName, args, timeoutMs, idempotencyKey, options);
}
'''


class NativeFabricAdapter(FabricAdapter):
    lang = "native"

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
                f"native fabric {decl.name} missing target at {decl.path}"
            )
        sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        fn_metas = {
            sig.name: FabricFunctionMeta(name=sig.name, param_names=[p.name for p in sig.params])
            for sig in decl.functions
        }
        return FabricResolvedMeta(
            lang="native",
            source_path=str(fp),
            source_sha256=sha,
            functions=fn_metas,
            binary_path=str(fp),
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
                    f"_invokePooledFabric({json.dumps(f'{meta.lang}:{decl.name}:' + target)}, _fabric_{decl.name}_bin, [], {{ idempotency_key: $fabricCall?.idempotencyKey, fn: {json.dumps(sig.name)}, args: [{args_list}] }}, $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, true, undefined, undefined, _fabricOptions_{decl.name})"
                )
            else:
                invoke_expr = (
                    f"_invokeNativeFabric(_fabric_{decl.name}_bin, {json.dumps(sig.name)}, [{args_list}], $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, $fabricCall?.idempotencyKey, _fabricOptions_{decl.name})"
                )
            lines.append(emit_ts_contract_wrapper(sig, invoke_expr, records, refinements))
        return "\n".join(lines)


_CPP_FN_RE = re.compile(
    r"(?:^|\n)\s*(?:inline\s+|static\s+|extern\s+\"C\"\s+)?([A-Za-z_][A-Za-z0-9_:<>&\s\*]+?)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{"
)


def _cpp_type_compat(loom_type: str, cpp_type: str, refinements: Dict[str, Any]) -> bool:
    base = base_loom_type(loom_type, refinements)
    ct = " ".join(cpp_type.replace("const", "").replace("&", "").split())
    if base in {"Int", "Quantity", "Currency", "Timestamp"}:
        return ct in {"int", "long", "long long", "int64_t", "std::int64_t", "int32_t", "size_t"}
    if base == "Bool":
        return ct in {"bool"}
    if base in {"String", "UUID", "Email", "Enum"}:
        return ct in {"std::string", "string", "char*"}
    return True


def _cpp_arg_extract(cpp_type: str, idx: int) -> str:
    ct = " ".join(cpp_type.replace("const", "").replace("&", "").split())
    if ct == "bool":
        return f"_j_bool(_args[{idx}])"
    if ct in {"std::string", "string"}:
        return f"_j_str(_args[{idx}])"
    return f"({ct})_j_i64(_args[{idx}])"


def _cpp_ret_json(cpp_type: str, call_expr: str) -> str:
    ct = " ".join(cpp_type.replace("const", "").replace("&", "").split())
    if ct == "bool":
        return f'(({call_expr}) ? "true" : "false")'
    if ct in {"std::string", "string"}:
        return f"_j_quote({call_expr})"
    return f"std::to_string((long long)({call_expr}))"


def _generate_cpp_wrapper(src_path: Path, decl: Any, fn_sigs: Dict[str, tuple[str, List[str]]]) -> str:
    dispatch_cases: List[str] = []
    for sig in decl.functions:
        ret_t, param_types = fn_sigs[sig.name]
        arg_exprs = ", ".join(_cpp_arg_extract(pt, i) for i, pt in enumerate(param_types))
        res_json = _cpp_ret_json(ret_t, f"{sig.name}({arg_exprs})")
        dispatch_cases.append(
            f'    else if (fn == {json.dumps(sig.name)} && _args.size() == {len(param_types)}) {{\n'
            f'      std::cout << "{{\\"ok\\":true,\\"value\\":" << {res_json} << "}}\\n" << std::flush;\n'
            f'    }}'
        )
    dispatch_block = "\n".join(dispatch_cases)
    return f'''#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>
#include "{src_path.as_posix()}"

static std::string _j_trim(const std::string& s) {{
  size_t a = s.find_first_not_of(" \\t\\r\\n");
  if (a == std::string::npos) return "";
  size_t b = s.find_last_not_of(" \\t\\r\\n");
  return s.substr(a, b - a + 1);
}}
static std::string _j_unescape(const std::string& s) {{
  std::string out;
  for (size_t i = 0; i < s.size(); ++i) {{
    if (s[i] == '\\\\' && i + 1 < s.size()) {{
      char c = s[++i];
      if (c == 'n') out.push_back('\\n');
      else if (c == 'r') out.push_back('\\r');
      else if (c == 't') out.push_back('\\t');
      else out.push_back(c);
    }} else out.push_back(s[i]);
  }}
  return out;
}}
static std::string _j_quote(const std::string& s) {{
  std::string out = "\\"";
  for (char c : s) {{
    if (c == '"' || c == '\\\\') {{ out.push_back('\\\\'); out.push_back(c); }}
    else if (c == '\\n') out += "\\\\n";
    else out.push_back(c);
  }}
  out.push_back('"');
  return out;
}}
static std::vector<std::string> _j_split_top(const std::string& arr) {{
  std::vector<std::string> out;
  size_t i = arr.find('[');
  if (i == std::string::npos) return out;
  ++i;
  int depth = 0;
  bool in_s = false;
  size_t start = i;
  for (; i < arr.size(); ++i) {{
    char c = arr[i];
    if (in_s) {{
      if (c == '\\\\') {{ ++i; continue; }}
      if (c == '"') in_s = false;
      continue;
    }}
    if (c == '"') in_s = true;
    else if (c == '[' || c == '{{') ++depth;
    else if (c == ']' || c == '}}') {{
      if (depth == 0) {{
        std::string tok = _j_trim(arr.substr(start, i - start));
        if (!tok.empty()) out.push_back(tok);
        break;
      }}
      --depth;
    }} else if (c == ',' && depth == 0) {{
      out.push_back(_j_trim(arr.substr(start, i - start)));
      start = i + 1;
    }}
  }}
  return out;
}}
static long long _j_i64(const std::string& tok) {{ return std::stoll(tok); }}
static bool _j_bool(const std::string& tok) {{ return tok == "true" || tok == "1"; }}
static std::string _j_str(const std::string& tok) {{
  if (tok.size() >= 2 && tok.front() == '"' && tok.back() == '"') {{
    return _j_unescape(tok.substr(1, tok.size() - 2));
  }}
  return tok;
}}
static std::string _j_extract_fn(const std::string& line) {{
  size_t k = line.find("\\"fn\\"");
  if (k == std::string::npos) return "";
  size_t c = line.find(':', k);
  size_t q1 = line.find('"', c + 1);
  size_t q2 = line.find('"', q1 + 1);
  if (q1 == std::string::npos || q2 == std::string::npos) return "";
  return line.substr(q1 + 1, q2 - q1 - 1);
}}
static std::string _j_extract_args(const std::string& line) {{
  size_t k = line.find("\\"args\\"");
  if (k == std::string::npos) return "[]";
  size_t b = line.find('[', k);
  if (b == std::string::npos) return "[]";
  return line.substr(b);
}}
int main() {{
  std::ios::sync_with_stdio(false);
  std::cin.tie(nullptr);
  std::cout << "{{\\"ready\\":true}}\\n" << std::flush;
  std::string line;
  while (std::getline(std::cin, line)) {{
    if (_j_trim(line).empty()) continue;
    std::string fn = _j_extract_fn(line);
    auto _args = _j_split_top(_j_extract_args(line));
    if (false) {{}}
{dispatch_block}
    else {{
      std::cout << "{{\\"ok\\":false,\\"error\\":\\"UNKNOWN_FN\\"}}\\n" << std::flush;
    }}
  }}
  return 0;
}}
'''


class CppFabricAdapter(NativeFabricAdapter):
    lang = "cpp"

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
                f"cpp fabric {decl.name} missing source at {decl.path}"
            )
        src = fp.read_text(encoding="utf-8")
        sha = hashlib.sha256(src.encode("utf-8")).hexdigest()
        has_main = bool(re.search(r"\bint\s+main\s*\(", src))
        refinements = getattr(resolved_system, "refinements", {})

        parsed_fns: Dict[str, tuple[str, List[str]]] = {}
        for m in _CPP_FN_RE.finditer(src):
            ret_t, fname, raw_params = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
            if fname == "main":
                continue
            ptypes: List[str] = []
            if raw_params and raw_params != "void":
                for p in raw_params.split(","):
                    parts = p.strip().split()
                    ptypes.append(" ".join(parts[:-1]) if len(parts) > 1 else parts[0])
            parsed_fns[fname] = (ret_t, ptypes)

        for sig in decl.functions:
            if sig.name not in parsed_fns and not re.search(rf"\b{re.escape(sig.name)}\b", src):
                raise FabricValidationError(
                    f"cpp fabric {decl.name} missing symbol {sig.name!r} in {fp.name}"
                )
            if sig.name in parsed_fns:
                ret_t, ptypes = parsed_fns[sig.name]
                if len(sig.params) != len(ptypes):
                    raise FabricValidationError(
                        f"cpp fabric {decl.name}.{sig.name} arity mismatch: Loom expects {len(sig.params)}, C++ has {len(ptypes)}"
                    )
                for p, ct in zip(sig.params, ptypes):
                    if not _cpp_type_compat(p.type_name, ct, refinements):
                        raise FabricValidationError(
                            f"cpp fabric {decl.name}.{sig.name} param {p.name!r} type {p.type_name} incompatible with C++ type {ct!r}"
                        )
                if not _cpp_type_compat(sig.return_type, ret_t, refinements):
                    raise FabricValidationError(
                        f"cpp fabric {decl.name}.{sig.name} return type {sig.return_type} incompatible with C++ type {ret_t!r}"
                    )

        bin_path: Optional[str] = None
        cxx = shutil.which("g++") or shutil.which("clang++")
        if cxx is not None:
            cache_dir = Path(tempfile.gettempdir()) / "skylang_cpp_fabrics"
            cache_dir.mkdir(parents=True, exist_ok=True)
            sig_hash = hashlib.sha256(
                (sha + ":" + ",".join(f"{s.name}/{len(s.params)}" for s in decl.functions)).encode("utf-8")
            ).hexdigest()[:16]
            exe_name = f"{decl.name}_{sig_hash}.exe" if os.name == "nt" else f"{decl.name}_{sig_hash}"
            out_bin = cache_dir / exe_name
            if not out_bin.is_file():
                if has_main:
                    compile_src = fp
                else:
                    if not all(s.name in parsed_fns for s in decl.functions):
                        missing = [s.name for s in decl.functions if s.name not in parsed_fns]
                        raise FabricValidationError(
                            f"cpp fabric {decl.name} cannot auto-wrap functions {missing}; check signatures"
                        )
                    wrapper_path = cache_dir / f"{decl.name}_{sig_hash}_main.cpp"
                    wrapper_path.write_text(_generate_cpp_wrapper(fp, decl, parsed_fns), encoding="utf-8")
                    compile_src = wrapper_path
                proc = subprocess.run(
                    [cxx, "-O2", "-std=c++17", str(compile_src), "-o", str(out_bin)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if proc.returncode != 0:
                    raise FabricValidationError(
                        f"cpp fabric {decl.name} failed compilation: {proc.stderr.strip()}"
                    )
            bin_path = str(out_bin)

        fn_metas = {
            sig.name: FabricFunctionMeta(name=sig.name, param_names=[p.name for p in sig.params])
            for sig in decl.functions
        }
        return FabricResolvedMeta(
            lang="cpp",
            source_path=str(fp),
            source_sha256=sha,
            functions=fn_metas,
            binary_path=bin_path or str(fp),
            extra={"persistent": not has_main},
        )
