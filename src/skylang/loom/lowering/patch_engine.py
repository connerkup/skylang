"""Craftsman Patch Engine for Language X & Y.

Extracts, validates, and weaves raw target-specific code patches (Language Y, C,
Python, JavaScript) into lowered artifacts and target compiler outputs.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Set
from skylang.loom.ast.nodes import (
    Program,
    System,
    ImportPatchDecl,
    PatchStatement,
    PatchExpr,
    PatchFabric,
)


class PatchEngine:
    """Extracts and weaves target-specific patches into compiled targets."""

    def __init__(self, program: Optional[Program] = None) -> None:
        self.patches_by_target: Dict[str, List[str]] = {
            "ly": [],
            "z": [],
            "c": [],
            "cpp": [],
            "python": [],
            "js": [],
            "ts": [],
            "wasm": [],
        }
        if program:
            self.collect_patches(program)

    def add_patch(self, target: str, code: str) -> None:
        target_lower = target.lower()
        if target_lower not in self.patches_by_target:
            self.patches_by_target[target_lower] = []
        self.patches_by_target[target_lower].append(code.strip())

    def collect_patches(self, program: Program) -> None:
        for system in program.systems:
            # System level import patches
            for imp in getattr(system, "import_patches", []):
                for patch in imp.patches:
                    target_name = getattr(patch, "fabric", None) or getattr(patch, "target", None)
                    if target_name and hasattr(patch, "code"):
                        self.add_patch(target_name, patch.code)

            # Contract level patch statements
            for contract in system.contracts:
                for stmt in contract.body:
                    if isinstance(stmt, PatchStatement):
                        for p in stmt.expr.patches:
                            target_name = getattr(p, "fabric", None) or getattr(p, "target", None)
                            if target_name and hasattr(p, "code"):
                                self.add_patch(target_name, p.code)

            # Seam level patch statements
            for seam in system.seams:
                stmts = seam.on_run.body if hasattr(seam, "on_run") and seam.on_run and hasattr(seam.on_run, "body") else (seam.body if isinstance(seam.body, list) else [])
                for stmt in stmts:
                    if isinstance(stmt, PatchStatement):
                        for p in stmt.expr.patches:
                            target_name = getattr(p, "fabric", None) or getattr(p, "target", None)
                            if target_name and hasattr(p, "code"):
                                self.add_patch(target_name, p.code)

    def get_patches(self, target: str) -> List[str]:
        return self.patches_by_target.get(target.lower(), [])

    def weave_into_code(self, base_code: str, target: str) -> str:
        patches = self.get_patches(target)
        if not patches:
            return base_code

        # If target is Language Z, parse and lower Z to thin Language Y before weaving into LY output
        if target.lower() == "z":
            from skylang.forge.parser import parse_z_source
            from skylang.forge.lowering.z_to_y import lower_z_to_y

            lowered_z_patches = []
            for z_code in patches:
                z_ast = parse_z_source(z_code)
                ly_code = lower_z_to_y(z_ast)
                lowered_z_patches.append(ly_code)
            patches = lowered_z_patches

        header = f"// Craftsman Inserted Patches for target: {target}\n" if target.lower() not in ("z", "ly") else ""
        patch_text = "\n\n".join(patches)
        if header:
            return f"{base_code.rstrip()}\n\n{header}{patch_text}\n"
        return f"{base_code.strip()} {patch_text.strip()}"
