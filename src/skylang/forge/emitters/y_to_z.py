"""Universal Y -> Z Target Emitter Framework.

Translates Language Y (Clay) AST/source into plug-and-play target languages
(JavaScript, Python, TypeScript, Rust, C, Go, WASM).
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union


class BaseYToZEmitter(ABC):
    """Abstract base class for all Y -> Z target language emitters."""

    @property
    @abstractmethod
    def target_name(self) -> str:
        """Name of the target language (e.g., 'JavaScript', 'Python', 'TypeScript', 'Rust')."""
        pass

    @abstractmethod
    def emit_function_header(self, name: str, params: List[str]) -> str:
        pass

    @abstractmethod
    def emit_function_footer(self) -> str:
        pass

    @abstractmethod
    def emit_let(self, binding: str, val_str: str) -> str:
        pass

    @abstractmethod
    def emit_assert(self, cond_str: str, code: int) -> str:
        pass

    @abstractmethod
    def emit_return(self, val_str: str) -> str:
        pass


class DeclarativeYToZEmitter(BaseYToZEmitter):
    """Declarative configuration-driven emitter for Y -> Z translation."""

    def __init__(self, config: Dict[str, Any]):
        self._target_name = config.get("target_name", "DeclarativeTarget")
        self._function_header_template = config.get("function_header", "fn {name}({params}) {{")
        self._function_footer_template = config.get("function_footer", "}}")
        self._let_template = config.get("let", "{binding} = {val_str}")
        self._assert_template = config.get("assert", "assert {cond_str}, {code}")
        self._return_template = config.get("return", "return {val_str}")
        self._parameter_format = config.get("parameter_format", "{param}")
        self._parameter_separator = config.get("parameter_separator", ", ")

    @property
    def target_name(self) -> str:
        return self._target_name

    def emit_function_header(self, name: str, params: List[str]) -> str:
        formatted_params = [self._parameter_format.format(param=p) for p in params]
        params_s = self._parameter_separator.join(formatted_params)
        return self._function_header_template.format(name=name, params=params_s)

    def emit_function_footer(self) -> str:
        return self._function_footer_template

    def emit_let(self, binding: str, val_str: str) -> str:
        return self._let_template.format(binding=binding, val_str=val_str)

    def emit_assert(self, cond_str: str, code: int) -> str:
        return self._assert_template.format(cond_str=cond_str, code=code)

    def emit_return(self, val_str: str) -> str:
        return self._return_template.format(val_str=val_str)

class JavaScriptYToZEmitter(BaseYToZEmitter):
    """Emits clean ES6 JavaScript code from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "JavaScript"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = ", ".join(params)
        return f"function {name}({params_s}) {{"

    def emit_function_footer(self) -> str:
        return "}"

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"let {binding} = {val_str};"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f"if (!({cond_str})) throw new Error('SYS_ASSERT failed code: ' + {code});"

    def emit_return(self, val_str: str) -> str:
        return f"return {val_str};"


class PythonYToZEmitter(BaseYToZEmitter):
    """Emits clean Python 3.11+ code from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "Python"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = ", ".join(params)
        return f"def {name}({params_s}):"

    def emit_function_footer(self) -> str:
        return ""

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"{binding} = {val_str}"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f"assert {cond_str}, f'SYS_ASSERT failed code: {code}'"

    def emit_return(self, val_str: str) -> str:
        return f"return {val_str}"


class TypeScriptYToZEmitter(BaseYToZEmitter):
    """Emits typed TypeScript code from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "TypeScript"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = ", ".join(f"{p}: number" for p in params)
        return f"export function {name}({params_s}): number {{"

    def emit_function_footer(self) -> str:
        return "}"

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"const {binding}: number = {val_str};"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f"if (!({cond_str})) throw new Error('SYS_ASSERT failed code: ' + {code});"

    def emit_return(self, val_str: str) -> str:
        return f"return {val_str};"


