"""Go Fabric Adapter (`lang = "go"`)."""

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

_GO_FN_RE = re.compile(
    r"(?:^|\n)\s*func\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*([^{\n]*?)\s*\{"
)


def _go_type_compat(loom_type: str, go_type: str, refinements: Dict[str, Any]) -> bool:
    base = base_loom_type(loom_type, refinements)
    gt = go_type.strip()
    if base in {"Int", "Quantity", "Currency", "Timestamp"}:
        return gt in {"int", "int64", "int32", "uint64", "uint"}
    if base == "Bool":
        return gt == "bool"
    if base in {"String", "UUID", "Email", "Enum"}:
        return gt == "string"
    return True


def _parse_go_params(raw_params: str) -> List[str]:
    out: List[str] = []
    if not raw_params.strip():
        return out
    groups = [g.strip() for g in raw_params.split(",") if g.strip()]
    # Go allows `a, b int64` -> assign trailing type backwards to untyped names
    pending: int = 0
    for grp in groups:
        parts = grp.split()
        if len(parts) == 1:
            pending += 1
        else:
            tname = " ".join(parts[1:])
            for _ in range(pending + 1):
                out.append(tname)
            pending = 0
    return out


def _go_arg_convert(go_type: str, idx: int) -> str:
    gt = go_type.strip()
    if gt == "bool":
        return f"_asBool(req.Args[{idx}])"
    if gt == "string":
        return f"_asString(req.Args[{idx}])"
    return f"{gt}(_asI64(req.Args[{idx}]))"


def _generate_go_main(decl: Any, parsed_fns: Dict[str, Tuple[str, List[str]]]) -> str:
    cases: List[str] = []
    for sig in decl.functions:
        _ret_t, ptypes = parsed_fns[sig.name]
        arg_exprs = ", ".join(_go_arg_convert(pt, i) for i, pt in enumerate(ptypes))
        cases.append(
            f'\t\tcase {json.dumps(sig.name)}:\n'
            f'\t\t\tif len(req.Args) != {len(ptypes)} {{\n'
            f'\t\t\t\t_writeResp(false, nil, "ARITY_MISMATCH")\n'
            f'\t\t\t\tcontinue\n'
            f'\t\t\t}}\n'
            f'\t\t\tval := {sig.name}({arg_exprs})\n'
            f'\t\t\t_writeResp(true, val, "")'
        )
    cases_block = "\n".join(cases)
    return f'''package main

import (
\t"bufio"
\t"encoding/json"
\t"fmt"
\t"os"
\t"strings"
)

type _rpcReq struct {{
\tFn   string `json:"fn"`
\tArgs []any  `json:"args"`
}}

type _rpcResp struct {{
\tOk    bool   `json:"ok"`
\tValue any    `json:"value,omitempty"`
\tError string `json:"error,omitempty"`
}}

func _writeResp(ok bool, val any, err string) {{
\tb, _ := json.Marshal(_rpcResp{{Ok: ok, Value: val, Error: err}})
\tfmt.Println(string(b))
}}

func _asI64(v any) int64 {{
\tswitch t := v.(type) {{
\tcase float64:
\t\treturn int64(t)
\tcase int64:
\t\treturn t
\tcase int:
\t\treturn int64(t)
\tdefault:
\t\treturn 0
\t}}
}}

func _asBool(v any) bool {{
\tb, ok := v.(bool)
\treturn ok && b
}}

func _asString(v any) string {{
\ts, ok := v.(string)
\tif ok {{
\t\treturn s
\t}}
\treturn ""
}}

func main() {{
\tfmt.Println(`{{"ready":true}}`)
\tscanner := bufio.NewScanner(os.Stdin)
\tscanner.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
\tfor scanner.Scan() {{
\t\tline := strings.TrimSpace(scanner.Text())
\t\tif line == "" {{
\t\t\tcontinue
\t\t}}
\t\tvar req _rpcReq
\t\tif err := json.Unmarshal([]byte(line), &req); err != nil {{
\t\t\t_writeResp(false, nil, "BAD_JSON")
\t\t\tcontinue
\t\t}}
\t\tswitch req.Fn {{
{cases_block}
\t\tdefault:
\t\t\t_writeResp(false, nil, "UNKNOWN_FN")
\t\t}}
\t}}
}}
'''


