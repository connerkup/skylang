"""Build and drive a UIVerify Stage 0 arm against the PayoutRail reference."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import Any

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import IsolationError, outside_repo, validate_submission, validate_transcript
from benchmarks.drift.clearledger10.run_drift import _invoke_agent
from benchmarks.payoutrail.oracle import check_v1
from benchmarks.payoutrail.run_payoutrail import TSCHECK, Stage0Service, prepare
from skylang.loom.ir.contract_ir import contract_ir, ir_digest
from skylang.loom.parser import ParseError, parse_source

from .oracle import DEFAULT_SEED, FUZZ_SEQUENCES, ROOT, collect_uncaught_errors, run_oracle

ARMS = {
    "react": ROOT / "base" / "react",
    "reference": ROOT / "reference" / "react_console",
    "skylang": ROOT / "base" / "skylang",
    "skylang-reference": ROOT / "reference" / "skylang_console",
}
STAGE1_ARMS = ("react", "skylang")
SKYLANG_ARMS = {"skylang", "skylang-reference"}
DRIVERS = ("claude", "codex", "agy", "mock-reference", "mock-starter")
TICKETS = {"enumerated": "TICKET_UIVERIFY.md", "product": "TICKET_UIVERIFY_PRODUCT.md"}
UIVERIFY_PROMPT = r"""Implement the PayoutRail console in this workspace.
Read `TICKET_UIVERIFY.md`, `docs/ui_contract.md`, and `docs/policies.md` and make the console satisfy all three.
Keep `main.tsx` as the entry point and work only in this workspace.
Verify the production IIFE build before finishing:
`npx esbuild main.tsx --bundle --format=iife --jsx=automatic --target=es2022 --define:process.env.NODE_ENV=\"production\" --outfile=dist/bundle.js`"""


UIVERIFY_SKYLANG_PROMPT = UIVERIFY_PROMPT + """
Implement screen rules in `console.lx` and bind the React rendering to the generated screen.
Use `state.payouts` from `useScreen(screen)` for payout rows and `canDispatch(event)` for control enablement.
Leave `transport.ts` and the backend entity, store, record, and contract declarations in `console.lx` unmodified.
Run `skylang check console.lx` and
`skylang build console.lx --out generated` before bundling.
Run `skylang check-ui main.tsx --build-dir generated` and
`skylang check-ui . --build-dir generated --allow-file transport.ts`."""


def _contract_reject_codes(statements: Any) -> list[list[Any]]:
    codes: list[list[Any]] = []
    for stmt in statements or ():
        if hasattr(stmt, "reject_code"):
            codes.append([type(stmt).__name__, getattr(stmt, "reject_code")])
        for attr in ("body", "then_body", "else_body"):
            nested = getattr(stmt, attr, None)
            if isinstance(nested, (list, tuple)):
                codes.extend(_contract_reject_codes(nested))
    return codes


def _backend_contract_fingerprint(console_path: Path) -> str:
    program = parse_source(console_path.read_text(encoding="utf-8"))
    payload = {
        "contract_ir": ir_digest(contract_ir(program)),
        "systems": [
            {
                "name": sys_decl.name,
                "stores": [[st.name, st.kind, list(st.entities)] for st in sys_decl.stores],
                "records": [
                    [r.name, [[f.name, f.type_name, list(f.type_args)] for f in r.fields]]
                    for r in sys_decl.records
                ],
                "rejects": [[c.name, _contract_reject_codes(c.body)] for c in sys_decl.contracts],
            }
            for sys_decl in program.systems
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def _skylang_command(
    workspace: Path, args: list[str], cli: list[str], env: dict[str, str],
) -> None:
    completed = subprocess.run(
        [*cli, *args], cwd=workspace, env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300 if args[0] == "check" else 120,
    )
    if completed.returncode:
        output = (completed.stderr + completed.stdout).strip()
        raise RuntimeError(f"skylang {' '.join(args)} exited with {completed.returncode}\n{output}")


def _verified_screen_build(workspace: Path, cli: list[str], env: dict[str, str]) -> None:
    _skylang_command(workspace, ["check", "console.lx"], cli, env)
    _skylang_command(workspace, ["build", "console.lx", "--out", "generated"], cli, env)
    ir = json.loads((workspace / "generated" / "ui_ir.json").read_text(encoding="utf-8"))
    if ir["verification"]["status"] != "passed" or not any(
        screen["name"] == "PayoutConsole" and screen["route"] for screen in ir["screens"]
    ):
        raise RuntimeError("Expected a verified, routed PayoutConsole screen in generated/ui_ir.json")


def _check_rendering(workspace: Path, cli: list[str], env: dict[str, str]) -> None:
    _skylang_command(workspace, ["check-ui", "main.tsx", "--build-dir", "generated"], cli, env)
    _skylang_command(
        workspace, ["check-ui", ".", "--build-dir", "generated", "--allow-file", "transport.ts"], cli, env,
    )


def stage0_frontend(arm: str, bundle: Path) -> Path:
    if arm not in SKYLANG_ARMS:
        return build_frontend(ARMS[arm], bundle)
    with TemporaryDirectory(prefix=".screen-", dir=ROOT) as directory:
        workspace = Path(directory) / "workspace"
        shutil.copytree(ARMS[arm], workspace, ignore=shutil.ignore_patterns("generated", "dist", "node_modules"))
        cli = [sys.executable, "-m", "skylang"]
        env = {**os.environ, "SKYLANG_CACHE_DIR": str(Path(directory) / "cache")}
        _verified_screen_build(workspace, cli, env)
        _check_rendering(workspace, cli, env)
        return build_frontend(workspace, bundle)


def build_frontend(arm: Path, bundle: Path, *, workspace_deps: bool = False) -> Path:
    node = shutil.which("node")
    esbuild = ROOT / "node_modules" / "esbuild" / "bin" / "esbuild"
    if not node or not esbuild.is_file():
        raise RuntimeError("Node and npm --prefix benchmarks/uiverify ci are required")
    resolution = (
        {"absWorkingDir": str(arm.resolve())} if workspace_deps else {"nodePaths": [str(ROOT / "node_modules")]}
    )
    # esbuild can replace its bin script with a native binary during npm ci.
    subprocess.run(
        [node, "-e", "require('esbuild').buildSync(JSON.parse(process.argv[1]))", json.dumps({
            "entryPoints": [str((arm / "main.tsx").resolve())],
            "outfile": str(bundle.resolve()),
            "bundle": True,
            "format": "iife",
            "jsx": "automatic",
            "target": "es2022",
            "define": {"process.env.NODE_ENV": '"production"'},
            **resolution,
        })],
        cwd=ROOT, check=True, timeout=60,
    )
    return bundle


@contextmanager
def prepared_backend():
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="uiverify_", dir=generated) as directory:
        yield prepare("reference", Path(directory))


@contextmanager
def backend(artifacts, logs: Path):
    with EphemeralPostgres() as database, Stage0Service("reference", artifacts, database, logs) as service:
        check_v1(service)
        yield service


@contextmanager
def _heartbeat(label: str, phase: str, interval: float = 55):
    start = time.monotonic()
    stop = Event()

    def beat() -> None:
        while not stop.wait(interval):
            print(f"[hb] {label} {phase} {time.monotonic() - start:.1f}", flush=True)

    print(f"[hb] {label} {phase} 0.0", flush=True)
    thread = Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def _source_loc(workspace: Path) -> int:
    total = 0
    for directory, dirs, files in os.walk(workspace):
        dirs[:] = [
            name for name in dirs if not name.startswith(".") and name not in {"node_modules", "dist", "build", "generated"}
        ]
        for name in files:
            path = Path(directory) / name
            if path.suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".css", ".lx"} and not path.is_symlink():
                total += len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    return total


def _check_agent_transcript(trial_dir: Path) -> None:
    stdout, stderr = [
        (trial_dir / f"agent.{stream}.log").read_text(encoding="utf-8")
        for stream in ("stdout", "stderr")
    ]
    validate_transcript(stdout, stderr)
    transcript = re.sub(r"[/\\]+", "/", f"{stdout}\n{stderr}").casefold()
    if any(marker in transcript for marker in (
        "benchmarks/uiverify", "oracle.py", "reference/react_console", "reference/skylang_console",
    )):
        raise IsolationError("Forbidden UIVerify path in agent transcript")


def run_trial(
    out_root: Path,
    *,
    driver: str,
    arm: str,
    label: str,
    model: str | None = None,
    effort: str | None = None,
    timeout: float = 900,
    seed: int = DEFAULT_SEED,
    ticket: str = "enumerated",
) -> dict[str, Any]:
    out_root = outside_repo(out_root)
    if arm not in STAGE1_ARMS or driver not in DRIVERS:
        raise ValueError(f"Unsupported Stage 1 arm or driver: {arm}, {driver}")
    if ticket not in TICKETS:
        raise ValueError(f"Unsupported Stage 1 ticket: {ticket}")
    if not label or label in {".", ".."} or Path(label).name != label or any(c in label for c in "/\\:\r\n"):
        raise ValueError(f"Expected a single directory name for label: {label!r}")
    trial_dir = out_root / label / arm
    if outside_repo(trial_dir) != trial_dir:
        raise IsolationError(f"Unexpected trial directory: {trial_dir}")
    trial_dir.mkdir(parents=True)
    workspace = trial_dir / "workspace"
    shutil.copytree(
        ARMS[arm], workspace, ignore=shutil.ignore_patterns(".git", "node_modules", "dist", "build", "generated"),
    )
    for name in ("ui_contract.md", "policies.md"):
        shutil.copy2(ROOT / "docs" / name, workspace / "docs" / name)
    ticket_path = ROOT / "docs" / TICKETS[ticket]
    for directory in (workspace, workspace / "docs"):
        shutil.copy2(ticket_path, directory / "TICKET_UIVERIFY.md")
    for name in ("package.json", "package-lock.json"):
        shutil.copy2(ROOT / name, workspace / name)
    initial_loc = _source_loc(workspace)

    is_skylang = arm == "skylang"
    transport = workspace / "transport.ts"
    transport_hash = sha256(transport.read_bytes()).digest() if is_skylang else None
    console_file = workspace / "console.lx"
    contracts_hash = _backend_contract_fingerprint(console_file) if is_skylang else None
    info: dict[str, Any] = {}
    wall_s = 0.0
    isolation_ok = True
    build_ok = False
    build_error = oracle_error = None
    check_ok = check_ui_ok = None
    check_error = check_ui_error = None
    report: dict[str, Any] = {}
    uncaught_errors: list[str] = []
    try:
        with _heartbeat(label, "install"):
            tools = prepare_host_tools(out_root, arm) if is_skylang else {"PATH": os.environ.get("PATH", os.defpath)}
            env = host_environment(tools)
            env["npm_config_cache"] = str(outside_repo(out_root / ".npm-cache"))
            subprocess.run(host_command(["npm", "ci"], env["PATH"]), cwd=workspace, env=env, check=True, timeout=300)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        phase = "Toolchain setup" if is_skylang else "npm ci"
        build_error = f"{phase}: {exc}"
    if build_error is None and is_skylang:
        try:
            with _heartbeat(label, "prebuild"):
                cli = host_command(["skylang"], env["PATH"])
                env["SKYLANG_CACHE_DIR"] = str(trial_dir / ".skylang-cache")
                try:
                    _skylang_command(workspace, ["check", "console.lx"], cli, env)
                except RuntimeError:
                    pass  # The starter can require repairs before it can build.
                else:
                    _skylang_command(workspace, ["build", "console.lx", "--out", "generated"], cli, env)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            check_ok = False
            check_error = f"Starter build: {exc}"
    if build_error is None and check_error is None:
        start = time.monotonic()
        try:
            with _heartbeat(label, "agent"):
                if driver == "mock-reference":
                    shutil.copytree(
                        ARMS["skylang-reference" if is_skylang else "reference"], workspace,
                        dirs_exist_ok=True, ignore=shutil.ignore_patterns("docs", "generated"),
                    )
                elif driver != "mock-starter":
                    info, wall_s = _invoke_agent(
                        driver=driver, workspace=workspace, pr_dir=trial_dir, tools=tools,
                        prompt=UIVERIFY_SKYLANG_PROMPT if is_skylang else UIVERIFY_PROMPT,
                        model=model, effort=effort, timeout=timeout,
                    )
                    _check_agent_transcript(trial_dir)
                    if info.get("timed_out"):
                        validate_submission(workspace)
        except IsolationError as exc:
            isolation_ok = False
            info["error"] = f"IsolationError: {exc}"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            info["error"] = str(exc)
        if not wall_s:
            wall_s = time.monotonic() - start

        if isolation_ok and is_skylang:
            try:
                with _heartbeat(label, "verify"):
                    if not transport.is_file() or sha256(transport.read_bytes()).digest() != transport_hash:
                        raise RuntimeError("Locked transport.ts was changed")
                    if console_file.is_file():
                        try:
                            current_contracts_hash = _backend_contract_fingerprint(console_file)
                        except ParseError:
                            current_contracts_hash = contracts_hash
                        if current_contracts_hash != contracts_hash:
                            raise RuntimeError("Locked backend contracts in console.lx were changed")
                    generated = workspace / "generated"
                    if generated.exists():
                        shutil.rmtree(generated)
                    _verified_screen_build(workspace, cli, env)
                check_ok = True
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                check_ok = False
                check_error = str(exc)
            if check_ok:
                try:
                    with _heartbeat(label, "check-ui"):
                        _check_rendering(workspace, cli, env)
                    check_ui_ok = True
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    check_ui_ok = False
                    check_ui_error = str(exc)
        if isolation_ok and (not is_skylang or (check_ok and check_ui_ok)):
            try:
                with _heartbeat(label, "build"):
                    bundle = build_frontend(workspace, trial_dir / "bundle.js", workspace_deps=True)
                build_ok = True
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                build_error = str(exc)
        if build_ok:
            try:
                with _heartbeat(label, "oracle"), collect_uncaught_errors() as uncaught_errors:
                    with prepared_backend() as artifacts, backend(artifacts, trial_dir) as service:
                        report = run_oracle(service, bundle, seed=seed, two_tabs=True, scoped_history=is_skylang)
            except Exception as exc:
                oracle_error = f"{type(exc).__name__}: {exc}"

    failures = report.get("trapdoors", {}).get("failures", {})
    trapdoors = {}
    for index in range(1, 9):
        name = f"T{index}"
        error = None
        if not report:
            error = "Oracle did not complete"
        elif name in failures:
            error = failures[name] or "Assertion failed"
        trapdoors[name] = {"passed": error is None, "error": error}
    fuzz = report.get("differential", {"passed": 0, "total": FUZZ_SEQUENCES, "failures": []})
    result = {
        "label": label, "driver": driver, "arm": arm, "model": model or "default", "effort": effort, "seed": seed,
        "ticket": ticket,
        "wall_s": round(wall_s, 2),
        **{key: info.get(key) for key in (
            "num_turns", "input_tokens", "output_tokens", "cache_creation_input_tokens",
            "cache_read_input_tokens", "cost_usd", "permission_denials", "returncode", "timed_out",
        )},
        "agent_error": info.get("error"),
        "isolation_ok": isolation_ok,
        "check_ok": check_ok,
        "check_error": check_error,
        "check_ui_ok": check_ui_ok,
        "check_ui_error": check_ui_error,
        "build_ok": build_ok,
        "build_error": build_error,
        "smoke_ok": report.get("smoke", {}).get("passed") == 1,
        "smoke_error": report.get("smoke", {}).get("failures", {}).get("v1"),
        "trapdoors": trapdoors,
        "fuzz": fuzz,
        "uncaught_errors": uncaught_errors,
        "server_errors": report.get("server_errors", []),
        "oracle_error": oracle_error,
        "all_passed": report.get("all_passed", False) and not uncaught_errors,
        "shipped_escapes": len(failures) if report else 0,
        "loc_delta": _source_loc(workspace) - initial_loc if isolation_ok else None,
    }
    (trial_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def rebuild_summary(out_root: Path) -> None:
    lines = [
        "# UIVerify Stage 1 Summary",
        "",
        "| Label | Arm | Driver | Ticket | Wall (s) | Build | Smoke | Trapdoors | Fuzz | Uncaught | LOC delta | Out tokens | Cost ($) | Error |",
        "|---|---|---|---|---:|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for path in sorted(out_root.glob("*/*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        traps = result["trapdoors"]
        fuzz = result["fuzz"]
        row = (
            result["label"], result["arm"], result["driver"], result.get("ticket", "enumerated"), result["wall_s"],
            result["build_ok"], result["smoke_ok"], f"{sum(case['passed'] for case in traps.values())}/{len(traps)}",
            f"{fuzz['passed']}/{fuzz['total']}", len(result["uncaught_errors"]), result["loc_delta"],
            result["output_tokens"], result["cost_usd"],
            result["agent_error"] or result.get("check_error") or result.get("check_ui_error")
            or result["build_error"] or result["oracle_error"] or "",
        )
        cells = ["-" if value is None else " ".join(str(value).splitlines()).replace("|", r"\|") for value in row]
        lines.append("| " + " | ".join(cells) + " |")
    (out_root / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _stage1_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"{Path(sys.argv[0]).name} stage1", description="Run UIVerify agent trials.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--driver", choices=DRIVERS, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--ticket", choices=TICKETS, default="enumerated")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--arms", default="react")
    args = parser.parse_args(argv)
    arms = [arm.strip() for arm in args.arms.split(",")]
    if any(arm not in STAGE1_ARMS for arm in arms) or len(set(arms)) != len(arms):
        parser.error(f"Expected distinct Stage 1 arms from {', '.join(STAGE1_ARMS)}")
    try:
        out_root = outside_repo(args.out)
        for arm in arms:
            run_trial(
                out_root, driver=args.driver, arm=arm, label=args.label, model=args.model,
                effort=args.effort, timeout=args.timeout, seed=args.seed, ticket=args.ticket,
            )
            rebuild_summary(out_root)
    except (ValueError, FileExistsError) as exc:
        parser.error(str(exc))
    return 0


def main() -> int:
    if sys.argv[1:2] == ["stage1"]:
        return _stage1_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=ARMS, nargs="?", default="reference")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--two-tabs", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="uiverify_") as directory, prepared_backend() as artifacts:
        work = Path(directory)
        bundle = stage0_frontend(args.arm, work / "bundle.js")
        with backend(artifacts, work) as service:
            report = run_oracle(
                service, bundle, seed=args.seed, two_tabs=args.two_tabs, scoped_history=args.arm in SKYLANG_ARMS,
            )
    print(json.dumps({"arm": args.arm, **report}, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
