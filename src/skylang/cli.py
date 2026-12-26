#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

# Allow running from a source checkout without install.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from skylang import __version__
from skylang.loom.compile import compile_path, write_artifacts  # noqa: E402
from skylang.loom.parser import parse_file  # noqa: E402


def _cmd_compile(args: argparse.Namespace) -> int:
    result = compile_path(
        args.source,
        h_max=args.h_max,
        out_dir=args.out,
        run_surfaces=not args.no_surfaces,
    )
    write_artifacts(result, args.out)
    if args.json:
        from skylang.repair import build_check_repair

        payload = result.as_dict()
        payload["repair"] = build_check_repair(result, target=args.source)
        print(json.dumps(payload, indent=2))
    else:
        hints = result.dof
        print(
            f"structural_hints H={hints.H} band={hints.band} "
            f"halted={result.halted}"
        )
        if result.surfaces is not None:
            n = len(result.surfaces.runs)
            print(f"surfaces={n} lxmap→{args.out / 'bindings.lxmap.json'}")
        if "bytecode" in result.emissions:
            print(f"bytecode (.lxb) → {args.out / 'emit_bytecode.lxb'}")
        if "wasm" in result.emissions:
            print(f"wasm (.wasm) → {args.out / 'emit_wasm.wasm'}")
        print(f"artifacts → {args.out}")
        if result.halted:
            for finding in hints.findings:
                print(f"  hint[{finding.kind}] {finding.module}: {finding.detail}")
            for diagnostic in result.diagnostics:
                print(
                    f"  {diagnostic.get('stage')}:{diagnostic.get('code')} "
                    f"{diagnostic.get('message')}"
                )
            if result.surfaces is not None:
                for err in result.surfaces.errors:
                    print(f"  surface: {err}")
            return 2
    return 1 if result.halted else 0


def _sole_system(program, override: str | None) -> str | None:
    if override is not None:
        return override
    if len(program.systems) != 1:
        print("error: --system required for multi-system programs", file=sys.stderr)
        return None
    return program.systems[0].name


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _cmd_diff(args: argparse.Namespace) -> int:
    old_program = parse_file(args.old) if args.old else None
    if getattr(args, "lock", None) is not None:
        from skylang.project import diff_against_lock

        rep = diff_against_lock(args.lock)
        print(json.dumps(rep.as_dict(), indent=2))
        if rep.compile_halted or not rep.migration_safe:
            return 2
        return 0
    if args.old is None or args.new is None:
        print("error: provide either <old> <new> or --lock <project_dir>", file=sys.stderr)
        return 2
    new_program = parse_file(args.new)
    from skylang.loom.worlds import (
        compare_contract_worlds,
        compare_programs,
        pairwise_document,
        profile_named,
    )

    profile = profile_named(args.profile)
    if args.contract:
        system = _sole_system(old_program, args.system)
        if system is None:
            return 2
        results = {
            f"{system}/{args.contract}": compare_contract_worlds(
                old_program,
                new_program,
                system=system,
                contract=args.contract,
                profile=profile,
            )
        }
    else:
        results = compare_programs(old_program, new_program, profile=profile)
    document = pairwise_document(results)
    print(json.dumps(document.to_dict(), indent=2))
    if any(not result.adjudicable for result in results.values()):
        return 2
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    base_program = parse_file(args.base)
    ours_program = parse_file(args.ours)
    theirs_program = parse_file(args.theirs)
    from skylang.loom.worlds import (
        MergeVerdict,
        merge_contract_worlds,
        merge_program_worlds,
        profile_named,
        three_way_document,
        three_way_program_document,
    )

    profile = profile_named(args.profile)
    system = _sole_system(base_program, args.system)
    if system is None:
        return 2
    digests = {
        "base": _sha256(args.base),
        "ours": _sha256(args.ours),
        "theirs": _sha256(args.theirs),
    }
    contract = args.contract
    if contract is None:
        base_contracts = sorted(
            {c.name for s in base_program.systems if s.name == system for c in s.contracts}
        )
        ours_contracts = sorted(
            {c.name for s in ours_program.systems if s.name == system for c in s.contracts}
        )
        theirs_contracts = sorted(
            {c.name for s in theirs_program.systems if s.name == system for c in s.contracts}
        )
        if len(base_contracts) == 1 and base_contracts == ours_contracts == theirs_contracts:
            contract = base_contracts[0]
        else:
            from skylang.repair import build_merge_repair

            prog_result = merge_program_worlds(
                base_program,
                ours_program,
                theirs_program,
                system=system,
                profile=profile,
            )
            document = three_way_program_document(prog_result, digests=digests)
            payload = document.to_dict()
            payload["repair"] = build_merge_repair(prog_result)
            print(json.dumps(payload, indent=2))
            if prog_result.verdict == MergeVerdict.NON_ADJUDICABLE:
                return 2
            if prog_result.verdict == MergeVerdict.EXCLUSIVE:
                return 1
            return 0
    result = merge_contract_worlds(
        base_program,
        ours_program,
        theirs_program,
        system=system,
        contract=contract,
        profile=profile,
    )
    from skylang.repair import build_merge_repair

    document = three_way_document(result, digests=digests)
    payload = document.to_dict()
    payload["repair"] = build_merge_repair(result)
    print(json.dumps(payload, indent=2))
    if result.verdict == MergeVerdict.NON_ADJUDICABLE:
        return 2
    if result.verdict == MergeVerdict.EXCLUSIVE:
        return 1
    return 0


