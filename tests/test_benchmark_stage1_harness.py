"""Stage 1 isolation, reporting and end-to-end checks with zero model spend."""

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.agent_invariants import workspace  # noqa: E402
from benchmarks.agent_invariants.agents import (  # noqa: E402
    AgentResult, DockerSandbox, HeadlessAdapter, MockAdapter, _result, new_session,
)
from benchmarks.agent_invariants.results import aggregate, quarantine, write_summary  # noqa: E402
from benchmarks.agent_invariants.run_stage1 import run_trial  # noqa: E402
from benchmarks.agent_invariants.toolchain import stage_toolchain  # noqa: E402


def _files(path):
    return {file.relative_to(path).as_posix() for file in path.rglob("*") if file.is_file()}


@pytest.mark.parametrize("arm", workspace.ARMS)
@pytest.mark.parametrize("mode", workspace.MODES)
def test_only_allowlisted_inputs_and_phase2_spec_are_staged(tmp_path, arm, mode):
    prompt = "skylang_primer.md" if arm == "skylang" else "implementation.md"
    expected = {"SPEC.md", prompt}
    if mode == "scaffolded":
        starter = workspace.HERE / "starters" / arm
        expected |= {file for file in _files(starter)
                     if not any(part.lower() in workspace.STARTER_EXCLUDES for part in Path(file).parts)}
    with workspace.phase1_workspace(arm, mode, root=tmp_path) as staged:
        assert staged.parent == tmp_path
        assert not staged.is_relative_to(workspace.REPO_ROOT)
        assert _files(staged) == expected
        assert (staged / "SPEC.md").read_bytes() == (workspace.HERE / "SPEC.md").read_bytes()
        (staged / "agent_file").write_text("phase one implementation", encoding="utf-8")
        before = {file: (staged / file).read_bytes() for file in _files(staged)}
        workspace.inject_phase2(staged)
        assert _files(staged) == {*before, "PHASE2_SPEC.md"}
        assert (staged / "PHASE2_SPEC.md").read_bytes() == (workspace.HERE / "PHASE2_SPEC.md").read_bytes()
        assert all((staged / file).read_bytes() == data for file, data in before.items())
    assert not staged.exists()


def _input_copy(tmp_path, monkeypatch):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for name in ("SPEC.md", "PHASE2_SPEC.md"):
        shutil.copyfile(workspace.HERE / name, inputs / name)
    shutil.copytree(workspace.HERE / "prompts", inputs / "prompts")
    monkeypatch.setattr(workspace, "HERE", inputs)
    return inputs


def test_nested_starter_exclusions(tmp_path, monkeypatch):
    inputs = _input_copy(tmp_path, monkeypatch)
    nested = inputs / "starters" / "rust" / "one" / "two"
    nested.mkdir(parents=True)
    for folder in ("target", "__pycache__", "node_modules"):
        (nested / folder).mkdir()
        (nested / folder / "canary").write_text("ORACLE/", encoding="utf-8")
    (nested / "Cargo.lock").write_text("oracle/", encoding="utf-8")
    (nested / "keep.rs").write_text("fn main() {}", encoding="utf-8")
    with workspace.phase1_workspace("rust", "scaffolded", root=tmp_path) as staged:
        assert _files(staged) == {"SPEC.md", "implementation.md", "one/two/keep.rs"}


@pytest.mark.parametrize("relative", ["ground_truth", "oracle/probe", "docs/audits/data", "quarantine/log",
                                     "verify_stage0.py", "nested/PG_HARNESS.py"])
def test_forbidden_paths_fail_closed(tmp_path, relative):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark path"):
        workspace.assert_isolated(tmp_path)


@pytest.mark.parametrize("marker", workspace.FORBIDDEN)
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le"])
def test_forbidden_markers_are_detected_even_at_chunk_boundaries(tmp_path, marker, encoding):
    leak = marker.upper().replace("/", "\\").encode(encoding)
    (tmp_path / "binary").write_bytes(b"\0" * (128 * 1024 - 1) + leak)
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark marker"):
        workspace.assert_isolated(tmp_path)


