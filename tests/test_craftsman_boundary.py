"""Tests for Craftsman Guarantee Boundary and Progressive Typing Dual-Tier Rules."""

import pytest
from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program, ResolutionError


def test_level1_novice_program_passes_semantic_resolution():
    """Novice program without power tools or seams passes resolution cleanly."""
    src = """
    system NoviceApp {
        entity Task {
            id: UUID
            title: String
        }
        store TaskDb: Relational<Task>
        contract CreateTask(title: String) {
            guarantee: Atomic
            onExecute {
                ensure title != "" else reject("EMPTY_TITLE")
            }
        }
    }
    """
    program = parse_source(src)
    resolved = resolve_program(program)
    assert "NoviceApp" in resolved.systems
    assert "CreateTask" in resolved.systems["NoviceApp"].contracts


def test_level1_novice_attempting_unsafe_without_seams_fails():
    """Attempting @unsafe without explicit seam/stitch fails with LXR010."""
    src = """
    system NoviceApp {
        @unsafe
        contract BypassCheck(val: Int) {
            onExecute {
                ensure val > 0 else reject("INVALID")
            }
        }
    }
    """
    program = parse_source(src)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert exc_info.value.code == "LXR010"
    assert "Level 2 craftsman power tools (@unsafe or patch)" in str(exc_info.value)


def test_level1_novice_attempting_patch_without_seams_fails():
    """Attempting patch in contract without explicit seam/stitch fails with LXR010."""
    src = """
    system NoviceApp {
        contract RunCustom() {
            onExecute {
                let x = patch {
                    Python "return 42"
                }
            }
        }
    }
    """
    program = parse_source(src)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert exc_info.value.code == "LXR010"
    assert "Craftsmen must explicitly declare seams and stitches" in str(exc_info.value)


def test_level2_craftsman_program_with_explicit_seams_and_stitches_passes():
    """Craftsman program declaring seam, stitch, and patch passes resolution cleanly."""
    src = """
    system CraftsmanEngine {
        stitch InputEvent {
            Tick(delta: Int)
        }
        seam MainLoop() binds InputEvent {
            onRun {
                let p = patch {
                    Python "print('seam tick')"
                }
            }
        }
        @unsafe
        contract FastProcess(val: Int) {
            guarantee: Atomic
            onExecute {
                let x = patch {
                    Python "return val * 2"
                }
            }
        }
    }
    """
    program = parse_source(src)
    resolved = resolve_program(program)
    assert "CraftsmanEngine" in resolved.systems
    assert "MainLoop" in resolved.systems["CraftsmanEngine"].seams
    assert "FastProcess" in resolved.systems["CraftsmanEngine"].contracts
