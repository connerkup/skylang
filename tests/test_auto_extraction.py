"""Tests for automated Language X specification extraction from C++ game engines, SQL schemas, and HTML templates."""

from pathlib import Path
from skylang.loom.extractor import auto_extract_lx
from skylang.loom.parser import parse_source


def test_auto_extract_from_sql_and_html(tmp_path: Path):
    sql_schema = (
        "CREATE TABLE users (\n"
        "  id UUID PRIMARY KEY,\n"
        "  username VARCHAR(255),\n"
        "  balance INT CHECK (balance >= 0)\n"
        ");\n"
        "CREATE TABLE products (\n"
        "  id UUID PRIMARY KEY,\n"
        "  title VARCHAR(255),\n"
        "  price DECIMAL CHECK (price > 0)\n"
        ");\n"
    )
    html_file = tmp_path / "index.html"
    html_file.write_text(
        "<!DOCTYPE html><html><body>\n"
        '<input name="username" type="text" />\n'
        '<button id="submitBtn">Submit</button>\n'
        "</body></html>",
        encoding="utf-8",
    )

    lx_spec = auto_extract_lx(sql_ddl=sql_schema, html_path=html_file, system_name="ExtractedShop")

    assert "system ExtractedShop {" in lx_spec
    assert "entity User {" in lx_spec
    assert "entity Product {" in lx_spec
    assert "invariant ValidBalance: balance >= 0" in lx_spec
    assert "surface Web: Html" in lx_spec
    assert "view WebView binds WebViewInputs" in lx_spec

    parsed_ast = parse_source(lx_spec)
    assert parsed_ast is not None
    assert len(parsed_ast.systems) == 1


def test_auto_extract_from_cpp_game_engine():
    cpp_game_header = (
        "struct Player {\n"
        "  int id;\n"
        "  int health;\n"
        "  int score;\n"
        "  assert(health >= 0);\n"
        "  assert(score >= 0);\n"
        "};\n"
        "struct Enemy {\n"
        "  int id;\n"
        "  int hp;\n"
        "  assert(hp >= 0);\n"
        "};\n"
        "void FireLaser(int playerX, int playerY);\n"
        "void UpdateGameLoop(int deltaTime);\n"
    )

    lx_spec = auto_extract_lx(cpp_code=cpp_game_header, system_name="ExtractedGameEngine")

    assert "system ExtractedGameEngine {" in lx_spec
    assert "entity Player {" in lx_spec
    assert "entity Enemy {" in lx_spec
    assert "invariant ValidPlayer1: health >= 0" in lx_spec
    assert "invariant ValidPlayer2: score >= 0" in lx_spec
    assert "contract FireLaser(playerX: Int, playerY: Int) {" in lx_spec
    assert "seam UpdateGameLoop(deltaTime: Int) {" in lx_spec

    # Verify that the automatically extracted game engine spec is 100% valid Language X syntax!
    parsed_ast = parse_source(lx_spec)
    assert parsed_ast is not None
    assert len(parsed_ast.systems) == 1
    assert parsed_ast.systems[0].name == "ExtractedGameEngine"
