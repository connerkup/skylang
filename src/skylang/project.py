"""Multi-file SkyLang project loader, stateful lockfile, and Z3-gated migration engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from skylang.loom.ast.nodes import (
    Entity,
    Field,
    Program,
    System,
    TransitionDecl,
)
from skylang.loom.compile import CompileResult, _compile_parsed_program, _halted_result
from skylang.loom.emitters.sql import _col, _fk_clause, _rendered_invariant, _sql_expr, _sql_type, emit_sql, emit_transition_sql
from skylang.loom.ir.transition import _unwrap_optional, expression_to_source
from skylang.loom.parser import ParseError, parse_source

LOCKFILE_NAME = "skylang.lock.json"
LOCKFILE_SCHEMA = "skylang.lock.v0.2"


class ProjectError(ValueError):
    def __init__(self, message: str, *, code: str = "LXP001"):
        super().__init__(message)
        self.code = code


@dataclass
class LoadedProject:
    entry_path: Path
    project_dir: Path
    program: Program
    module_paths: List[Path]
    canonical_lx: str
    origin_file: Dict[str, str] = field(default_factory=dict)
    forge_files: Dict[str, Path] = field(default_factory=dict)


@dataclass
class LockDiffReport:
    has_lock: bool
    lock_revision: int
    compile_halted: bool
    compile_result: CompileResult
    world_diff: Dict[str, Any] = field(default_factory=dict)
    entity_diffs: List[Dict[str, Any]] = field(default_factory=list)
    migration_safe: bool = True
    migration_name: str = ""
    migration_sql: str = ""
    migration_diagnostics: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "has_lock": self.has_lock,
            "lock_revision": self.lock_revision,
            "compile_halted": self.compile_halted,
            "world_diff": self.world_diff,
            "entity_diffs": self.entity_diffs,
            "migration_safe": self.migration_safe,
            "migration_name": self.migration_name,
            "migration_sql": self.migration_sql,
            "migration_diagnostics": self.migration_diagnostics,
        }


def resolve_entry_path(project_or_file: Path | str) -> Path:
    p = Path(project_or_file).resolve()
    if p.is_file():
        return p
    if p.is_dir():
        main_lx = p / "main.lx"
        if main_lx.is_file():
            return main_lx
        lx_files = sorted(p.glob("*.lx"))
        if len(lx_files) == 1:
            return lx_files[0]
        raise ProjectError(
            f"directory {p} has no main.lx and {len(lx_files)} top-level .lx files",
            code="LXP001",
        )
    raise ProjectError(f"path {p} does not exist", code="LXP001")


def _extract_system_inner_blocks(source: str) -> List[Tuple[str, str]]:
    """Extract (system_name, inner_body_text) pairs from source using brace matching."""
    from skylang.loom.pythonic import desugar_pythonic_loom, is_pythonic_loom

    if is_pythonic_loom(source):
        source = desugar_pythonic_loom(source)
    out: List[Tuple[str, str]] = []
    n = len(source)
    i = 0

    def skip_ws_and_comments(pos: int) -> int:
        while pos < n:
            if source[pos].isspace():
                pos += 1
            elif source.startswith("//", pos):
                nl = source.find("\n", pos)
                pos = n if nl == -1 else nl + 1
            elif source.startswith("/*", pos):
                end = source.find("*/", pos + 2)
                pos = n if end == -1 else end + 2
            else:
                break
        return pos

    while i < n:
        m = re.search(
            r"\bsystem\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+refines\s+[A-Za-z_][A-Za-z0-9_]*)?\s*\{",
            source[i:],
        )
        if not m:
            break
        # Verify keyword is not inside a comment line or string
        match_start = i + m.start()
        line_start = source.rfind("\n", 0, match_start) + 1
        line_prefix = source[line_start:match_start]
        if "//" in line_prefix:
            i = match_start + 6
            continue
        sys_name = m.group(1)
        body_start = i + m.end()
        depth = 1
        pos = body_start
        in_str = False
        while pos < n and depth > 0:
            ch = source[pos]
            if in_str:
                if ch == "\\" and pos + 1 < n:
                    pos += 2
                    continue
                if ch == '"':
                    in_str = False
                pos += 1
                continue
            if source.startswith("//", pos):
                nl = source.find("\n", pos)
                pos = n if nl == -1 else nl + 1
                continue
            if source.startswith("/*", pos):
                end = source.find("*/", pos + 2)
                pos = n if end == -1 else end + 2
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    out.append((sys_name, source[body_start:pos]))
                    pos += 1
                    break
            pos += 1
        i = pos
    return out


def _merge_systems(target: System, addition: System, rel_file: str, origin_file: Dict[str, str], mod_dir: Path) -> None:
    def _claim(kind: str, name: str) -> None:
        key = f"{kind}:{name}"
        if key in origin_file:
            raise ProjectError(
                f"duplicate {kind} {name!r} across modules ({origin_file[key]} and {rel_file})",
                code="LXR001",
            )
        origin_file[key] = rel_file

    if getattr(addition, "refines", None) is not None:
        if getattr(target, "refines", None) is not None and target.refines != addition.refines:
            raise ProjectError(
                f"conflicting refines declarations ({target.refines!r} vs {addition.refines!r}) in {rel_file}",
                code="LXR001",
            )
        target.refines = addition.refines
    if getattr(addition, "dof_spec", None) is not None:
        if getattr(target, "dof_spec", None) is not None and target.dof_spec != addition.dof_spec:
            raise ProjectError(
                f"conflicting dof declarations ({target.dof_spec!r} vs {addition.dof_spec!r}) in {rel_file}",
                code="LXR001",
            )
        target.dof_spec = addition.dof_spec
    for ac in getattr(addition, "abstract_contracts", []):
        _claim("abstract_contract", ac.name)
        target.abstract_contracts.append(ac)
    for e in addition.entities:
        _claim("entity", e.name)
        target.entities.append(e)
    for r in addition.records:
        _claim("record", r.name)
        target.records.append(r)
    for p in addition.principals:
        _claim("principal", p.name)
        target.principals.append(p)
    for pol in addition.policies:
        _claim("policy", pol.name)
        target.policies.append(pol)
    for rel in getattr(addition, "relations", []):
        _claim("relation", rel.name)
        target.relations.append(rel)
    for ref in getattr(addition, "refinements", []):
        _claim("refinement", ref.name)
        target.refinements.append(ref)
    for df in getattr(addition, "defs", []):
        _claim("def", df.name)
        target.defs.append(df)
    for wf in getattr(addition, "workflows", []):
        _claim("workflow", wf.name)
        target.workflows.append(wf)
    for col in getattr(addition, "collapses", []):
        target.collapses.append(col)
    for q in addition.queries:
        _claim("query", q.name)
        target.queries.append(q)
    for err in getattr(addition, "errors", []):
        _claim("error", err.name)
        target.errors.append(err)
    for gd in getattr(addition, "guards", []):
        _claim("guard", gd.name)
        target.guards.append(gd)
    if getattr(addition, "caller_principal", None) is not None:
        if (
            getattr(target, "caller_principal", None) is not None
            and target.caller_principal != addition.caller_principal
        ):
            raise ProjectError(
                f"conflicting default principal declarations ({target.caller_principal!r} vs {addition.caller_principal!r}) in {rel_file}",
                code="LXR001",
            )
        target.caller_principal = addition.caller_principal
    for rp in getattr(addition, "retry_policies", []):
        _claim("retry_policy", rp.name)
        target.retry_policies.append(rp)
    for cr in getattr(addition, "crons", []):
        _claim("cron", cr.name)
        target.crons.append(cr)
    for s in addition.stores:
        _claim("store", s.name)
        target.stores.append(s)
    for st in addition.streams:
        _claim("stream", st.name)
        target.streams.append(st)
    for sf in addition.surfaces:
        _claim("surface", sf.name)
        target.surfaces.append(sf)
    for c in addition.contracts:
        _claim("contract", c.name)
        target.contracts.append(c)
    for v in addition.views:
        _claim("view", v.name)
        target.views.append(v)
    for stc in addition.stitches:
        _claim("stitch", stc.name)
        target.stitches.append(stc)
    for sc in addition.screens:
        _claim("screen", sc.name)
        target.screens.append(sc)
    for sm in addition.seams:
        _claim("seam", sm.name)
        target.seams.append(sm)
    for ip in addition.import_patches:
        target.import_patches.append(ip)
    for adt in addition.adts:
        _claim("adt", adt.name)
        target.adts.append(adt)
    for fj in addition.forge_joints:
        _claim("forge", fj.name)
        jp = Path(fj.path)
        if not jp.is_absolute():
            fj.path = str((mod_dir / jp).resolve())
        target.forge_joints.append(fj)
    for fd in getattr(addition, "fabric_decls", []):
        _claim("fabric", fd.name)
        fp = Path(fd.path)
        if not fp.is_absolute():
            fd.path = str((mod_dir / fp).resolve())
        if getattr(fd, "manifest_path", None):
            mp = Path(fd.manifest_path)
            if not mp.is_absolute():
                fd.manifest_path = str((mod_dir / mp).resolve())
        target.fabric_decls.append(fd)


def load_project(
    project_or_file: Path | str,
    *,
    overrides: Optional[Dict[Path, str]] = None,
) -> LoadedProject:
    entry = resolve_entry_path(project_or_file)
    project_dir = entry.parent
    override_map: Dict[Path, str] = {
        Path(k).resolve(): v for k, v in (overrides or {}).items()
    }
    visited: set[Path] = set()
    visiting: List[Path] = []
    ordered_modules: List[Tuple[Path, str, Program]] = []

    def dfs(path: Path) -> None:
        resolved = path.resolve()
        if resolved in visiting:
            cycle = " -> ".join(p.name for p in visiting + [resolved])
            raise ProjectError(f"cyclic .lx import detected: {cycle}", code="LXP001")
        if resolved in visited:
            return
        if resolved in override_map:
            raw = override_map[resolved]
        else:
            if not resolved.is_file():
                raise ProjectError(f"imported module not found: {path}", code="LXP001")
            raw = resolved.read_text(encoding="utf-8")
        visiting.append(resolved)
        prog = parse_source(raw)
        for imp in prog.imports:
            imp_path = (resolved.parent / imp).resolve()
            dfs(imp_path)
        visiting.pop()
        visited.add(resolved)
        ordered_modules.append((resolved, raw, prog))

    dfs(entry)

    merged_systems: Dict[str, System] = {}
    all_transitions: List[TransitionDecl] = []
    all_fabrics: List[str] = []
    origin_file: Dict[str, str] = {}
    system_bodies: Dict[str, List[str]] = {}
    forge_files: Dict[str, Path] = {}
    fabric_files: Dict[str, Path] = {}
    fabric_manifests: Dict[str, Path] = {}

    for mod_path, raw_src, prog in ordered_modules:
        try:
            rel_file = mod_path.relative_to(project_dir).as_posix()
        except ValueError:
            rel_file = mod_path.name
        for fab in prog.fabrics:
            if fab not in all_fabrics:
                all_fabrics.append(fab)
        for sys_decl in prog.systems:
            if sys_decl.name not in merged_systems:
                merged_systems[sys_decl.name] = System(name=sys_decl.name, span=sys_decl.span)
            _merge_systems(
                merged_systems[sys_decl.name], sys_decl, rel_file, origin_file, mod_path.parent
            )
            for fj in sys_decl.forge_joints:
                forge_files[fj.name] = Path(fj.path)
            for fd in getattr(sys_decl, "fabric_decls", []):
                fabric_files[fd.name] = Path(fd.path)
                if getattr(fd, "manifest_path", None):
                    fabric_manifests[fd.name] = Path(fd.manifest_path)
        for tr in prog.transitions:
            all_transitions.append(tr)
        for s_name, body_txt in _extract_system_inner_blocks(raw_src):
            system_bodies.setdefault(s_name, []).append(body_txt)

    canonical_parts: List[str] = []
    for s_name, chunks in system_bodies.items():
        # Rewrite relative forge and fabric paths in canonical_lx to POSIX relative to project_dir
        joined = "\n".join(chunks)
        for j_name, f_path in forge_files.items():
            try:
                rel_z = f_path.relative_to(project_dir).as_posix()
                joined = re.sub(
                    rf'(forge\s+{re.escape(j_name)}\s+from\s+)"([^"]+)"',
                    rf'\1"./{rel_z}"',
                    joined,
                )
            except ValueError:
                pass
        for f_name, f_path in fabric_files.items():
            try:
                rel_f = f_path.relative_to(project_dir).as_posix()
                joined = re.sub(
                    rf'(fabric\s+{re.escape(f_name)}\s*\([^)]+\)\s+from\s+)"([^"]+)"',
                    rf'\1"./{rel_f}"',
                    joined,
                )
            except ValueError:
                pass
        for f_name, m_path in fabric_manifests.items():
            try:
                rel_m = m_path.relative_to(project_dir).as_posix()
                joined = re.sub(
                    rf'(fabric\s+{re.escape(f_name)}\s*\([^)]+\)\s+from\s+"[^"]+"[^\n{{]*\bmanifest\s+)"([^"]+)"',
                    rf'\1"./{rel_m}"',
                    joined,
                )
            except ValueError:
                pass
        canonical_parts.append(f"system {s_name} {{\n{joined}\n}}")
    canonical_lx = "\n\n".join(canonical_parts) + "\n"

    merged_prog = Program(
        systems=list(merged_systems.values()),
        transitions=all_transitions,
        fabrics=all_fabrics,
        imports=[],
        span=ordered_modules[-1][2].span,
    )
    return LoadedProject(
        entry_path=entry,
        project_dir=project_dir,
        program=merged_prog,
        module_paths=[m[0] for m in ordered_modules],
        canonical_lx=canonical_lx,
        origin_file=origin_file,
        forge_files=forge_files,
    )


def compile_project(
    project_or_file: Path | str,
    *,
    h_max: int = 8,
    out_dir: Optional[Path] = None,
    run_surfaces: bool = True,
    use_cache: bool = True,
    no_z3: bool = False,
    require_e3: bool = False,
    overrides: Optional[Dict[Path, str]] = None,
) -> Tuple[CompileResult, Optional[LoadedProject]]:
    try:
        loaded = load_project(project_or_file, overrides=overrides)
    except ParseError as exc:
        return (
            _halted_result(diagnostics=[exc.as_dict()], notes="project parse halted"),
            None,
        )
    except ProjectError as exc:
        return (
            _halted_result(
                diagnostics=[{"stage": "project", "code": exc.code, "message": str(exc)}],
                notes="project load halted",
            ),
            None,
        )
    res = _compile_parsed_program(
        loaded.program,
        h_max=h_max,
        source_dir=loaded.project_dir,
        out_dir=out_dir,
        run_surfaces=run_surfaces,
        use_cache=use_cache,
        no_z3=no_z3,
        require_e3=require_e3,
    )
    return res, loaded


def _project_source_digest(loaded: LoadedProject) -> str:
    h = hashlib.sha256()
    h.update(loaded.canonical_lx.encode("utf-8"))
    for j_name in sorted(loaded.forge_files):
        fpath = loaded.forge_files[j_name]
        if fpath.is_file():
            h.update(j_name.encode("utf-8"))
            h.update(fpath.read_bytes())
    return "sha256:" + h.hexdigest()


def write_lockfile(
    project_or_file: Path | str,
    *,
    applied_migration: Optional[str] = None,
    revision: Optional[int] = None,
) -> Path:
    res, loaded = compile_project(project_or_file, run_surfaces=False)
    if loaded is None or res.halted:
        raise ProjectError("cannot update lockfile while project fails verification", code="LXL001")
    lock_path = loaded.project_dir / LOCKFILE_NAME
    existing: Dict[str, Any] = {}
    if lock_path.is_file():
        existing = json.loads(lock_path.read_text(encoding="utf-8"))

    next_rev = revision if revision is not None else (
        int(existing.get("revision", 0)) + 1 if existing else 1
    )
    applied = list(existing.get("applied_migrations", []))
    if applied_migration and applied_migration not in applied:
        applied.append(applied_migration)

    sys0 = loaded.program.first_system()
    forge_digests = {
        j_name: "sha256:" + hashlib.sha256(fpath.read_bytes()).hexdigest()
        for j_name, fpath in sorted(loaded.forge_files.items())
        if fpath.is_file()
    }
    fabric_digests: Dict[str, Dict[str, str]] = {}
    for fd in getattr(sys0, "fabric_decls", []):
        if fd.lang == "forge":
            continue
        meta = getattr(fd, "resolved_meta", None)
        fabric_digests[fd.name] = {
            "lang": fd.lang,
            "source_sha256": getattr(meta, "source_sha256", ""),
            "manifest_sha256": str(getattr(meta, "extra", {}).get("manifest_sha256", "")) if meta else "",
        }
    payload = {
        "schema": LOCKFILE_SCHEMA,
        "system": sys0.name,
        "revision": next_rev,
        "source_digest": _project_source_digest(loaded),
        "canonical_lx": loaded.canonical_lx,
        "forge_digests": forge_digests,
        "fabric_digests": fabric_digests,
        "entities": {
            e.name: {
                "fields": [{"name": f.name, "type": f.type_name} for f in e.fields],
                "invariants": [
                    {"name": inv.name, "expr": expression_to_source(inv.expression)}
                    for inv in e.invariants
                ],
                "uniques": [u.fields for u in getattr(e, "uniques", [])],
            }
            for e in sys0.entities
        },
        "contracts": [c.name for c in sys0.contracts],
        "queries": [q.name for q in getattr(sys0, "queries", [])],
        "applied_migrations": applied,
    }
    lock_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return lock_path


def _check_invariant_entailment(
    old_ent: Entity, new_ent: Entity, records: Optional[Dict[str, Any]] = None
) -> Tuple[bool, Dict[str, str]]:
    """Ask Z3 whether existing rows satisfying old_ent invariants satisfy all new_ent invariants."""
    import z3
    from skylang.loom.verify.symbolic import invariant_expr, symbolic_alloc

    fields_map: Dict[str, Any] = {}
    premises: List[Any] = []
    enum_values: set[str] = set()
    for fld in list(old_ent.fields) + list(new_ent.fields):
        if fld.type_name == "Enum" and fld.type_args:
            enum_values.update(fld.type_args)
    for fld in new_ent.fields:
        sym, _f, pr = symbolic_alloc(fld.name, fld.type_name, records=records)
        if fld.type_name == "Enum" and fld.type_args:
            premises.append(z3.Or([sym == z3.StringVal(v) for v in fld.type_args]))
        fields_map[fld.name] = sym
        premises.extend(pr)
    for fld in old_ent.fields:
        if fld.name not in fields_map:
            sym, _f, pr = symbolic_alloc(fld.name, fld.type_name, records=records)
            if fld.type_name == "Enum" and fld.type_args:
                premises.append(z3.Or([sym == z3.StringVal(v) for v in fld.type_args]))
            fields_map[fld.name] = sym
            premises.extend(pr)

    try:
        for inv in old_ent.invariants:
            if getattr(inv, "scope", None) is not None:
                continue
            premises.append(
                invariant_expr(inv.expression, "__row__", fields_map, {"__row__": fields_map}, enum_values, {})
            )
        solver = z3.Solver()
        solver.set("timeout", 5000)
        solver.add(*premises)
        new_conj = [
            invariant_expr(inv.expression, "__row__", fields_map, {"__row__": fields_map}, enum_values, {})
            for inv in new_ent.invariants
            if getattr(inv, "scope", None) is None
        ]
        if not new_conj:
            return True, {}
        solver.add(z3.Not(z3.And(*new_conj)))
        r = solver.check()
        if r == z3.unsat:
            return True, {}
        if r == z3.sat:
            m = solver.model()
            return False, {d.name(): str(m[d]) for d in m.decls()}
        return False, {"reason": solver.reason_unknown()}
    except Exception as exc:
        return False, {"reason": str(exc)}


def _clone_system_renamed(system: System, new_name: str) -> System:
    return System(
        name=new_name,
        entities=list(system.entities),
        records=list(system.records),
        stores=list(system.stores),
        streams=list(system.streams),
        contracts=[],
        views=[],
        surfaces=[],
        stitches=[],
        seams=[],
        import_patches=[],
        adts=list(system.adts),
        forge_joints=[],
        principals=list(system.principals),
        policies=[],
        queries=[],
    )


def _find_matching_transition(project_dir: Path, loaded: LoadedProject) -> Optional[TransitionDecl]:
    if loaded.program.transitions:
        return loaded.program.transitions[-1]
    tr_dir = project_dir / "transitions"
    if tr_dir.is_dir():
        for p in sorted(tr_dir.glob("*.lx")):
            try:
                prog = parse_source(p.read_text(encoding="utf-8"))
                if prog.transitions:
                    return prog.transitions[-1]
            except Exception:
                continue
    return None


def diff_against_lock(project_or_file: Path | str) -> LockDiffReport:
    entry = resolve_entry_path(project_or_file)
    project_dir = entry.parent
    compile_res, loaded = compile_project(entry, run_surfaces=False)
    lock_path = project_dir / LOCKFILE_NAME

    if not lock_path.is_file() or loaded is None:
        return LockDiffReport(
            has_lock=lock_path.is_file(),
            lock_revision=0,
            compile_halted=compile_res.halted,
            compile_result=compile_res,
        )

    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    rev = int(lock.get("revision", 1))
    if compile_res.halted:
        return LockDiffReport(
            has_lock=True,
            lock_revision=rev,
            compile_halted=True,
            compile_result=compile_res,
            migration_safe=False,
        )

    old_prog = parse_source(lock["canonical_lx"])
    # Resolve forge joints and fabric declarations relative to project_dir if any
    for s in old_prog.systems:
        for fj in getattr(s, "forge_joints", []):
            jp = Path(fj.path)
            if not jp.is_absolute():
                fj.path = str((project_dir / jp).resolve())
        for fd in getattr(s, "fabric_decls", []):
            fp = Path(fd.path)
            if not fp.is_absolute():
                fd.path = str((project_dir / fp).resolve())
            if getattr(fd, "manifest_path", None):
                mp = Path(fd.manifest_path)
                if not mp.is_absolute():
                    fd.manifest_path = str((project_dir / mp).resolve())

    # Pairwise WorldDiff across contracts
    from skylang.loom.worlds import compare_programs, pairwise_document

    wd_results = compare_programs(old_prog, loaded.program)
    wd_doc = pairwise_document(wd_results).to_dict()

    old_sys = old_prog.first_system()
    new_sys = loaded.program.first_system()
    old_ents = {e.name: e for e in old_sys.entities}
    new_ents = {e.name: e for e in new_sys.entities}

    records_map = {r.name: r for r in getattr(new_sys, "records", [])}
    entity_diffs: List[Dict[str, Any]] = []
    needs_verified_transition = False
    migration_diags: List[Dict[str, Any]] = []

    for e_name, e_new in new_ents.items():
        if e_name not in old_ents:
            entity_diffs.append({"entity": e_name, "change": "added", "trivial": True})
            continue
        e_old = old_ents[e_name]
        old_field_objs = {f.name: f for f in e_old.fields}
        old_fields = {f.name: f.type_name for f in e_old.fields}
        added_fields = [f for f in e_new.fields if f.name not in old_fields]
        added_non_null = [f for f in added_fields if _unwrap_optional(f.type_name) is None]
        old_invs = {inv.name: expression_to_source(inv.expression) for inv in e_old.invariants if getattr(inv, "scope", None) is None}
        new_invs = {inv.name: expression_to_source(inv.expression) for inv in e_new.invariants if getattr(inv, "scope", None) is None}
        inv_changed = old_invs != new_invs

        old_indexes = {tuple(idx.fields) for idx in getattr(e_old, "indexes", [])}
        added_indexes = [
            idx for idx in getattr(e_new, "indexes", [])
            if tuple(idx.fields) not in old_indexes
        ]
        old_uniques = {
            (tuple(uq.fields), expression_to_source(uq.where) if getattr(uq, "where", None) is not None else None)
            for uq in getattr(e_old, "uniques", [])
        }
        added_uniques = [
            uq for uq in getattr(e_new, "uniques", [])
            if (tuple(uq.fields), expression_to_source(uq.where) if getattr(uq, "where", None) is not None else None)
            not in old_uniques
        ]
        widened_enums: List[Dict[str, Any]] = []
        narrowed_enums: List[Dict[str, Any]] = []
        widened_texts: List[Dict[str, Any]] = []
        narrowed_texts: List[Dict[str, Any]] = []
        for fld in e_new.fields:
            if fld.name not in old_field_objs:
                continue
            old_f = old_field_objs[fld.name]
            old_base = _unwrap_optional(old_f.type_name) or old_f.type_name
            new_base = _unwrap_optional(fld.type_name) or fld.type_name
            if old_base == "Enum" and new_base == "Enum":
                old_vals = set(old_f.type_args)
                new_vals = set(fld.type_args)
                if old_vals < new_vals:
                    widened_enums.append(
                        {
                            "field": fld.name,
                            "optional": _unwrap_optional(fld.type_name) is not None,
                            "values": list(fld.type_args),
                            "added": sorted(new_vals - old_vals),
                        }
                    )
                elif not (old_vals <= new_vals):
                    removed = sorted(old_vals - new_vals)
                    narrowed_enums.append({"field": fld.name, "removed": removed})
            elif old_base == "String" and new_base == "Text":
                widened_texts.append({"field": fld.name})
            elif old_base == "Text" and new_base == "String":
                narrowed_texts.append({"field": fld.name})

        enum_changes = bool(widened_enums or narrowed_enums or widened_texts or narrowed_texts)
        if not added_fields and not inv_changed and not added_indexes and not added_uniques and not enum_changes:
            continue

        entailed, cex = (True, {})
        if inv_changed:
            entailed, cex = _check_invariant_entailment(e_old, e_new, records=records_map)
        if narrowed_enums:
            for item in narrowed_enums:
                cex.setdefault(item["field"], item["removed"][0])
        if narrowed_texts:
            for item in narrowed_texts:
                cex.setdefault(item["field"], "x" * 256)

        trivial = (len(added_non_null) == 0) and entailed and not narrowed_enums and not narrowed_texts
        entity_diffs.append(
            {
                "entity": e_name,
                "change": "modified",
                "added_fields": [f.name for f in added_fields],
                "added_non_null": [f.name for f in added_non_null],
                "added_indexes": [list(idx.fields) for idx in added_indexes],
                "added_uniques": [
                    {
                        "fields": list(uq.fields),
                        "where": expression_to_source(uq.where) if getattr(uq, "where", None) is not None else None,
                    }
                    for uq in added_uniques
                ],
                "widened_enums": widened_enums,
                "narrowed_enums": narrowed_enums,
                "widened_texts": widened_texts,
                "narrowed_texts": narrowed_texts,
                "invariants_entailed": entailed,
                "trivial": trivial,
                "counterexample": cex,
            }
        )
        if not trivial:
            needs_verified_transition = True
            if narrowed_enums:
                removed_desc = ", ".join(
                    f"{item['field']} removed {item['removed']}" for item in narrowed_enums
                )
                migration_diags.append(
                    {
                        "stage": "migration",
                        "code": "LXM001",
                        "entity": e_name,
                        "message": f"Enum narrowing on {e_name} ({removed_desc}) requires a verified transition backfill",
                        "counterexample": cex,
                    }
                )
            elif narrowed_texts:
                fields_desc = ", ".join(item["field"] for item in narrowed_texts)
                migration_diags.append(
                    {
                        "stage": "migration",
                        "code": "LXM001",
                        "entity": e_name,
                        "message": f"Narrowing Text to String on {e_name} ({fields_desc}) requires a verified transition backfill",
                        "counterexample": cex,
                    }
                )
            elif cex:
                migration_diags.append(
                    {
                        "stage": "migration",
                        "code": "LXM001",
                        "entity": e_name,
                        "message": f"Schema tightening on {e_name} requires a verified transition backfill",
                        "counterexample": cex,
                    }
                )

    migration_sql = ""
    migration_name = ""
    migration_safe = True

    old_fabrics = dict(lock.get("fabric_digests", {}))
    for fd in getattr(new_sys, "fabric_decls", []):
        if fd.lang == "forge" or fd.name not in old_fabrics:
            continue
        meta = getattr(fd, "resolved_meta", None)
        cur_m = str(getattr(meta, "extra", {}).get("manifest_sha256", "")) if meta else ""
        if cur_m != old_fabrics[fd.name].get("manifest_sha256", ""):
            migration_diags.append(
                {
                    "stage": "fabric",
                    "code": "LXF002",
                    "entity": fd.name,
                    "message": f"Fabric {fd.name} manifest digest changed since lockfile rev {rev}",
                }
            )

    if entity_diffs:
        if not needs_verified_transition:
            # Synthesize simple additive DDL
            stmts = ["BEGIN;"]
            rec_names = {r.name for r in new_sys.records}
            for diff_item in entity_diffs:
                en = diff_item["entity"]
                ent = new_ents[en]
                if diff_item["change"] == "added":
                    tmp_sys = System(name=new_sys.name, entities=[ent], records=new_sys.records)
                    ddl = emit_sql(tmp_sys).strip()
                    stmts.append(ddl)
                else:
                    tbl = f"{en.lower()}s"
                    old_fnames = {f.name for f in old_ents[en].fields}
                    for fld in ent.fields:
                        if fld.name not in old_fnames:
                            col = _col(fld.name)
                            sqlt = _sql_type(fld.type_name, fld.type_args, rec_names)
                            fk = _fk_clause(fld)
                            stmts.append(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col} {sqlt}{fk};")
                            opt_inner = _unwrap_optional(fld.type_name)
                            if opt_inner == "Enum" and fld.type_args:
                                vals = ", ".join(f"'{v}'" for v in fld.type_args)
                                stmts.append(
                                    f"ALTER TABLE {tbl} ADD CONSTRAINT {col}_enum_check "
                                    f"CHECK ({col} IS NULL OR {col} IN ({vals}));"
                                )
                    for w_text in diff_item.get("widened_texts", []):
                        col = _col(w_text["field"])
                        stmts.append(f"ALTER TABLE {tbl} ALTER COLUMN {col} TYPE TEXT;")
                    for w_enum in diff_item.get("widened_enums", []):
                        col = _col(w_enum["field"])
                        vals = ", ".join(f"'{v}'" for v in w_enum["values"])
                        null_prefix = f"{col} IS NULL OR " if w_enum["optional"] else ""
                        stmts.append(f"ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {tbl}_{col}_check;")
                        stmts.append(f"ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {col}_enum_check;")
                        stmts.append(
                            f"ALTER TABLE {tbl} ADD CONSTRAINT {col}_enum_check "
                            f"CHECK ({null_prefix}{col} IN ({vals}));"
                        )
                    ent_enums = {
                        v for f in ent.fields
                        if (_unwrap_optional(f.type_name) or f.type_name) == "Enum"
                        for v in f.type_args
                    }
                    old_ent_enums = {
                        v for f in old_ents[en].fields
                        if (_unwrap_optional(f.type_name) or f.type_name) == "Enum"
                        for v in f.type_args
                    }
                    all_ent_enums = ent_enums | old_ent_enums
                    old_invs_map = {i.name: _rendered_invariant(i, all_ent_enums) for i in old_ents[en].invariants if getattr(i, "scope", None) is None}
                    for inv in ent.invariants:
                        if getattr(inv, "scope", None) is not None:
                            continue
                        rendered = _rendered_invariant(inv, all_ent_enums)
                        if inv.name not in old_invs_map or old_invs_map[inv.name] != rendered:
                            stmts.append(f"ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {_col(inv.name)};")
                            stmts.append(
                                f"ALTER TABLE {tbl} ADD CONSTRAINT {_col(inv.name)} CHECK ({rendered});"
                            )
                    old_idx_set = {tuple(idx.fields) for idx in getattr(old_ents[en], "indexes", [])}
                    for idx_c in getattr(ent, "indexes", []):
                        if tuple(idx_c.fields) not in old_idx_set:
                            idx_cols = ", ".join(_col(f) for f in idx_c.fields)
                            idx_suffix = "_".join(_col(f) for f in idx_c.fields)
                            stmts.append(f"CREATE INDEX IF NOT EXISTS idx_{tbl}_{idx_suffix} ON {tbl} ({idx_cols});")
                    old_uq_set = {
                        (tuple(uq.fields), expression_to_source(uq.where) if getattr(uq, "where", None) is not None else None)
                        for uq in getattr(old_ents[en], "uniques", [])
                    }
                    for uq in getattr(ent, "uniques", []):
                        uq_where = getattr(uq, "where", None)
                        uq_key = (tuple(uq.fields), expression_to_source(uq_where) if uq_where is not None else None)
                        if uq_key in old_uq_set:
                            continue
                        uq_cols = ", ".join(_col(f) for f in uq.fields)
                        uq_suffix = "_".join(_col(f) for f in uq.fields)
                        if uq_where is None:
                            stmts.append(
                                f"CREATE UNIQUE INDEX IF NOT EXISTS uq_{tbl}_{uq_suffix} ON {tbl} ({uq_cols});"
                            )
                        else:
                            where_sql = _sql_expr(uq_where, all_ent_enums, allow_row_qualifier=True)
                            if where_sql.startswith("(") and where_sql.endswith(")"):
                                where_sql = where_sql[1:-1]
                            stmts.append(
                                f"CREATE UNIQUE INDEX IF NOT EXISTS uq_{tbl}_{uq_suffix}_partial "
                                f"ON {tbl} ({uq_cols}) WHERE ({where_sql});"
                            )
            stmts.append("COMMIT;")
            migration_name = f"{rev + 1:04d}_schema_evolution.sql"
            migration_sql = "\n".join(stmts) + "\n"
        else:
            tr = _find_matching_transition(project_dir, loaded)
            if tr is None:
                migration_safe = False
                if not migration_diags:
                    migration_diags.append(
                        {
                            "stage": "migration",
                            "code": "LXM001",
                            "message": "Non-trivial schema/invariant change has no verified transition block",
                            "counterexample": {},
                        }
                    )
            else:
                v1_sys = _clone_system_renamed(old_sys, tr.from_system)
                v2_sys = _clone_system_renamed(new_sys, tr.to_system)
                syn_prog = Program(systems=[v1_sys, v2_sys], transitions=[tr])
                from skylang.loom.verify.smt import verify_program

                tr_verify = verify_program(syn_prog, use_cache=False)
                if not tr_verify.passed:
                    migration_safe = False
                    failed = [o for o in tr_verify.obligations if o.status != "unsat"]
                    migration_diags = [
                        {
                            "stage": "migration",
                            "code": "LXM001",
                            "entity": o.entity,
                            "message": f"Transition {tr.name} failed Z3 proof on {o.entity}.{o.invariant}",
                            "counterexample": o.counterexample,
                        }
                        for o in failed
                    ]
                else:
                    migs = emit_transition_sql(syn_prog)
                    migration_sql = migs.get(tr.name, "")
                    slug = re.sub(r"[^a-z0-9]+", "_", tr.name.lower()).strip("_")
                    migration_name = f"{rev + 1:04d}_{slug}.sql"
                    migration_diags = []

    return LockDiffReport(
        has_lock=True,
        lock_revision=rev,
        compile_halted=False,
        compile_result=compile_res,
        world_diff=wd_doc,
        entity_diffs=entity_diffs,
        migration_safe=migration_safe,
        migration_name=migration_name,
        migration_sql=migration_sql,
        migration_diagnostics=migration_diags,
    )
