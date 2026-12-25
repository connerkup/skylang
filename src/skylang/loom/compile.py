from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from skylang.loom.dof.linter import DoFReport, analyze_program
from skylang.loom.ir.contract_ir import contract_ir
from skylang.loom.emitters import (
    emit_openapi_program,
    emit_outbox_dispatcher,
    emit_sql,
    emit_terraform,
    emit_transition_sql,
    emit_typescript_program,
)
from skylang.loom.ir.graph import GraphIR, build_graph_ir
from skylang.loom.ir.transition import (
    TransitionLoweringError,
    TransitionProgram,
    lower_program,
)
from skylang.loom.parser import ParseError, parse_source
from skylang.loom.semantics import ResolutionError, ResolvedProgram, resolve_program
from skylang.loom.surfaces.pipeline import SurfacePipelineResult, run_surface_pipeline
from skylang.loom.verify.report import VerifyReport
from skylang.loom.verify.guarantees import GuaranteeReport, verify_guarantees
from skylang.loom.verify.patches import verify_patches, PatchVerificationError


from skylang.clay.backend import compile_to_bytecode, compile_to_wasm
from skylang.clay.backend.wasm_compiler import compile_forge_to_wasm


@dataclass
class CompileResult:
    dof: DoFReport
    verify: VerifyReport
    guarantees: GuaranteeReport
    graph: GraphIR
    emissions: Dict[str, Any]
    halted: bool
    surfaces: Optional[SurfacePipelineResult] = None
    diagnostics: list[dict] = field(default_factory=list)
    ui_ir: dict | None = None
    resolved: ResolvedProgram | None = field(default=None, repr=False, compare=False)

    def as_dict(self) -> dict:
        emissions_summary = {}
        for k, v in self.emissions.items():
            if isinstance(v, bytes):
                emissions_summary[k] = f"<binary {len(v)} bytes>"
            elif isinstance(v, dict):
                emissions_summary[k] = {
                    sub_k: f"<binary {len(sub_v)} bytes>" if isinstance(sub_v, bytes) else sub_v
                    for sub_k, sub_v in v.items()
                }
            else:
                emissions_summary[k] = v
        payload: Dict[str, Any] = {
            "halted": self.halted,
            # Heuristic structural hints — not the semantic DoF measure.
            "structural_hints": self.dof.as_dict(),
            "dof": self.dof.as_dict(),
            "verify": self.verify.as_dict(),
            "guarantees": self.guarantees.as_dict(),
            "graph": self.graph.to_dict(),
            "emissions": emissions_summary,
            "diagnostics": self.diagnostics,
        }
        if self.surfaces is not None:
            payload["surfaces"] = self.surfaces.as_dict()
        if self.ui_ir is not None:
            payload["ui_ir"] = self.ui_ir
        return payload


def _emit_all(program, transitions: TransitionProgram) -> Dict[str, Any]:
    emissions: Dict[str, Any] = {}
    sql_chunks: list[str] = []
    dispatcher_chunks: list[str] = []
    tf_chunks: list[str] = []
    for system in program.systems:
        sql_chunks.append(emit_sql(system, transitions))
        dispatcher = emit_outbox_dispatcher(system, transitions)
        if dispatcher:
            dispatcher_chunks.append(dispatcher)
        tf = emit_terraform(system)
        if tf:
            tf_chunks.append(tf)
    if sql_chunks:
        emissions["sql"] = "\n".join(sql_chunks)
    typescript = emit_typescript_program(program.systems, transitions)
    if typescript:
        emissions["typescript"] = typescript
    openapi = emit_openapi_program(program.systems, transitions)
    if openapi:
        emissions["openapi"] = openapi
    if dispatcher_chunks:
        emissions["dispatcher"] = "\n".join(dispatcher_chunks)
    if tf_chunks:
        emissions["terraform"] = "\n".join(tf_chunks)

    migrations = emit_transition_sql(program)
    if migrations:
        emissions["migrations"] = migrations

    forge_clay: dict[str, str] = {}
    forge_wasm: dict[str, bytes] = {}
    for system in program.systems:
        for joint in getattr(system, "forge_joints", []):
            z_mod = getattr(joint, "resolved_z_module", None)
            if z_mod is not None:
                clay_src, wasm_bytes = compile_forge_to_wasm(z_mod)
                forge_clay[joint.name] = clay_src
                forge_wasm[joint.name] = wasm_bytes
    if forge_clay:
        emissions["forge_clay"] = forge_clay
    if forge_wasm:
        emissions["forge_wasm"] = forge_wasm

    try:
        bytecode = compile_to_bytecode(program)
        emissions["bytecode"] = bytecode.to_bytes()
    except Exception:
        pass

    try:
        wasm_bytes = compile_to_wasm(program)
        emissions["wasm"] = wasm_bytes
    except Exception:
        pass

    return emissions


