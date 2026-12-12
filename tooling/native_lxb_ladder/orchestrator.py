#!/usr/bin/env python3
"""Native LXB ladder: worker agent → mechanical gate → checker.

Runs sprints from sprints.json (native wedges, peels, Floor 11, Forge, H-ret,
TCB MVP mouths). Each sprint gets up to max_attempts (default 3). Stops on
exhaustion; writes progress.json.

Usage:
  # dry-run (no agents) — TCB MVP tranche
  python tooling/native_lxb_ladder/orchestrator.py --dry-run --from A-n1d --to F1

  # live (commit on green; no push unless --push)
  set -a && source ~/.env && set +a
  python tooling/native_lxb_ladder/orchestrator.py \
    --from A-n1d --to F1 --commit --no-flex

Requires CURSOR_API_KEY for live agent runs. Mechanical gate is pytest (local
or skylang_flex_run when sprint.use_flex / --flex). Peels / TCB MVP may set gate_tests.
Phase 8 (H-ret2h–F11n) is sealed. TCB MVP is not Phase 9 form-densify.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[1]  # ~/skylang
_SPRINTS_PATH = _HERE / "sprints.json"
_DEFAULT_RESULTS = Path.home() / "results" / "skylang_native_lxb_ladder"
_FLEX_RUN = Path.home() / "bin" / "skylang_flex_run.sh"
_FLEX_RESIZE = Path.home() / "bin" / "skylang_flex_resize.sh"


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def load_dotenv_api_key() -> None:
    """Load CURSOR_API_KEY from ~/.env if unset (never print the value)."""
    if os.environ.get("CURSOR_API_KEY"):
        return
    env_path = Path.home() / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k.strip() != "CURSOR_API_KEY":
            continue
        v = v.strip().strip("'").strip('"')
        if v:
            os.environ["CURSOR_API_KEY"] = v
        return


def load_sprints() -> dict[str, Any]:
    return json.loads(_SPRINTS_PATH.read_text(encoding="utf-8"))


def select_sprints(cfg: dict[str, Any], fr: str, to: str) -> list[dict[str, Any]]:
    ids = [s["id"] for s in cfg["sprints"]]
    if fr not in ids or to not in ids:
        raise SystemExit(f"unknown sprint id (have {ids})")
    i0, i1 = ids.index(fr), ids.index(to)
    if i1 < i0:
        raise SystemExit("--to before --from")
    return cfg["sprints"][i0 : i1 + 1]


@dataclass
class AttemptRecord:
    attempt: int
    worker_status: str = ""
    worker_agent_id: str = ""
    worker_run_id: str = ""
    worker_summary: str = ""
    gate_ok: bool = False
    gate_log: str = ""
    checker_status: str = ""
    checker_verdict: str = ""
    checker_agent_id: str = ""
    committed: bool = False
    error: str = ""


@dataclass
class SprintRecord:
    id: str
    rung: str
    status: str = "pending"  # pending|passed|failed|skipped
    attempts: list[AttemptRecord] = field(default_factory=list)


def run_cmd(
    argv: list[str],
    *,
    cwd: Path,
    timeout: Optional[int] = None,
    env: Optional[dict[str, str]] = None,
) -> tuple[int, str]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    # Prefer skylang/src over any worktree shadow for language_x imports.
    merged.setdefault("PYTHONPATH", str(_ROOT / "src"))
    if "PYTHONPATH" in merged and str(_ROOT / "src") not in merged["PYTHONPATH"]:
        merged["PYTHONPATH"] = str(_ROOT / "src") + os.pathsep + merged["PYTHONPATH"]
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=merged,
    )
    out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    return proc.returncode, out


def _gate_python(*, remote: bool) -> str:
    """Python executable for mechanical gate (local venv or flex PATH)."""
    if remote:
        # skylang_flex_run.sh activates ~/.venvs/skylang; never pass local .venv path.
        return "python"
    venv_py = _ROOT / ".venv" / "bin" / "python"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable or "python3"


def mechanical_gate(
    sprint: dict[str, Any],
    *,
    use_flex: bool,
    timeout: int,
) -> tuple[bool, str]:
    test = sprint["test"]
    # Peels may declare gate_tests; native sprints keep the full AOT suite green.
    if sprint.get("gate_tests"):
        base_tests = list(sprint["gate_tests"])
        if test not in base_tests:
            base_tests.append(test)
    else:
        base_tests = [
            "tests/test_wedge_native_aot.py",
            test,
        ]
    seen: set[str] = set()
    tests: list[str] = []
    for t in base_tests:
        if t not in seen:
            seen.add(t)
            tests.append(t)

    py = _gate_python(remote=use_flex)
    pytest_cmd = [py, "-m", "pytest", "-q", *tests]

    if use_flex:
        if not _FLEX_RUN.is_file():
            return False, f"missing {_FLEX_RUN}"
        if _FLEX_RESIZE.is_file():
            run_cmd([str(_FLEX_RESIZE), "up", "8", "48"], cwd=_ROOT, timeout=300)
        remote = " ".join(pytest_cmd)
        rsync_paths = [
            "bootstrap/y0/",
            "tests/test_wedge_native_aot.py",
            "tests/test_module_closed_loop_driver_fresh.py",
            "tests/test_module_closed_loop_attach.py",
            "tests/test_y0_codegen_seed.py",
            "tests/test_lx_in_y_self_host.py",
            "tests/test_z_in_y_self_host.py",
            "tests/test_host_retirement_peels.py",
            "tests/test_y0_elf_gen.py",
            "tests/test_tcb_mvp_spec.py",
            "tests/test_tcb_mvp_ladder.py",
            "tests/test_mouth_a4_elf_gen_seed.py",
            "tests/test_mouth_b_clay_text.py",
            "tests/test_mouth_c_loom_load_bearing.py",
            "tests/test_mouth_d_forge_feed.py",
            "tests/test_mouth_e_z3_tcb_locked.py",
            "tests/test_mouth_f_install_studio.py",
            "tests/fixtures/",
            "docs/TCB_MVP.md",
            "docs/NATIVE_CLOSED_LOOP_SCOUT.md",
            "docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md",
            "docs/BOOTSTRAP_PROGRESS_M6.md",
            "src/language_x/",
            "kernel/",
            "tooling/build_module_closed_loop_driver.py",
            "tooling/build_hret2_sealed_elf.py",
            "tooling/build_hret2_flex.sh",
            "tooling/rebuild_hret2.sh",
            "tooling/skylang_hret2",
            "tooling/run_sealed_closed_loop_native.py",
            "tooling/native_lxb_ladder/",
        ]
        for rel in rsync_paths:
            src = _ROOT / rel
            if not src.exists():
                continue
            run_cmd(
                [
                    "rsync",
                    "-az",
                    "--relative",
                    str(_ROOT / "." / rel),
                    "skylang-flex:~/skylang/",
                ],
                cwd=_ROOT,
                timeout=120,
            )
        rc, out = run_cmd(
            [str(_FLEX_RUN), "--no-sync", "--", remote],
            cwd=_ROOT,
            timeout=timeout,
        )
        return rc == 0, out

    rc, out = run_cmd(pytest_cmd, cwd=_ROOT, timeout=timeout)
    return rc == 0, out


def run_agent(
    prompt: str,
    *,
    model: str,
    api_key: str,
    label: str,
    job_dir: Path,
) -> tuple[str, str, str, str]:
    """Returns (status, agent_id, run_id, text)."""
    from cursor_sdk import Agent, CursorAgentError, LocalAgentOptions

    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / f"{label}_prompt.txt").write_text(prompt, encoding="utf-8")

    try:
        with Agent.create(
            model=model,
            api_key=api_key,
            local=LocalAgentOptions(cwd=str(_ROOT)),
        ) as agent:
            agent_id = getattr(agent, "agent_id", "") or ""
            run = agent.send(prompt)
            run_id = getattr(run, "id", "") or ""
            (job_dir / f"{label}_ids.txt").write_text(
                f"agent_id={agent_id}\nrun_id={run_id}\n", encoding="utf-8"
            )
            chunks: list[str] = []
            try:
                for message in run.messages():
                    if getattr(message, "type", None) == "assistant":
                        msg = getattr(message, "message", None)
                        content = getattr(msg, "content", None) if msg else None
                        if content:
                            for block in content:
                                if getattr(block, "type", None) == "text":
                                    t = getattr(block, "text", "") or ""
                                    chunks.append(t)
                                    print(t, end="", flush=True)
            except Exception:
                pass
            result = run.wait()
            status = getattr(result, "status", "") or ""
            text = "".join(chunks) or getattr(result, "result", "") or ""
            if not text:
                try:
                    text = run.text()
                except Exception:
                    text = ""
            (job_dir / f"{label}_result.txt").write_text(
                f"status={status}\n\n{text}", encoding="utf-8"
            )
            return str(status), str(agent_id), str(run_id), text
    except CursorAgentError as err:
        msg = f"CursorAgentError: {err}"
        (job_dir / f"{label}_error.txt").write_text(msg, encoding="utf-8")
        return "startup_error", "", "", msg


def parse_checker_verdict(text: str) -> str:
    for line in reversed(text.strip().splitlines()):
        s = line.strip()
        if s == "CHECKER: PASS":
            return "PASS"
        if s == "CHECKER: FAIL":
            return "FAIL"
    return "FAIL"


def git_commit_sprint(sprint: dict[str, Any], *, push: bool) -> tuple[bool, str]:
    env = {
        "GIT_AUTHOR_NAME": os.environ.get("GIT_AUTHOR_NAME", "SkyLang Maintainer"),
        "GIT_AUTHOR_EMAIL": os.environ.get("GIT_AUTHOR_EMAIL", "maintainer@skylang.dev"),
        "GIT_COMMITTER_NAME": os.environ.get(
            "GIT_COMMITTER_NAME", os.environ.get("GIT_AUTHOR_NAME", "SkyLang Maintainer")
        ),
        "GIT_COMMITTER_EMAIL": os.environ.get(
            "GIT_COMMITTER_EMAIL",
            os.environ.get("GIT_AUTHOR_EMAIL", "maintainer@skylang.dev"),
        ),
    }
    paths = [
        "bootstrap/y0/",
        "kernel/",
        "tests/test_wedge_native_aot.py",
        "tests/test_module_closed_loop_driver_fresh.py",
        "tests/test_module_closed_loop_attach.py",
        "tests/test_y0_codegen_seed.py",
        "tests/test_lx_in_y_self_host.py",
        "tests/test_z_in_y_self_host.py",
        "tests/test_host_retirement_peels.py",
        "tests/test_y0_elf_gen.py",
        "tests/test_tcb_mvp_spec.py",
        "tests/test_tcb_mvp_ladder.py",
        "tests/test_mouth_a4_elf_gen_seed.py",
        "tests/test_mouth_b_clay_text.py",
        "tests/test_mouth_c_loom_load_bearing.py",
        "tests/test_mouth_d_forge_feed.py",
        "tests/test_mouth_e_z3_tcb_locked.py",
        "tests/test_mouth_f_install_studio.py",
        "tests/fixtures/",
        "src/language_x/vm/",
        "src/language_x/bootstrap/",
        "docs/",
        "AGENTS.md",
        "DEVLOG.md",
        "tooling/",
    ]
    for p in paths:
        if (_ROOT / p).exists():
            run_cmd(["git", "add", "--", p], cwd=_ROOT, env=env)
    rc, st = run_cmd(["git", "status", "--porcelain"], cwd=_ROOT, env=env)
    if not st.strip():
        return True, "nothing to commit"
    kind = str(sprint.get("kind") or "")
    prefix = (
        f"Land {sprint['rung']} TCB MVP sprint {sprint['id']} "
        if kind == "tcb_mvp"
        else f"Land {sprint['rung']} native LXB sprint {sprint['id']} "
    )
    msg = prefix + f"({sprint['title']}).\n"
    rc, out = run_cmd(["git", "commit", "-m", msg], cwd=_ROOT, env=env)
    if rc != 0:
        return False, out
    if push:
        rc, out2 = run_cmd(["git", "push", "origin", "HEAD"], cwd=_ROOT, env=env)
        return rc == 0, out + "\n" + out2
    return True, out


def write_progress(
    path: Path, records: list[SprintRecord], meta: dict[str, Any]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": meta,
        "sprints": [
            {
                "id": r.id,
                "rung": r.rung,
                "status": r.status,
                "attempts": [asdict(a) for a in r.attempts],
            }
            for r in records
        ],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from", dest="fr", default="A-n1d", help="first sprint id")
    ap.add_argument("--to", dest="to", default="F1", help="last sprint id")
    ap.add_argument("--dry-run", action="store_true", help="print plan; no agents")
    ap.add_argument("--gate-only", action="store_true", help="run mechanical gates only")
    ap.add_argument("--commit", action="store_true", help="git commit on green sprint")
    ap.add_argument("--push", action="store_true", help="git push after commit")
    ap.add_argument("--flex", action="store_true", help="force flex for all gates")
    ap.add_argument("--no-flex", action="store_true", help="force local pytest only")
    ap.add_argument("--skip-checker", action="store_true", help="skip checker agent")
    ap.add_argument("--model", default="composer-2.5")
    ap.add_argument(
        "--max-attempts", type=int, default=0, help="override (default from json)"
    )
    ap.add_argument("--gate-timeout", type=int, default=900)
    ap.add_argument("--results-dir", type=Path, default=_DEFAULT_RESULTS)
    args = ap.parse_args(argv)

    cfg = load_sprints()
    max_attempts = args.max_attempts or int(cfg.get("max_attempts", 3))
    sprints = select_sprints(cfg, args.fr, args.to)
    run_id = _utc()
    job_root = args.results_dir / run_id
    job_root.mkdir(parents=True, exist_ok=True)
    progress_path = job_root / "progress.json"

    print(f"ladder run {run_id}")
    print(f"sprints: {[s['id'] for s in sprints]}")
    print(f"results: {job_root}")
    print(f"max_attempts: {max_attempts}")

    if args.dry_run:
        for s in sprints:
            flex = (s.get("use_flex") or args.flex) and not args.no_flex
            print(
                f"  {s['id']} {s['rung']}: wedge={s['wedge']} "
                f"test={s['test']} flex={flex}"
            )
        print("dry-run OK")
        return 0

    load_dotenv_api_key()
    api_key = os.environ.get("CURSOR_API_KEY", "")
    if not args.gate_only and not api_key:
        print(
            "error: CURSOR_API_KEY not set (export or put in ~/.env)",
            file=sys.stderr,
        )
        return 1

    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))
    if str(_HERE) not in sys.path:
        sys.path.insert(0, str(_HERE))
    try:
        from tooling.native_lxb_ladder.prompts import checker_prompt, worker_prompt
    except ImportError:
        from prompts import checker_prompt, worker_prompt  # type: ignore

    records: list[SprintRecord] = []
    meta = {
        "run_id": run_id,
        "from": args.fr,
        "to": args.to,
        "model": args.model,
        "max_attempts": max_attempts,
        "commit": args.commit,
        "push": args.push,
        "started_utc": run_id,
    }

    stopped_early = False
    for sprint in sprints:
        rec = SprintRecord(id=sprint["id"], rung=sprint["rung"])
        records.append(rec)
        write_progress(progress_path, records, meta)
        print(f"\n=== {sprint['id']} {sprint['rung']} — {sprint['title']} ===")

        use_flex = bool(sprint.get("use_flex")) or args.flex
        if args.no_flex:
            use_flex = False

        if args.gate_only:
            ok, log = mechanical_gate(
                sprint, use_flex=use_flex, timeout=args.gate_timeout
            )
            att = AttemptRecord(attempt=1, gate_ok=ok, gate_log=log[-8000:])
            rec.attempts.append(att)
            rec.status = "passed" if ok else "failed"
            write_progress(progress_path, records, meta)
            print("GATE", "PASS" if ok else "FAIL")
            if not ok:
                stopped_early = True
                break
            continue

        prior_gate = ""
        passed = False
        for attempt in range(1, max_attempts + 1):
            att = AttemptRecord(attempt=attempt)
            sprint_job = job_root / f"{sprint['id']}_a{attempt}"
            sprint_job.mkdir(parents=True, exist_ok=True)
            print(f"-- attempt {attempt}/{max_attempts}")

            wprompt = worker_prompt(
                sprint,
                attempt=attempt,
                max_attempts=max_attempts,
                prior_gate=prior_gate,
            )
            status, aid, rid, text = run_agent(
                wprompt,
                model=args.model,
                api_key=api_key,
                label="worker",
                job_dir=sprint_job,
            )
            att.worker_status = status
            att.worker_agent_id = aid
            att.worker_run_id = rid
            att.worker_summary = text[-8000:]
            print(f"\nworker status={status} agent={aid} run={rid}")

            if status in ("startup_error", "error") and not text:
                att.error = status
                rec.attempts.append(att)
                prior_gate = f"worker {status}"
                write_progress(progress_path, records, meta)
                continue

            ok, glog = mechanical_gate(
                sprint, use_flex=use_flex, timeout=args.gate_timeout
            )
            att.gate_ok = ok
            att.gate_log = glog[-12000:]
            (sprint_job / "gate.log").write_text(glog, encoding="utf-8")
            print("GATE", "PASS" if ok else "FAIL")
            if not ok:
                prior_gate = glog[-6000:]
                rec.attempts.append(att)
                write_progress(progress_path, records, meta)
                continue

            if args.skip_checker:
                att.checker_verdict = "PASS"
                att.checker_status = "skipped"
            else:
                cprompt = checker_prompt(
                    sprint, gate_log=glog, worker_summary=att.worker_summary
                )
                cstatus, caid, crid, ctext = run_agent(
                    cprompt,
                    model=args.model,
                    api_key=api_key,
                    label="checker",
                    job_dir=sprint_job,
                )
                att.checker_status = cstatus
                att.checker_agent_id = caid
                att.checker_verdict = parse_checker_verdict(ctext)
                print(f"checker verdict={att.checker_verdict} status={cstatus}")
                if att.checker_verdict != "PASS":
                    prior_gate = ctext[-4000:] or "CHECKER: FAIL"
                    rec.attempts.append(att)
                    write_progress(progress_path, records, meta)
                    continue

            if args.commit:
                cok, cout = git_commit_sprint(sprint, push=args.push)
                att.committed = cok
                (sprint_job / "commit.log").write_text(cout, encoding="utf-8")
                if not cok:
                    att.error = "commit failed"
                    rec.attempts.append(att)
                    write_progress(progress_path, records, meta)
                    prior_gate = cout[-4000:]
                    continue

            rec.attempts.append(att)
            rec.status = "passed"
            write_progress(progress_path, records, meta)
            passed = True
            break

        if not passed:
            rec.status = "failed"
            write_progress(progress_path, records, meta)
            stopped_early = True
            print(f"STOP: {sprint['id']} failed after {max_attempts} attempts")
            break

    if _FLEX_RESIZE.is_file() and any(
        (s.get("use_flex") or args.flex) and not args.no_flex for s in sprints
    ):
        run_cmd([str(_FLEX_RESIZE), "down"], cwd=_ROOT, timeout=300)

    meta["finished_utc"] = _utc()
    meta["stopped_early"] = stopped_early
    write_progress(progress_path, records, meta)

    passed_n = sum(1 for r in records if r.status == "passed")
    print(f"\nDone. passed={passed_n}/{len(records)} progress={progress_path}")
    return 1 if stopped_early else 0


if __name__ == "__main__":
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))
    raise SystemExit(main())
