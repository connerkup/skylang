"""Java / JVM Fabric Adapter (`lang = "java"`)."""

from __future__ import annotations

import hashlib
import json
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

_JAVA_CLASS_RE = re.compile(r"\bpublic\s+class\s+([A-Za-z_][A-Za-z0-9_]*)")
_JAVA_METHOD_RE = re.compile(
    r"\bpublic\s+static\s+([A-Za-z0-9_<>\[\]]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{"
)


def _java_type_compat(loom_type: str, java_type: str, refinements: Dict[str, Any]) -> bool:
    base = base_loom_type(loom_type, refinements)
    jt = java_type.strip()
    if base in {"Int", "Quantity", "Currency", "Timestamp"}:
        return jt in {"long", "int", "Long", "Integer"}
    if base == "Bool":
        return jt in {"boolean", "Boolean"}
    if base in {"String", "UUID", "Email", "Enum"}:
        return jt == "String"
    return True


def _java_arg_extract(java_type: str, idx: int) -> str:
    jt = java_type.strip()
    if jt in {"boolean", "Boolean"}:
        return f"_jBool(args.get({idx}))"
    if jt == "String":
        return f"_jStr(args.get({idx}))"
    if jt in {"int", "Integer"}:
        return f"(int) _jLong(args.get({idx}))"
    return f"_jLong(args.get({idx}))"


def _java_ret_json(java_type: str, call_expr: str) -> str:
    jt = java_type.strip()
    if jt == "String":
        return f"_jQuote({call_expr})"
    return f"String.valueOf({call_expr})"


def _generate_java_bridge(class_name: str, decl: Any, parsed_fns: Dict[str, Tuple[str, List[str]]]) -> str:
    cases: List[str] = []
    for sig in decl.functions:
        ret_t, ptypes = parsed_fns[sig.name]
        arg_exprs = ", ".join(_java_arg_extract(pt, i) for i, pt in enumerate(ptypes))
        res_expr = _java_ret_json(ret_t, f"{class_name}.{sig.name}({arg_exprs})")
        cases.append(
            f'          if ({json.dumps(sig.name)}.equals(fn) && args.size() == {len(ptypes)}) {{\n'
            f'            System.out.println("{{\\"ok\\":true,\\"value\\":" + ({res_expr}) + "}}");\n'
            f'            System.out.flush();\n'
            f'            continue;\n'
            f'          }}'
        )
    cases_block = "\n".join(cases)
    return f'''import java.io.*;
import java.util.*;

public class SkyLangJavaBridge {{
  private static String _jQuote(String s) {{
    if (s == null) return "null";
    StringBuilder sb = new StringBuilder("\\"");
    for (int i = 0; i < s.length(); i++) {{
      char c = s.charAt(i);
      if (c == '"' || c == '\\\\') sb.append('\\\\').append(c);
      else if (c == '\\n') sb.append("\\\\n");
      else sb.append(c);
    }}
    return sb.append('"').toString();
  }}

  private static List<String> _jSplitTop(String arr) {{
    List<String> out = new ArrayList<>();
    int b = arr.indexOf('[');
    if (b < 0) return out;
    int depth = 0;
    boolean inS = false;
    int start = b + 1;
    for (int i = b + 1; i < arr.length(); i++) {{
      char c = arr.charAt(i);
      if (inS) {{
        if (c == '\\\\') {{ i++; continue; }}
        if (c == '"') inS = false;
        continue;
      }}
      if (c == '"') inS = true;
      else if (c == '[' || c == '{{') depth++;
      else if (c == ']' || c == '}}') {{
        if (depth == 0) {{
          String tok = arr.substring(start, i).trim();
          if (!tok.isEmpty()) out.add(tok);
          break;
        }}
        depth--;
      }} else if (c == ',' && depth == 0) {{
        out.add(arr.substring(start, i).trim());
        start = i + 1;
      }}
    }}
    return out;
  }}

  private static long _jLong(String tok) {{ return Long.parseLong(tok.trim()); }}
  private static boolean _jBool(String tok) {{ return "true".equals(tok.trim()); }}
  private static String _jStr(String tok) {{
    String t = tok.trim();
    if (t.length() >= 2 && t.startsWith("\\"") && t.endsWith("\\"")) {{
      return t.substring(1, t.length() - 1).replace("\\\\n", "\\n").replace("\\\\\\"", "\\"").replace("\\\\\\\\", "\\\\");
    }}
    return t;
  }}

  private static String _jExtractFn(String line) {{
    int k = line.indexOf("\\"fn\\"");
    if (k < 0) return "";
    int c = line.indexOf(':', k);
    int q1 = line.indexOf('"', c + 1);
    int q2 = line.indexOf('"', q1 + 1);
    if (q1 < 0 || q2 < 0) return "";
    return line.substring(q1 + 1, q2);
  }}

  private static String _jExtractArgs(String line) {{
    int k = line.indexOf("\\"args\\"");
    if (k < 0) return "[]";
    int b = line.indexOf('[', k);
    return b < 0 ? "[]" : line.substring(b);
  }}

  public static void main(String[] _a) throws Exception {{
    System.out.println("{{\\"ready\\":true}}");
    System.out.flush();
    BufferedReader br = new BufferedReader(new InputStreamReader(System.in, "UTF-8"));
    String line;
    while ((line = br.readLine()) != null) {{
      if (line.trim().isEmpty()) continue;
      try {{
        String fn = _jExtractFn(line);
        List<String> args = _jSplitTop(_jExtractArgs(line));
{cases_block}
        System.out.println("{{\\"ok\\":false,\\"error\\":\\"UNKNOWN_FN\\"}}");
      }} catch (Throwable t) {{
        System.out.println("{{\\"ok\\":false,\\"error\\":\\"RUNTIME_ERROR\\"}}");
      }}
      System.out.flush();
    }}
  }}
}}
'''