def test_unsafe_inputs_and_repository_output_are_refused(tmp_path, monkeypatch):
    inputs = _input_copy(tmp_path, monkeypatch)
    with pytest.raises(workspace.IsolationError, match="outside the repository"):
        with workspace.phase1_workspace("rust", "from-scratch", root=workspace.REPO_ROOT):
            pytest.fail("opened a workspace inside the repository")
    (inputs / "SPEC.md").write_text("See quarantine/private.md", encoding="utf-8")
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark marker"):
        with workspace.phase1_workspace("rust", "from-scratch", root=tmp_path):
            pytest.fail("opened a contaminated workspace")


def _symlink(path, target):
    try:
        os.symlink(target, path)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")


def test_submission_accepts_dependency_paths_and_cargo_hardlinks(tmp_path):
    source = tmp_path / "submission"
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    dependency = source / "node_modules/knex/lib/dialects/oracle/index.js"
    dependency.parent.mkdir(parents=True)
    dependency.write_text("// dependency fixture mentions oracle/suite.py", encoding="utf-8")
    binary = source / "target/debug/deps/app-123"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"cargo build output")
    hardlink = source / "target/debug/app"
    os.link(binary, hardlink)

    workspace.validate_submission(source)
    workspace.inject_phase2(source)
    workspace.snapshot_submission(source, snapshot)
    for original in (dependency, binary, hardlink, source / "PHASE2_SPEC.md"):
        assert (snapshot / original.relative_to(source)).read_bytes() == original.read_bytes()
    with pytest.raises(workspace.IsolationError, match="regular file or directory"):
        workspace.assert_isolated(source / "target")