def _cmd_git_merge(args: argparse.Namespace) -> int:
    from skylang.loom.worlds.git_driver import (
        install_git_merge_driver,
        run_git_merge_driver,
    )

    if args.install is not None:
        try:
            rep = install_git_merge_driver(
                args.install,
                install_hook=bool(args.hook),
                force=bool(args.force),
            )
        except (FileExistsError, RuntimeError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(rep, indent=2))
        else:
            print(f"installed SkyLang Git merge driver in {rep['repo_root']}")
            print(f"  gitattributes: {rep['gitattributes']}")
            print(f"  driver: {rep['driver']}")
            if rep["pre_merge_commit_hook"]:
                print(f"  hook: {rep['pre_merge_commit_hook']}")
        return 0

    if args.base is None or args.ours is None or args.theirs is None:
        print(
            "error: provide <base> <ours> <theirs> [marker_size] [path] or --install [repo_dir]",
            file=sys.stderr,
        )
        return 2

    res = run_git_merge_driver(
        args.base,
        args.ours,
        args.theirs,
        marker_size=args.marker_size,
        target_path=args.target_path,
        profile=args.profile,
        dry_run=bool(args.dry_run),
    )
    if args.json:
        print(json.dumps(res.as_dict(), indent=2))
    elif res.exit_code != 0:
        print(f"skylang git-merge [{res.stage}]: {res.summary}", file=sys.stderr)
        for detail in res.details:
            print(f"  - {detail}", file=sys.stderr)
    return res.exit_code


def _cmd_check(args: argparse.Namespace) -> int:
    no_z3 = bool(getattr(args, "no_z3", False))
    require_e3 = bool(getattr(args, "require_e3", False))
    from skylang.project import compile_project, load_project

    res, loaded = compile_project(args.target, run_surfaces=False, no_z3=no_z3, require_e3=require_e3)
    if args.out is not None and res.ui_ir is not None:
        from skylang.loom.ir.ui_ir import ui_ir_json

        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "ui_ir.json").write_text(ui_ir_json(res.ui_ir), encoding="utf-8", newline="\n")
    rep = None
    if loaded is not None and not no_z3:
        from skylang.project import diff_against_lock

        rep = diff_against_lock(args.target)
    ref_rep = None
    if getattr(args, "refines", None) is not None and loaded is not None:
        from skylang.loom.worlds.refinement import verify_refinement

        try:
            spec_prog = load_project(args.refines).program
        except Exception:
            spec_prog = parse_file(args.refines)
        ref_rep = verify_refinement(spec_prog, loaded.program)

    if args.json:
        from skylang.repair import build_check_repair

        payload = res.as_dict()
        if rep is not None:
            payload["lock_diff"] = rep.as_dict()
        if ref_rep is not None:
            payload["refinement"] = ref_rep.as_dict()
        payload["repair"] = build_check_repair(
            res,
            loaded=loaded,
            target=args.target,
            refinement=ref_rep,
            lock_diff=rep,
        )
        print(json.dumps(payload, indent=2))
    else:
        v = res.verify
        tiers_count: dict[str, int] = {}
        for t in v.proof_tiers.values():
            tiers_count[t] = tiers_count.get(t, 0) + 1
        tier_str = " ".join(f"{k}={cnt}" for k, cnt in sorted(tiers_count.items()))
        print(
            f"halted={res.halted} obligations={len(v.obligations)} "
            f"cache_hits={v.cache_hits} cache_misses={v.cache_misses} solve_ms={v.solve_ms}"
            + (f" tiers=[{tier_str}]" if tier_str else "")
            + (f" screen_verification={res.ui_ir['verification']['status']}" if res.ui_ir else "")
        )
        for d in res.diagnostics:
            severity = f"{d['severity']} " if d.get("stage") == "screen_verify" else ""
            print(f"  {severity}{d.get('stage')}:{d.get('code')} {d.get('message')}")
            if d.get("trace"):
                events = [step["event"] + "(" + ", ".join(f"{key}={value!r}" for key, value in step["args"].items()) + ")"
                          for step in d["trace"]]
                print(f"    trace: {' -> '.join(events)}")
        for ob in v.obligations:
            if ob.status != "unsat":
                ce_str = ", ".join(f"{k}={val}" for k, val in sorted(ob.counterexample.items()))
                line = f"  FAILED {ob.contract} [{ob.entity}.{ob.invariant}] status={ob.status}"
                if ce_str:
                    line += f" counterexample={{{ce_str}}}"
                print(line)
        if rep is not None and rep.has_lock:
            print(f"lock_rev={rep.lock_revision} migration_safe={rep.migration_safe}")
        if ref_rep is not None:
            print(f"refinement spec={ref_rep.spec_system} impl={ref_rep.impl_system} passed={ref_rep.passed}")
            for f in ref_rep.failures:
                print(f"  {f.code} [{f.scope}]: {f.message}", file=sys.stderr)
    if res.halted or (ref_rep is not None and not ref_rep.passed):
        return 2
    return 0


