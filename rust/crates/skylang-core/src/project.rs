//! Multi-file Loom project resolution and module merging (`v1.3-5`).
//!
//! Matches `src/skylang/project.py::load_project` semantics:
//! - DFS post-order module traversal with cycle and missing-module detection (`LXP001`)
//! - Per-system merging across modules (`entities`, `records`, `adts`, `refinements`,
//!   `policies`, `relations`, `defs`, `queries`, `stores`, `principals`, `contracts`,
//!   `workflows`, `views`, `fabrics`, `forges`, `functions`)
//! - Duplicate declaration and conflicting `refines`/`dof` detection (`LXR001`)
//! - Fail-closed preservation of `unsupported` declarations from every imported module (`LXE303`)
//!
//! Pure virtual-map resolution (`load_project_from_map`) uses no filesystem calls so it runs
//! identically on native targets and `wasm32-unknown-unknown`.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Component, Path, PathBuf};

use crate::ast::{Program, Span, System, TransitionDecl, Unsupported};
use crate::parser::{parse_source, ParseError};

#[derive(Debug, Clone)]
pub struct ProjectError {
    pub code: String,
    pub message: String,
    pub file: Option<String>,
    pub line: usize,
    pub col: usize,
}

impl ProjectError {
    pub fn new(
        code: impl Into<String>,
        message: impl Into<String>,
        file: Option<String>,
        span: Span,
    ) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            file,
            line: span.line.max(1),
            col: span.col.max(1),
        }
    }

    pub fn from_parse(file: Option<String>, err: ParseError) -> Self {
        Self {
            code: err.code,
            message: err.message,
            file,
            line: err.line.max(1),
            col: err.col.max(1),
        }
    }
}

#[derive(Debug, Clone)]
pub struct LoadedProject {
    pub entry: String,
    pub modules: Vec<String>,
    pub program: Program,
    pub origin_file: BTreeMap<String, String>,
    pub symbol_spans: BTreeMap<String, (String, Span)>,
    pub module_programs: BTreeMap<String, Program>,
    pub module_disk_paths: BTreeMap<String, PathBuf>,
}

/// Normalize a virtual POSIX path (`./ledger.lx` -> `ledger.lx`, `sub/../a.lx` -> `a.lx`).
pub fn normalize_virtual_path(path: &str) -> String {
    let replaced = path.replace('\\', "/");
    let trimmed = replaced.trim();
    let rooted = trimmed.starts_with('/');
    let mut parts: Vec<String> = Vec::new();
    for seg in trimmed.split('/') {
        match seg {
            "" | "." => {}
            ".." => {
                if let Some(last) = parts.last() {
                    if last != ".." {
                        parts.pop();
                        continue;
                    }
                }
                if !rooted {
                    parts.push("..".to_string());
                }
            }
            other => parts.push(other.to_string()),
        }
    }
    let joined = parts.join("/");
    if rooted {
        format!("/{joined}")
    } else {
        joined
    }
}

/// Resolve an import specifier relative to the importing virtual module path.
pub fn resolve_virtual_import(current_file: &str, import_spec: &str) -> String {
    let spec_fwd = import_spec.replace('\\', "/");
    if spec_fwd.trim_start().starts_with('/') {
        return normalize_virtual_path(&spec_fwd);
    }
    let cur = normalize_virtual_path(current_file);
    let combined = match cur.rfind('/') {
        Some(idx) => format!("{}/{}", &cur[..idx], spec_fwd),
        None => spec_fwd,
    };
    normalize_virtual_path(&combined)
}

fn is_direct_child_lx(dir: &str, candidate: &str) -> bool {
    if !candidate.ends_with(".lx") {
        return false;
    }
    if dir.is_empty() || dir == "." {
        !candidate.contains('/')
    } else {
        let prefix = format!("{dir}/");
        candidate
            .strip_prefix(&prefix)
            .is_some_and(|rest| !rest.is_empty() && !rest.contains('/'))
    }
}

