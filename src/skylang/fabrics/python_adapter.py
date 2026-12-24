"""Python Reference Fabric Adapter (`lang = "python"`)."""

from __future__ import annotations

import ast
import hashlib
import json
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
from skylang.loom.ir.transition import _unwrap_list, _unwrap_optional

_INT_TYPES = frozenset({"Int", "Quantity", "Currency", "Timestamp"})
_STR_TYPES = frozenset({"String", "UUID", "Email", "Enum"})


def _annotation_name(node: Optional[ast.AST]) -> Optional[str]:
    if node is None:
        return None
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        return node.value.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ast.unparse(node) if hasattr(ast, "unparse") else None


def _is_annotation_compatible(
    loom_type: str,
    py_ann: Optional[str],
    records: Dict[str, Any],
    refinements: Dict[str, Any],
) -> bool:
    if py_ann is None or py_ann in {"Any", "object"}:
        return True
    base = base_loom_type(loom_type, refinements)
    opt_inner = _unwrap_optional(base)
    if opt_inner is not None:
        if py_ann in {"Optional", "Union"} or "|" in py_ann or "None" in py_ann:
            return True
        return _is_annotation_compatible(opt_inner, py_ann, records, refinements)
    if _unwrap_list(base) is not None:
        return py_ann in {"list", "List", "Sequence", "Iterable"}
    if base in records:
        return py_ann in {"dict", "Dict", "Mapping", base}
    if base in _INT_TYPES:
        return py_ann in {"int", "Int"}
    if base == "Bool":
        return py_ann in {"bool", "Bool"}
    if base in _STR_TYPES:
        return py_ann in {"str", "String"}
    return True


PYTHON_BRIDGE_HELPER = '''
import { execFile as _pyProbeExecFile } from "node:child_process";
import { promisify as _pyPromisify } from "node:util";

const _PY_PERSISTENT_WORKER = [
  "import importlib.util, json, os, sys",
  "_CACHE = {}",
  "sys.stdout.write(json.dumps({'ready': True}) + '\\\\n')",
  "sys.stdout.flush()",
  "for _line in sys.stdin:",
  "    _line = _line.strip()",
  "    if not _line:",
  "        continue",
  "    try:",
  "        _req = json.loads(_line)",
  "        _mp = _req['module_path']",
  "        _mod = _CACHE.get(_mp)",
  "        if _mod is None:",
  "            _spec = importlib.util.spec_from_file_location('skylang_fabric_mod_' + str(abs(hash(_mp))), _mp)",
  "            _mod = importlib.util.module_from_spec(_spec)",
  "            _spec.loader.exec_module(_mod)",
  "            _CACHE[_mp] = _mod",
  "        _fn = getattr(_mod, _req['fn'])",
  "        _env_name = 'SKYLANG_IDEMPOTENCY_KEY'",
  "        _previous_key = os.environ.pop(_env_name, None)",
  "        try:",
  "            if 'idempotency_key' in _req:",
  "                os.environ[_env_name] = _req['idempotency_key']",
  "            _val = _fn(*_req.get('args', []))",
  "        finally:",
  "            os.environ.pop(_env_name, None)",
  "            if _previous_key is not None:",
  "                os.environ[_env_name] = _previous_key",
  "        try:",
  "            _out = json.dumps({'ok': True, 'value': _val}, allow_nan='idempotency_key' not in _req)",
  "        except (TypeError, ValueError):",
  "            if 'idempotency_key' not in _req:",
  "                raise",
  "            _out = json.dumps({'ok': False, 'code': 'FABRIC_RETURN_TYPE_MISMATCH'})",
  "    except Exception as _exc:",
  "        _out = json.dumps({'ok': False, 'error': str(_exc)})",
  "    sys.stdout.write(_out + '\\\\n')",
  "    sys.stdout.flush()",
].join("\\n");

const _probePython = _pyPromisify(_pyProbeExecFile);
let _RESOLVING_PY_BIN: Promise<string> | undefined;
async function _resolvePythonBin(): Promise<string> {
  const candidates = process.env.SKYLANG_PYTHON_BIN
    ? [process.env.SKYLANG_PYTHON_BIN]
    : (process.platform === "win32" ? ["python", "python3"] : ["python3", "python"]);
  for (const bin of candidates) {
    try {
      await _probePython(bin, ["-c", "import sys"], { timeout: 3000, windowsHide: true });
      return bin;
    } catch {}
  }
  throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
}

function _pythonFabricBin(): Promise<string> {
  _RESOLVING_PY_BIN ??= _resolvePythonBin().catch((error) => {
    _RESOLVING_PY_BIN = undefined;
    throw error;
  });
  return _RESOLVING_PY_BIN;
}

function _invokePythonFabric(
  modulePath: string, fnName: string, args: unknown[], timeoutMs: number, poolSize: number, memoryMb: number,
  idempotencyKey: string | undefined, options: _FabricTransportOptions,
): Promise<any> {
  return _invokePooledFabric(
    "python:" + options.name,
    _pythonFabricBin,
    ["-u", "-c", _PY_PERSISTENT_WORKER],
    { module_path: modulePath, fn: fnName, args, idempotency_key: idempotencyKey },
    timeoutMs,
    true,
    poolSize,
    memoryMb,
    options
  );
}
'''


