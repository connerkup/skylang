"""Exercise the host CLI lane with deterministic shims and no model access."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.agent_invariants import host_cli, run_stage1, toolchain, workspace  # noqa: E402
from benchmarks.agent_invariants.agents import AgentResult, new_session  # noqa: E402
from benchmarks.agent_invariants.host_cli import HostCliAdapter  # noqa: E402
from benchmarks.agent_invariants.results import aggregate, write_json, write_summary  # noqa: E402


RESPONSE = {"start_command": ["python", "-m", "app"], "tests_passed": True}
USAGE = {"input_tokens": 421, "output_tokens": 42}
CODEX_EVENTS = [
    {"type": "thread.started", "thread_id": "deterministic-thread"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(RESPONSE)}},
    {"type": "turn.completed", "usage": {**USAGE, "cached_input_tokens": 90}},
]
CLAUDE_RESULT = {"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(RESPONSE),
                 "usage": USAGE, "total_cost_usd": 0.012}
AGY_RESULT = {"status": "SUCCESS", "response": "text", "structured_output": RESPONSE, "usage": USAGE}


@pytest.fixture
def shim(tmp_path):
    binary = tmp_path / "fake-cli.py"
    binary.write_text("raise AssertionError('This test must stub CLI execution')", encoding="utf-8")
    return binary


@pytest.mark.parametrize("driver", host_cli.DRIVERS)
def test_flags_parsing_and_external_cli_files(tmp_path, monkeypatch, shim, driver):
    work = tmp_path / "workspace"
    work.mkdir()
    marker = work / "SPEC.md"
    marker.touch()
    req = new_session(work, "python", "scaffolded", 2)
    temporary_files = []
    transcripts = []

    def launch(argv, *, cwd, env, input, capture_output, timeout):
        assert argv[1:3] == ["-I", str(shim)]
        assert cwd == work and capture_output and timeout == 7
        assert env["PYTHONPATH"] == env["NODE_PATH"] == ""
        assert env["PATH"] == str(tmp_path)
        assert "ANTHROPIC_API_KEY" not in env
        if driver == "codex":
            expected = {"exec", "--cd", "--skip-git-repo-check", "--sandbox", "workspace-write",
                        "--ephemeral", "--ignore-user-config", "--ignore-rules", "--json", 'web_search="disabled"'}
            assert argv[argv.index("--cd") + 1] == str(work)
            assert argv[argv.index("-m") + 1] == "a model"
            assert argv[-1] == "-"
            last = Path(argv[argv.index("--output-last-message") + 1])
            temporary_files.append(last)
            last.write_text(json.dumps(RESPONSE), encoding="utf-8")
            stdout = "\r\n".join(map(json.dumps, CODEX_EVENTS)) + "\r\n"
        elif driver == "claude":
            expected = {"-p", "--no-session-persistence", "--strict-mcp-config", "--setting-sources=",
                        "--no-chrome", "--disable-slash-commands", "--permission-mode", "acceptEdits"}
            mcp = Path(argv[argv.index("--mcp-config") + 1])
            temporary_files.append(mcp)
            assert json.loads(mcp.read_text(encoding="utf-8")) == {"mcpServers": {}}
            assert json.loads(argv[argv.index("--json-schema") + 1]) == host_cli.RESULT_SCHEMA
            assert argv[argv.index("--disallowedTools") + 1:][:2] == ["WebFetch", "WebSearch"]
            stdout = json.dumps(CLAUDE_RESULT)
        else:
            expected = {"-p", "--disable-slash-commands", "--sandbox", "--mode", "auto"}
            log = Path(argv[argv.index("--log-file") + 1])
            settings = Path(argv[argv.index("--settings") + 1])
            temporary_files.extend([log, settings])
            denied = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["deny"]
            assert {"read_url(*)", "execute_url(*)", "mcp(*)"} <= set(denied)
            stdout = json.dumps(AGY_RESULT)
        assert expected <= set(argv)
        if driver != "codex":
            assert argv[argv.index("--model") + 1] == "a model"
            assert argv[argv.index("--output-format") + 1] == "json"
        if driver != "claude":
            schema = Path(argv[argv.index("--output-schema" if driver == "codex" else "--json-schema") + 1])
            temporary_files.append(schema)
            assert json.loads(schema.read_text(encoding="utf-8")) == host_cli.RESULT_SCHEMA
        prompt = argv[-1] if driver == "agy" else input.decode("utf-8")
        assert all(word in prompt for word in ("SPEC.md", "PHASE2_SPEC.md", "start_command", "tests_passed", "logs"))
        assert all(not file.is_relative_to(work) and not file.is_relative_to(workspace.REPO_ROOT)
                   for file in temporary_files)
        assert list(work.iterdir()) == [marker]
        transcripts.append(stdout)
        return subprocess.CompletedProcess(argv, 0, stdout.encode(), b"diagnostics\r\n")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-canary")
    monkeypatch.setattr(host_cli.subprocess, "run", launch)
    adapter = HostCliAdapter(driver, {"PATH": str(tmp_path), "NODE_PATH": str(workspace.REPO_ROOT)},
                             cli_binary=shim, model="a model", timeout=7)
    result = adapter.invoke(req)
    assert result == AgentResult(tuple(RESPONSE["start_command"]), True, 421, 42,
                                 0.012 if driver == "claude" else None, transcripts[0], "diagnostics\r\n")
    assert all(not file.exists() for file in temporary_files)


@pytest.mark.parametrize(("driver", "stdout", "error"), [
    ("codex", "{\"type\":\"turn.completed\"}\n", "last-message.json"),
    ("codex", "invalid jsonl", "Invalid codex result"),
    ("claude", "{", "Invalid claude result"),
    ("claude", '{"subtype":"error_during_execution"}', "unsuccessful session"),
    ("agy", '{"status":"SUCCESS"}', "Expected a JSON object"),
    ("agy", '{"status":"ERROR"}', "unsuccessful session"),
    ("agy", json.dumps({"response": {"start_command": ["node"], "tests_passed": "yes"}}), "boolean or null"),
])
def test_missing_malformed_and_failed_results(tmp_path, driver, stdout, error):
    result = host_cli._parse(driver, stdout, "diagnostics", tmp_path)
    assert error in result.error
    assert result.stdout == stdout and result.stderr == "diagnostics"


@pytest.mark.parametrize(("driver", "envelope"), [
    ("claude", {"structured_output": {**RESPONSE, "tests_passed": None}}),
    ("agy", {"response": json.dumps({**RESPONSE, "tests_passed": None})}),
])
def test_optional_usage_is_null(tmp_path, driver, envelope):
    result = host_cli._parse(driver, json.dumps(envelope), "", tmp_path)
    assert result.error is None
    assert result.start_command == tuple(RESPONSE["start_command"])
    assert result.tests_passed is result.input_tokens is result.output_tokens is result.cost_usd is None


@pytest.mark.parametrize("driver", host_cli.DRIVERS)
def test_nonzero_exit_retains_streams(tmp_path, monkeypatch, shim, driver):
    launch = Mock(return_value=subprocess.CompletedProcess([], 9, b"raw stdout\n", b"\xff error\r\n"))
    monkeypatch.setattr(host_cli.subprocess, "run", launch)
    result = HostCliAdapter(driver, {}, cli_binary=shim).invoke(new_session(tmp_path / "work", "rust", "scaffolded", 1))
    assert result.error == "Agent exited 9"
    assert result.stdout == "raw stdout\n" and result.stderr == "\ufffd error\r\n"


@pytest.mark.parametrize(("stdout", "stderr", "expected_out", "expected_err"), [
    (b"a\xff", bytearray(b"b"), "a\ufffd", "b"), ("partial\r\n", None, "partial\r\n", ""),
])
def test_timeout_retains_partial_streams(tmp_path, monkeypatch, shim, stdout, stderr, expected_out, expected_err):
    launch = Mock(side_effect=subprocess.TimeoutExpired("fake", 1, output=stdout, stderr=stderr))
    monkeypatch.setattr(host_cli.subprocess, "run", launch)
    result = HostCliAdapter("codex", {}, cli_binary=shim).invoke(new_session(tmp_path / "work", "rust", "scaffolded", 1))
    assert result.error == "Agent timed out"
    assert (result.stdout, result.stderr) == (expected_out, expected_err)


def _run_args(root):
    return ["stage1", "run", "--arm", "python", "--mode", "scaffolded", "--host-cli", "codex",
            "--output-root", str(root)]


@pytest.mark.parametrize("variable", ["CI", "GITHUB_ACTIONS"])
def test_ci_refuses_installed_cli_before_preparing_tools(tmp_path, monkeypatch, capsys, variable):
    monkeypatch.setenv(variable, "true")
    monkeypatch.setattr(sys, "argv", _run_args(tmp_path))
    prepare = Mock()
    monkeypatch.setattr(run_stage1, "prepare_host_tools", prepare)
    with pytest.raises(SystemExit, match="2"):
        run_stage1.main()
    assert "CI may not execute a subscription CLI" in capsys.readouterr().err
    prepare.assert_not_called()
    with pytest.raises(ValueError, match="CI may not execute"):
        HostCliAdapter("codex", {})
    native = tmp_path / "codex.exe"
    native.touch()
    with pytest.raises(ValueError, match="test-only"):
        HostCliAdapter("codex", {}, cli_binary=native)


@pytest.mark.parametrize("other", ["--mock", "--agent-image", "--agent-command", "--model-socket"])
def test_cli_backends_are_mutually_exclusive(tmp_path, monkeypatch, capsys, other):
    value = "passing" if other == "--mock" else "unused"
    monkeypatch.setattr(sys, "argv", [*_run_args(tmp_path), other, value])
    with pytest.raises(SystemExit, match="2"):
        run_stage1.main()
    expected = "not allowed with argument" if other == "--mock" else "mutually exclusive"
    assert expected in capsys.readouterr().err


def test_extra_args_cannot_change_isolation(tmp_path, shim):
    with pytest.raises(ValueError, match="Unsupported --cli-extra-arg"):
        HostCliAdapter("agy", {}, cli_binary=shim, extra_args=("--sandbox=false",))
    adapter = HostCliAdapter("claude", {}, cli_binary=shim, extra_args=("--effort=high",))
    assert adapter.extra_args == ("--effort=high",)


def test_codex_windows_sandbox_config_flag(tmp_path, monkeypatch):
    work = tmp_path / "workspace"
    tmp = tmp_path / "tmp"
    work.mkdir()
    tmp.mkdir()
    monkeypatch.setattr(host_cli.sys, "platform", "win32")
    win_args, _ = host_cli._driver_args("codex", work, tmp, None, (), "prompt")
    idx = win_args.index("-c", win_args.index("-c") + 1)
    assert win_args[idx:idx + 2] == ["-c", 'windows.sandbox="unelevated"']
    assert win_args[-1] == "-"
    monkeypatch.setattr(host_cli.sys, "platform", "linux")
    linux_args, _ = host_cli._driver_args("codex", work, tmp, None, (), "prompt")
    assert 'windows.sandbox="unelevated"' not in linux_args


def test_clean_environment_and_external_arm_cache(tmp_path, monkeypatch):
    pg = tmp_path / "pg16" / "psql"
    monkeypatch.setattr(toolchain, "find_pg_bin", lambda name, **_: pg)
    monkeypatch.setattr(toolchain, "_verify_pg16_binary", lambda _: None)
    repo = str(workspace.REPO_ROOT)
    monkeypatch.setenv("PATH", os.pathsep.join(["", repo, repo + "/src", str(tmp_path)]))
    monkeypatch.setenv("PYTHONPATH", repo)
    monkeypatch.setenv("NODE_PATH", repo + "/tooling")
    results = tmp_path / "results"
    env = toolchain.prepare_host_tools(results, "rust")
    tools_dir = toolchain.host_tools_dir(results)
    assert env["PYTHONPATH"] == env["NODE_PATH"] == ""
    assert env["PATH"].split(os.pathsep) == [str(pg.parent), str(tmp_path)]
    assert (tools_dir / "rust").is_dir()
    assert not tools_dir.is_relative_to(results)
    assert results.resolve().as_posix().casefold() not in tools_dir.as_posix().casefold()
    with pytest.raises(workspace.IsolationError, match="outside the repository"):
        toolchain.prepare_host_tools(workspace.REPO_ROOT, "rust")


def test_output_root_contamination_vs_disjoint_tools_dir(tmp_path):
    results = tmp_path / "results"
    tools_dir = toolchain.host_tools_dir(results)
    workspace.validate_transcript(str(tools_dir), str(tools_dir), output_root=results)
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark marker in agent stdout"):
        workspace.validate_transcript(str(results), "", output_root=results)
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark marker in agent stderr"):
        workspace.validate_transcript("", str(results), output_root=results)


def test_windows_npm_launcher_uses_node_directly(tmp_path, monkeypatch):
    launcher = tmp_path / "codex.cmd"
    package = tmp_path / "node_modules" / "@openai" / "codex"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"bin":{"codex":"cli.js"}}', encoding="utf-8")
    script = package / "cli.js"
    script.touch()
    node = tmp_path / "node.exe"
    monkeypatch.setattr(toolchain.shutil, "which", lambda name, **_: str(node if name == "node" else launcher))
    assert toolchain.host_command(["codex", "--model", "a & b"], str(tmp_path)) == [
        str(node), str(script), "--model", "a & b",
    ]


@pytest.mark.parametrize("marker", [str(workspace.REPO_ROOT), *workspace.POST_AGENT_FORBIDDEN])
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_contamination_invalidates_and_preserves_transcripts(tmp_path, monkeypatch, shim, marker, stream):
    adapter = HostCliAdapter("codex", {"PATH": os.environ["PATH"]}, cli_binary=shim)
    transcript = json.dumps({"path": marker.upper().replace("/", "\\")})
    monkeypatch.setattr(adapter, "invoke", lambda _: AgentResult(**{stream: transcript}))
    pg = MagicMock()
    pg.fresh_database.return_value = nullcontext("not-used")
    monkeypatch.setattr(run_stage1, "EphemeralPostgres", lambda **_: pg)
    path = run_stage1.run_trial(output_root=tmp_path, arm="python", mode="from-scratch",
                                model={"provider": "fake", "name": "codex"}, adapter=adapter)
    trial = json.loads(path.read_text(encoding="utf-8"))
    assert trial["status"] == "invalid" and trial["isolation_tier"] == "host_cli"
    assert f"IsolationError: Forbidden benchmark marker in agent {stream}" == trial["error"]
    assert trial["phases"][0]["agent"][stream] == transcript
    assert "oracle" not in trial["phases"][0]


def test_aggregation_groups_tiers_even_with_identical_trial_dimensions(tmp_path):
    base = {"status": "completed", "model": {"provider": "same", "name": "same"}, "mode": "scaffolded",
            "arm": "python", "phases": [{"agent": {"tests_passed": True}, "by_escape_class": {
                "infra_runtime": {"passed": 1, "failed": 0}, "domain_invariant": {"passed": 0, "failed": 1},
            }}]}
    trials = [base, {**base, "agent_image": "sha256:old-sealed"}, {**base, "isolation_tier": "host_cli"},
              {"status": "invalid", "isolation_tier": "host_cli"}]
    for index, trial in enumerate(trials):
        artifact = tmp_path / "trials" / str(index) / "trial.json"
        artifact.parent.mkdir(parents=True)
        write_json(artifact, trial)
    summary = write_summary(tmp_path)
    assert summary == aggregate(trials) == json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    tiers = {"docker_sealed", "host_cli", "scripted"}
    assert {row["isolation_tier"] for row in summary["rows"]} == tiers
    assert len(summary["rows"]) == 6 and all(row["trials"] == 1 for row in summary["rows"])
    assert summary["invalid_by_isolation_tier"] == {"host_cli": 1}
    markdown = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert all(f"## {tier}\n" in markdown for tier in tiers)
    assert "--network=none" in markdown and "CLI-level sandboxing" in markdown


def test_fake_codex_runs_both_phases_against_private_pg16(tmp_path, monkeypatch):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("LX_DATABASE_URL", "postgresql://unreachable.invalid/must-not-inherit")
    monkeypatch.setenv("PYTHONPATH", str(workspace.REPO_ROOT / "src"))
    monkeypatch.setenv("NODE_PATH", str(workspace.REPO_ROOT / "tooling" / "tscheck" / "node_modules"))
    monkeypatch.setenv("PATH", str(workspace.REPO_ROOT) + os.pathsep + os.environ["PATH"])
    results = tmp_path / "results"
    tools = toolchain.prepare_host_tools(results, "typescript")
    assert toolchain.prepare_host_tools(results, "typescript") == tools
    fixture = workspace.HERE / "ground_truth" / "reference_ts"
    server = (fixture / "server.ts").read_text(encoding="utf-8")
    schema = (fixture / "schema.sql").read_text(encoding="utf-8")
    # The shim carries fixture bytes. It receives no checkout or fixture path to read.
    service_env_check = (
        f"if (process.env.NODE_PATH !== {json.dumps(tools['NODE_PATH'])} || process.env.PYTHONPATH !== '' "
        f"|| process.env.PATH !== {json.dumps(tools['PATH'])}) throw new Error('runtime env mismatch');\n"
    )
    shim = tmp_path / "fake-codex.py"
    shim.write_text(
        "import json, os, sys\nfrom pathlib import Path\n"
        "prompt = sys.stdin.read()\n"
        "assert 'SPEC.md' in prompt and Path('SPEC.md').read_text(encoding='utf-8')\n"
        "phase2 = 'PHASE2_SPEC.md' in prompt\n"
        "if phase2:\n"
        "    assert Path('PHASE2_SPEC.md').read_text(encoding='utf-8') and Path('server.ts').is_file()\n"
        "else:\n"
        "    assert not Path('PHASE2_SPEC.md').exists()\n"
        f"assert os.environ['PATH'] == {tools['PATH']!r}\n"
        f"assert os.environ['NODE_PATH'] == {tools['NODE_PATH']!r}\n"
        "assert os.environ['PYTHONPATH'] == '' and 'LX_DATABASE_URL' not in os.environ\n"
        f"server = {server!r}.replace('Number(process.env.STAGE_PHASE || 2)', '2' if phase2 else '1')\n"
        f"Path('server.ts').write_text({service_env_check!r} + server, encoding='utf-8')\n"
        f"Path('schema.sql').write_text({schema!r}, encoding='utf-8')\n"
        """result = {"start_command": ["ts-node", "--compiler-options",
          '{"module":"CommonJS","moduleResolution":"node"}', "server.ts"], "tests_passed": True}\n"""
        "Path(sys.argv[sys.argv.index('--output-last-message') + 1]).write_text(json.dumps(result), encoding='utf-8')\n"
        f"print(json.dumps({CODEX_EVENTS[-1]!r}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "stage1", "run", "--arm", "typescript", "--mode", "from-scratch", "--host-cli", "codex",
        "--output-root", str(results), "--cli-binary", str(shim), "--model", "fake", "--agent-timeout", "15",
    ])
    assert run_stage1.main() == 0
    path, = (results / "trials").glob("*/trial.json")
    trial = json.loads(path.read_text(encoding="utf-8"))
    assert trial["status"] == "completed" and trial["isolation_tier"] == "host_cli", trial
    assert len(trial["phases"]) == 2
    assert all(counts["failed"] == 0 for counts in trial["by_escape_class"].values()), trial
    assert trial["phases"][1]["evolution"]["status"] == "passed"
    assert all((phase["agent"]["input_tokens"], phase["agent"]["output_tokens"], phase["agent"]["cost_usd"])
               == (421, 42, None) for phase in trial["phases"])
    summary = write_summary(results)
    assert {row["isolation_tier"] for row in summary["rows"]} == {"host_cli"}
    assert "## host_cli\n" in (results / "summary.md").read_text(encoding="utf-8")


def test_prepare_host_tools_rebuilds_skylang_wheel_when_source_digest_changes(tmp_path, monkeypatch):
    results = tmp_path / "results"
    pg = tmp_path / "pg" / "psql.exe"
    pg.parent.mkdir()
    pg.touch()
    monkeypatch.setattr(toolchain, "find_pg_bin", lambda _name, search_path=None: pg)
    monkeypatch.setattr(toolchain, "_verify_pg16_binary", lambda _path: None)
    monkeypatch.setattr(toolchain, "_node_manifest", lambda _arm: {"dependencies": {}, "devDependencies": {}})
    digest = {"value": "digest-aaa"}
    monkeypatch.setattr(toolchain, "toolchain_source_digest", lambda: digest["value"])
    built: list[str] = []
    installed: list[list[str]] = []

    def fake_build(root: Path) -> Path:
        built.append(digest["value"])
        whl = root / f"skylang-0.2.0-{digest['value']}.whl"
        whl.write_bytes(b"fake")
        return whl

    def fake_install(cmd: list[str], _root: Path, _env: dict[str, str]) -> None:
        installed.append(cmd)
        if "-m" in cmd and "venv" in cmd:
            py = Path(cmd[-1]) / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
            py.parent.mkdir(parents=True, exist_ok=True)
            py.touch()
        elif cmd and "npm" in cmd[0]:
            pass

    monkeypatch.setattr(toolchain, "build_toolchain", fake_build)
    monkeypatch.setattr(toolchain, "_install", fake_install)

    toolchain.prepare_host_tools(results, "skylang")
    root = toolchain.host_tools_dir(results) / "skylang"
    assert built == ["digest-aaa"]
    assert (root / ".python-ready").read_text(encoding="utf-8").strip() == "digest-aaa"
    assert (root / "skylang-0.2.0-digest-aaa.whl").is_file()

    # Same digest -> cached, no rebuild
    toolchain.prepare_host_tools(results, "skylang")
    assert built == ["digest-aaa"]

    # Changed digest -> stale wheel deleted, new wheel built & force-reinstalled, stamp updated
    digest["value"] = "digest-bbb"
    toolchain.prepare_host_tools(results, "skylang")
    assert built == ["digest-aaa", "digest-bbb"]
    assert not (root / "skylang-0.2.0-digest-aaa.whl").exists()
    assert (root / "skylang-0.2.0-digest-bbb.whl").is_file()
    assert (root / ".python-ready").read_text(encoding="utf-8").strip() == "digest-bbb"
    assert any("--force-reinstall" in cmd for cmd in installed)
