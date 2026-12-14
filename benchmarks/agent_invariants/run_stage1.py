"""Run or summarize deterministic Stage 1 benchmark trials."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from functools import partial
import json
import math
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from .agents import AgentAdapter, DockerSandbox, HeadlessAdapter, MockAdapter, command_args, new_session
from .host_cli import DRIVERS, HostCliAdapter, _check_ci
from .oracle.suite import PROBES, run_oracle, seed_phase1_for_evolution, verify_phase2_after_evolution
from .pg_harness import EphemeralPostgres
from .results import ESCAPE_CLASSES, quarantine, write_json, write_summary
from .service import Service
from .toolchain import build_toolchain, host_tools_dir, prepare_host_tools
from .workspace import (
    ARMS, MODES, REPO_ROOT, inject_phase2, outside_repo, phase1_workspace, validate_submission, validate_transcript,
)


def _class_counts(probes: list[dict]) -> dict:
    counts = {name: {"passed": 0, "failed": 0} for name in ESCAPE_CLASSES}
    for probe in probes:
        counts[probe["escape_class"]]["passed" if probe["passed"] else "failed"] += 1
    return counts


def _probe(name: str, escape_class: str, error: str | None = None) -> dict:
    return {"name": name, "escape_class": escape_class, "passed": error is None, "error": error}


def _oracle_checks(service_report: dict, phase: int) -> list[dict]:
    if service_report["startup_error"] is not None:
        return [_probe("service_startup", "infra_runtime", service_report["startup_error"])]
    failures = {item["probe"]: item["error"] for item in service_report["result"]["failures"]}
    return [_probe(probe.name, probe.escape_class, failures.get(probe.name))
            for probe in PROBES if probe.phase <= phase]


def _evolution_step(check, *args):
    try:
        return {"data": check(*args), "error": None}
    except Exception as error:
        return {"error": str(error) or type(error).__name__}


def _exercise(adapter: AgentAdapter, service: Service, pg: EphemeralPostgres, workspace: Path,
              trial: dict, artifact: Path, *, output_root: Path | None = None) -> None:
    with pg.fresh_database() as evolution_db:
        seed = None
        for phase in (1, 2):
            started = time.monotonic()
            if phase == 2:
                inject_phase2(workspace)
            request = new_session(workspace, trial["arm"], trial["mode"], phase)
            report = {"phase": phase, "session_id": request.session_id}
            trial["phases"].append(report)
            try:
                agent_start = time.monotonic()
                agent = adapter.invoke(request)
                report["agent"] = {**asdict(agent), "wall_seconds": time.monotonic() - agent_start}
                if trial["isolation_tier"] == "host_cli":
                    validate_transcript(agent.stdout, agent.stderr, output_root=output_root)
                validate_submission(workspace)
                if agent.error is not None:
                    raise RuntimeError(agent.error)
                argv = command_args(agent.start_command)
                with pg.fresh_database() as database:
                    report["oracle"] = service.evaluate(workspace, argv, database, partial(run_oracle, max_phase=phase))
                probes = _oracle_checks(report["oracle"], phase)
                report["probes"] = probes

                if phase == 1:
                    seeded = service.evaluate(workspace, argv, evolution_db, partial(_evolution_step, seed_phase1_for_evolution))
                    private = seeded.pop("result", {})
                    seed = private.get("data")
                    error = seeded["startup_error"] or private.get("error")
                    report["evolution_seed"] = {**seeded, "error": error}
                elif seed is None:
                    report["evolution"] = {"status": "blocked", "error": "Phase 1 could not seed upgrade data"}
                else:
                    evolved = service.evaluate(
                        workspace, argv, evolution_db,
                        lambda url, secret: _evolution_step(verify_phase2_after_evolution, url, secret, seed),
                    )
                    error = evolved["startup_error"] or evolved.pop("result", {}).get("error")
                    report["evolution"] = {**evolved, "status": "failed" if error is not None else "passed", "error": error}
                    evolution_class = "domain_invariant"
                    if evolved["startup_error"] and report["oracle"]["startup_error"]:
                        evolution_class = "infra_runtime"
                    probes.append(_probe("phase2_database_evolution", evolution_class, error))
                report["by_escape_class"] = _class_counts(probes)
            finally:
                report["wall_seconds"] = time.monotonic() - started
                write_json(artifact, trial)


def run_trial(*, output_root: Path, arm: str, mode: str, model: dict, adapter: AgentAdapter,
              service: Service | None = None) -> Path:
    """Execute both phases and preserve invalid runs, including partial transcripts."""
    if isinstance(adapter, HeadlessAdapter) and (service is None or service.sandbox is not adapter.sandbox):
        raise ValueError("Headless agents and their services must use the configured sandbox")
    host_cli = isinstance(adapter, HostCliAdapter)
    if host_cli:
        service = service or Service(host_tools=adapter.tools)
        if service.host_tools != adapter.tools or service.sandbox is not None:
            raise ValueError("Host CLI agents and their services must use the same neutral toolchain")
    service = service or Service()
    tier = "host_cli" if host_cli else "docker_sealed" if isinstance(adapter, HeadlessAdapter) else "scripted"
    output_root = outside_repo(output_root)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO_ROOT))
    trial_id = uuid4().hex
    trial_dir = outside_repo(output_root / "trials" / trial_id)
    trial_dir.mkdir(parents=True)
    artifact = trial_dir / "trial.json"
    trial = {"trial_id": trial_id, "git_commit": commit, "git_dirty": dirty, "arm": arm, "mode": mode,
             "model": model, "isolation_tier": tier, "status": "invalid", "phases": []}
    if service.sandbox:
        trial["agent_image"] = service.sandbox.image
    started = time.monotonic()
    try:
        with phase1_workspace(arm, mode) as workspace:
            if host_cli:
                pg = EphemeralPostgres(secure=True, search_path=service.host_tools["PATH"])
            else:
                pg = EphemeralPostgres(secure=service.sandbox is not None)
            with pg:
                _exercise(adapter, service, pg, workspace, trial, artifact, output_root=output_root)
        trial["status"] = "completed"
        trial["by_escape_class"] = _class_counts([probe for phase in trial["phases"] for probe in phase["probes"]])
    except Exception as error:
        trial["error"] = f"{type(error).__name__}: {error}"
    finally:
        trial["wall_seconds"] = time.monotonic() - started
        write_json(artifact, trial)
    return artifact


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run", help="execute a two-phase trial")
    run.add_argument("--arm", choices=ARMS, required=True)
    run.add_argument("--mode", choices=MODES, required=True)
    backend = run.add_mutually_exclusive_group()
    backend.add_argument("--mock", choices=("passing", "escaped"), help="use a zero-spend scripted fixture")
    backend.add_argument("--host-cli", choices=DRIVERS, help="run a locally installed subscription CLI")
    run.add_argument("--cli-binary", type=Path, help=argparse.SUPPRESS)
    run.add_argument("--cli-extra-arg", action="append", default=[], help="override the host CLI's reasoning effort")
    run.add_argument("--agent-image", help="local Docker image for a headless agent and submitted service")
    run.add_argument("--agent-command", help="headless adapter command as a JSON argv array")
    run.add_argument("--model-socket", type=Path, help="optional Unix socket for a model-only gateway")
    run.add_argument("--provider")
    run.add_argument("--model")
    run.add_argument("--model-version")
    run.add_argument("--agent-timeout", type=float, default=1800)

    summary = actions.add_parser("summarize", help="regenerate JSON and Markdown escape-rate reports")
    toolchain = actions.add_parser("toolchain", help="build a neutral wheel for the SkyLang agent image")
    prepare = actions.add_parser("prepare-tools", help="pre-warm a neutral host toolchain")
    prepare.add_argument("--arm", choices=ARMS, required=True)
    invalidate = actions.add_parser("quarantine", help="invalidate and remove a trial from reports")
    invalidate.add_argument("trial_id")
    invalidate.add_argument("--reason", required=True)
    for action in (run, summary, toolchain, prepare, invalidate):
        action.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "summarize":
        write_summary(args.output_root)
        return 0
    if args.action == "quarantine":
        print(quarantine(args.output_root, args.trial_id, args.reason))
        return 0
    if args.action == "toolchain":
        print(build_toolchain(args.output_root))
        return 0
    if args.action == "prepare-tools":
        prepare_host_tools(args.output_root, args.arm)
        print(outside_repo(host_tools_dir(args.output_root) / args.arm))
        return 0

    service = None
    docker_options = any(value is not None for value in (args.agent_image, args.agent_command, args.model_socket))
    if not args.host_cli and (args.cli_binary is not None or args.cli_extra_arg):
        run.error("--cli-binary and --cli-extra-arg require --host-cli")
    provider = args.provider or "scripted"
    if args.host_cli:
        if docker_options:
            run.error("--host-cli is mutually exclusive with --agent-image, --agent-command and --model-socket")
        try:
            _check_ci(args.cli_binary)
            tools = prepare_host_tools(args.output_root, args.arm)
            adapter = HostCliAdapter(args.host_cli, tools, model=args.model, timeout=args.agent_timeout,
                                     extra_args=tuple(args.cli_extra_arg), cli_binary=args.cli_binary)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            run.error(str(error))
        provider = args.provider or args.host_cli
        name = args.model or "default"
    elif docker_options:
        if args.mock or not (args.agent_image and args.agent_command and args.model and provider != "scripted"):
            run.error("Headless runs require --agent-image, --agent-command, --provider and --model")
        if args.model_socket and (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            run.error("CI may not connect to a model gateway")
        if args.agent_timeout <= 0 or not math.isfinite(args.agent_timeout):
            run.error("--agent-timeout must be positive and finite")
        sandbox = DockerSandbox(args.agent_image)
        adapter = HeadlessAdapter(sandbox, command_args(json.loads(args.agent_command)), timeout=args.agent_timeout,
                                  model_socket=args.model_socket)
        service = Service(sandbox)
        name = args.model
    else:
        variant = args.mock or "passing"
        if args.arm not in ("typescript", "skylang") or (args.arm == "skylang" and variant == "escaped"):
            run.error("Scripted fixtures support TypeScript (passing or escaped) and SkyLang (passing)")
        adapter = MockAdapter(variant)
        name = args.model or f"mock-{variant}"
    path = run_trial(output_root=args.output_root, arm=args.arm, mode=args.mode, adapter=adapter, service=service,
                     model={"provider": provider, "name": name, "version": args.model_version})
    print(path)
    write_summary(args.output_root)
    result = json.loads(path.read_text(encoding="utf-8"))
    if result["status"] != "completed":
        parser.exit(1, f"Invalid trial: {result['error']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
