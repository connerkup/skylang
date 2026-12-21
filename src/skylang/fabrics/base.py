"""Pluggable polyglot FabricAdapter registry (`v0.5`).

A `fabric` declares an external computation boundary in Python, C++/native,
or Forge `.z`, checked statically at compile time (`LXF001`) and enforced at
runtime with timeouts (`504 FABRIC_TIMEOUT`) and `requires`/`ensures` boundary
contracts.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


from skylang.loom.ir.transition import _unwrap_list, _unwrap_optional

_INT_TYPES = frozenset({"Int", "Quantity", "Currency", "Timestamp"})
_STR_TYPES = frozenset({"String", "UUID", "Email", "Enum"})


def base_loom_type(tname: str, refinements: Dict[str, Any]) -> str:
    seen: set[str] = set()
    cur = tname
    while cur in refinements and cur not in seen:
        seen.add(cur)
        cur = refinements[cur].base_type
    return cur


def runtime_type_guard(
    expr_js: str,
    loom_type: str,
    records: Dict[str, Any],
    refinements: Dict[str, Any],
    err_code: str,
    depth: int = 0,
) -> List[str]:
    """Emit recursive TypeScript boundary assertions for a fabric return value."""
    base = base_loom_type(loom_type, refinements)
    opt_inner = _unwrap_optional(base)
    if opt_inner is not None:
        return [
            f"  if ({expr_js} !== null && {expr_js} !== undefined) {{",
            *[
                f"  {line}"
                for line in runtime_type_guard(
                    expr_js, opt_inner, records, refinements, err_code, depth + 1
                )
            ],
            "  }",
        ]
    list_info = _unwrap_list(base)
    if list_info is not None:
        elem_t, bound = list_info
        idx_var = f"_fi_{depth}"
        elem_guards = runtime_type_guard(
            f"{expr_js}[{idx_var}]", elem_t, records, refinements, err_code, depth + 1
        )
        lines = [
            f'  if (!Array.isArray({expr_js}) || {expr_js}.length > {bound}) throw new HttpError(502, "{err_code}");'
        ]
        if elem_guards:
            lines.append(f"  for (let {idx_var} = 0; {idx_var} < {expr_js}.length; {idx_var}++) {{")
            lines.extend(f"  {line}" for line in elem_guards)
            lines.append("  }")
        return lines
    if base in records:
        rec = records[base]
        lines = [
            f'  if (!{expr_js} || typeof {expr_js} !== "object" || Array.isArray({expr_js})) throw new HttpError(502, "{err_code}");'
        ]
        for fld in getattr(rec, "fields", []):
            lines.extend(
                runtime_type_guard(
                    f"({expr_js} as any).{fld.name}",
                    fld.type_name,
                    records,
                    refinements,
                    err_code,
                    depth + 1,
                )
            )
        return lines
    if base == "Bool":
        return [f'  if (typeof {expr_js} !== "boolean") throw new HttpError(502, "{err_code}");']
    if base in _INT_TYPES:
        return [
            f'  if (typeof {expr_js} !== "number" || !Number.isSafeInteger({expr_js})) throw new HttpError(502, "{err_code}");'
        ]
    if base in _STR_TYPES:
        return [f'  if (typeof {expr_js} !== "string") throw new HttpError(502, "{err_code}");']
    return []


def emit_ts_contract_wrapper(
    sig: Any,
    invoke_expr: str,
    records: Dict[str, Any],
    refinements: Dict[str, Any],
) -> str:
    """Emit one typed TS wrapper function enforcing pre/post/type guards around a fabric call."""
    from skylang.loom.emitters.typescript import _ts_expr, _ts_type

    params_ts = ", ".join(f"{p.name}: {_ts_type(p.type_name, refinements)}" for p in sig.params)
    params_ts = (params_ts + ", " if params_ts else "") + "$fabricCall?: { idempotencyKey: string; timeoutMs?: number }"
    ret_ts = _ts_type(sig.return_type, refinements)
    fn_ident = f"_fabric_{sig._fabric_name}_{sig.name}" if hasattr(sig, "_fabric_name") else sig.name
    env_names = {p.name: p.name for p in sig.params}
    pre_checks = [
        f'  if (!({_ts_expr(req, set(), set(), env_names)})) throw new HttpError(400, "FABRIC_PRECONDITION_FAILED");'
        for req in getattr(sig, "requires", [])
    ]
    arg_guards = [
        guard
        for param in sig.params
        for guard in runtime_type_guard(
            param.name, param.type_name, records, refinements, "FABRIC_ARGUMENT_TYPE_MISMATCH"
        )
    ]
    ret_guards = runtime_type_guard(
        "result", sig.return_type, records, refinements, "FABRIC_RETURN_TYPE_MISMATCH"
    )
    post_env = {**env_names, "result": "result"}
    post_checks = [
        f'  if (!({_ts_expr(ens, set(), set(), post_env)})) throw new HttpError(500, "FABRIC_POSTCONDITION_FAILED");'
        for ens in getattr(sig, "ensures", [])
    ]
    body_parts = (
        (["  if ($fabricCall) {", *[f"  {line}" for line in arg_guards], "  }"] if arg_guards else [])
        + pre_checks
        + [f"  const result = (await {invoke_expr}) as {ret_ts};"]
        + ret_guards
        + post_checks
        + ["  return result;"]
    )
    return (
        f"async function {fn_ident}({params_ts}): Promise<{ret_ts}> {{\n"
        f"  return _runFabricCall(_fabricOptions_{sig._fabric_name}, {json.dumps(sig.name)}, async () => {{\n"
        + "\n".join(f"  {line}" for line in body_parts)
        + "\n  });\n}"
    )


class FabricValidationError(Exception):
    """Static or boundary validation error for a polyglot fabric (`LXF001`)."""

    def __init__(self, message: str, *, code: str = "LXF001") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class FabricFunctionMeta:
    name: str
    param_names: List[str] = field(default_factory=list)
    return_annotation: Optional[str] = None


@dataclass
class FabricResolvedMeta:
    lang: str
    source_path: str
    source_sha256: str
    functions: Dict[str, FabricFunctionMeta] = field(default_factory=dict)
    binary_path: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)


class FabricAdapter(ABC):
    lang: str

    @abstractmethod
    def validate(
        self,
        decl: Any,
        base_dir: Path,
        resolved_system: Any,
    ) -> FabricResolvedMeta:
        """Validate source file, exported symbols, arity, and signatures (`LXF001`)."""

    @abstractmethod
    def emit_ts_bridge(
        self,
        decl: Any,
        meta: FabricResolvedMeta,
        records: Dict[str, Any],
        refinements: Dict[str, Any],
    ) -> str:
        """Emit TypeScript runtime bridge functions `_fabric_<Name>_<fn>(...)`."""


_ADAPTERS: Dict[str, FabricAdapter] = {}


def register_adapter(adapter: FabricAdapter, *aliases: str) -> None:
    for lang in (adapter.lang, *aliases):
        _ADAPTERS[lang] = adapter


def get_adapter(lang: str) -> Optional[FabricAdapter]:
    return _ADAPTERS.get(lang)


def list_adapters() -> List[str]:
    return sorted(_ADAPTERS.keys())
