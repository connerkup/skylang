import pytest

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program
from skylang.loom.verify.patches import verify_patches, PatchVerificationError
from skylang.loom.compile import compile_source


def test_missing_patch_file_raises_error():
    source = """
    system S {
        stitch SIn {
            Ping()
        }
        seam SRun() binds SIn {
            onRun {
            }
        }
        contract HashPayload(data: String) {
            onExecute {
                result = patch {
                    Python from "./non_existent_file.py"
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    
    with pytest.raises(PatchVerificationError) as exc:
        verify_patches(program)
        
    assert "non_existent_file.py does not exist" in str(exc.value)


def test_compile_source_halts_on_missing_patch_file():
    source = """
    system S {
        stitch SIn {
            Ping()
        }
        seam SRun() binds SIn {
            onRun {
            }
        }
        contract HashPayload(data: String) {
            onExecute {
                result = patch {
                    TypeScript from "./missing_script.ts"
                }
            }
        }
    }
    """
    result = compile_source(source, run_surfaces=False)
    assert result.halted
    assert any(
        "missing_script.ts does not exist" in d["message"]
        for d in result.diagnostics
    )
