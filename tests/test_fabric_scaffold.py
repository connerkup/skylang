"""Scaffold fabrics through the CLI and MCP."""

import json
import shutil

import pytest

from skylang.cli import main
from skylang.mcp.server import McpServer


@pytest.fixture
def project(tmp_path, capsys):
    root = tmp_path / "starter"
    assert main(["init", str(root)]) == 0
    capsys.readouterr()
    return root


@pytest.mark.parametrize("lang", ["python", "typescript", "rust"])
@pytest.mark.parametrize("effect", [False, True], ids=["pure", "effect"])
def test_scaffold_check_and_build(project, capsys, lang, effect):
    if lang == "rust" and not shutil.which("cargo"):
        pytest.skip("cargo is required for Rust fabric scaffolding test")
    loom = project / "main.lx"
    original = loom.read_bytes()
    args = ["fabric", "new", "Echo", "--lang", lang, "--fn", "echo", "--dir", str(project)]
    if effect:
        args += ["--effect", "--json"]
    assert main(args) == 0
    output = capsys.readouterr().out
    assert loom.read_bytes() == original

    if effect:
        payload = json.loads(output)
        assert set(payload) == {"files", "lx_snippet", "workflow_snippet"}
        assert "effect fn echo" in payload["lx_snippet"]
        assert "call Echo.echo(value: value)" in payload["workflow_snippet"]
        for path in payload["files"]:
            assert (project / path).is_file()
        snippets = payload["lx_snippet"] + "\n\n" + payload["workflow_snippet"]
    else:
        snippets = output.split("Add inside your Loom system:\n\n")[1]
        assert "fn echo" in snippets
        assert "effect fn" not in snippets

    with loom.open("a", encoding="utf-8") as source:
        source.write("\n" + snippets + "\n")
    assert main(["check", str(project), "--json"]) == 0, capsys.readouterr()
    capsys.readouterr()
    assert main(["build", str(project), "--out", str(project / "dist"), "--json"]) == 0, capsys.readouterr()


def _mcp_request(server, method, params=None):
    return server.handle_request({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})["result"]


def test_mcp_scaffold(project, capsys):
    server = McpServer(workspace_root=project.parent)
    tools = _mcp_request(server, "tools/list")["tools"]
    assert any(tool["name"] == "fabric_scaffold" for tool in tools)
    args = {"name": "Echo", "lang": "python", "effect": True, "dir": project.name}
    params = {"name": "fabric_scaffold", "arguments": args}
    result = _mcp_request(server, "tools/call", params)
    assert not result["isError"]
    payload = result["structuredContent"]
    assert json.loads(result["content"][0]["text"]) == payload
    assert set(payload) == {"files", "lx_snippet", "workflow_snippet"}
    assert all((project / path).is_file() for path in payload["files"])
    assert "effect fn run" in payload["lx_snippet"]
    assert "call Echo.run(value: value)" in payload["workflow_snippet"]

    args["dir"] = ".."
    escaped = _mcp_request(server, "tools/call", params)
    assert escaped["isError"]
    assert "escapes configured workspace root" in escaped["content"][0]["text"]

    assert main(["fabric", "new", "Echo", "--lang", "python", "--dir", str(project)]) == 2
    assert "refusing to overwrite" in capsys.readouterr().err


def test_scaffold_rejects_redirected_output(project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (project / "fabrics").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlinks unavailable: {exc}")

    server = McpServer(workspace_root=project)
    result = _mcp_request(server, "tools/call", {
        "name": "fabric_scaffold",
        "arguments": {"name": "Echo", "lang": "python"},
    })
    assert result["isError"]
    assert "escapes project directory" in result["content"][0]["text"]
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("code", ["LXF001", "LXF003"])
def test_scaffold_repair_hint(project, capsys, code):
    assert main(["fabric", "new", "Echo", "--lang", "python", "--effect", "--dir", str(project), "--json"]) == 0
    snippet = json.loads(capsys.readouterr().out)["lx_snippet"]
    contract = """
  contract Invalid(value: Int):
    guarantee: Atomic
    let bad = Echo.run(value)
"""
    if code == "LXF001":
        snippet = snippet.replace('.py":', '.py" unknown 1:')
        contract = ""
    with (project / "main.lx").open("a", encoding="utf-8") as source:
        source.write("\n" + snippet + "\n" + contract)
    assert main(["check", str(project), "--json"]) == 2
    repair = json.loads(capsys.readouterr().out)["repair"]
    assert repair["schema"] == "skylang.repair.v1"
    item = next(i for i in repair["items"] if i["code"] == code)
    expected = "use manifest or one of" if code == "LXF001" else "s: call Echo.run("
    assert expected in item["hint"]