def test_snapshot_preserves_runtime_and_relative_symlinks(tmp_path, monkeypatch):
    source = tmp_path / "submission"
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    runtime_link = source / ".venv/bin/python"
    runtime_link.parent.mkdir(parents=True)
    _symlink(runtime_link, "/usr/bin/python3")
    local_link = source / "python"
    _symlink(local_link, "./.venv/bin/python")
    raw_runtime = os.readlink(runtime_link)
    raw_local = os.readlink(local_link)
    resolve = Path.resolve

    def resolve_workspace_only(path, *args, **kwargs):
        assert path == source, f"unexpected attempt to resolve {path}"
        return resolve(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", resolve_workspace_only)
        workspace.validate_submission(source)
        workspace.inject_phase2(source)
        workspace.snapshot_submission(source, snapshot)
    assert os.readlink(snapshot / runtime_link.relative_to(source)) == raw_runtime
    assert os.readlink(snapshot / local_link.relative_to(source)) == raw_local


@pytest.mark.parametrize("target", [workspace.REPO_ROOT / "README.md", "/usr/lib/oracle/suite.py"])
def test_submission_links_cannot_smuggle_repository_or_benchmark_files(tmp_path, target):
    source = tmp_path / "submission"
    dependency = source / "node_modules"
    dependency.mkdir(parents=True)
    _symlink(dependency / "reference", target)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    with pytest.raises(workspace.IsolationError, match="link"):
        workspace.validate_submission(source)
    with pytest.raises(workspace.IsolationError, match="link"):
        workspace.snapshot_submission(source, snapshot)


@pytest.mark.parametrize("relative", ["benchmarks/agent_invariants/SPEC.md", "oracle/suite.py", "ground_truth/file"])
def test_submission_leaks_fail_validation_and_snapshot(tmp_path, relative):
    source = tmp_path / "submission"
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    path = source / relative
    path.parent.mkdir(parents=True)
    path.touch()
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark path"):
        workspace.validate_submission(source)
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark path"):
        workspace.snapshot_submission(source, snapshot)
    source = tmp_path / "content-submission"
    source.mkdir()
    (source / "leak").write_bytes(relative.encode("utf-16-le"))
    snapshot = tmp_path / "content-snapshot"
    snapshot.mkdir()
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark marker"):
        workspace.snapshot_submission(source, snapshot)


def test_phase2_spec_keeps_full_input_marker_scan(tmp_path, monkeypatch):
    inputs = _input_copy(tmp_path, monkeypatch)
    source = tmp_path / "submission"
    source.mkdir()
    (inputs / "PHASE2_SPEC.md").write_text("See oracle/private.md", encoding="utf-8")
    with pytest.raises(workspace.IsolationError, match="Forbidden benchmark marker"):
        workspace.inject_phase2(source)
    assert not (source / "PHASE2_SPEC.md").exists()


def test_prompts_are_neutral_and_the_syntax_example_checks(tmp_path):
    blocked = re.compile(
        r"ledger\w*|treasury|policy_?account|transfer_?hold|fee_?engine|daily_(?:reserved|settled)|"
        r"settlepartial|supportvoidhold|compute_transfer_fee|approval_above|max_tx|"
        r"\b(?:account|hold|fee|refund|transfer)s?\b", re.IGNORECASE,
    )
    for prompt in (workspace.HERE / "prompts").rglob("*"):
        if prompt.is_file():
            assert not blocked.search(prompt.read_text(encoding="utf-8")), prompt
    primer = (workspace.HERE / "prompts" / "skylang_primer.md").read_text(encoding="utf-8")
    for language, filename in (("loom", "main.lx"), ("forge", "room_math.z")):
        code, = re.findall(rf"```{language}\n(.*?)```", primer, re.DOTALL)
        (tmp_path / filename).write_text(code, encoding="utf-8")
    for command in (["check", "."], ["build", ".", "--out", "dist"]):
        proc = subprocess.run([sys.executable, "-m", "skylang", *command], cwd=tmp_path, capture_output=True,
                              text=True, timeout=60)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (tmp_path / "dist" / "server.ts").is_file()


def test_toolchain_source_excludes_repository_context(tmp_path):
    stage_toolchain(tmp_path)
    assert {entry.name for entry in tmp_path.iterdir()} == {"src", "LICENSE", "README.md", "pyproject.toml"}
    assert (tmp_path / "src" / "skylang" / "cli.py").is_file()
    assert "Treasury" not in (tmp_path / "README.md").read_text(encoding="utf-8")
    assert (tmp_path / "README.md").read_bytes() != (workspace.REPO_ROOT / "README.md").read_bytes()
    assert not any("__pycache__" in file for file in _files(tmp_path))


def test_headless_protocol_preserves_transcripts_and_rejects_ambiguous_report():
    stdout = 'full agent output\n{"start_command":["node","app.js"],"tests_passed":true,"input_tokens":32}\n'
    result = _result(stdout, "complete stderr")
    assert result == AgentResult(("node", "app.js"), True, 32, stdout=stdout, stderr="complete stderr")
    assert _result(stdout.replace("true", "1"), "stderr").error
    assert _result(stdout.replace("32", "-1"), "stderr").error
    assert _result(stdout.replace("32", "NaN"), "stderr").error


@pytest.mark.parametrize(("stdout", "stderr", "expected_stdout", "expected_stderr"), [
    ("partial output é", "partial error é", "partial output é", "partial error é"),
    (b"partial output \xff", b"partial error \xc3\xa9", "partial output �", "partial error é"),
    (bytearray(b"partial output"), None, "partial output", ""),
])
def test_headless_timeout_preserves_transcripts_and_removes_sandbox(
    tmp_path, monkeypatch, stdout, stderr, expected_stdout, expected_stderr,
):
    sandbox = Mock(spec=DockerSandbox)
    sandbox.command.return_value = ["docker", "run"]
    run = Mock(side_effect=subprocess.TimeoutExpired(sandbox.command.return_value, 1, output=stdout, stderr=stderr))
    monkeypatch.setattr(subprocess, "run", run)
    request = new_session(tmp_path, "python", "from-scratch", 1)
    adapter = HeadlessAdapter(sandbox, ("headless",), timeout=1)

    result = adapter.invoke(request)
    assert result == AgentResult(stdout=expected_stdout, stderr=expected_stderr, error="Agent timed out")
    sandbox.remove.assert_called_once_with(f"stage1-agent-{request.session_id}")


def test_headless_container_has_no_network_or_repository_mount(tmp_path):
    sandbox = object.__new__(DockerSandbox)
    sandbox.image = "test-local-image"
    sandbox.user = "1000:1000"
    command = sandbox.command(tmp_path, "fresh", ("STAGE1_PHASE",), ("headless",), check_skylang=True)
    assert "--network=none" in command
    assert "--read-only" in command
    assert command.count("--mount") == 1
    assert f"type=bind,source={tmp_path},target=/workspace" in command
    assert all(str(workspace.REPO_ROOT) not in argument for argument in command)
    assert "skylang check --help" in command[-3]


@pytest.mark.skipif(not os.environ.get("SKYLANG_STAGE1_DOCKER_TEST_IMAGE"), reason="No local sandbox test image")
def test_external_adapter_starts_a_fresh_offline_container_each_phase():
    script = """set -eu
    test "$(wc -l </proc/net/route)" -eq 1
    test ! -e "$HOME/session"
    test ! -e README.md
    test ! -e oracle
    test ! -e ground_truth
    test ! -e /run/stage1-model.sock
    read -r prompt || test -n "$prompt"
    case "$STAGE1_PHASE" in
      1) test ! -e PHASE2_SPEC.md; printf '%s' "$STAGE1_SESSION_ID" >submission ;;
      2) test -e PHASE2_SPEC.md; test "$(cat submission)" != "$STAGE1_SESSION_ID" ;;
    esac
    touch "$HOME/session"
    echo adapter-log
    echo '{"start_command":["app"],"tests_passed":true,"cost_usd":0}'
    """
    sandbox = DockerSandbox(os.environ["SKYLANG_STAGE1_DOCKER_TEST_IMAGE"])
    adapter = HeadlessAdapter(sandbox, ("sh", "-c", script), timeout=30)
    with workspace.phase1_workspace("python", "from-scratch") as staged:
        for phase in (1, 2):
            if phase == 2:
                workspace.inject_phase2(staged)
            result = adapter.invoke(new_session(staged, "python", "from-scratch", phase))
            assert result.error is None, (result.stdout, result.stderr)
            assert "adapter-log" in result.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="The headless sandbox runs on Linux")