def _halted_result(
    *,
    diagnostics: list[dict],
    notes: str,
    dof: DoFReport | None = None,
) -> CompileResult:
    return CompileResult(
        dof=dof or DoFReport(),
        verify=VerifyReport(passed=False, notes=notes),
        guarantees=GuaranteeReport(),
        graph=GraphIR(),
        emissions={},
        halted=True,
        diagnostics=diagnostics,
    )


def _compile_parsed_program(
    program,
    h_max: int = 8,
    *,
    source_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    run_surfaces: bool = True,
    use_cache: bool = True,
    no_z3: bool = False,
    require_e3: bool = False,
) -> CompileResult:
    diagnostics: list[dict] = []
    try:
        from skylang.loom.semantics.ergonomics import desugar_ergonomics

        desugar_ergonomics(program)
        # Certificates bind to the IR of the source as written: resolution rewrites the program
        # in place (for example, inlining pure `def` helpers).
        source_ir = contract_ir(program)
        resolved = resolve_program(program, source_dir=source_dir)
        verify_patches(program)
        transitions = lower_program(program)
    except (ValueError, TransitionLoweringError, ResolutionError, PatchVerificationError) as exc:
        if isinstance(exc, ParseError):
            diagnostics = [exc.as_dict()]
        elif isinstance(exc, ResolutionError):
            diagnostics = [exc.as_dict()]
        elif isinstance(exc, PatchVerificationError):
            diagnostics = [exc.as_dict()]
        else:
            diagnostics = [
                {
                    "stage": "parse_or_lower",
                    "code": "LXS001",
                    "message": str(exc),
                }
            ]
        return _halted_result(
            diagnostics=diagnostics,
            notes="semantic resolution or lowering halted",
        )

    dof = analyze_program(program, h_max=h_max)
    guarantees = verify_guarantees(program, transitions)
    if no_z3:
        from skylang.kernel_e3.constructive import verify_program_constructive

        verify = verify_program_constructive(program, transitions, source_ir=source_ir)
    else:
        from skylang.loom.verify.smt import verify_program

        verify = verify_program(program, transitions, use_cache=use_cache, source_ir=source_ir)
    graph = GraphIR()
    emissions: Dict[str, Any] = {}
    halted = not guarantees.passed or not verify.passed
    screens = None
    if any(system.screens for system in program.systems):
        from skylang.loom.ir.ui_ir import ui_ir

        if no_z3:
            scope_diagnostics = [
                {"stage": "screen_verify", "code": "LXU207", "severity": "error",
                 "system": system.name, "screen": screen.name,
                 "message": f"screen {screen.name}: proving scoped state resets requires Z3"}
                for system in program.systems for screen in system.screens
                if any(value.scoped for value in screen.state)
            ]
            failed_screens = {(item["system"], item["screen"]) for item in scope_diagnostics}
            screen_statuses = [
                {"system": system.name, "screen": screen.name,
                 "status": "failed" if (system.name, screen.name) in failed_screens else "undecided"}
                for system in program.systems for screen in system.screens
            ]
            verification = {
                "status": "failed" if scope_diagnostics else "undecided",
                "screens": screen_statuses, "server_checked": [],
                "diagnostics": [{
                    "stage": "screen_verify", "code": "LXU202", "severity": "warning",
                    "message": "screen verification requires Z3",
                }, *scope_diagnostics],
            }
        else:
            from skylang.loom.verify.screens import verify_screens

            verification = verify_screens(resolved, transitions)
        screens = ui_ir(program)
        screens["verification"] = verification
        diagnostics.extend(verification["diagnostics"])
        halted |= verification["status"] == "failed"
    if no_z3 and any(o.status == "needs_z3" for o in verify.obligations):
        diagnostics.append(
            {
                "stage": "verify",
                "code": "LXE301",
                "message": "obligation requires Z3 oracle under --no-z3 mode",
            }
        )
    if require_e3 and verify.passed:
        oracle_obs = [
            o for o in verify.obligations if o.status == "unsat" and o.proof_tier == "proved_by_z3_oracle"
        ]
        if oracle_obs:
            halted = True
            diagnostics.append(
                {
                    "stage": "verify",
                    "code": "LXE302",
                    "message": f"{len(oracle_obs)} obligation(s) rely on Z3 oracle under --require-e3 mode",
                }
            )
    if not guarantees.passed:
        diagnostics.append(
            {
                "stage": "guarantee",
                "code": "LXG000",
                "message": "capability gate failed",
            }
        )
    if not verify.passed:
        has_forge_fail = any(
            o.status != "unsat" and (o.invariant.startswith("forge.") or o.invariant.startswith("forge_sig."))
            for o in verify.obligations
        )
        has_dof_fail = any(
            o.status != "unsat" and o.invariant.startswith("dof.")
            for o in verify.obligations
        )
        has_ambiguity_fail = any(
            o.status != "unsat" and o.invariant == "seam.ambiguity_gate"
            for o in verify.obligations
        )
        has_loom_fail = any(
            o.status != "unsat"
            and not (
                o.invariant.startswith("forge.")
                or o.invariant.startswith("forge_sig.")
                or o.invariant.startswith("dof.")
                or o.invariant == "seam.ambiguity_gate"
            )
            for o in verify.obligations
        )
        if has_forge_fail:
            diagnostics.append(
                {
                    "stage": "verify",
                    "code": "LZF001",
                    "message": "forge kernel proof gate failed",
                }
            )
        if has_dof_fail:
            diagnostics.append(
                {
                    "stage": "verify",
                    "code": "LXV002",
                    "message": "overspecified system (DoF = 0)",
                }
            )
        if has_ambiguity_fail:
            diagnostics.append(
                {
                    "stage": "verify",
                    "code": "LXV003",
                    "message": "seam loop missing decreases clause or @infinite/@unchecked waiver",
                }
            )
        if has_loom_fail or (not has_forge_fail and not has_dof_fail and not has_ambiguity_fail):
            diagnostics.append(
                {
                    "stage": "verify",
                    "code": "LXV001",
                    "message": "transition proof gate failed",
                }
            )
    surfaces: Optional[SurfacePipelineResult] = None
    if not halted:
        graph = build_graph_ir(program, transitions)
    has_surfaces = any(system.surfaces for system in program.systems)
    if not halted and run_surfaces and has_surfaces:
        root = Path(source_dir or ".")
        surfaces = run_surface_pipeline(
            program,
            source_dir=root,
            out_dir=None,
            write_projections=True,
        )
        if surfaces.halted:
            halted = True
            diagnostics.append(
                {
                    "stage": "surface",
                    "code": "LXF001",
                    "message": "surface binding or verification failed; hint: fix the errors in surfaces.errors",
                }
            )
    if not halted:
        try:
            emissions = _emit_all(program, transitions)
        except Exception as exc:  # noqa: BLE001 - emission must fail closed
            halted = True
            emissions = {}
            diagnostics.append(
                {
                    "stage": "emit",
                    "code": "LXE001",
                    "message": str(exc),
                }
            )
        if (
            not halted
            and run_surfaces
            and has_surfaces
            and out_dir is not None
        ):
            surfaces = run_surface_pipeline(
                program,
                source_dir=Path(source_dir or "."),
                out_dir=out_dir,
                write_projections=True,
            )
            if surfaces.halted:
                halted = True
                emissions.clear()
    diagnostics.extend(
        {
            "stage": "guarantee",
            **diagnostic.as_dict(),
        }
        for diagnostic in guarantees.diagnostics
    )
    return CompileResult(
        dof=dof,
        verify=verify,
        guarantees=guarantees,
        graph=graph,
        emissions=emissions,
        halted=halted,
        surfaces=surfaces,
        diagnostics=diagnostics,
        ui_ir=screens,
        resolved=resolved if screens else None,
    )