fn resolve_virtual_entry(
    entry: &str,
    files: &BTreeMap<String, String>,
) -> Result<String, ProjectError> {
    let norm_entry = normalize_virtual_path(entry);
    if !norm_entry.is_empty() && norm_entry != "." {
        if files.contains_key(&norm_entry) {
            return Ok(norm_entry);
        }
        let main_candidate = normalize_virtual_path(&format!("{norm_entry}/main.lx"));
        if files.contains_key(&main_candidate) {
            return Ok(main_candidate);
        }
        let children: Vec<&String> = files
            .keys()
            .filter(|k| is_direct_child_lx(&norm_entry, k))
            .collect();
        if children.len() == 1 {
            return Ok(children[0].clone());
        }
        return Err(ProjectError::new(
            "LXP001",
            format!("entry module not found: {entry}"),
            None,
            Span::zero(),
        ));
    }

    if files.contains_key("main.lx") {
        return Ok("main.lx".to_string());
    }
    let top_lx: Vec<&String> = files
        .keys()
        .filter(|k| is_direct_child_lx("", k))
        .collect();
    if top_lx.len() == 1 {
        return Ok(top_lx[0].clone());
    }
    if files.len() == 1 {
        if let Some(only) = files.keys().next() {
            return Ok(only.clone());
        }
    }
    Err(ProjectError::new(
        "LXP001",
        format!(
            "directory has no main.lx and {} top-level .lx files",
            top_lx.len()
        ),
        None,
        Span::zero(),
    ))
}

/// Resolve and merge a multi-file Loom project from an in-memory `{path -> source}` map.
pub fn load_project_from_map(
    entry: &str,
    files: &BTreeMap<String, String>,
) -> Result<LoadedProject, ProjectError> {
    let mut norm_files = BTreeMap::new();
    for (k, v) in files {
        norm_files.insert(normalize_virtual_path(k), v.clone());
    }
    let entry_key = resolve_virtual_entry(entry, &norm_files)?;

    let mut visited = BTreeSet::new();
    let mut visiting = Vec::new();
    let mut ordered: Vec<(String, Program)> = Vec::new();

    #[allow(clippy::too_many_arguments)]
    fn dfs_map(
        mod_key: &str,
        importer: Option<(&str, Span)>,
        files: &BTreeMap<String, String>,
        visited: &mut BTreeSet<String>,
        visiting: &mut Vec<String>,
        ordered: &mut Vec<(String, Program)>,
    ) -> Result<(), ProjectError> {
        if visiting.iter().any(|v| v == mod_key) {
            let mut chain: Vec<String> = visiting.clone();
            chain.push(mod_key.to_string());
            let (err_file, err_span) = match importer {
                Some((f, s)) => (Some(f.to_string()), s),
                None => (Some(mod_key.to_string()), Span::zero()),
            };
            return Err(ProjectError::new(
                "LXP001",
                format!("cyclic .lx import detected: {}", chain.join(" -> ")),
                err_file,
                err_span,
            ));
        }
        if visited.contains(mod_key) {
            return Ok(());
        }
        let Some(raw) = files.get(mod_key) else {
            let (err_file, err_span) = match importer {
                Some((f, s)) => (Some(f.to_string()), s),
                None => (None, Span::zero()),
            };
            return Err(ProjectError::new(
                "LXP001",
                format!("imported module not found: {mod_key}"),
                err_file,
                err_span,
            ));
        };
        visiting.push(mod_key.to_string());
        let prog =
            parse_source(raw).map_err(|e| ProjectError::from_parse(Some(mod_key.to_string()), e))?;
        for (imp, span) in &prog.imports {
            let target = resolve_virtual_import(mod_key, imp);
            dfs_map(
                &target,
                Some((mod_key, *span)),
                files,
                visited,
                visiting,
                ordered,
            )?;
        }
        visiting.pop();
        visited.insert(mod_key.to_string());
        ordered.push((mod_key.to_string(), prog));
        Ok(())
    }

    dfs_map(
        &entry_key,
        None,
        &norm_files,
        &mut visited,
        &mut visiting,
        &mut ordered,
    )?;
    merge_ordered_modules(entry_key, ordered, BTreeMap::new())
}

fn strip_windows_verbatim(path: PathBuf) -> PathBuf {
    let s = path.to_string_lossy();
    if let Some(rest) = s.strip_prefix(r"\\?\UNC\") {
        PathBuf::from(format!(r"\\{rest}"))
    } else if let Some(rest) = s.strip_prefix(r"\\?\") {
        PathBuf::from(rest)
    } else {
        path
    }
}

fn normalize_lexical(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::Prefix(p) => out.push(p.as_os_str()),
            Component::RootDir => out.push(comp.as_os_str()),
            Component::CurDir => {}
            Component::ParentDir => {
                let can_pop = matches!(out.components().next_back(), Some(Component::Normal(_)));
                if can_pop {
                    out.pop();
                } else {
                    out.push("..");
                }
            }
            Component::Normal(n) => out.push(n),
        }
    }
    out
}