def _cmd_collapse(args: argparse.Namespace) -> int:
    from skylang.loom.worlds.collapse import build_collapse_plan, collapse_program
    from skylang.project import load_project

    try:
        prog = load_project(args.target).program
    except Exception:
        prog = parse_file(args.target)

    if args.plan:
        plan = build_collapse_plan(prog, max_worlds=args.max_worlds)
        if args.json:
            from skylang.repair import build_collapse_plan_repair

            payload = plan.as_dict()
            payload["repair"] = build_collapse_plan_repair(plan, target=args.target)
            print(json.dumps(payload, indent=2))
        else:
            print(f"spec={plan.spec_system} dof={plan.dof_spec} has_empty={plan.has_empty} open_scopes={len(plan.open_scopes)}")
        return 2 if plan.has_empty else 0

    choices = None
    mode = "defaults"
    if args.choices is not None:
        choices = json.loads(args.choices.read_text(encoding="utf-8"))
        mode = "choices"
    res = collapse_program(prog, mode=mode, choices=choices, impl_name=args.impl)
    if args.out is not None and res.ok:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(res.source_lx, encoding="utf-8")
    if args.json:
        from skylang.repair import build_collapse_result_repair

        payload = res.as_dict()
        payload["repair"] = build_collapse_result_repair(res, target=args.target)
        print(json.dumps(payload, indent=2))
    else:
        print(f"ok={res.ok} spec={res.spec_system} impl={res.impl_system} refinement_passed={res.refinement_passed}")
        for fail in res.refinement_failures:
            print(f"  {fail.get('code')} [{fail.get('scope')}]: {fail.get('message')}", file=sys.stderr)
    return 0 if res.ok else 2


def _find_native_binary(name: str) -> Path | None:
    import os
    import shutil

    ext = ".exe" if os.name == "nt" else ""
    for profile in ("release", "debug"):
        cand = ROOT / "rust" / "target" / profile / f"{name}{ext}"
        if cand.is_file():
            return cand
    found = shutil.which(name)
    return Path(found) if found else None


def _source_contract_ir(target: Path) -> dict | None:
    from skylang.loom.ir.contract_ir import contract_ir
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.project import load_project

    try:
        prog = load_project(target).program
    except Exception:
        prog = parse_file(target)
    desugar_ergonomics(prog)
    return contract_ir(prog)


