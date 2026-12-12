"""Forge Reference Fabric Adapter (`lang = "forge"`)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict

from skylang.fabrics.base import (
    FabricAdapter,
    FabricFunctionMeta,
    FabricResolvedMeta,
    FabricValidationError,
)


class ForgeFabricAdapter(FabricAdapter):
    lang = "forge"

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
                f"forge fabric {decl.name} missing .z module at {decl.path}"
            )
        sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        fn_metas = {
            sig.name: FabricFunctionMeta(name=sig.name, param_names=[p.name for p in sig.params])
            for sig in decl.functions
        }
        return FabricResolvedMeta(
            lang="forge",
            source_path=str(fp),
            source_sha256=sha,
            functions=fn_metas,
        )

    def emit_ts_bridge(
        self,
        decl: Any,
        meta: FabricResolvedMeta,
        records: Dict[str, Any],
        refinements: Dict[str, Any],
    ) -> str:
        # Forge fabrics delegate to _emit_forge_joints_for_system via ForgeJointDecl.
        return ""