/// Canonicalize a filesystem path cleanly (stripping Windows `\\?\` verbatim prefixes
/// and normalizing remaining components when the target does not exist on disk).
pub fn canon_path(path: &Path) -> PathBuf {
    if let Ok(c) = fs::canonicalize(path) {
        return strip_windows_verbatim(c);
    }
    let abs = if path.is_absolute() {
        path.to_path_buf()
    } else if let Ok(cwd) = std::env::current_dir() {
        cwd.join(path)
    } else {
        path.to_path_buf()
    };
    let lex = normalize_lexical(&abs);
    let mut probe = lex.as_path();
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    while let Some(name) = probe.file_name() {
        if let Ok(c) = fs::canonicalize(probe) {
            let mut base = strip_windows_verbatim(c);
            for part in tail.iter().rev() {
                base.push(part);
            }
            return base;
        }
        tail.push(name.to_os_string());
        match probe.parent() {
            Some(parent) => probe = parent,
            None => break,
        }
    }
    lex
}

/// Resolve a `.lx` file or project directory (`main.lx` or sole top-level `*.lx`).
pub fn resolve_entry_path(project_or_file: &Path) -> Result<PathBuf, ProjectError> {
    let p = canon_path(project_or_file);
    if p.is_file() {
        return Ok(p);
    }
    if p.is_dir() {
        let main_lx = p.join("main.lx");
        if main_lx.is_file() {
            return Ok(canon_path(&main_lx));
        }
        let mut lx_files: Vec<PathBuf> = fs::read_dir(&p)
            .map_err(|e| {
                ProjectError::new(
                    "LXP001",
                    format!("failed to read directory {}: {e}", p.display()),
                    None,
                    Span::zero(),
                )
            })?
            .filter_map(|res| res.ok().map(|e| e.path()))
            .filter(|cand| cand.is_file() && cand.extension().and_then(|s| s.to_str()) == Some("lx"))
            .collect();
        lx_files.sort();
        if lx_files.len() == 1 {
            return Ok(canon_path(&lx_files[0]));
        }
        return Err(ProjectError::new(
            "LXP001",
            format!(
                "directory {} has no main.lx and {} top-level .lx files",
                p.display(),
                lx_files.len()
            ),
            None,
            Span::zero(),
        ));
    }
    Err(ProjectError::new(
        "LXP001",
        format!("path {} does not exist", p.display()),
        None,
        Span::zero(),
    ))
}

fn rel_posix(path: &Path, project_dir: &Path) -> String {
    if let Ok(rel) = path.strip_prefix(project_dir) {
        let s = rel.to_string_lossy().replace('\\', "/");
        if !s.is_empty() {
            return s;
        }
    }
    path.file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| path.to_string_lossy().replace('\\', "/"))
}

/// Resolve and merge a multi-file Loom project from disk.
pub fn load_project_from_disk(project_or_file: &Path) -> Result<LoadedProject, ProjectError> {
    load_project_from_disk_with_overrides(project_or_file, &BTreeMap::new())
}

