"""Pluggable polyglot FabricAdapter registry."""

from __future__ import annotations

from skylang.fabrics.base import (
    FabricAdapter,
    FabricFunctionMeta,
    FabricResolvedMeta,
    FabricValidationError,
    get_adapter,
    list_adapters,
    register_adapter,
)
from skylang.fabrics.forge_adapter import ForgeFabricAdapter
from skylang.fabrics.go_adapter import GoFabricAdapter
from skylang.fabrics.java_adapter import JavaFabricAdapter
from skylang.fabrics.native_adapter import (
    NATIVE_BRIDGE_HELPER,
    CppFabricAdapter,
    NativeFabricAdapter,
)
from skylang.fabrics.pool_bridge import FABRIC_POOL_HELPER
from skylang.fabrics.python_adapter import (
    PYTHON_BRIDGE_HELPER,
    PythonFabricAdapter,
)
from skylang.fabrics.rust_adapter import RustFabricAdapter
from skylang.fabrics.typescript_adapter import TYPESCRIPT_BRIDGE_HELPER, TypeScriptFabricAdapter

register_adapter(PythonFabricAdapter())
register_adapter(NativeFabricAdapter())
register_adapter(CppFabricAdapter())
register_adapter(RustFabricAdapter())
register_adapter(GoFabricAdapter())
register_adapter(JavaFabricAdapter())
register_adapter(ForgeFabricAdapter())
register_adapter(TypeScriptFabricAdapter(), "ts")

__all__ = [
    "CppFabricAdapter",
    "FABRIC_POOL_HELPER",
    "FabricAdapter",
    "FabricFunctionMeta",
    "FabricResolvedMeta",
    "FabricValidationError",
    "ForgeFabricAdapter",
    "GoFabricAdapter",
    "JavaFabricAdapter",
    "NATIVE_BRIDGE_HELPER",
    "NativeFabricAdapter",
    "PYTHON_BRIDGE_HELPER",
    "PythonFabricAdapter",
    "RustFabricAdapter",
    "TYPESCRIPT_BRIDGE_HELPER",
    "TypeScriptFabricAdapter",
    "get_adapter",
    "list_adapters",
    "register_adapter",
]