class PythonFabricAdapter(FabricAdapter):
    lang = "python"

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
                f"python fabric {decl.name} missing module at {decl.path}"
            )
        raw = fp.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        try:
            tree = ast.parse(raw.decode("utf-8"), filename=str(fp))
        except Exception as exc:
            raise FabricValidationError(
                f"python fabric {decl.name} failed ast.parse on {fp.name}: {exc}"
            ) from exc

        defs: Dict[str, ast.FunctionDef] = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }
        records = {k: v.record for k, v in getattr(resolved_system, "records", {}).items()}
        refinements = getattr(resolved_system, "refinements", {})
        fn_metas: Dict[str, FabricFunctionMeta] = {}

        for sig in decl.functions:
            fn_node = defs.get(sig.name)
            if fn_node is None:
                raise FabricValidationError(
                    f"python fabric {decl.name} missing function {sig.name!r} in {fp.name}"
                )
            pos_args = list(getattr(fn_node.args, "posonlyargs", [])) + list(fn_node.args.args)
            min_args = len(pos_args) - len(fn_node.args.defaults)
            max_args = len(pos_args)
            has_vararg = fn_node.args.vararg is not None
            if len(sig.params) < min_args or (not has_vararg and len(sig.params) > max_args):
                raise FabricValidationError(
                    f"python fabric {decl.name}.{sig.name} arity mismatch: Loom expects {len(sig.params)}, Python accepts {min_args}..{max_args}"
                )
            for idx, p in enumerate(sig.params):
                if idx < len(pos_args):
                    ann = _annotation_name(pos_args[idx].annotation)
                    if not _is_annotation_compatible(p.type_name, ann, records, refinements):
                        raise FabricValidationError(
                            f"python fabric {decl.name}.{sig.name} parameter {p.name!r} type {p.type_name} incompatible with Python annotation {ann!r}"
                        )
            ret_ann = _annotation_name(fn_node.returns)
            if not _is_annotation_compatible(sig.return_type, ret_ann, records, refinements):
                raise FabricValidationError(
                    f"python fabric {decl.name}.{sig.name} return type {sig.return_type} incompatible with Python annotation {ret_ann!r}"
                )
            fn_metas[sig.name] = FabricFunctionMeta(
                name=sig.name,
                param_names=[a.arg for a in pos_args],
                return_annotation=ret_ann,
            )

        return FabricResolvedMeta(
            lang="python",
            source_path=str(fp),
            source_sha256=sha,
            functions=fn_metas,
            extra={"persistent": True},
        )

    def emit_ts_bridge(
        self,
        decl: Any,
        meta: FabricResolvedMeta,
        records: Dict[str, Any],
        refinements: Dict[str, Any],
    ) -> str:
        env_override = f"SKYLANG_FABRIC_{decl.name.upper()}_PATH"
        path_json = json.dumps(meta.source_path)
        lines: List[str] = [
            f'const _fabric_{decl.name}_path = process.env.{env_override} || {path_json};'
        ]
        for sig in decl.functions:
            sig._fabric_name = decl.name
            args_list = ", ".join(p.name for p in sig.params)
            invoke_expr = (
                f"_invokePythonFabric(_fabric_{decl.name}_path, {json.dumps(sig.name)}, [{args_list}], "
                f"$fabricCall?.timeoutMs ?? {decl.timeout_ms}, {decl.pool_size}, {decl.memory_mb}, "
                f"$fabricCall?.idempotencyKey, _fabricOptions_{decl.name})"
            )
            lines.append(emit_ts_contract_wrapper(sig, invoke_expr, records, refinements))
        return "\n".join(lines)