def compile_source(
    source: str,
    h_max: int = 8,
    *,
    source_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    run_surfaces: bool = True,
    use_cache: bool = True,
    no_z3: bool = False,
    require_e3: bool = False,
) -> CompileResult:
    try:
        program = parse_source(source)
    except ParseError as exc:
        return _halted_result(
            diagnostics=[exc.as_dict()],
            notes="semantic resolution or lowering halted",
        )
    except ValueError as exc:
        return _halted_result(
            diagnostics=[{"stage": "parse_or_lower", "code": "LXS001", "message": str(exc)}],
            notes="semantic resolution or lowering halted",
        )
    return _compile_parsed_program(
        program,
        h_max=h_max,
        source_dir=source_dir,
        out_dir=out_dir,
        run_surfaces=run_surfaces,
        use_cache=use_cache,
        no_z3=no_z3,
        require_e3=require_e3,
    )


def compile_path(
    path: str | Path,
    h_max: int = 8,
    *,
    out_dir: Optional[Path] = None,
    run_surfaces: bool = True,
    use_cache: bool = True,
    no_z3: bool = False,
    require_e3: bool = False,
) -> CompileResult:
    path = Path(path)
    source = path.read_text(encoding="utf-8")
    try:
        parsed = parse_source(source)
    except ParseError as exc:
        return _halted_result(
            diagnostics=[exc.as_dict()],
            notes="semantic resolution or lowering halted",
        )
    if parsed.imports:
        from skylang.project import compile_project

        result, _loaded = compile_project(
            path,
            h_max=h_max,
            out_dir=out_dir,
            run_surfaces=run_surfaces,
            use_cache=use_cache,
            no_z3=no_z3,
            require_e3=require_e3,
        )
        return result
    return _compile_parsed_program(
        parsed,
        h_max=h_max,
        source_dir=path.parent,
        out_dir=out_dir,
        run_surfaces=run_surfaces,
        use_cache=use_cache,
        no_z3=no_z3,
        require_e3=require_e3,
    )


