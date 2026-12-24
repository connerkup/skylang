"""Zero-spend checks for the UIVerify Stage 1 runner."""

import json
import os
import sys
from contextlib import nullcontext
from hashlib import sha256
from threading import Event

import pytest

from benchmarks.agent_invariants.workspace import REPO_ROOT
from benchmarks.uiverify import run_uiverify as runner
from benchmarks.uiverify.oracle import Driver, collect_uncaught_errors


def _stage1(monkeypatch, out, label, driver, *options):
    monkeypatch.setattr(sys, "argv", [
        "run_uiverify.py", "stage1", "--out", str(out), "--label", label, "--driver", driver, *options,
    ])
    return runner.main()


@pytest.mark.skipif(not os.environ.get("LX_DATABASE_URL"), reason="PostgreSQL 16 integration job required")
@pytest.mark.parametrize(("arm", "ticket"), [("react", "enumerated"), ("skylang", "product")])
def test_stage1_mock_trials(tmp_path, monkeypatch, arm, ticket):
    def unexpected_agent(**_):
        pytest.fail("Mock trials must never invoke an agent")

    monkeypatch.setattr(runner, "_invoke_agent", unexpected_agent)
    results = {}
    for label in ("reference", "starter"):
        assert _stage1(monkeypatch, tmp_path, label, f"mock-{label}", "--arms", arm, "--ticket", ticket) == 0
        trial = tmp_path / label / arm
        results[label] = result = json.loads((trial / "result.json").read_text(encoding="utf-8"))
        assert result["seed"] == 1881940275734
        assert result["ticket"] == ticket
        assert result["agent_error"] is None
        assert result["fuzz"]["total"] == 200
        assert set(result["trapdoors"]) == {f"T{i}" for i in range(1, 9)}
        if arm == "skylang" and label == "starter":
            assert result["check_ok"] is False and result["check_ui_ok"] is None, result
            assert result["build_ok"] is False and result["smoke_ok"] is False, result
            assert result["shipped_escapes"] == 0 and result["oracle_error"] is None
            assert all(code in result["check_error"] for code in ("LXU203", "LXU207"))
            assert not (trial / "bundle.js").exists()
            continue
        assert result["build_ok"] and result["smoke_ok"], result
        assert result["check_ok"] is (True if arm == "skylang" else None), result
        assert result["check_ui_ok"] is (True if arm == "skylang" else None), result
        assert result["check_error"] is result["check_ui_error"] is None

    reference, starter = results["reference"], results["starter"]
    assert reference["all_passed"], reference
    assert all(case == {"passed": True, "error": None} for case in reference["trapdoors"].values())
    assert reference["fuzz"] == {"passed": 200, "total": 200, "failures": []}
    assert reference["uncaught_errors"] == []
    reference_arm = "skylang-reference" if arm == "skylang" else "reference"
    reference_loc = runner._source_loc(runner.ARMS[reference_arm])
    assert reference["loc_delta"] == reference_loc - runner._source_loc(runner.ARMS[arm])
    assert starter["loc_delta"] == 0
    if arm == "react":
        failures = [case for case in starter["trapdoors"].values() if not case["passed"]]
        assert len(failures) >= 3, starter
        assert all(case["error"] for case in failures)

    summary = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")
    assert f"| reference | {arm} | mock-reference | {ticket} |" in summary
    assert f"| starter | {arm} | mock-starter | {ticket} |" in summary