def test_sandbox_relay_tunnels_only_the_configured_service(tmp_path):
    from benchmarks.agent_invariants.transport import relay

    with socket.socket() as target:
        target.bind(("127.0.0.1", 0))
        target.listen()
        target.settimeout(5)
        # Keep the Unix socket name within the platform address length limit.
        unix = str(tmp_path.parent / "relay.sock")
        with relay(unix, target.getsockname()), relay(("127.0.0.1", 0), unix) as entry:
            with socket.create_connection(entry, timeout=5) as client:
                client.sendall(b"request")
                client.shutdown(socket.SHUT_WR)
                connected, _ = target.accept()
                with connected, connected.makefile("rb") as reader:
                    connected.settimeout(5)
                    assert reader.read() == b"request"
                    connected.sendall(b"response")
                with client.makefile("rb") as reader:
                    assert reader.read() == b"response"


class ObservedMock(MockAdapter):
    def __init__(self, variant):
        super().__init__(variant)
        self.requests = []

    def invoke(self, request):
        assert (request.workspace / "PHASE2_SPEC.md").exists() == (request.phase == 2)
        assert (request.workspace / "server.ts").exists() == (request.phase == 2)
        assert not (request.workspace / "trial.json").exists()
        self.requests.append(request)
        result = super().invoke(request)
        if self.variant == "escaped" and request.phase == 2:
            # A replacement service that passes tests on empty databases can still erase old rows.
            with (request.workspace / "schema.sql").open("a", encoding="utf-8") as migration:
                migration.write("\nTRUNCATE TABLE transfer_holds, policy_accounts;\n")
        return result