/// Resolve and merge a multi-file Loom project from disk with unsaved in-memory buffer overrides.
pub fn load_project_from_disk_with_overrides(
    project_or_file: &Path,
    overrides: &BTreeMap<PathBuf, String>,
) -> Result<LoadedProject, ProjectError> {
    let mut norm_overrides = BTreeMap::new();
    for (k, v) in overrides {
        norm_overrides.insert(canon_path(k), v.clone());
    }

    let direct_canon = canon_path(project_or_file);
    let entry = if norm_overrides.contains_key(&direct_canon) {
        direct_canon
    } else if project_or_file.is_dir()
        && norm_overrides.contains_key(&canon_path(&project_or_file.join("main.lx")))
    {
        canon_path(&project_or_file.join("main.lx"))
    } else {
        resolve_entry_path(project_or_file)?
    };

    let project_dir = entry
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("."));

    let mut visited = BTreeSet::new();
    let mut visiting = Vec::new();
    let mut ordered_raw: Vec<(PathBuf, Program)> = Vec::new();

    #[allow(clippy::too_many_arguments)]
    fn dfs_disk(
        resolved: PathBuf,
        display_target: Option<String>,
        importer: Option<(String, Span)>,
        project_dir: &Path,
        overrides: &BTreeMap<PathBuf, String>,
        visited: &mut BTreeSet<PathBuf>,
        visiting: &mut Vec<PathBuf>,
        ordered: &mut Vec<(PathBuf, Program)>,
    ) -> Result<(), ProjectError> {
        if visiting.iter().any(|v| v == &resolved) {
            let mut names: Vec<String> = visiting
                .iter()
                .map(|p| {
                    p.file_name()
                        .map(|n| n.to_string_lossy().to_string())
                        .unwrap_or_else(|| p.to_string_lossy().to_string())
                })
                .collect();
            names.push(
                resolved
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| resolved.to_string_lossy().to_string()),
            );
            let (err_file, err_span) = match importer {
                Some((f, s)) => (Some(f), s),
                None => (Some(rel_posix(&resolved, project_dir)), Span::zero()),
            };
            return Err(ProjectError::new(
                "LXP001",
                format!("cyclic .lx import detected: {}", names.join(" -> ")),
                err_file,
                err_span,
            ));
        }
        if visited.contains(&resolved) {
            return Ok(());
        }
        let raw = if let Some(buf) = overrides.get(&resolved) {
            buf.clone()
        } else if resolved.is_file() {
            fs::read_to_string(&resolved).map_err(|e| {
                let (err_file, err_span) = match importer.clone() {
                    Some((f, s)) => (Some(f), s),
                    None => (None, Span::zero()),
                };
                ProjectError::new(
                    "LXP001",
                    format!("failed to read module {}: {e}", resolved.display()),
                    err_file,
                    err_span,
                )
            })?
        } else {
            let what = display_target.unwrap_or_else(|| resolved.to_string_lossy().to_string());
            let (err_file, err_span) = match importer {
                Some((f, s)) => (Some(f), s),
                None => (None, Span::zero()),
            };
            return Err(ProjectError::new(
                "LXP001",
                format!("imported module not found: {what}"),
                err_file,
                err_span,
            ));
        };

        let rel = rel_posix(&resolved, project_dir);
        visiting.push(resolved.clone());
        let prog =
            parse_source(&raw).map_err(|e| ProjectError::from_parse(Some(rel.clone()), e))?;
        let mod_dir = resolved.parent().unwrap_or(project_dir);
        for (imp, span) in &prog.imports {
            let next_path = canon_path(&mod_dir.join(imp));
            dfs_disk(
                next_path,
                Some(imp.clone()),
                Some((rel.clone(), *span)),
                project_dir,
                overrides,
                visited,
                visiting,
                ordered,
            )?;
        }
        visiting.pop();
        visited.insert(resolved.clone());
        ordered.push((resolved, prog));
        Ok(())
    }

    dfs_disk(
        entry.clone(),
        None,
        None,
        &project_dir,
        &norm_overrides,
        &mut visited,
        &mut visiting,
        &mut ordered_raw,
    )?;

    let mut disk_paths = BTreeMap::new();
    let mut ordered_rel = Vec::with_capacity(ordered_raw.len());
    for (p, prog) in ordered_raw {
        let rel = rel_posix(&p, &project_dir);
        disk_paths.insert(rel.clone(), p);
        ordered_rel.push((rel, prog));
    }
    let entry_rel = rel_posix(&entry, &project_dir);
    merge_ordered_modules(entry_rel, ordered_rel, disk_paths)
}

fn empty_system(name: String, span: Span) -> System {
    System {
        name,
        refines: None,
        dof: None,
        dof_open: false,
        entities: Vec::new(),
        records: Vec::new(),
        adts: Vec::new(),
        refinements: Vec::new(),
        policies: Vec::new(),
        relations: Vec::new(),
        defs: Vec::new(),
        queries: Vec::new(),
        stores: Vec::new(),
        streams: Vec::new(),
        stitches: Vec::new(),
        seams: Vec::new(),
        principals: Vec::new(),
        contracts: Vec::new(),
        workflows: Vec::new(),
        screens: Vec::new(),
        views: Vec::new(),
        surfaces: Vec::new(),
        fabrics: Vec::new(),
        forges: Vec::new(),
        functions: Vec::new(),
        errors: Vec::new(),
        guards: Vec::new(),
        caller_principal: None,
        retry_policies: Vec::new(),
        crons: Vec::new(),
        abstract_contracts: Vec::new(),
        import_patches: Vec::new(),
        collapses: Vec::new(),
        span,
    }
}