@pytest.mark.parametrize("driver", ["mock-starter", "mock-reference"])
def test_stage1_product_ticket(tmp_path, monkeypatch, driver):
    monkeypatch.setattr(runner, "host_command", lambda command, _: command)
    monkeypatch.setattr(runner.subprocess, "run", lambda *_, **__: None)
    monkeypatch.setattr(runner, "build_frontend", lambda _, bundle, **__: bundle)
    monkeypatch.setattr(runner, "prepared_backend", nullcontext)
    monkeypatch.setattr(runner, "backend", lambda *_: nullcontext())
    monkeypatch.setattr(runner, "run_oracle", lambda *_, **__: {"all_passed": True})
    monkeypatch.setattr(runner, "_invoke_agent", lambda **_: pytest.fail("Mock trials must never invoke an agent"))

    assert _stage1(monkeypatch, tmp_path, "product", driver, "--ticket", "product") == 0

    trial = tmp_path / "product" / "react"
    workspace = trial / "workspace"
    expected = sha256((runner.ROOT / "docs" / "TICKET_UIVERIFY_PRODUCT.md").read_bytes()).digest()
    for directory in (workspace, workspace / "docs"):
        assert sha256((directory / "TICKET_UIVERIFY.md").read_bytes()).digest() == expected

    result = json.loads((trial / "result.json").read_text(encoding="utf-8"))
    assert result["ticket"] == "product"
    assert result["all_passed"], result
    summary = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")
    assert "| Label | Arm | Driver | Ticket |" in summary
    assert f"| product | react | {driver} | product |" in summary