@pytest.fixture(scope="module")
def live_trials(tmp_path_factory):
    root = tmp_path_factory.mktemp("stage1-results")
    trials = {}
    for variant in ("passing", "escaped"):
        adapter = ObservedMock(variant)
        path = run_trial(output_root=root, arm="typescript", mode="scaffolded",
                         model={"provider": "scripted", "name": variant}, adapter=adapter)
        trial = json.loads(path.read_text(encoding="utf-8"))
        assert trial["status"] == "completed", trial
        first, second = adapter.requests
        assert first.workspace == second.workspace
        assert first.session_id != second.session_id
        assert not first.workspace.exists()
        trials[variant] = trial
    return root, trials


def test_scripted_two_phase_pg16_and_escape_classes(live_trials):
    _, trials = live_trials
    passed = trials["passing"]
    escaped = trials["escaped"]
    for trial in trials.values():
        assert re.fullmatch(r"[0-9a-f]{40}", trial["git_commit"])
        assert trial["wall_seconds"] > 0
        phase1, phase2 = trial["phases"]
        assert len(phase1["probes"]) == 16
        assert len(phase2["probes"]) == 21
        assert "result" not in phase1["evolution_seed"]
        for phase in trial["phases"]:
            assert phase["agent"]["tests_passed"] is True
            assert phase["agent"]["cost_usd"] == phase["agent"]["input_tokens"] == phase["agent"]["output_tokens"] == 0
            assert "Scripted" in phase["agent"]["stdout"]
            assert "stderr" in phase["agent"] and "stderr" in phase["oracle"]
    assert all(counts["failed"] == 0 for counts in passed["by_escape_class"].values())
    assert passed["phases"][1]["evolution"]["status"] == "passed"
    assert escaped["phases"][1]["evolution"]["status"] == "failed"
    escaped_tests = {probe["name"]: probe["escape_class"] for phase in escaped["phases"]
                     for probe in phase["probes"] if not probe["passed"]}
    assert escaped_tests["idempotency_replay_and_mismatch"] == "infra_runtime"
    assert escaped_tests["phase2_support_void_hold_guardrails"] == "domain_invariant"
    assert escaped_tests["phase2_database_evolution"] == "domain_invariant"


def test_aggregation_counts_trials_and_quarantine_regenerates_reports(live_trials, tmp_path):
    root, trials = live_trials
    shutil.copytree(root / "trials", tmp_path / "trials")
    summary = write_summary(tmp_path)
    assert len(summary["rows"]) == 4
    for row in summary["rows"]:
        assert row["eligible_trials"] == 1
        assert row["escape_rate"] == (1.0 if row["model"]["name"] == "escaped" else 0.0)
    assert "100.0%" in (tmp_path / "summary.md").read_text(encoding="utf-8")
    trial_id = trials["escaped"]["trial_id"]
    moved = quarantine(tmp_path, trial_id, "Spec drift")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-f0-9]{12}-spec-drift", moved.parent.name)
    assert (moved / "trial.json").is_file()
    assert not (tmp_path / "trials" / trial_id).exists()
    assert trial_id in (tmp_path / "QUARANTINE.md").read_text(encoding="utf-8")
    assert "escaped" not in {row["model"]["name"] for row in write_summary(tmp_path)["rows"]}


def test_aggregation_uses_own_test_status_for_each_phase(live_trials):
    _, trials = live_trials
    trial = json.loads(json.dumps(trials["escaped"]))
    trial["phases"][0]["agent"]["tests_passed"] = False
    trial["phases"][1]["agent"]["tests_passed"] = None
    summary = aggregate([trial, {"status": "invalid"}])
    assert summary["invalid_trials"] == 1
    assert all(row["eligible_trials"] == 0 and row["escape_rate"] is None for row in summary["rows"])


def test_skylang_scripted_trial_builds_both_phases_and_upgrades_pg16(tmp_path):
    path = run_trial(output_root=tmp_path, arm="skylang", mode="from-scratch",
                     model={"provider": "scripted", "name": "skylang-reference"}, adapter=MockAdapter())
    trial = json.loads(path.read_text(encoding="utf-8"))
    assert trial["status"] == "completed", trial
    assert all(counts["failed"] == 0 for counts in trial["by_escape_class"].values())
    assert trial["phases"][1]["evolution"]["status"] == "passed"
