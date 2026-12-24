"""Drop-in Git custom merge driver for SkyLang `.lx` files (`skylang git-merge`).

Follows Git's custom merge driver protocol (`%O %A %B %L %P`):
1. Runs a 3-way textual merge (`git merge-file -p`, with a pure-Python fallback).
2. Parses the merged `.lx` text; halts fail-closed on parse errors.
3. Adjudicates shared contracts via 3-way WorldDiff (`merge_program_worlds`)
   and runs full Z3 compilation (`compile_source` or `compile_project` with
   in-memory module overlays) to catch silent cross-contract semantic conflicts
   such as invariant violations, policy breaks, and `DoF = 0` overspecification.
4. Writes the clean merged output to `%A` (exit `0`), or writes standard
   conflict markers into `%A` with actionable witness/counterexample details
   on `stderr` (exit `1`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from skylang.loom.compile import CompileResult, compile_source
from skylang.loom.parser import ParseError, parse_source
from skylang.loom.worlds.merge import merge_program_worlds
from skylang.loom.worlds.model import MergeVerdict, ProgramMergeResult
from skylang.project import compile_project, load_project

_HOOK_MARKER = "# managed-by: skylang git-merge --install --hook"


@dataclass
class GitMergeDriverResult:
    exit_code: int
    stage: str  # "clean" | "text_conflict" | "parse_conflict" | "worlddiff_conflict" | "verify_conflict"
    summary: str
    merged_text: str
    target_path: str = ""
    details: List[str] = field(default_factory=list)
    world_merge: Optional[Dict[str, Any]] = None
    compile_diagnostics: List[Dict[str, Any]] = field(default_factory=list)
    failed_obligations: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "exit_code": self.exit_code,
            "stage": self.stage,
            "summary": self.summary,
            "target_path": self.target_path,
            "details": list(self.details),
            "world_merge": self.world_merge,
            "compile_diagnostics": list(self.compile_diagnostics),
            "failed_obligations": list(self.failed_obligations),
        }


def _fallback_three_way_merge(
    base_text: str,
    ours_text: str,
    theirs_text: str,
    *,
    marker_size: int = 7,
) -> Tuple[bool, str]:
    if ours_text == theirs_text or theirs_text == base_text:
        return True, ours_text
    if ours_text == base_text:
        return True, theirs_text
    m_open = "<" * max(1, int(marker_size))
    m_mid = "=" * max(1, int(marker_size))
    m_close = ">" * max(1, int(marker_size))
    ours_body = ours_text if ours_text.endswith("\n") or not ours_text else ours_text + "\n"
    theirs_body = theirs_text if theirs_text.endswith("\n") or not theirs_text else theirs_text + "\n"
    return (
        False,
        f"{m_open} ours\n{ours_body}{m_mid}\n{theirs_body}{m_close} theirs\n",
    )


def three_way_text_merge(
    base_path: Path,
    ours_path: Path,
    theirs_path: Path,
    *,
    marker_size: int = 7,
) -> Tuple[bool, str]:
    """Run 3-way text merge via `git merge-file -p` with pure-Python fallback."""
    ms = max(1, int(marker_size))
    cmd = [
        "git",
        "merge-file",
        "-p",
        "-L",
        "ours",
        "-L",
        "base",
        "-L",
        "theirs",
        f"--marker-size={ms}",
        str(ours_path),
        str(base_path),
        str(theirs_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return _fallback_three_way_merge(
            base_path.read_text(encoding="utf-8"),
            ours_path.read_text(encoding="utf-8"),
            theirs_path.read_text(encoding="utf-8"),
            marker_size=ms,
        )
    if proc.returncode < 0:
        return _fallback_three_way_merge(
            base_path.read_text(encoding="utf-8"),
            ours_path.read_text(encoding="utf-8"),
            theirs_path.read_text(encoding="utf-8"),
            marker_size=ms,
        )
    return (proc.returncode == 0), proc.stdout


def format_semantic_conflict_text(
    ours_text: str,
    theirs_text: str,
    *,
    reason: str,
    detail: str,
    marker_size: int = 7,
) -> str:
    """Wrap exact `ours` and `theirs` revisions in standard Git conflict markers."""
    ms = max(1, int(marker_size))
    m_open = "<" * ms
    m_mid = "=" * ms
    m_close = ">" * ms
    clean_reason = " ".join(reason.splitlines()).strip()
    clean_detail = " ".join(detail.splitlines()).strip()
    ours_body = ours_text if ours_text.endswith("\n") or not ours_text else ours_text + "\n"
    theirs_body = theirs_text if theirs_text.endswith("\n") or not theirs_text else theirs_text + "\n"
    return (
        f"{m_open} ours (SkyLang semantic conflict: {clean_reason})\n"
        f"{ours_body}"
        f"{m_mid}\n"
        f"{theirs_body}"
        f"{m_close} theirs ({clean_detail})\n"
    )


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def _extract_worlddiff_details(pm: ProgramMergeResult) -> List[str]:
    details: List[str] = []
    for scope_key, res in sorted(pm.results.items()):
        if res.verdict != MergeVerdict.EXCLUSIVE:
            continue
        notes = "; ".join(w.notes for w in res.witnesses if w.notes) or "mutually exclusive observable worlds"
        details.append(f"{scope_key}: exclusive ({notes})")
    return details


def _extract_verify_details(res: CompileResult) -> Tuple[List[str], List[Dict[str, Any]]]:
    details: List[str] = []
    failed_obs: List[Dict[str, Any]] = []
    for ob in getattr(res.verify, "obligations", []):
        if getattr(ob, "status", "") == "unsat":
            continue
        cex = dict(getattr(ob, "counterexample", {}) or {})
        entry = {
            "contract": ob.contract,
            "entity": ob.entity,
            "invariant": ob.invariant,
            "formula": ob.formula,
            "status": ob.status,
            "proof_tier": getattr(ob, "proof_tier", "proved_by_z3_oracle"),
            "counterexample": cex,
        }
        failed_obs.append(entry)
        cex_str = ", ".join(f"{k}={v}" for k, v in sorted(cex.items()))
        line = f"{ob.contract} [{ob.entity}.{ob.invariant}] status={ob.status}"
        if cex_str:
            line += f" counterexample={{{cex_str}}}"
        details.append(line)
    if not details:
        for d in res.diagnostics:
            details.append(f"{d.get('stage')}:{d.get('code')} {d.get('message')}")
    return details, failed_obs


def _resolve_project_entry(resolved_target: Path, merged_imports: List[str]) -> Optional[Path]:
    candidate_main = resolved_target.parent / "main.lx"
    if resolved_target.name != "main.lx" and candidate_main.is_file():
        return candidate_main
    if merged_imports and resolved_target.parent.is_dir():
        return resolved_target
    return None


def _try_parse(text: str):
    try:
        return parse_source(text)
    except (ParseError, ValueError):
        return None


def run_git_merge_driver(
    base_path: Path | str,
    ours_path: Path | str,
    theirs_path: Path | str,
    *,
    marker_size: int = 7,
    target_path: Optional[Path | str] = None,
    profile: str = "contract_baseline",
    repo_dir: Optional[Path | str] = None,
    dry_run: bool = False,
) -> GitMergeDriverResult:
    """Execute SkyLang's 3-way semantic Git merge driver against (%O, %A, %B)."""
    base_p = Path(base_path)
    ours_p = Path(ours_path)
    theirs_p = Path(theirs_path)
    ms = max(1, int(marker_size))
    target_str = str(target_path) if target_path is not None else str(ours_p)

    base_text = base_p.read_text(encoding="utf-8")
    ours_text = ours_p.read_text(encoding="utf-8")
    theirs_text = theirs_p.read_text(encoding="utf-8")

    # Step A: 3-way textual merge
    text_clean, merged_text = three_way_text_merge(
        base_p, ours_p, theirs_p, marker_size=ms
    )
    if not text_clean:
        if not dry_run:
            _write_text(ours_p, merged_text)
        return GitMergeDriverResult(
            exit_code=1,
            stage="text_conflict",
            summary=f"textual merge conflict in {target_str}",
            merged_text=merged_text,
            target_path=target_str,
            details=["3-way text merge produced conflict markers"],
        )

    # Step B: Parse merged output
    try:
        merged_prog = parse_source(merged_text)
    except (ParseError, ValueError) as exc:
        detail = str(exc)
        conflicted = format_semantic_conflict_text(
            ours_text,
            theirs_text,
            reason="merged output failed to parse",
            detail=detail,
            marker_size=ms,
        )
        if not dry_run:
            _write_text(ours_p, conflicted)
        return GitMergeDriverResult(
            exit_code=1,
            stage="parse_conflict",
            summary=f"merged output failed to parse in {target_str}",
            merged_text=conflicted,
            target_path=target_str,
            details=[detail],
        )

    # Step C: Determine standalone vs multi-file project verification context
    work_root = Path(repo_dir).resolve() if repo_dir is not None else Path.cwd().resolve()
    if target_path is not None:
        tp = Path(target_path)
        resolved_target = tp.resolve() if tp.is_absolute() else (work_root / tp).resolve()
    else:
        resolved_target = ours_p.resolve()

    entry_lx = _resolve_project_entry(resolved_target, list(merged_prog.imports))
    world_merge_dict: Optional[Dict[str, Any]] = None

    if entry_lx is not None:
        # Multi-file project overlay check
        ours_res, ours_loaded = compile_project(
            entry_lx, run_surfaces=False, overrides={resolved_target: ours_text}
        )
        theirs_res, theirs_loaded = compile_project(
            entry_lx, run_surfaces=False, overrides={resolved_target: theirs_text}
        )
        if (
            ours_loaded is not None
            and theirs_loaded is not None
            and not ours_res.halted
            and not theirs_res.halted
        ):
            try:
                base_loaded = load_project(
                    entry_lx, overrides={resolved_target: base_text}
                )
            except Exception:
                base_loaded = None

            if base_loaded is not None and base_loaded.program.systems:
                pm = merge_program_worlds(
                    base_loaded.program,
                    ours_loaded.program,
                    theirs_loaded.program,
                    profile=profile,
                )
                world_merge_dict = pm.as_dict()
                if pm.verdict == MergeVerdict.EXCLUSIVE:
                    details = _extract_worlddiff_details(pm)
                    scopes = ", ".join(
                        sorted(k for k, v in pm.results.items() if v.verdict == MergeVerdict.EXCLUSIVE)
                    )
                    conflicted = format_semantic_conflict_text(
                        ours_text,
                        theirs_text,
                        reason=f"exclusive WorldDiff on {scopes}",
                        detail=details[0] if details else "mutually exclusive observable worlds",
                        marker_size=ms,
                    )
                    if not dry_run:
                        _write_text(ours_p, conflicted)
                    return GitMergeDriverResult(
                        exit_code=1,
                        stage="worlddiff_conflict",
                        summary=f"WorldDiff semantic conflict on {scopes} in {target_str}",
                        merged_text=conflicted,
                        target_path=target_str,
                        details=details,
                        world_merge=world_merge_dict,
                    )

            merged_res, _ = compile_project(
                entry_lx, run_surfaces=False, overrides={resolved_target: merged_text}
            )
            if merged_res.halted:
                details, failed_obs = _extract_verify_details(merged_res)
                conflicted = format_semantic_conflict_text(
                    ours_text,
                    theirs_text,
                    reason="merged project failed verification",
                    detail=details[0] if details else "Z3 verification halted",
                    marker_size=ms,
                )
                if not dry_run:
                    _write_text(ours_p, conflicted)
                return GitMergeDriverResult(
                    exit_code=1,
                    stage="verify_conflict",
                    summary=f"merged project failed verification in {target_str}",
                    merged_text=conflicted,
                    target_path=target_str,
                    details=details,
                    world_merge=world_merge_dict,
                    compile_diagnostics=list(merged_res.diagnostics),
                    failed_obligations=failed_obs,
                )
        else:
            # Sibling modules are not both cleanly verifiable on disk (e.g.
            # isolated merge of an imported module); fall back to verifying the
            # merged file if it is self-contained with a system and no imports.
            if not merged_prog.imports and merged_prog.systems:
                merged_res = compile_source(
                    merged_text, source_dir=resolved_target.parent, run_surfaces=False
                )
                if merged_res.halted:
                    details, failed_obs = _extract_verify_details(merged_res)
                    conflicted = format_semantic_conflict_text(
                        ours_text,
                        theirs_text,
                        reason="merged file failed verification",
                        detail=details[0] if details else "Z3 verification halted",
                        marker_size=ms,
                    )
                    if not dry_run:
                        _write_text(ours_p, conflicted)
                    return GitMergeDriverResult(
                        exit_code=1,
                        stage="verify_conflict",
                        summary=f"merged file failed verification in {target_str}",
                        merged_text=conflicted,
                        target_path=target_str,
                        details=details,
                        compile_diagnostics=list(merged_res.diagnostics),
                        failed_obligations=failed_obs,
                    )
    else:
        # Standalone `.lx` file
        base_prog = _try_parse(base_text)
        ours_prog = _try_parse(ours_text)
        theirs_prog = _try_parse(theirs_text)
        if (
            base_prog is not None
            and ours_prog is not None
            and theirs_prog is not None
            and base_prog.systems
            and ours_prog.systems
            and theirs_prog.systems
        ):
            pm = merge_program_worlds(
                base_prog, ours_prog, theirs_prog, profile=profile
            )
            world_merge_dict = pm.as_dict()
            if pm.verdict == MergeVerdict.EXCLUSIVE:
                details = _extract_worlddiff_details(pm)
                scopes = ", ".join(
                    sorted(k for k, v in pm.results.items() if v.verdict == MergeVerdict.EXCLUSIVE)
                )
                conflicted = format_semantic_conflict_text(
                    ours_text,
                    theirs_text,
                    reason=f"exclusive WorldDiff on {scopes}",
                    detail=details[0] if details else "mutually exclusive observable worlds",
                    marker_size=ms,
                )
                if not dry_run:
                    _write_text(ours_p, conflicted)
                return GitMergeDriverResult(
                    exit_code=1,
                    stage="worlddiff_conflict",
                    summary=f"WorldDiff semantic conflict on {scopes} in {target_str}",
                    merged_text=conflicted,
                    target_path=target_str,
                    details=details,
                    world_merge=world_merge_dict,
                )

        merged_res = compile_source(
            merged_text, source_dir=resolved_target.parent, run_surfaces=False
        )
        if merged_res.halted:
            details, failed_obs = _extract_verify_details(merged_res)
            conflicted = format_semantic_conflict_text(
                ours_text,
                theirs_text,
                reason="merged file failed verification",
                detail=details[0] if details else "Z3 verification halted",
                marker_size=ms,
            )
            if not dry_run:
                _write_text(ours_p, conflicted)
            return GitMergeDriverResult(
                exit_code=1,
                stage="verify_conflict",
                summary=f"merged file failed verification in {target_str}",
                merged_text=conflicted,
                target_path=target_str,
                details=details,
                world_merge=world_merge_dict,
                compile_diagnostics=list(merged_res.diagnostics),
                failed_obligations=failed_obs,
            )

    # Step D: Clean semantic merge
    if not dry_run:
        _write_text(ours_p, merged_text)
    return GitMergeDriverResult(
        exit_code=0,
        stage="clean",
        summary=f"clean semantic merge for {target_str}",
        merged_text=merged_text,
        target_path=target_str,
        world_merge=world_merge_dict,
    )