def test_stage1_rejects_output_inside_repo(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc:
        _stage1(monkeypatch, REPO_ROOT, "rejected", "mock-starter")
    assert exc.value.code == 2
    assert "outside the repository" in capsys.readouterr().err


@pytest.mark.parametrize("marker", [
    str(REPO_ROOT), "../oracle.py", "../reference/react_console", r"..\reference\skylang_console",
])
def test_stage1_rejects_hidden_paths_after_timeout(tmp_path, monkeypatch, marker):
    def install(command, *, cwd, **_):
        assert command[-1] == "ci"
        assert set(path.name for path in cwd.iterdir()) == {
            "docs", "main.tsx", "TICKET_UIVERIFY.md", "package.json", "package-lock.json",
        }
        assert (cwd / "TICKET_UIVERIFY.md").read_bytes() == (runner.ROOT / "docs/TICKET_UIVERIFY.md").read_bytes()

    def agent(*, workspace, pr_dir, **_):
        assert workspace == pr_dir / "workspace"
        (pr_dir / "agent.stdout.log").write_text(json.dumps({"command": marker}), encoding="utf-8")
        (pr_dir / "agent.stderr.log").touch()
        return {"timed_out": True, "error": "timeout", "output_tokens": 42}, 12.5

    monkeypatch.setattr(runner, "host_command", lambda command, _: command)
    monkeypatch.setattr(runner.subprocess, "run", install)
    monkeypatch.setattr(runner, "_invoke_agent", agent)
    monkeypatch.setattr(runner, "build_frontend", lambda *_, **__: pytest.fail("Isolated build required"))
    result = runner.run_trial(tmp_path, driver="codex", arm="react", label="blocked-agent")
    assert result["agent_error"].startswith("IsolationError:")
    assert result["timed_out"] and result["output_tokens"] == 42 and result["wall_s"] == 12.5
    assert not result["isolation_ok"] and not result["build_ok"]


@pytest.mark.parametrize("failure", ["transport", "contract", "check", "check-ui", "starter-check"])
def test_stage1_skylang_gate_halts_before_bundle(tmp_path, monkeypatch, failure):
    commands = []

    def skylang(workspace, args, cli, env):
        assert cli == ["skylang"]
        assert env["SKYLANG_CACHE_DIR"] == str(workspace.parent / ".skylang-cache")
        commands.append(args[0])
        if failure == "starter-check" and args[0] == "check":
            raise RuntimeError("failed starter-check")
        if args[0] == failure and len(commands) > 1:
            raise RuntimeError(f"failed {failure}")
        if args[0] == "build":
            output = workspace / "generated"
            output.mkdir()
            (output / "ui_ir.json").write_text(json.dumps({
                "screens": [{"name": "PayoutConsole", "route": {"field": "step"}}],
                "verification": {"status": "passed"},
            }), encoding="utf-8")

    def agent(*, workspace, pr_dir, prompt, **_):
        assert (workspace / "generated/ui_ir.json").is_file() is (failure != "starter-check")
        assert prompt == runner.UIVERIFY_SKYLANG_PROMPT
        if failure == "transport":
            (workspace / "transport.ts").write_text("// modified", encoding="utf-8")
        elif failure == "contract":
            console_path = workspace / "console.lx"
            text = console_path.read_text(encoding="utf-8")
            text = text.replace('      account = Db.get(Account, payoutId) else reject("NOT_FOUND")\n', "")
            text = text.replace('      ensure account.available >= cents + feeCents else reject("NO_FUNDS")\n', "")
            console_path.write_text(text, encoding="utf-8")
        (pr_dir / "agent.stdout.log").touch()
        (pr_dir / "agent.stderr.log").touch()
        return {}, 1

    monkeypatch.setattr(runner, "prepare_host_tools", lambda out, arm: {"PATH": os.defpath})
    monkeypatch.setattr(runner, "host_command", lambda command, _: command)
    monkeypatch.setattr(runner.subprocess, "run", lambda *_, **__: None)
    monkeypatch.setattr(runner, "_skylang_command", skylang)
    monkeypatch.setattr(runner, "_invoke_agent", agent)
    monkeypatch.setattr(runner, "build_frontend", lambda *_, **__: pytest.fail("Verification gate must halt"))
    result = runner.run_trial(tmp_path, driver="codex", arm="skylang", label=failure)
    assert not result["build_ok"] and not result["smoke_ok"]
    assert result["shipped_escapes"] == 0 and result["oracle_error"] is None
    if failure == "check-ui":
        assert result["check_ok"] and result["check_ui_ok"] is False
        assert result["check_ui_error"] == "failed check-ui"
        assert commands == ["check", "build", "check", "build", "check-ui"]
    elif failure == "starter-check":
        assert result["check_ok"] is False and result["check_ui_ok"] is None
        assert result["check_error"] == "failed starter-check"
        assert commands == ["check", "check"]
    elif failure == "contract":
        assert result["check_ok"] is False and result["check_ui_ok"] is None
        assert result["check_error"] == "Locked backend contracts in console.lx were changed"
        assert commands == ["check", "build"]
    else:
        assert result["check_ok"] is False and result["check_ui_ok"] is None
        assert result["check_error"] == ("Locked transport.ts was changed" if failure == "transport" else "failed check")
        assert commands == (["check", "build"] if failure == "transport" else ["check", "build", "check"])


def test_stage1_skylang_transport_is_shared():
    starter = (runner.ARMS["skylang"] / "transport.ts").read_bytes()
    assert starter == (runner.ARMS["skylang-reference"] / "transport.ts").read_bytes()


def test_stage1_skylang_contracts_are_shared():
    starter = runner._backend_contract_fingerprint(runner.ARMS["skylang"] / "console.lx")
    assert starter == runner._backend_contract_fingerprint(runner.ARMS["skylang-reference"] / "console.lx")


def test_stage1_heartbeat_repeats(monkeypatch):
    lines = []
    repeated = Event()

    def record(line, *, flush):
        assert flush
        lines.append(line)
        if len(lines) >= 2:
            repeated.set()

    monkeypatch.setattr(runner, "print", record, raising=False)
    with runner._heartbeat("reference", "oracle", interval=0.01):
        assert repeated.wait(2)
    assert all(line.startswith("[hb] reference oracle ") for line in lines)


@pytest.mark.parametrize("script", [
    "throw new Error('broken console');",
    "window.setTimeout(() => { throw new Error('broken console'); }, 0);",
    "Promise.reject(new Error('broken console'));",
])
def test_stage1_collects_uncaught_frontend_errors(tmp_path, script):
    bundle = tmp_path / "broken.js"
    bundle.write_text(script, encoding="utf-8")
    with collect_uncaught_errors() as errors:
        with Driver(bundle, "http://127.0.0.1:1") as driver:
            with pytest.raises(AssertionError):
                driver.step("open")
    assert len(errors) == 1
    assert "broken console" in errors[0]