def write_artifacts(result: CompileResult, out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "compile_report.json").write_text(
        json.dumps(result.as_dict(), indent=2) + "\n", encoding="utf-8"
    )
    if result.ui_ir is not None:
        from skylang.loom.ir.ui_ir import ui_ir_json

        (out / "ui_ir.json").write_text(ui_ir_json(result.ui_ir), encoding="utf-8", newline="\n")
    if result.verify.proof_certificate is not None:
        (out / "proof_cert.json").write_text(
            json.dumps(result.verify.proof_certificate, indent=2) + "\n", encoding="utf-8"
        )
    if result.halted:
        return
    (out / "graph_ir.json").write_text(
        json.dumps(result.graph.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    for name, body in result.emissions.items():
        if name == "migrations" and isinstance(body, dict):
            mig_dir = out / "migrations"
            mig_dir.mkdir(parents=True, exist_ok=True)
            for mig_name, sql_body in body.items():
                (mig_dir / f"{mig_name}.sql").write_text(sql_body, encoding="utf-8")
            continue
        if name == "forge_clay" and isinstance(body, dict):
            forge_dir = out / "forge"
            forge_dir.mkdir(parents=True, exist_ok=True)
            for joint_name, clay_body in body.items():
                (forge_dir / f"{joint_name}.ly").write_text(clay_body, encoding="utf-8")
            continue
        if name == "forge_wasm" and isinstance(body, dict):
            forge_dir = out / "forge"
            forge_dir.mkdir(parents=True, exist_ok=True)
            for joint_name, wasm_body in body.items():
                (forge_dir / f"{joint_name}.wasm").write_bytes(wasm_body)
            continue
        ext = {
            "sql": "sql",
            "typescript": "ts",
            "dispatcher": "ts",
            "openapi": "json",
            "terraform": "tf",
            "bytecode": "lxb",
            "wasm": "wasm",
        }.get(name, "txt")
        if isinstance(body, bytes):
            (out / f"emit_{name}.{ext}").write_bytes(body)
        else:
            (out / f"emit_{name}.{ext}").write_text(body, encoding="utf-8")
    if result.surfaces is not None:
        (out / "bindings.lxmap.json").write_text(
            json.dumps(result.surfaces.lxmap, indent=2) + "\n", encoding="utf-8"
        )
        for run in result.surfaces.runs:
            if run.projected_text is not None:
                surf_dir = out / "surfaces"
                surf_dir.mkdir(parents=True, exist_ok=True)
                (surf_dir / run.catalog.path.name).write_text(
                    run.projected_text, encoding="utf-8"
                )