def _run_git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def install_git_merge_driver(
    repo_dir: Path | str,
    *,
    install_hook: bool = False,
    force: bool = False,
) -> Dict[str, Any]:
    """Configure local Git repo `.gitattributes` and `merge.skylang.driver`."""
    target = Path(repo_dir).resolve()
    top_proc = _run_git(target, "rev-parse", "--show-toplevel")
    if top_proc.returncode != 0:
        raise RuntimeError(f"not a git repository: {target}: {top_proc.stderr.strip()}")
    toplevel = Path(top_proc.stdout.strip()).resolve()

    git_dir_proc = _run_git(toplevel, "rev-parse", "--git-dir")
    if git_dir_proc.returncode != 0:
        raise RuntimeError(f"unable to resolve git dir: {git_dir_proc.stderr.strip()}")
    raw_git_dir = Path(git_dir_proc.stdout.strip())
    git_dir = raw_git_dir if raw_git_dir.is_absolute() else (toplevel / raw_git_dir).resolve()

    py_posix = Path(sys.executable).resolve().as_posix()
    driver_cmd = f'"{py_posix}" -m skylang git-merge %O %A %B %L %P'

    cfg_name = _run_git(toplevel, "config", "--local", "merge.skylang.name", "SkyLang WorldDiff semantic merge driver")
    if cfg_name.returncode != 0:
        raise RuntimeError(f"git config failed: {cfg_name.stderr.strip()}")
    cfg_drv = _run_git(toplevel, "config", "--local", "merge.skylang.driver", driver_cmd)
    if cfg_drv.returncode != 0:
        raise RuntimeError(f"git config failed: {cfg_drv.stderr.strip()}")

    gitattributes = toplevel / ".gitattributes"
    attr_line = "*.lx merge=skylang"
    attr_updated = False
    if gitattributes.is_file():
        existing = gitattributes.read_text(encoding="utf-8")
        lines = [ln.strip() for ln in existing.splitlines()]
        if attr_line not in lines:
            sep = "" if (not existing or existing.endswith("\n")) else "\n"
            gitattributes.write_text(existing + sep + attr_line + "\n", encoding="utf-8", newline="\n")
            attr_updated = True
    else:
        gitattributes.write_text(attr_line + "\n", encoding="utf-8", newline="\n")
        attr_updated = True

    hook_path: Optional[str] = None
    if install_hook:
        hooks_dir = git_dir / "hooks"
        hooks_dir.mkdir(parents=True, exist_ok=True)
        hook_file = hooks_dir / "pre-merge-commit"
        if hook_file.is_file() and not force:
            cur = hook_file.read_text(encoding="utf-8", errors="replace")
            if _HOOK_MARKER not in cur:
                raise FileExistsError(
                    f"refusing to overwrite existing hook {hook_file}; pass --force to replace"
                )
        toplevel_posix = toplevel.as_posix()
        hook_src = (
            "#!/bin/sh\n"
            f"{_HOOK_MARKER}\n"
            f'exec "{py_posix}" -m skylang check "{toplevel_posix}"\n'
        )
        hook_file.write_text(hook_src, encoding="utf-8", newline="\n")
        try:
            mode = hook_file.stat().st_mode
            hook_file.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
        hook_path = str(hook_file)

    return {
        "ok": True,
        "repo_root": str(toplevel),
        "driver": driver_cmd,
        "gitattributes": str(gitattributes),
        "gitattributes_updated": attr_updated,
        "pre_merge_commit_hook": hook_path,
    }