class RustYToZEmitter(BaseYToZEmitter):
    """Emits idiomatic Rust code from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "Rust"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = ", ".join(f"{p}: i64" for p in params)
        return f"pub fn {name}({params_s}) -> i64 {{"

    def emit_function_footer(self) -> str:
        return "}"

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"let {binding} = {val_str};"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f'assert!({cond_str}, "SYS_ASSERT failed code: {{}}", {code});'

    def emit_return(self, val_str: str) -> str:
        return f"return {val_str};"


class CYToZEmitter(BaseYToZEmitter):
    """Emits clean, ISO C99 code from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "C"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = ", ".join(f"int64_t {p}" for p in params) if params else "void"
        return f"int64_t {name}({params_s}) {{"

    def emit_function_footer(self) -> str:
        return "}"

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"int64_t {binding} = {val_str};"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f'assert(({cond_str}) && "SYS_ASSERT failed code: {code}");'

    def emit_return(self, val_str: str) -> str:
        return f"return {val_str};"


class CppYToZEmitter(BaseYToZEmitter):
    """Emits clean C++17 code from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "C++"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = ", ".join(f"int64_t {p}" for p in params)
        return f"auto {name}({params_s}) -> int64_t {{"

    def emit_function_footer(self) -> str:
        return "}"

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"auto {binding} = {val_str};"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f'assert(({cond_str}) && "SYS_ASSERT failed code: {code}");'

    def emit_return(self, val_str: str) -> str:
        return f"return {val_str};"


class WasmYToZEmitter(BaseYToZEmitter):
    """Emits WebAssembly Text (WAT) format from Language Y AST."""

    @property
    def target_name(self) -> str:
        return "WebAssembly"

    def emit_function_header(self, name: str, params: List[str]) -> str:
        params_s = " ".join(f"(param ${p} i64)" for p in params)
        return f"(func ${name} {params_s} (result i64)"

    def emit_function_footer(self) -> str:
        return ")"

    def emit_let(self, binding: str, val_str: str) -> str:
        return f"(local.set ${binding} {val_str})"

    def emit_assert(self, cond_str: str, code: int) -> str:
        return f"(if (i64.eqz {cond_str}) (then (unreachable)))"

    def emit_return(self, val_str: str) -> str:
        return f"(return {val_str})"


# Registry of target emitters
EMITTERS: Dict[str, BaseYToZEmitter] = {
    "js": JavaScriptYToZEmitter(),
    "python": PythonYToZEmitter(),
    "ts": TypeScriptYToZEmitter(),
    "rust": RustYToZEmitter(),
    "c": CYToZEmitter(),
    "cpp": CppYToZEmitter(),
    "wasm": WasmYToZEmitter(),
}


def register_emitter(name: str, emitter: BaseYToZEmitter):
    """Register a custom target emitter dynamically."""
    EMITTERS[name.lower()] = emitter


def load_declarative_emitter(config_path_or_dict: Union[str, Path, Dict[str, Any]]) -> DeclarativeYToZEmitter:
    """Load a declarative target emitter from a JSON file path or a dictionary config."""
    if isinstance(config_path_or_dict, (str, Path)):
        with open(config_path_or_dict, "r", encoding="utf-8") as f:
            config = json.load(f)
    else:
        config = config_path_or_dict
    return DeclarativeYToZEmitter(config)


def get_y_to_z_emitter(target: str) -> BaseYToZEmitter:
    """Get target emitter instance by name (e.g. 'js', 'python', 'ts', 'rust', 'c', 'cpp', 'wasm') or JSON config path."""
    target_lower = target.lower()
    if target_lower.endswith(".json") or Path(target).is_file():
        return load_declarative_emitter(target)
    if target_lower not in EMITTERS:
        raise KeyError(f"Unsupported Y -> Z target language {target!r}. Available: {list(EMITTERS.keys())}")
    return EMITTERS[target_lower]