def _cmd_verify_cert(args: argparse.Namespace) -> int:
    expected_ir = None
    if getattr(args, "source", None) is not None:
        expected_ir = _source_contract_ir(args.source)
        if expected_ir is None:
            print(f"--source {args.source} declares no system to bind the certificate to", file=sys.stderr)
            return 2
    if getattr(args, "native", False):
        import subprocess

        bin_path = _find_native_binary("skylang-verify")
        if bin_path is None:
            print("native binary 'skylang-verify' not found; build with `cargo build --release --manifest-path rust/Cargo.toml`", file=sys.stderr)
            return 2
        cmd = [str(bin_path), str(args.cert)]
        if args.strict_no_oracle:
            cmd.append("--strict-no-oracle")
        if args.json:
            cmd.append("--json")
        if expected_ir is not None:
            import tempfile

            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
                json.dump(expected_ir, fh)
            cmd += ["--ir", fh.name]
        try:
            return subprocess.run(cmd, check=False).returncode
        finally:
            if expected_ir is not None:
                Path(fh.name).unlink(missing_ok=True)

    from skylang.kernel_e3.certificate import verify_proof_certificate

    cert_data = json.loads(args.cert.read_text(encoding="utf-8"))
    res = verify_proof_certificate(
        cert_data, require_no_oracle=bool(args.strict_no_oracle), expected_ir=expected_ir
    )
    if args.json:
        print(json.dumps(res.as_dict(), indent=2))
    else:
        print(
            f"ok={res.ok} checked={res.checked_count} oracle={res.oracle_count} reason={res.reason}"
        )
    return 0 if res.ok else 1


def _cmd_worlds(args: argparse.Namespace) -> int:
    from skylang.loom.worlds.enumerate import enumerate_system_worlds
    from skylang.project import load_project

    try:
        prog = load_project(args.target).program
    except Exception:
        prog = parse_file(args.target)
    rep = enumerate_system_worlds(prog, max_worlds=args.max_worlds)
    if args.json:
        print(json.dumps(rep.as_dict(), indent=2))
    else:
        print(f"system={rep.system} max_worlds={rep.max_worlds} has_empty={rep.has_empty}")
        for sc in rep.scopes:
            print(
                f"  [{sc.kind}] {sc.scope}: status={sc.status} witnesses={sc.witness_count} "
                f"dof={sc.declared_dof} outcomes={sc.declared_outcomes} free={sc.free_dimensions}"
            )
    return 2 if rep.has_empty else 0


def _cmd_lock(args: argparse.Namespace) -> int:
    from skylang.project import ProjectError, write_lockfile

    try:
        lp = write_lockfile(args.target)
    except ProjectError as exc:
        print(f"error[{exc.code}]: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {lp}")
    return 0


def _cmd_migrate(args: argparse.Namespace) -> int:
    from skylang.project import diff_against_lock, resolve_entry_path, write_lockfile

    entry = resolve_entry_path(args.target)
    rep = diff_against_lock(entry)
    if args.json:
        print(json.dumps(rep.as_dict(), indent=2))
    if rep.compile_halted or not rep.migration_safe:
        if not args.json:
            for d in rep.migration_diagnostics:
                print(f"  {d.get('code')}: {d.get('message')} cex={d.get('counterexample')}", file=sys.stderr)
        return 2
    if not rep.migration_sql:
        if not args.json:
            print("no schema migration needed")
        return 0
    mig_dir = entry.parent / "migrations"
    mig_dir.mkdir(parents=True, exist_ok=True)
    mig_path = mig_dir / rep.migration_name
    mig_path.write_text(rep.migration_sql, encoding="utf-8")
    if not args.json:
        print(f"wrote {mig_path}")
    if args.apply:
        lp = write_lockfile(entry, applied_migration=rep.migration_name)
        if not args.json:
            print(f"updated {lp}")
    return 0


def _cmd_lsp(args: argparse.Namespace) -> int:
    if getattr(args, "native", False):
        import subprocess

        bin_path = _find_native_binary("skylang-native")
        if bin_path is None:
            print(
                "native binary 'skylang-native' not found; build with `cargo build --release --manifest-path rust/Cargo.toml`",
                file=sys.stderr,
            )
            return 2
        proc = subprocess.run([str(bin_path), "lsp"], check=False)
        return proc.returncode

    from skylang.lsp.server import run_stdio_server

    return run_stdio_server(use_z3=not getattr(args, "no_z3", False))


def _cmd_mcp(args: argparse.Namespace) -> int:
    from skylang.mcp.server import run_stdio_server

    return run_stdio_server(
        workspace_root=args.root,
        default_no_z3=bool(getattr(args, "no_z3", False)),
    )