class JavaFabricAdapter(FabricAdapter):
    lang = "java"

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
                f"java fabric {decl.name} missing source at {decl.path}"
            )
        src = fp.read_text(encoding="utf-8")
        sha = hashlib.sha256(src.encode("utf-8")).hexdigest()
        cm = _JAVA_CLASS_RE.search(src)
        class_name = cm.group(1) if cm else fp.stem
        refinements = getattr(resolved_system, "refinements", {})

        parsed_fns: Dict[str, Tuple[str, List[str]]] = {}
        for m in _JAVA_METHOD_RE.finditer(src):
            ret_t = m.group(1).strip()
            fname = m.group(2).strip()
            raw_params = m.group(3).strip()
            if fname == "main":
                continue
            ptypes: List[str] = []
            if raw_params:
                for p in raw_params.split(","):
                    parts = p.strip().split()
                    ptypes.append(" ".join(parts[:-1]) if len(parts) > 1 else parts[0])
            parsed_fns[fname] = (ret_t, ptypes)

        for sig in decl.functions:
            if sig.name not in parsed_fns:
                raise FabricValidationError(
                    f"java fabric {decl.name} missing public static method {sig.name!r} in {fp.name}"
                )
            ret_t, ptypes = parsed_fns[sig.name]
            if len(sig.params) != len(ptypes):
                raise FabricValidationError(
                    f"java fabric {decl.name}.{sig.name} arity mismatch: Loom expects {len(sig.params)}, Java has {len(ptypes)}"
                )
            for p, jt in zip(sig.params, ptypes):
                if not _java_type_compat(p.type_name, jt, refinements):
                    raise FabricValidationError(
                        f"java fabric {decl.name}.{sig.name} param {p.name!r} type {p.type_name} incompatible with Java type {jt!r}"
                    )
            if not _java_type_compat(sig.return_type, ret_t, refinements):
                raise FabricValidationError(
                    f"java fabric {decl.name}.{sig.name} return type {sig.return_type} incompatible with Java type {ret_t!r}"
                )

        class_dir: Optional[str] = None
        javac = shutil.which("javac")
        if javac is not None:
            sig_hash = hashlib.sha256(
                (sha + ":" + ",".join(f"{s.name}/{len(s.params)}" for s in decl.functions)).encode("utf-8")
            ).hexdigest()[:16]
            cdir = Path(tempfile.gettempdir()) / "skylang_java_fabrics" / f"{class_name}_{sig_hash}"
            cdir.mkdir(parents=True, exist_ok=True)
            bridge_class = cdir / "SkyLangJavaBridge.class"
            if not bridge_class.is_file():
                user_java = cdir / f"{class_name}.java"
                user_java.write_text(src, encoding="utf-8")
                bridge_java = cdir / "SkyLangJavaBridge.java"
                bridge_java.write_text(
                    _generate_java_bridge(class_name, decl, parsed_fns), encoding="utf-8"
                )
                proc = subprocess.run(
                    [javac, "-d", str(cdir), str(user_java), str(bridge_java)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if proc.returncode != 0:
                    raise FabricValidationError(
                        f"java fabric {decl.name} failed javac compilation: {proc.stderr.strip()}"
                    )
            class_dir = str(cdir)

        fn_metas = {
            sig.name: FabricFunctionMeta(
                name=sig.name,
                param_names=[p.name for p in sig.params],
                return_annotation=parsed_fns[sig.name][0],
            )
            for sig in decl.functions
        }
        return FabricResolvedMeta(
            lang="java",
            source_path=str(fp),
            source_sha256=sha,
            functions=fn_metas,
            binary_path=class_dir,
            extra={"persistent": True, "class_name": class_name},
        )

    def emit_ts_bridge(
        self,
        decl: Any,
        meta: FabricResolvedMeta,
        records: Dict[str, Any],
        refinements: Dict[str, Any],
    ) -> str:
        env_override = f"SKYLANG_FABRIC_{decl.name.upper()}_CP"
        cp = meta.binary_path or str(Path(meta.source_path).parent)
        lines: List[str] = [
            f"const _fabric_{decl.name}_cp = process.env.{env_override} || {json.dumps(cp)};"
        ]
        for sig in decl.functions:
            sig._fabric_name = decl.name
            args_list = ", ".join(p.name for p in sig.params)
            invoke_expr = (
                f'_invokePooledFabric({json.dumps(f"java:{decl.name}:" + cp)}, process.env.SKYLANG_JAVA_BIN || "java", ["-cp", _fabric_{decl.name}_cp, "SkyLangJavaBridge"], {{ idempotency_key: $fabricCall?.idempotencyKey, fn: {json.dumps(sig.name)}, args: [{args_list}] }}, $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, true, undefined, undefined, _fabricOptions_{decl.name})'
            )
            lines.append(emit_ts_contract_wrapper(sig, invoke_expr, records, refinements))
        return "\n".join(lines)
