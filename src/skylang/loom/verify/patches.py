import subprocess
import shutil
import tempfile
from pathlib import Path
from typing import List, Dict, Optional

from skylang.loom.ast.nodes import Program, PatchExpr, ImportPatchDecl, PatchFabric, PatchStatement


class PatchVerificationError(ValueError):
    def __init__(self, message: str, span=None):
        super().__init__(message)
        self.span = span

    def as_dict(self):
        return {
            "stage": "patch_verification",
            "code": "LXP004",
            "message": str(self),
            "line": self.span.line if self.span else None,
            "column": self.span.column if self.span else None,
        }


def verify_patches(program: Program) -> None:
    # 1. Collect all patch fabrics from program
    patches: List[PatchFabric] = []
    
    # Check top-level import patches
    for system in program.systems:
        for imp in system.import_patches:
            patches.extend(imp.patches)
            
    # Check inline contract/seam patches
    def walk_expr(expr):
        if isinstance(expr, PatchExpr):
            patches.extend(expr.patches)
        elif hasattr(expr, "__dict__"):
            for val in expr.__dict__.values():
                if isinstance(val, list):
                    for item in val:
                        walk_expr(item)
                else:
                    walk_expr(val)

    for system in program.systems:
        for contract in system.contracts:
            for stmt in contract.body:
                if isinstance(stmt, PatchStatement):
                    walk_expr(stmt.expr)
                else:
                    walk_expr(stmt)
        for seam in system.seams:
            for stmt in seam.body:
                walk_expr(stmt)

    # 2. Verify each patch fabric
    for patch in patches:
        if patch.path:
            clean_path = patch.path.split("#")[0]
            path = Path(clean_path)
            if not path.exists():
                raise PatchVerificationError(f"Patch file {clean_path} does not exist", span=patch.span)

        if patch.fabric == "TypeScript" and shutil.which("tsc"):
            _verify_typescript(patch)
        elif patch.fabric == "Python" and shutil.which("mypy"):
            _verify_python(patch)


def _verify_typescript(patch: PatchFabric) -> None:
    if patch.path:
        _run_cmd(["tsc", "--noEmit", patch.path], patch.span)
    else:
        with tempfile.NamedTemporaryFile(suffix=".ts", mode="w", delete=False) as f:
            f.write(patch.code)
            temp_path = f.name
        try:
            _run_cmd(["tsc", "--noEmit", temp_path], patch.span)
        finally:
            Path(temp_path).unlink(missing_ok=True)


def _verify_python(patch: PatchFabric) -> None:
    if patch.path:
        clean_path = patch.path.split("#")[0]
        _run_cmd(["mypy", "--ignore-missing-imports", clean_path], patch.span)
    else:
        with tempfile.NamedTemporaryFile(suffix=".py", mode="w", delete=False) as f:
            f.write(patch.code)
            temp_path = f.name
        try:
            _run_cmd(["mypy", "--ignore-missing-imports", temp_path], patch.span)
        finally:
            Path(temp_path).unlink(missing_ok=True)


def _run_cmd(cmd: List[str], span) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        error_msg = f"Type check failure running {' '.join(cmd)}:\n{res.stdout}\n{res.stderr}"
        raise PatchVerificationError(error_msg, span=span)