def _cmd_studio(args: argparse.Namespace) -> int:
    import os
    from skylang.studio_server import serve_studio

    target = args.target
    if target is None:
        default_tower = ROOT / "examples" / "grid_control_tower"
        target = default_tower if default_tower.is_dir() else Path(".")
    db_url = args.db_url or os.environ.get("LX_DATABASE_URL")
    return serve_studio(
        target,
        host=args.host,
        port=args.port,
        db_url=db_url,
        open_browser=not args.no_open,
    )


def _cmd_build(args: argparse.Namespace) -> int:
    from skylang.build import build_project

    rep = build_project(args.target, args.out)
    if args.json:
        print(json.dumps(rep.as_dict(), indent=2))
    else:
        if rep.halted:
            for d in rep.diagnostics:
                print(
                    f"  {d.get('stage')}:{d.get('code')} {d.get('message')}",
                    file=sys.stderr,
                )
        else:
            print(f"built {rep.system} -> {rep.out_dir} ({len(rep.files)} files)")
    return 2 if rep.halted else 0


def _cmd_check_ui(args: argparse.Namespace) -> int:
    from skylang.check_ui import check_ui

    try:
        report = check_ui(args.ui_path, build_dir=args.build_dir, allow_files=args.allow_file)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for violation in report["violations"]:
            print("{file}:{line}: {code}: {message}\n  Hint: {hint}".format(**violation), file=sys.stderr)
        if report["ok"]:
            print(f"UI membrane check passed ({len(report['checked_files'])} files checked).")
    return 0 if report["ok"] else 2


def _cmd_ui_conformance(args: argparse.Namespace) -> int:
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        print("ui-conformance requires Node.js 20 or later.", file=sys.stderr)
        return 2
    if args.sequences < 1 or args.windows < 1:
        print("--sequences and --windows must be positive.", file=sys.stderr)
        return 2
    driver = Path(__file__).with_name("ui_conformance.mjs")
    return subprocess.run([
        node, str(driver), str(args.build_dir.resolve()), str(args.bundle.resolve()),
        str(args.seed), str(args.sequences), str(args.windows), args.screen or "",
    ]).returncode


def _cmd_init(args: argparse.Namespace) -> int:
    from skylang.cli_dx import init_project

    try:
        res = init_project(
            args.dir,
            name=args.name,
            template=args.template,
            force=bool(args.force),
        )
    except (FileExistsError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"initialized {res['system']} ({res['template']}) -> {res['dir']}")
        for rel in res["files"]:
            print(f"  created {rel}")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    from skylang.cli_dx import format_doctor_report, run_doctor

    rep = run_doctor(strict=bool(args.strict))
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(format_doctor_report(rep))
    return 0 if rep["ok"] else 1


def _cmd_fabric_new(args: argparse.Namespace) -> int:
    from skylang.fabrics.scaffold import scaffold_fabric

    try:
        result = scaffold_fabric(args.dir, name=args.name, lang=args.lang, fn=args.fn, effect=args.effect)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for path in result["files"]:
            print(f"  created {path}")
        print("\nAdd inside your Loom system:\n")
        print(result["lx_snippet"])
        if result["workflow_snippet"]:
            print()
            print(result["workflow_snippet"])
    return 0


