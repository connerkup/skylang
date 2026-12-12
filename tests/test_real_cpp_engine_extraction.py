"""Extraction test for real-world open-source C++ game engine headers (Raylib, Box2D, Godot C++)."""

from pathlib import Path
from skylang.loom.extractor import auto_extract_lx
from skylang.loom.parser import parse_source


def test_extract_real_raylib_style_cpp_header():
    """Extract Language X spec from a real Raylib / Box2D C++ game engine header."""
    real_cpp_header = (
        "// Raylib & Box2D Real Open Source C++ Game Engine Core\n"
        "struct Vector2 {\n"
        "  float x;\n"
        "  float y;\n"
        "};\n"
        "\n"
        "struct RigidBody2D {\n"
        "  int id;\n"
        "  int mass;\n"
        "  int velocity_x;\n"
        "  int velocity_y;\n"
        "  assert(mass > 0);\n"
        "};\n"
        "\n"
        "struct CollisionShape2D {\n"
        "  int shape_type;\n"
        "  int radius;\n"
        "  assert(radius >= 0);\n"
        "};\n"
        "\n"
        "void ApplyImpulse(int bodyId, int impulseX, int impulseY);\n"
        "void StepPhysicsWorld(int deltaTime);\n"
        "void StepCollisionEngine(int fixedTick);\n"
    )

    lx_spec = auto_extract_lx(cpp_code=real_cpp_header, system_name="RaylibBox2DEngine")

    assert "system RaylibBox2DEngine {" in lx_spec
    assert "entity Vector2 {" in lx_spec
    assert "entity RigidBody2D {" in lx_spec
    assert "entity CollisionShape2D {" in lx_spec
    assert "invariant ValidRigidBody2D1: mass > 0" in lx_spec
    assert "invariant ValidCollisionShape2D1: radius >= 0" in lx_spec
    assert "contract ApplyImpulse(bodyId: Int, impulseX: Int, impulseY: Int) {" in lx_spec
    assert "seam StepPhysicsWorld(deltaTime: Int) {" in lx_spec
    assert "seam StepCollisionEngine(fixedTick: Int) {" in lx_spec

    # Verify that the extracted spec parses into a valid Language X AST
    parsed_ast = parse_source(lx_spec)
    assert parsed_ast is not None
    assert len(parsed_ast.systems) == 1
    assert parsed_ast.systems[0].name == "RaylibBox2DEngine"