fn claim_decl(
    claimed: &mut BTreeMap<(String, &'static str, String), String>,
    origin_file: &mut BTreeMap<String, String>,
    symbol_spans: &mut BTreeMap<String, (String, Span)>,
    sys_name: &str,
    kind: &'static str,
    name: &str,
    rel_file: &str,
    span: Span,
) -> Result<(), ProjectError> {
    let dup_key = (sys_name.to_string(), kind, name.to_string());
    if let Some(prev) = claimed.get(&dup_key) {
        return Err(ProjectError::new(
            "LXR001",
            format!(
                "duplicate {kind} '{name}' across modules ({prev} and {rel_file})"
            ),
            Some(rel_file.to_string()),
            span,
        ));
    }
    claimed.insert(dup_key, rel_file.to_string());
    let flat_key = format!("{kind}:{name}");
    origin_file.insert(flat_key.clone(), rel_file.to_string());
    symbol_spans.insert(flat_key, (rel_file.to_string(), span));
    Ok(())
}

fn merge_systems(
    target: &mut System,
    addition: &System,
    rel_file: &str,
    claimed: &mut BTreeMap<(String, &'static str, String), String>,
    origin_file: &mut BTreeMap<String, String>,
    symbol_spans: &mut BTreeMap<String, (String, Span)>,
) -> Result<(), ProjectError> {
    if let Some(ref add_refines) = addition.refines {
        if let Some(ref cur_refines) = target.refines {
            if cur_refines != add_refines {
                return Err(ProjectError::new(
                    "LXR001",
                    format!(
                        "conflicting refines declarations ('{cur_refines}' vs '{add_refines}') in {rel_file}"
                    ),
                    Some(rel_file.to_string()),
                    addition.span,
                ));
            }
        }
        target.refines = Some(add_refines.clone());
    }
    if addition.dof_open {
        if let Some(cur_dof) = target.dof {
            return Err(ProjectError::new(
                "LXR001",
                format!(
                    "conflicting dof declarations ({cur_dof} vs open) in {rel_file}"
                ),
                Some(rel_file.to_string()),
                addition.span,
            ));
        }
        target.dof_open = true;
    } else if let Some(add_dof) = addition.dof {
        if target.dof_open {
            return Err(ProjectError::new(
                "LXR001",
                format!(
                    "conflicting dof declarations (open vs {add_dof}) in {rel_file}"
                ),
                Some(rel_file.to_string()),
                addition.span,
            ));
        }
        if let Some(cur_dof) = target.dof {
            if cur_dof != add_dof {
                return Err(ProjectError::new(
                    "LXR001",
                    format!(
                        "conflicting dof declarations ({cur_dof} vs {add_dof}) in {rel_file}"
                    ),
                    Some(rel_file.to_string()),
                    addition.span,
                ));
            }
        }
        target.dof = Some(add_dof);
    }

    let sys_name = &target.name;
    for e in &addition.entities {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "entity", &e.name, rel_file, e.span)?;
        target.entities.push(e.clone());
    }
    for r in &addition.records {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "record", &r.name, rel_file, r.span)?;
        target.records.push(r.clone());
    }
    for adt in &addition.adts {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "adt", &adt.name, rel_file, adt.span)?;
        target.adts.push(adt.clone());
    }
    for rf in &addition.refinements {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "refinement", &rf.name, rel_file, rf.span)?;
        target.refinements.push(rf.clone());
    }
    for pol in &addition.policies {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "policy", &pol.name, rel_file, pol.span)?;
        target.policies.push(pol.clone());
    }
    for rel in &addition.relations {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "relation", &rel.name, rel_file, rel.span)?;
        target.relations.push(rel.clone());
    }
    for d in &addition.defs {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "def", &d.name, rel_file, d.span)?;
        target.defs.push(d.clone());
    }
    for q in &addition.queries {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "query", &q.name, rel_file, q.span)?;
        target.queries.push(q.clone());
    }
    for st in &addition.stores {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "store", &st.name, rel_file, st.span)?;
        target.stores.push(st.clone());
    }
    for sm in &addition.streams {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "stream", &sm.name, rel_file, sm.span)?;
        target.streams.push(sm.clone());
    }
    for sx in &addition.stitches {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "stitch", &sx.name, rel_file, sx.span)?;
        target.stitches.push(sx.clone());
    }
    for se in &addition.seams {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "seam", &se.name, rel_file, se.span)?;
        target.seams.push(se.clone());
    }
    for pr in &addition.principals {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "principal", &pr.name, rel_file, pr.span)?;
        target.principals.push(pr.clone());
    }
    for con in &addition.contracts {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "contract", &con.name, rel_file, con.span)?;
        target.contracts.push(con.clone());
    }
    for wf in &addition.workflows {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "workflow", &wf.name, rel_file, wf.span)?;
        target.workflows.push(wf.clone());
    }
    for sc in &addition.screens {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "screen", &sc.name, rel_file, sc.span)?;
        target.screens.push(sc.clone());
    }
    for vw in &addition.views {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "view", &vw.name, rel_file, vw.span)?;
        target.views.push(vw.clone());
    }
    for sf in &addition.surfaces {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "surface", &sf.name, rel_file, sf.span)?;
        target.surfaces.push(sf.clone());
    }
    for fb in &addition.fabrics {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "fabric", &fb.name, rel_file, fb.span)?;
        target.fabrics.push(fb.clone());
    }
    for fg in &addition.forges {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "forge", &fg.name, rel_file, fg.span)?;
        target.forges.push(fg.clone());
    }
    target.functions.extend(addition.functions.iter().cloned());
    for err in &addition.errors {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "error", &err.name, rel_file, err.span)?;
        target.errors.push(err.clone());
    }
    for gd in &addition.guards {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "guard", &gd.name, rel_file, gd.span)?;
        target.guards.push(gd.clone());
    }
    if let Some(ref add_caller) = addition.caller_principal {
        if let Some(ref cur_caller) = target.caller_principal {
            if cur_caller != add_caller {
                return Err(ProjectError::new(
                    "LXR001",
                    format!(
                        "conflicting default principal declarations ('{cur_caller}' vs '{add_caller}') in {rel_file}"
                    ),
                    Some(rel_file.to_string()),
                    addition.span,
                ));
            }
        }
        target.caller_principal = Some(add_caller.clone());
    }
    for rp in &addition.retry_policies {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "retry_policy", &rp.name, rel_file, rp.span)?;
        target.retry_policies.push(rp.clone());
    }
    for cr in &addition.crons {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "cron", &cr.name, rel_file, cr.span)?;
        target.crons.push(cr.clone());
    }
    for ac in &addition.abstract_contracts {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "abstract_contract", &ac.name, rel_file, ac.span)?;
        target.abstract_contracts.push(ac.clone());
    }
    for ip in &addition.import_patches {
        claim_decl(claimed, origin_file, symbol_spans, sys_name, "import_patch", &ip.name, rel_file, ip.span)?;
        target.import_patches.push(ip.clone());
    }
    target.collapses.extend(addition.collapses.iter().cloned());
    Ok(())
}

