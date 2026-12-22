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
def test_stage1_mock_trials(tmp_path, monkeypatch):
    def unexpected_agent(**_):
        pytest.fail("Mock trials must never invoke an agent")

    monkeypatch.setattr(runner, "_invoke_agent", unexpected_agent)
    results = {}
    for label in ("reference", "starter"):
        assert _stage1(monkeypatch, tmp_path, label, f"mock-{label}") == 0
        trial = tmp_path / label / "react"
        results[label] = result = json.loads((trial / "result.json").read_text(encoding="utf-8"))
        assert result["build_ok"] and result["smoke_ok"], result
        assert result["seed"] == 1881940275734
        assert result["ticket"] == "enumerated"
        assert result["agent_error"] is None
        assert result["fuzz"]["total"] == 200
        assert set(result["trapdoors"]) == {f"T{i}" for i in range(1, 9)}

    reference, starter = results["reference"], results["starter"]
    assert reference["all_passed"], reference
    assert all(case == {"passed": True, "error": None} for case in reference["trapdoors"].values())
    assert reference["fuzz"] == {"passed": 200, "total": 200, "failures": []}
    assert reference["uncaught_errors"] == []
    assert reference["loc_delta"] != 0
    assert starter["loc_delta"] == 0
    failures = [case for case in starter["trapdoors"].values() if not case["passed"]]
    assert len(failures) >= 3, starter
    assert all(case["error"] for case in failures)

    summary = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")
    assert "| reference | react | mock-reference | enumerated |" in summary
    assert "| starter | react | mock-starter | enumerated |" in summary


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


@pytest.mark.parametrize("marker", [str(REPO_ROOT), "../oracle.py", "../reference/react_console"])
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
