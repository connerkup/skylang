"""Run TypeScript fabrics in the service's Node process.

Export a named function or async function with the Loom parameters in order.
Workflow calls pass an idempotency key in a final optional
`context?: { idempotencyKey: string }` argument, after the Loom parameters.

In-process execution provides no crash isolation. The timeout bounds how
long the service waits for asynchronous work and cannot stop that work or
preempt a synchronous busy loop. Prefer Python or Rust fabrics for untrusted
or CPU-heavy code.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict

from tree_sitter import Language, Parser
from tree_sitter_typescript import language_typescript

from skylang.fabrics.base import (
    FabricAdapter,
    FabricFunctionMeta,
    FabricResolvedMeta,
    FabricValidationError,
    emit_ts_contract_wrapper,
)


TYPESCRIPT_BRIDGE_HELPER = """\
import { resolve as _resolveFabricPath } from "node:path";
import { pathToFileURL as _fabricFileURL } from "node:url";

async function _invokeTypeScriptFabric(
  modulePath: string, fnName: string, args: unknown[], timeoutMs: number,
  idempotencyKey: string | undefined, options: _FabricTransportOptions,
): Promise<unknown> {
  _checkFabricPayload(JSON.stringify({ idempotency_key: idempotencyKey, fn: fnName, args }), options, 413);
  const source = _fabricFileURL(_resolveFabricPath(__dirname, "..", modulePath)).href;
  let timer: ReturnType<typeof setTimeout>;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new HttpError(504, "FABRIC_TIMEOUT")), timeoutMs);
  });
  const call = import(source).then((module) => {
    const fn = module[fnName];
    if (idempotencyKey !== undefined) args.push({ idempotencyKey });
    return fn(...args);
  }).catch(() => {
    throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
  });
  try {
    const value = await Promise.race([call, timeout]);
    let output: string;
    try {
      output = JSON.stringify({ ok: true, value });
    } catch {
      throw new HttpError(502, "FABRIC_RETURN_TYPE_MISMATCH");
    }
    _checkFabricPayload(output, options, 502);
    return value;
  } finally {
    clearTimeout(timer);
  }
}
"""

_JS_SUFFIXES = {".ts": ".js", ".cts": ".cjs", ".mts": ".mjs"}


class TypeScriptFabricAdapter(FabricAdapter):
    lang = "typescript"

    def validate(
        self,
        decl: Any,
        base_dir: Path,
        resolved_system: Any,
    ) -> FabricResolvedMeta:
        source = (base_dir / decl.path).resolve()
        if not source.is_file():
            raise FabricValidationError(
                f"typescript fabric {decl.name} missing module at {decl.path}"
            )
        if source.suffix not in _JS_SUFFIXES or source.stem.endswith(".d"):
            raise FabricValidationError(
                f"typescript fabric {decl.name} needs a .ts, .cts or .mts source file"
            )
        try:
            raw = source.read_bytes()
        except OSError as exc:
            raise FabricValidationError(
                f"typescript fabric {decl.name} could not read {source.name}: {exc}"
            ) from exc
        root = Parser(Language(language_typescript())).parse(raw).root_node
        if root.has_error:
            raise FabricValidationError(
                f"typescript fabric {decl.name} could not parse {source.name}"
            )
        exports = {}
        for node in root.named_children:
            if node.type != "export_statement" or any(child.type == "default" for child in node.children):
                continue
            fn = node.child_by_field_name("declaration")
            if fn is not None and fn.type == "function_declaration":
                exports[fn.child_by_field_name("name").text.decode("utf-8")] = fn

        functions = {}
        for sig in decl.functions:
            fn = exports.get(sig.name)
            label = f"typescript fabric {decl.name}.{sig.name}"
            if fn is None:
                raise FabricValidationError(f"{label} missing named export in {source.name}")
            params = [
                p for p in fn.child_by_field_name("parameters").named_children
                if p.type != "comment"
            ]
            expected = [p.name for p in sig.params]
            if len(params) == len(expected) + 1:
                context = params[-1]
                if context.type == "optional_parameter" or context.child_by_field_name("value"):
                    params.pop()
            if len(params) != len(expected):
                raise FabricValidationError(
                    f"{label} arity mismatch: Loom expects {len(expected)} parameters "
                    f"and TypeScript declares {len(params)} (plus an optional workflow context is allowed)"
                )
            for param, name in zip(params, expected):
                pattern = param.child_by_field_name("pattern")
                if pattern is None or pattern.type != "identifier" or pattern.text != name.encode():
                    raise FabricValidationError(f"{label} parameter name mismatch: expected {name!r}")
            functions[sig.name] = FabricFunctionMeta(name=sig.name, param_names=expected)

        return FabricResolvedMeta(
            lang=self.lang,
            source_path=str(source),
            source_sha256=hashlib.sha256(raw).hexdigest(),
            functions=functions,
        )

    def emit_ts_bridge(
        self,
        decl: Any,
        meta: FabricResolvedMeta,
        records: Dict[str, Any],
        refinements: Dict[str, Any],
    ) -> str:
        source = Path(meta.source_path)
        filename = source.with_suffix(_JS_SUFFIXES[source.suffix]).name
        module_path = json.dumps(f"fabrics/{decl.name}/{filename}")
        lines = []
        for sig in decl.functions:
            sig._fabric_name = decl.name
            args = ", ".join(p.name for p in sig.params)
            invoke_expr = (
                f"_invokeTypeScriptFabric({module_path}, {json.dumps(sig.name)}, [{args}], "
                f"$fabricCall?.timeoutMs ?? {int(decl.timeout_ms)}, $fabricCall?.idempotencyKey, _fabricOptions_{decl.name})"
            )
            lines.append(emit_ts_contract_wrapper(sig, invoke_expr, records, refinements))
        return "\n".join(lines)