fn merge_ordered_modules(
    entry: String,
    ordered: Vec<(String, Program)>,
    module_disk_paths: BTreeMap<String, PathBuf>,
) -> Result<LoadedProject, ProjectError> {
    let mut systems: Vec<System> = Vec::new();
    let mut sys_index: BTreeMap<String, usize> = BTreeMap::new();
    let mut all_fabrics: Vec<String> = Vec::new();
    let mut all_transitions: Vec<TransitionDecl> = Vec::new();
    let mut all_unsupported: Vec<Unsupported> = Vec::new();
    let mut claimed: BTreeMap<(String, &'static str, String), String> = BTreeMap::new();
    let mut origin_file: BTreeMap<String, String> = BTreeMap::new();
    let mut symbol_spans: BTreeMap<String, (String, Span)> = BTreeMap::new();
    let mut module_programs: BTreeMap<String, Program> = BTreeMap::new();
    let mut modules: Vec<String> = Vec::with_capacity(ordered.len());

    for (rel_file, prog) in ordered {
        modules.push(rel_file.clone());
        for sys_decl in &prog.systems {
            let idx = if let Some(&idx) = sys_index.get(&sys_decl.name) {
                idx
            } else {
                let idx = systems.len();
                sys_index.insert(sys_decl.name.clone(), idx);
                systems.push(empty_system(sys_decl.name.clone(), sys_decl.span));
                origin_file
                    .entry(format!("system:{}", sys_decl.name))
                    .or_insert_with(|| rel_file.clone());
                symbol_spans
                    .entry(format!("system:{}", sys_decl.name))
                    .or_insert_with(|| (rel_file.clone(), sys_decl.span));
                idx
            };
            merge_systems(
                &mut systems[idx],
                sys_decl,
                &rel_file,
                &mut claimed,
                &mut origin_file,
                &mut symbol_spans,
            )?;
        }
        for f in &prog.fabrics {
            if !all_fabrics.contains(f) {
                all_fabrics.push(f.clone());
            }
        }
        all_transitions.extend(prog.transitions.iter().cloned());
        all_unsupported.extend(prog.unsupported.iter().cloned());
        module_programs.insert(rel_file, prog);
    }

    let merged_prog = Program {
        fabrics: all_fabrics,
        imports: Vec::new(),
        systems,
        transitions: all_transitions,
        unsupported: all_unsupported,
        ergonomics_desugared: false,
    };

    Ok(LoadedProject {
        entry,
        modules,
        program: merged_prog,
        origin_file,
        symbol_spans,
        module_programs,
        module_disk_paths,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::constructive::verify_program_constructive;
    use skylang_e3::certificate::verify_proof_certificate;

    #[test]
    fn virtual_map_merges_and_certifies_multifile_project() {
        let mut files = BTreeMap::new();
        files.insert(
            "ledger.lx".to_string(),
            r#"
system WalletApp:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>
"#
            .to_string(),
        );
        files.insert(
            "main.lx".to_string(),
            r#"
import "./ledger.lx"

system WalletApp:
  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 1000 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance += amount
    Db.save(w)
"#
            .to_string(),
        );

        let loaded = load_project_from_map("main.lx", &files).expect("project load");
        assert_eq!(loaded.modules, vec!["ledger.lx", "main.lx"]);
        assert!(loaded.program.imports.is_empty());
        assert_eq!(loaded.origin_file.get("entity:Wallet").map(String::as_str), Some("ledger.lx"));
        assert_eq!(loaded.origin_file.get("contract:Credit").map(String::as_str), Some("main.lx"));

        let rep = verify_program_constructive(&loaded.program);
        assert!(rep.passed, "{:?}", rep.diagnostics);
        let cert = rep.proof_certificate.expect("certificate");
        let ir = crate::contract_ir::contract_ir(&loaded.program);
        let chk = verify_proof_certificate(&cert, true, ir.as_ref());
        assert!(chk.ok, "{}", chk.reason);
    }

    #[test]
    fn nested_relative_imports_and_diamond_dedup() {
        let mut files = BTreeMap::new();
        files.insert(
            "shared/types.lx".to_string(),
            "system App {\n  entity Item {\n    id: UUID\n    qty: Quantity\n    invariant pos: qty >= 0\n  }\n}\n".to_string(),
        );
        files.insert(
            "sub/ops.lx".to_string(),
            "import \"../shared/types.lx\"\nsystem App {\n  store Db: Relational<Item>\n}\n".to_string(),
        );
        files.insert(
            "main.lx".to_string(),
            r#"
import "./shared/types.lx"
import "./sub/ops.lx"

system App {
  contract Touch(id: UUID) {
    guarantee: Atomic
    onExecute {
      x = Db.get(Item, id) else reject("NF")
      Db.save(x)
    }
  }
}
"#
            .to_string(),
        );

        let loaded = load_project_from_map("", &files).expect("diamond load");
        assert_eq!(
            loaded.modules,
            vec!["shared/types.lx", "sub/ops.lx", "main.lx"]
        );
        assert_eq!(loaded.program.systems[0].entities.len(), 1);
        let rep = verify_program_constructive(&loaded.program);
        assert!(rep.passed, "{:?}", rep.diagnostics);
    }

    #[test]
    fn cycle_missing_and_entry_errors_emit_lxp001() {
        let mut cyc = BTreeMap::new();
        cyc.insert("a.lx".to_string(), "import \"./b.lx\"\nsystem S { entity E { id: UUID } }".to_string());
        cyc.insert("b.lx".to_string(), "import \"./a.lx\"\nsystem S { store Db: Relational<E> }".to_string());
        let err = load_project_from_map("a.lx", &cyc).unwrap_err();
        assert_eq!(err.code, "LXP001");
        assert!(err.message.contains("cyclic"), "{}", err.message);

        let mut miss = BTreeMap::new();
        miss.insert("main.lx".to_string(), "import \"./nope.lx\"\nsystem S { entity E { id: UUID } }".to_string());
        let err2 = load_project_from_map("main.lx", &miss).unwrap_err();
        assert_eq!(err2.code, "LXP001");
        assert!(err2.message.contains("not found"), "{}", err2.message);

        let err3 = load_project_from_map("absent.lx", &miss).unwrap_err();
        assert_eq!(err3.code, "LXP001");
    }

    #[test]
    fn duplicate_decl_and_conflicting_headers_emit_lxr001() {
        let mut dup = BTreeMap::new();
        dup.insert("a.lx".to_string(), "system S { entity E { id: UUID } }".to_string());
        dup.insert("main.lx".to_string(), "import \"./a.lx\"\nsystem S { entity E { id: UUID } }".to_string());
        let err = load_project_from_map("main.lx", &dup).unwrap_err();
        assert_eq!(err.code, "LXR001");
        assert!(err.message.contains("duplicate entity 'E'"), "{}", err.message);

        let mut dof_conflict = BTreeMap::new();
        dof_conflict.insert("a.lx".to_string(), "system S { dof: 1 }".to_string());
        dof_conflict.insert("main.lx".to_string(), "import \"./a.lx\"\nsystem S { dof: 2 }".to_string());
        let err_dof = load_project_from_map("main.lx", &dof_conflict).unwrap_err();
        assert_eq!(err_dof.code, "LXR001");
        assert!(err_dof.message.contains("conflicting dof"), "{}", err_dof.message);

        let mut ref_conflict = BTreeMap::new();
        ref_conflict.insert("a.lx".to_string(), "system S refines SpecA { }".to_string());
        ref_conflict.insert("main.lx".to_string(), "import \"./a.lx\"\nsystem S refines SpecB { }".to_string());
        let err_ref = load_project_from_map("main.lx", &ref_conflict).unwrap_err();
        assert_eq!(err_ref.code, "LXR001");
        assert!(err_ref.message.contains("conflicting refines"), "{}", err_ref.message);
    }

    #[test]
    fn distinct_systems_may_declare_same_entity_name_for_migrations() {
        let mut files = BTreeMap::new();
        files.insert(
            "migration.lx".to_string(),
            r#"
system V1 {
  entity Acct {
    id: UUID
  }
}
system V2 {
  entity Acct {
    id: UUID
  }
}
"#
            .to_string(),
        );
        let loaded = load_project_from_map("migration.lx", &files).expect("multi-system");
        assert_eq!(loaded.program.systems.len(), 2);
    }

    #[test]
    fn imported_unsupported_constructs_fail_closed() {
        let mut files = BTreeMap::new();
        files.insert(
            "sub.lx".to_string(),
            "system S {\n  query ListItems() -> Int { return 1 }\n  entity Item {\n    id: UUID\n    n: Quantity\n    invariant nonneg: n >= 0\n  }\n}\n".to_string(),
        );
        files.insert(
            "main.lx".to_string(),
            "import \"./sub.lx\"\nsystem S {\n  store Db: Relational<Item>\n}\n".to_string(),
        );
        let loaded = load_project_from_map("main.lx", &files).expect("load");
        assert!(!loaded.program.unsupported.is_empty());
        let rep = verify_program_constructive(&loaded.program);
        assert!(!rep.passed && rep.halted);
        assert!(rep.diagnostics.iter().any(|d| d.code == "LXE303"));
    }

    #[test]
    fn imported_stream_stitch_and_fabrics_merge_cleanly() {
        let mut files = BTreeMap::new();
        files.insert(
            "sub.lx".to_string(),
            "fabrics TypeScript\nsystem S {\n  entity Item {\n    id: UUID\n    n: Quantity\n    invariant nonneg: n >= 0\n  }\n  stream Events: EventQueue<Item>\n  stitch ItemEvents {\n    Created(id: UUID)\n  }\n}\n".to_string(),
        );
        files.insert(
            "main.lx".to_string(),
            "import \"./sub.lx\"\nsystem S {\n  store Db: Relational<Item>\n}\n".to_string(),
        );
        let loaded = load_project_from_map("main.lx", &files).expect("load");
        assert_eq!(loaded.program.fabrics, vec!["TypeScript".to_string()]);
        assert_eq!(loaded.program.systems[0].streams.len(), 1);
        assert_eq!(loaded.program.systems[0].stitches.len(), 1);
        assert!(loaded.program.unsupported.is_empty(), "{:?}", loaded.program.unsupported);
        let rep = verify_program_constructive(&loaded.program);
        assert!(rep.passed, "{:?}", rep.diagnostics);
    }

    #[test]
    fn loads_real_example_projects_from_disk() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("..")
            .join("examples");

        let gct = load_project_from_disk(&root.join("grid_control_tower")).expect("gct dir");
        assert_eq!(
            gct.modules,
            vec!["catalog.lx", "credit_ledger.lx", "depot_qc.lx", "fulfillment.lx", "main.lx"]
        );
        let gct_rep = verify_program_constructive(&gct.program);
        assert!(!gct_rep.passed, "grid_control_tower uses stream/query/relation/forge so must fail closed");

        let pcp = load_project_from_disk(&root.join("polyglot_control_plane")).expect("pcp dir");
        assert_eq!(pcp.modules, vec!["ledger.lx", "main.lx"]);
        let pcp_rep = verify_program_constructive(&pcp.program);
        assert!(!pcp_rep.passed, "polyglot_control_plane uses loops/fabrics so must fail closed");
    }
}