def main(argv: list[str] | None = None) -> int:
    from skylang.fabrics.scaffold import SCAFFOLD_LANGUAGES

    parser = argparse.ArgumentParser(
        prog="skylang", description="SkyLang compiler, proof cache, lockfile, and workbench"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    compile_parser = sub.add_parser("compile", help="Compile a .lx program")
    compile_parser.add_argument("source", type=Path, help="Path to .lx source")
    compile_parser.add_argument(
        "--out", type=Path, default=Path("out"), help="Artifact directory"
    )
    compile_parser.add_argument(
        "--h-max",
        type=int,
        default=8,
        help="Structural-hint threshold (informational; does not gate emission)",
    )
    compile_parser.add_argument("--json", action="store_true", help="Print compile report JSON")
    compile_parser.add_argument(
        "--no-surfaces",
        action="store_true",
        help="Skip foreign surface parse/bind/project",
    )
    compile_parser.set_defaults(func=_cmd_compile)

    # `diff` is the preferred name; `compare` is kept as a back-compat alias.
    for name, help_text in (
        ("diff", "WorldDiff: compare logical worlds between two .lx revisions"),
        ("compare", "Alias of diff (back-compat)"),
    ):
        diff_parser = sub.add_parser(name, help=help_text)
        diff_parser.add_argument("old", type=Path, nargs="?", help="Previous .lx source")
        diff_parser.add_argument("new", type=Path, nargs="?", help="Revised .lx source")
        diff_parser.add_argument("--lock", type=Path, help="Compare project directory against skylang.lock.json")
        diff_parser.add_argument(
            "--profile",
            default="contract_baseline",
            help="Observation profile name",
        )
        diff_parser.add_argument("--system", help="System name (default: sole system)")
        diff_parser.add_argument("--contract", help="Compare a single contract")
        diff_parser.set_defaults(func=_cmd_diff)

    merge_parser = sub.add_parser(
        "merge", help="Three-way world composition (base/ours/theirs)"
    )
    merge_parser.add_argument("base", type=Path, help="Common ancestor .lx source")
    merge_parser.add_argument("ours", type=Path, help="Our revision .lx source")
    merge_parser.add_argument("theirs", type=Path, help="Their revision .lx source")
    merge_parser.add_argument(
        "--profile",
        default="contract_baseline",
        help="Observation profile name",
    )
    merge_parser.add_argument("--system", help="System name (default: sole system)")
    merge_parser.add_argument(
        "--contract", help="Contract name (default: sole contract of the system)"
    )
    merge_parser.set_defaults(func=_cmd_merge)

    git_merge_parser = sub.add_parser(
        "git-merge", help="Git custom merge driver (%O %A %B [marker_size] [path]) for .lx files"
    )
    git_merge_parser.add_argument("base", type=Path, nargs="?", help="Common ancestor temp file (%O)")
    git_merge_parser.add_argument("ours", type=Path, nargs="?", help="Current branch temp file (%A)")
    git_merge_parser.add_argument("theirs", type=Path, nargs="?", help="Incoming branch temp file (%B)")
    git_merge_parser.add_argument("marker_size", type=int, nargs="?", default=7, help="Conflict marker size (%L)")
    git_merge_parser.add_argument("target_path", nargs="?", default=None, help="Repository-relative file path (%P)")
    git_merge_parser.add_argument("--install", type=Path, nargs="?", const=Path("."), default=None, help="Configure .gitattributes and git config merge.skylang.driver in repo_dir")
    git_merge_parser.add_argument("--hook", action="store_true", help="With --install, also install a pre-merge-commit hook running skylang check")
    git_merge_parser.add_argument("--force", action="store_true", help="With --install --hook, overwrite an existing pre-merge-commit hook")
    git_merge_parser.add_argument("--profile", default="contract_baseline", help="Observation profile name")
    git_merge_parser.add_argument("--dry-run", action="store_true", help="Do not overwrite ours (%A)")
    git_merge_parser.add_argument("--json", action="store_true", help="Print JSON result")
    git_merge_parser.set_defaults(func=_cmd_git_merge)

    check_parser = sub.add_parser("check", help="Compile multi-file project with proof cache & lock check")
    check_parser.add_argument("target", type=Path, nargs="?", default=Path("."), help="Project dir or .lx entry")
    check_parser.add_argument("--refines", type=Path, default=None, help="Verify realization refines a higher-DoF spec .lx or project")
    check_parser.add_argument("--no-z3", action="store_true", help="Run E3 constructive kernel only without importing Z3")
    check_parser.add_argument("--require-e3", action="store_true", help="Fail closed if any obligation relies on proved_by_z3_oracle")
    check_parser.add_argument("--json", action="store_true", help="Print JSON report")
    check_parser.add_argument("--out", type=Path, help="Write ui_ir.json for projects with screens")
    check_parser.set_defaults(func=_cmd_check)

    cert_parser = sub.add_parser("verify-cert", help="Independently verify a proof_cert.json without Z3")
    cert_parser.add_argument("cert", type=Path, help="Path to proof_cert.json")
    cert_parser.add_argument("--strict-no-oracle", action="store_true", help="Reject certificates containing z3_oracle entries")
    cert_parser.add_argument("--native", action="store_true", help="Delegate verification to the zero-dependency Rust skylang-verify binary")
    cert_parser.add_argument("--json", action="store_true", help="Print JSON result")
    cert_parser.add_argument("--source", type=Path, help="Project dir or .lx entry the certificate must be bound to (its contract IR)")
    cert_parser.set_defaults(func=_cmd_verify_cert)

    worlds_parser = sub.add_parser("worlds", help="Enumerate Z3 AllSAT logical worlds and free dimensions")
    worlds_parser.add_argument("target", type=Path, nargs="?", default=Path("."), help="Project dir or .lx entry")
    worlds_parser.add_argument("--max-worlds", type=int, default=8, help="Max witnesses to enumerate per scope (default: 8)")
    worlds_parser.add_argument("--json", action="store_true", help="Print JSON world enumeration report")
    worlds_parser.set_defaults(func=_cmd_worlds)

    collapse_parser = sub.add_parser("collapse", help="Deterministically collapse open-DoF spec into a verified refinement")
    collapse_parser.add_argument("target", type=Path, nargs="?", default=Path("."), help="Project dir or .lx entry")
    collapse_parser.add_argument("--plan", action="store_true", help="Emit collapse plan JSON of open dimensions and defaults")
    collapse_parser.add_argument("--defaults", action="store_true", help="Collapse using progressive defaults (default)")
    collapse_parser.add_argument("--choices", type=Path, default=None, help="JSON file of pin/abstract choices")
    collapse_parser.add_argument("--impl", default=None, help="Target realization system name")
    collapse_parser.add_argument("--out", type=Path, default=None, help="Write realized .lx source to path when verified")
    collapse_parser.add_argument("--max-worlds", type=int, default=8, help="Max witnesses for plan enumeration")
    collapse_parser.add_argument("--json", action="store_true", help="Print JSON report")
    collapse_parser.set_defaults(func=_cmd_collapse)

    lock_parser = sub.add_parser("lock", help="Write or update skylang.lock.json")
    lock_parser.add_argument("target", type=Path, nargs="?", default=Path("."), help="Project dir or .lx entry")
    lock_parser.set_defaults(func=_cmd_lock)

    mig_parser = sub.add_parser("migrate", help="Generate Z3-verified numbered SQL migration against lockfile")
    mig_parser.add_argument("target", type=Path, nargs="?", default=Path("."), help="Project dir or .lx entry")
    mig_parser.add_argument("--apply", action="store_true", help="Advance skylang.lock.json after writing migration")
    mig_parser.add_argument("--json", action="store_true", help="Print JSON diff report")
    mig_parser.set_defaults(func=_cmd_migrate)

    studio_parser = sub.add_parser("studio", help="Launch local disk-synced SkyLang Studio workbench")
    studio_parser.add_argument("target", type=Path, nargs="?", default=None, help="Project dir or .lx entry")
    studio_parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    studio_parser.add_argument("--port", type=int, default=4173, help="Bind port (default: 4173)")
    studio_parser.add_argument("--db-url", help="PostgreSQL connection URL (optional; defaults to in-memory runtime)")
    studio_parser.add_argument("--no-open", action="store_true", help="Do not open browser automatically")
    studio_parser.set_defaults(func=_cmd_studio)

    build_parser = sub.add_parser(
        "build", help="Compile & emit deployable Node/Express + PG16 server, migrations, Wasm & typed SDK"
    )
    build_parser.add_argument("target", type=Path, nargs="?", default=Path("."), help="Project dir or .lx entry")
    build_parser.add_argument("--out", type=Path, default=Path("dist"), help="Output build directory")
    build_parser.add_argument("--json", action="store_true", help="Print build manifest JSON")
    build_parser.set_defaults(func=_cmd_build)

    check_ui_parser = sub.add_parser("check-ui", help="Check rendering code for UI membrane violations")
    check_ui_parser.add_argument("ui_path", type=Path, help="Rendering source file or directory")
    check_ui_parser.add_argument("--build-dir", type=Path, help="Build output directory with ui_ir.json")
    check_ui_parser.add_argument("--json", action="store_true", help="Print JSON diagnostics")
    check_ui_parser.add_argument(
        "--allow-file", action="append", type=Path, default=[],
        help="Exempt a file relative to the UI directory or single file's parent (repeatable)",
    )
    check_ui_parser.set_defaults(func=_cmd_check_ui)

    conformance_parser = sub.add_parser(
        "ui-conformance", help="Compare a browser bundle against the generated screen core in jsdom",
        epilog=(
            "Install jsdom and typescript in the app or build directory. Supply a standalone browser "
            "script that mounts into #root and uses hash history for screens with routes. "
            "Expose each state field with data-lx-state and optionally expose derives with data-lx-derive. "
            "Use raw strings, JSON for other values, or native form values. "
            "Mark clickable controls with data-lx-action and give parameterized actions a "
            "data-lx-args JSON object matching the click's payload. See screens/<Name>.hooks.json "
            "for hook names and parameters. Browser fetches receive a deterministic REQUEST_FAILED response."
        ),
    )
    conformance_parser.add_argument("build_dir", type=Path, help="Directory produced by skylang build")
    conformance_parser.add_argument("--bundle", type=Path, required=True, help="Standalone browser JavaScript file")
    conformance_parser.add_argument("--seed", type=int, default=0, help="Random seed (default: 0)")
    conformance_parser.add_argument("--sequences", type=int, default=200, help="Sequence count (default: 200)")
    conformance_parser.add_argument("--windows", type=int, default=2, help="Independent windows per sequence (default: 2)")
    conformance_parser.add_argument("--screen", help="Screen name when a build contains multiple screens")
    conformance_parser.set_defaults(func=_cmd_ui_conformance)

    lsp_parser = sub.add_parser("lsp", help="Run JSON-RPC 2.0 Language Server over stdio")
    lsp_parser.add_argument("--no-z3", action="store_true", help="Run E3 constructive kernel only without importing Z3")
    lsp_parser.add_argument("--native", action="store_true", help="Delegate to the zero-dependency Rust skylang-native LSP server")
    lsp_parser.set_defaults(func=_cmd_lsp)

    mcp_parser = sub.add_parser("mcp", help="Run zero-dependency stdlib MCP guardrail server over stdio")
    mcp_parser.add_argument("--root", type=Path, default=None, help="Confine tool file paths to this workspace directory")
    mcp_parser.add_argument("--no-z3", action="store_true", help="Default skylang_check to E3 constructive kernel only")
    mcp_parser.set_defaults(func=_cmd_mcp)

    init_parser = sub.add_parser("init", help="Scaffold a verified SkyLang starter project")
    init_parser.add_argument("dir", type=Path, nargs="?", default=Path("."), help="Target directory (default: current directory)")
    init_parser.add_argument("--name", default=None, help="System identifier (default: PascalCase directory name)")
    init_parser.add_argument("--template", choices=["loom-forge", "e3"], default="loom-forge", help="Project template (default: loom-forge)")
    init_parser.add_argument("--force", action="store_true", help="Overwrite existing scaffold files")
    init_parser.add_argument("--json", action="store_true", help="Print JSON summary")
    init_parser.set_defaults(func=_cmd_init)

    fabric_parser = sub.add_parser("fabric", help="Manage polyglot fabrics")
    fabric_sub = fabric_parser.add_subparsers(dest="fabric_command", required=True)
    fabric_new = fabric_sub.add_parser("new", help="Scaffold a fabric and print its Loom declaration")
    fabric_new.add_argument("name", help="Loom fabric identifier")
    fabric_new.add_argument("--lang", choices=SCAFFOLD_LANGUAGES, required=True)
    fabric_new.add_argument("--effect", action="store_true", help="Declare an effect function and show a workflow example")
    fabric_new.add_argument("--fn", default="run", help="Function identifier (default: run)")
    fabric_new.add_argument("--dir", type=Path, default=Path("."), help="Project directory (default: current directory)")
    fabric_new.add_argument("--json", action="store_true", help="Print files and snippets as JSON")
    fabric_new.set_defaults(func=_cmd_fabric_new)

    doctor_parser = sub.add_parser("doctor", help="Check Python, Z3, Node, Rust/Cargo/wasm32, and PostgreSQL toolchains")
    doctor_parser.add_argument("--strict", action="store_true", help="Fail if any optional toolchain check is not ok")
    doctor_parser.add_argument("--json", action="store_true", help="Print JSON diagnostics")
    doctor_parser.set_defaults(func=_cmd_doctor)

    # Back-compat: `skylang path.lx` behaves like compile.
    if argv is None:
        argv = sys.argv[1:]
    if argv and not argv[0].startswith("-") and argv[0] not in {
        "compile",
        "compare",
        "diff",
        "merge",
        "git-merge",
        "check",
        "check-ui",
        "verify-cert",
        "worlds",
        "collapse",
        "lock",
        "migrate",
        "studio",
        "build",
        "ui-conformance",
        "lsp",
        "mcp",
        "init",
        "doctor",
        "-h",
        "--help",
    }:
        if Path(argv[0]).suffix == ".lx" or "/" in argv[0] or argv[0].endswith(".lx"):
            argv = ["compile", *argv]

    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