class GoFabricAdapter(FabricAdapter):
    lang = "go"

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
                f"go fabric {decl.name} missing source at {decl.path}"
            )
        src = fp.read_text(encoding="utf-8")
        sha = hashlib.sha256(src.encode("utf-8")).hexdigest()
        has_main = bool(re.search(r"\bfunc\s+main\s*\(", src))
        refinements = getattr(resolved_system, "refinements", {})

        parsed_fns: Dict[str, Tuple[str, List[str]]] = {}
        for m in _GO_FN_RE.finditer(src):
            fname = m.group(1).strip()
            raw_params = m.group(2).strip()
            ret_t = (m.group(3) or "").strip()
            if fname == "main":
                continue
            parsed_fns[fname] = (ret_t, _parse_go_params(raw_params))

        for sig in decl.functions:
            if sig.name not in parsed_fns:
                raise FabricValidationError(
                    f"go fabric {decl.name} missing function {sig.name!r} in {fp.name}"
                )
            ret_t, ptypes = parsed_fns[sig.name]
            if len(sig.params) != len(ptypes):
                raise FabricValidationError(
                    f"go fabric {decl.name}.{sig.name} arity mismatch: Loom expects {len(sig.params)}, Go has {len(ptypes)}"
                )
            for p, gt in zip(sig.params, ptypes):
                if not _go_type_compat(p.type_name, gt, refinements):
                    raise FabricValidationError(
                        f"go fabric {decl.name}.{sig.name} param {p.name!r} type {p.type_name} incompatible with Go type {gt!r}"
                    )
            if not _go_type_compat(sig.return_type, ret_t, refinements):
                raise FabricValidationError(
                    f"go fabric {decl.name}.{sig.name} return type {sig.return_type} incompatible with Go type {ret_t!r}"
                )

        bin_path: Optional[str] = None
        go_bin = shutil.which("go")
        if go_bin is not None:
            sig_hash = hashlib.sha256(
                (sha + ":" + ",".join(f"{s.name}/{len(s.params)}" for s in decl.functions)).encode("utf-8")
            ).hexdigest()[:16]
            build_dir = Path(tempfile.gettempdir()) / "skylang_go_fabrics" / f"{decl.name}_{sig_hash}"
            build_dir.mkdir(parents=True, exist_ok=True)
            exe_name = f"{decl.name}.exe" if os.name == "nt" else decl.name
            out_bin = build_dir / exe_name
            if not out_bin.is_file():
                (build_dir / "go.mod").write_text("module skylang_go_fabric\n\ngo 1.20\n", encoding="utf-8")
                norm_src = re.sub(r"^\s*package\s+\w+", "package main", src, count=1, flags=re.MULTILINE)
                (build_dir / fp.name).write_text(norm_src, encoding="utf-8")
                if not has_main:
                    (build_dir / "skylang_bridge_main.go").write_text(
                        _generate_go_main(decl, parsed_fns), encoding="utf-8"
                    )
                proc = subprocess.run(
                    [go_bin, "build", "-o", str(out_bin), "."],
                    cwd=build_dir,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if proc.returncode != 0:
                    raise FabricValidationError(
                        f"go fabric {decl.name} failed compilation: {proc.stderr.strip()}"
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
            lang="go",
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
                    f"_invokePooledFabric({json.dumps(f'go:{decl.name}:' + target)}, _fabric_{decl.name}_bin, [], {{ idempotency_key: $fabricCall?.idempotencyKey, fn: {json.dumps(sig.name)}, args: [{args_list}] }}, $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, true, undefined, undefined, _fabricOptions_{decl.name})"
                )
            else:
                invoke_expr = (
                    f"_invokeOneShotFabric(_fabric_{decl.name}_bin, {json.dumps(sig.name)}, [{args_list}], $fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, $fabricCall?.idempotencyKey, _fabricOptions_{decl.name})"
                )
            lines.append(emit_ts_contract_wrapper(sig, invoke_expr, records, refinements))
        return "\n".join(lines)
