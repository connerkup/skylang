"""Standardized structured JSON repair payloads (`skylang.repair.v1`).

Normalizes diagnostics, failed Z3/E3 obligations, `DoF = 0` unsat cores,
refinement mismatches, open-DoF build halts, collapse plans/results, and
`WorldDiff` merge conflicts into a single deterministic schema designed for
agentic edit-verify-repair loops.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from skylang.loom.ast.nodes import Program, SourceSpan
from skylang.loom.pythonic import is_pythonic_loom

REPAIR_SCHEMA = "skylang.repair.v1"

UI_MEMBRANE_HINTS = {
    "LXU301": "Route API calls through the generated screen using `createScreen` or `useScreen` and `dispatch`.",
    "LXU302": "Use a Loom screen `send` handler or an allow-listed transport adapter bound to `createScreen`.",
    "LXU303": "Use `bindHistory(screen, window)` and dispatch stitch or navigate events.",
}

_HINT_SPLIT = "; hint: "

_GENERIC_VERIFY_MESSAGES = {
    "transition proof gate failed",
    "overspecified system (DoF = 0)",
    "forge kernel proof gate failed",
    "seam loop missing decreases clause or @infinite/@unchecked waiver",
}


def _split_hint(message: str) -> Tuple[str, str]:
    msg = str(message or "")
    if _HINT_SPLIT in msg:
        base, hint = msg.split(_HINT_SPLIT, 1)
        return base.strip(), hint.strip()
    return msg.strip(), ""


def _parse_unsat_core(counterexample: Dict[str, Any]) -> List[str]:
    raw = counterexample.get("unsat_core")
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [part.strip() for part in raw.split(",") if part.strip()]
    return []


def _span_dict(span: Optional[SourceSpan]) -> Optional[Dict[str, int]]:
    if span is None:
        return None
    return {
        "line": int(span.line),
        "column": int(span.column),
        "end_line": int(span.end_line),
        "end_column": int(span.end_column),
    }


def _scan_decl_span(raw_text: str, keywords: Tuple[str, ...], name: str) -> Optional[Dict[str, int]]:
    if not raw_text or not name:
        return None
    escaped_name = re.escape(name)
    for kw in keywords:
        pat = re.compile(rf"^\s*{re.escape(kw)}\s+{escaped_name}\b")
        for idx, line in enumerate(raw_text.splitlines(), start=1):
            m = pat.search(line)
            if m:
                col = line.find(name, m.start())
                start_col = (col + 1) if col >= 0 else 1
                return {
                    "line": idx,
                    "column": start_col,
                    "end_line": idx,
                    "end_column": start_col + len(name),
                }
    return None


class _SourceIndex:
    """Resolve source file paths and 1-based spans for AST declarations."""

    def __init__(self, *, loaded: Any = None, target: Optional[Path] = None):
        self._file_texts: Dict[str, str] = {}
        self._file_pythonic: Dict[str, bool] = {}
        self._decl_spans: Dict[Tuple[str, str], SourceSpan] = {}
        self._origin: Dict[str, str] = {}
        self._default_file: str = ""
        self._project_dir: Optional[Path] = None

        if loaded is not None:
            self._project_dir = Path(loaded.project_dir).resolve()
            self._origin = dict(getattr(loaded, "origin_file", {}) or {})
            for mp in getattr(loaded, "module_paths", []):
                p = Path(mp).resolve()
                try:
                    rel = p.relative_to(self._project_dir).as_posix()
                except ValueError:
                    rel = p.name
                self._load_file(rel, p)
            if getattr(loaded, "entry_path", None) is not None:
                ep = Path(loaded.entry_path).resolve()
                try:
                    self._default_file = ep.relative_to(self._project_dir).as_posix()
                except ValueError:
                    self._default_file = ep.name
                if self._default_file not in self._file_texts:
                    self._load_file(self._default_file, ep)
            self._index_program(getattr(loaded, "program", None))
        elif target is not None:
            tp = Path(target)
            self._default_file = tp.name
            if tp.is_file():
                self._project_dir = tp.resolve().parent
                self._load_file(self._default_file, tp.resolve())

    def _load_file(self, rel_key: str, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return
        self._file_texts[rel_key] = text
        self._file_pythonic[rel_key] = is_pythonic_loom(text)

    def _index_program(self, program: Optional[Program]) -> None:
        if program is None:
            return
        for sys in program.systems:
            if sys.span is not None:
                self._decl_spans[("system", sys.name)] = sys.span
            for ent in sys.entities:
                if ent.span is not None:
                    self._decl_spans[("entity", ent.name)] = ent.span
                for inv in ent.invariants:
                    if inv.span is not None:
                        self._decl_spans[("invariant", inv.name)] = inv.span
                        self._decl_spans[("invariant", f"{ent.name}.{inv.name}")] = inv.span
            for con in sys.contracts:
                if con.span is not None:
                    self._decl_spans[("contract", con.name)] = con.span
            for ac in getattr(sys, "abstract_contracts", []):
                if ac.span is not None:
                    self._decl_spans[("abstract_contract", ac.name)] = ac.span
            for pol in getattr(sys, "policies", []):
                if pol.span is not None:
                    self._decl_spans[("policy", pol.name)] = pol.span
            for rel in getattr(sys, "relations", []):
                if rel.span is not None:
                    self._decl_spans[("relation", rel.name)] = rel.span
            for wf in getattr(sys, "workflows", []):
                if wf.span is not None:
                    self._decl_spans[("workflow", wf.name)] = wf.span
            for sm in getattr(sys, "seams", []):
                if sm.span is not None:
                    self._decl_spans[("seam", sm.name)] = sm.span

    def _resolve_file_for(self, kind: str, name: str) -> str:
        if name:
            f = self._origin.get(f"{kind}:{name}")
            if f:
                return f
        return self._default_file

    def _keywords_for(self, kind: str) -> Tuple[str, ...]:
        return {
            "contract": ("contract", "abstract contract"),
            "abstract_contract": ("abstract contract",),
            "entity": ("entity",),
            "invariant": ("invariant",),
            "policy": ("policy",),
            "relation": ("relation",),
            "workflow": ("workflow",),
            "seam": ("seam",),
            "system": ("system",),
        }.get(kind, (kind,))

    def resolve(self, candidates: List[Tuple[str, str]]) -> Tuple[str, Optional[Dict[str, int]]]:
        for kind, name in candidates:
            if not name:
                continue
            rel_file = self._resolve_file_for(kind, name)
            raw_text = self._file_texts.get(rel_file, "")
            py_mode = self._file_pythonic.get(rel_file, False)

            if py_mode and raw_text:
                scanned = _scan_decl_span(raw_text, self._keywords_for(kind), name)
                if scanned is not None:
                    return rel_file, scanned

            ast_span = self._decl_spans.get((kind, name))
            if ast_span is not None and not py_mode:
                return rel_file, _span_dict(ast_span)

            if raw_text:
                scanned = _scan_decl_span(raw_text, self._keywords_for(kind), name)
                if scanned is not None:
                    return rel_file, scanned

            # Search across all loaded modules if origin wasn't recorded (e.g., invariants/policies)
            for other_file, other_text in self._file_texts.items():
                if other_file == rel_file:
                    continue
                scanned = _scan_decl_span(other_text, self._keywords_for(kind), name)
                if scanned is not None:
                    return other_file, scanned

        return self._default_file, None


def _obligation_code(ob: Any) -> str:
    entity = str(getattr(ob, "entity", "") or "")
    inv = str(getattr(ob, "invariant", "") or "")
    if entity.startswith("forge.") or inv.startswith("forge."):
        return "LZF001"
    if inv.startswith("dof."):
        return "LXV002"
    if inv == "seam.ambiguity_gate":
        return "LXV003"
    return "LXV001"


def _synthesize_obligation_hint(
    code: str,
    contract: str,
    entity: str,
    invariant: str,
    counterexample: Dict[str, Any],
    unsat_core: List[str],
) -> str:
    if code == "LXV002":
        if unsat_core:
            core_str = ", ".join(unsat_core)
            return (
                f"Relax or remove one or more mutually conflicting constraints in "
                f"unsat_core [{core_str}] so the scope admits at least one reachable world."
            )
        return (
            f"Relax conflicting guards or invariants in {contract or entity} so the "
            "scope admits at least one satisfiable execution path (DoF > 0)."
        )
    if code == "LZF001":
        return (
            f"Strengthen guards or fix the Forge `.z` implementation/postcondition for "
            f"{contract or entity} ({invariant})."
        )
    if code == "LXV003":
        return (
            f"Add a provably decreasing `decreases` expression to the seam loop in "
            f"{contract or entity}, or declare an explicit `@infinite`/`@unchecked` waiver."
        )
    if invariant.startswith("policy."):
        pol_name = invariant.split(".", 1)[1]
        return (
            f"Ensure contract {contract} enforces policy `{pol_name}` preconditions "
            f"(e.g., actor role/tenant/ownership check) before mutating {entity}."
        )
    if invariant.startswith("transitions."):
        field_name = invariant.split(".", 1)[1]
        return (
            f"Add a guard ensuring {entity}.{field_name} starts in an allowed source state "
            f"before transitioning in contract {contract}."
        )
    if entity == "arithmetic" or invariant == "overflow":
        vars_hint = ", ".join(f"{k}={v}" for k, v in sorted(counterexample.items())[:4])
        suffix = f" (counterexample: {vars_hint})" if vars_hint else ""
        return (
            f"Add an explicit upper/lower bound `ensure` guard before the arithmetic operation "
            f"in contract {contract} to prevent overflow{suffix}."
        )
    vars_hint = ", ".join(f"{k}={v}" for k, v in sorted(counterexample.items())[:4])
    suffix = f" (counterexample: {vars_hint})" if vars_hint else ""
    return (
        f"Add a precondition `ensure` guard or adjust the state update in contract "
        f"{contract} so `{entity}.{invariant}` holds on every accepted path{suffix}."
    )


def _diagnostic_hint(code: str, message: str) -> str:
    if code in UI_MEMBRANE_HINTS:
        return UI_MEMBRANE_HINTS[code]
    if code == "LXU106":
        return "Use `mirrors Entity.field` with a declared entity field whose type matches the screen state."
    if code == "LXU107":
        return "Declare one `scope field` naming a non-scoped state field before using `scoped state`."
    if code == "LXU108":
        if "cannot assign" in message:
            return "Use `setCollection` on the generated screen store to update the collection."
        return "Use a declared SDK item type, such as an entity or record, for the collection."
    if code == "LXU207":
        return "Use Z3 verification and reset each named scoped state field to its initial value on every path that changes scope."
    if code == "LXD002":
        return "Run `skylang collapse <target> --defaults --out impl.lx` or concretize the open/abstract declaration before building."
    if code == "LXG001":
        return "Add the required guarantee metadata (e.g., `idempotency: requestId` for `Idempotent`/`ExactlyOnce`)."
    if code == "LXL001":
        return "Fix the verification failures reported above before updating skylang.lock.json."
    if code == "LXR001":
        return "Remove or rename the duplicate declaration across imported `.lx` modules."
    if code == "LXP001":
        return "Check the import path, break any cyclic `.lx` imports, or fix the syntax error at the indicated line."
    if code == "LXS001":
        return "Fix the referenced type, binding, or statement structure in the indicated declaration."
    return f"Review diagnostic {code}: {message}"


def _make_item(
    *,
    code: str,
    stage: str,
    severity: str = "error",
    file: str = "",
    span: Optional[Dict[str, int]] = None,
    system: str = "",
    contract: str = "",
    entity: str = "",
    invariant: str = "",
    symbol: str = "",
    status: str = "",
    message: str = "",
    hint: str = "",
    counterexample: Optional[Dict[str, Any]] = None,
    unsat_core: Optional[List[str]] = None,
    witness: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "code": code,
        "stage": stage,
        "severity": severity,
        "file": file,
        "span": span,
        "system": system,
        "contract": contract,
        "entity": entity,
        "invariant": invariant,
        "symbol": symbol,
        "status": status,
        "message": message,
        "hint": hint,
        "counterexample": dict(counterexample or {}),
        "unsat_core": list(unsat_core or []),
        "witness": dict(witness or {}),
    }


def _choose_action(items: List[Dict[str, Any]], *, ok: bool) -> str:
    if ok or not items:
        return "none"
    codes = {str(it.get("code", "")) for it in items}
    stages = {str(it.get("stage", "")) for it in items}
    if "LXD002" in codes:
        return "collapse_open_dof"
    if "LXD001" in codes:
        return "fix_refinement"
    if "world_merge" in stages or any(c.startswith("LXW") for c in codes):
        return "resolve_semantic_merge"
    if codes & {"LXP001", "LXS001", "LXR001"} or any(c.startswith("LXU1") for c in codes):
        return "fix_parse_or_syntax"
    if "LXV002" in codes:
        return "resolve_dof_conflict"
    if "LXM001" in codes or "migration" in stages:
        return "fix_migration_lock"
    return "discharge_proof_obligations"


def build_check_repair(
    result: Any,
    *,
    loaded: Any = None,
    target: Optional[Path] = None,
    refinement: Any = None,
    lock_diff: Any = None,
) -> Dict[str, Any]:
    """Build a `skylang.repair.v1` payload for `check`, `compile`, or `build`."""
    idx = _SourceIndex(loaded=loaded, target=target)
    default_sys = ""
    if loaded is not None and getattr(loaded.program, "systems", []):
        default_sys = loaded.program.systems[0].name

    items: List[Dict[str, Any]] = []
    failed_obs = [
        ob
        for ob in getattr(getattr(result, "verify", None), "obligations", [])
        if getattr(ob, "status", "unsat") != "unsat"
    ]
    covered_verify_codes: set[str] = set()

    for ob in failed_obs:
        code = _obligation_code(ob)
        covered_verify_codes.add(code)
        contract = str(getattr(ob, "contract", "") or "")
        entity = str(getattr(ob, "entity", "") or "")
        invariant = str(getattr(ob, "invariant", "") or "")
        cex = {str(k): str(v) for k, v in dict(getattr(ob, "counterexample", {}) or {}).items()}
        unsat_core = _parse_unsat_core(cex)

        candidates: List[Tuple[str, str]] = []
        if invariant.startswith("policy."):
            candidates.append(("policy", invariant.split(".", 1)[1]))
        if contract:
            candidates.append(("contract", contract))
            candidates.append(("abstract_contract", contract))
            candidates.append(("seam", contract))
            candidates.append(("workflow", contract))
        if entity and entity not in {"arithmetic", "system"}:
            candidates.append(("entity", entity))
            if invariant and not invariant.startswith(("dof.", "policy.", "transitions.", "seam.")):
                candidates.append(("invariant", invariant))
        rel_file, span = idx.resolve(candidates)

        symbol = f"{contract}:{entity}.{invariant}" if contract else f"{entity}.{invariant}"
        msg = f"Obligation failed in {contract or default_sys} [{entity}.{invariant}] (status={ob.status})"
        hint = _synthesize_obligation_hint(code, contract, entity, invariant, cex, unsat_core)
        items.append(
            _make_item(
                code=code,
                stage="verify",
                severity="error",
                file=rel_file,
                span=span,
                system=default_sys,
                contract=contract,
                entity=entity,
                invariant=invariant,
                symbol=symbol,
                status=str(ob.status),
                message=msg,
                hint=hint,
                counterexample=cex,
                unsat_core=unsat_core,
            )
        )

    for diag in getattr(result, "diagnostics", []) or []:
        code = str(diag.get("code") or "LX000")
        stage = str(diag.get("stage") or "compile")
        raw_msg = str(diag.get("message") or diag.get("detail") or code)
        clean_msg, parsed_hint = _split_hint(raw_msg)
        if (
            stage == "verify"
            and code in covered_verify_codes
            and clean_msg in _GENERIC_VERIFY_MESSAGES
        ):
            continue
        span: Optional[Dict[str, int]] = None
        if isinstance(diag.get("span"), dict):
            s = diag["span"]
            if "line" in s:
                span = {
                    "line": int(s.get("line", 1)),
                    "column": int(s.get("column", 1)),
                    "end_line": int(s.get("end_line", s.get("line", 1))),
                    "end_column": int(s.get("end_column", s.get("column", 1))),
                }
        elif isinstance(diag.get("line"), int) and int(diag["line"]) > 0:
            ln = int(diag["line"])
            col = max(1, int(diag.get("column", 1)))
            span = {"line": ln, "column": col, "end_line": ln, "end_column": col + 1}

        rel_file = str(diag.get("file") or "")
        if not rel_file:
            rel_file = idx._default_file
        if span is None:
            cands: List[Tuple[str, str]] = []
            for key in ("contract", "entity", "system"):
                val = diag.get(key)
                if isinstance(val, str) and val:
                    cands.append((key, val))
            if cands:
                f2, s2 = idx.resolve(cands)
                if f2:
                    rel_file = f2
                span = s2

        cex_raw = diag.get("counterexample")
        cex = (
            {str(k): str(v) for k, v in cex_raw.items()}
            if isinstance(cex_raw, dict)
            else {}
        )
        items.append(
            _make_item(
                code=code,
                stage=stage,
                severity=str(diag.get("severity") or "error"),
                file=rel_file,
                span=span,
                system=str(diag.get("system") or default_sys),
                contract=str(diag.get("contract") or ""),
                entity=str(diag.get("entity") or ""),
                invariant=str(diag.get("invariant") or ""),
                symbol=str(diag.get("symbol") or diag.get("contract") or diag.get("entity") or ""),
                message=clean_msg,
                hint=parsed_hint or _diagnostic_hint(code, clean_msg),
                counterexample=cex,
                unsat_core=_parse_unsat_core(cex),
            )
        )

    if refinement is not None and not getattr(refinement, "passed", True):
        for fail in getattr(refinement, "failures", []) or []:
            scope = str(getattr(fail, "scope", "") or "")
            short_name = scope.split("/")[-1].split(".")[0] if scope else ""
            rel_file, span = idx.resolve(
                [
                    ("contract", short_name),
                    ("abstract_contract", short_name),
                    ("entity", short_name),
                    ("system", getattr(refinement, "impl_system", "")),
                ]
            )
            cex = {
                str(k): str(v)
                for k, v in dict(getattr(fail, "counterexample", {}) or {}).items()
            }
            items.append(
                _make_item(
                    code=str(getattr(fail, "code", "LXD001")),
                    stage="refinement",
                    severity="error",
                    file=rel_file,
                    span=span,
                    system=str(getattr(refinement, "impl_system", "") or default_sys),
                    symbol=scope,
                    message=str(getattr(fail, "message", "")),
                    hint=(
                        f"Align realization `{getattr(refinement, 'impl_system', '')}` scope `{scope}` "
                        "so its invariants and contract behaviors entail the abstract specification."
                    ),
                    counterexample=cex,
                    unsat_core=_parse_unsat_core(cex),
                )
            )

    if lock_diff is not None and not getattr(lock_diff, "migration_safe", True):
        for d in getattr(lock_diff, "migration_diagnostics", []) or []:
            cex_raw = d.get("counterexample")
            cex = (
                {str(k): str(v) for k, v in cex_raw.items()}
                if isinstance(cex_raw, dict)
                else {}
            )
            items.append(
                _make_item(
                    code=str(d.get("code") or "LXM001"),
                    stage="migration",
                    severity="error",
                    file=idx._default_file,
                    system=default_sys,
                    message=str(d.get("message") or "unsafe schema migration"),
                    hint="Keep existing data invariants compatible with the lockfile revision or add a verified backfill transition.",
                    counterexample=cex,
                    unsat_core=_parse_unsat_core(cex),
                )
            )

    halted = bool(getattr(result, "halted", False))
    ref_ok = refinement is None or bool(getattr(refinement, "passed", True))
    ok = (not halted) and ref_ok and (not any(it["severity"] == "error" for it in items if it["stage"] != "migration"))
    if lock_diff is not None and not getattr(lock_diff, "migration_safe", True):
        ok = False
    return {
        "schema": REPAIR_SCHEMA,
        "ok": ok,
        "action_required": _choose_action(items, ok=ok),
        "items": items,
    }


def build_build_repair(
    build_result: Any,
    *,
    compile_result: Any = None,
    loaded: Any = None,
    target: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build a `skylang.repair.v1` payload for `skylang build`."""
    if compile_result is not None and getattr(compile_result, "halted", False):
        return build_check_repair(compile_result, loaded=loaded, target=target)
    if not getattr(build_result, "halted", False):
        return {
            "schema": REPAIR_SCHEMA,
            "ok": True,
            "action_required": "none",
            "items": [],
        }
    return build_check_repair(build_result, loaded=loaded, target=target)


def build_collapse_plan_repair(plan: Any, *, target: Optional[Path] = None) -> Dict[str, Any]:
    """Build a `skylang.repair.v1` payload for `skylang collapse --plan`."""
    file_name = Path(target).name if target is not None else ""
    items: List[Dict[str, Any]] = []
    for conflict in getattr(plan, "conflicts", []) or []:
        scope = str(conflict.get("scope") or "")
        items.append(
            _make_item(
                code="LXV002",
                stage="collapse",
                severity="error",
                file=file_name,
                system=str(getattr(plan, "spec_system", "") or ""),
                symbol=scope,
                status="empty",
                message=f"Open-DoF scope {scope} has an empty world set (DoF = 0)",
                hint="Relax contradictory constraints in this scope before collapsing to a realization.",
            )
        )
    ok = not bool(getattr(plan, "has_empty", False))
    return {
        "schema": REPAIR_SCHEMA,
        "ok": ok,
        "action_required": "resolve_dof_conflict" if not ok else "none",
        "items": items,
    }


def build_collapse_result_repair(res: Any, *, target: Optional[Path] = None) -> Dict[str, Any]:
    """Build a `skylang.repair.v1` payload for `skylang collapse`."""
    file_name = Path(target).name if target is not None else ""
    items: List[Dict[str, Any]] = []
    for diag in getattr(res, "diagnostics", []) or []:
        code = str(diag.get("code") or "LXV001")
        clean_msg, parsed_hint = _split_hint(str(diag.get("message") or code))
        cex_raw = diag.get("counterexample")
        cex = {str(k): str(v) for k, v in cex_raw.items()} if isinstance(cex_raw, dict) else {}
        items.append(
            _make_item(
                code=code,
                stage=str(diag.get("stage") or "collapse"),
                severity="error",
                file=file_name,
                system=str(getattr(res, "impl_system", "") or ""),
                message=clean_msg,
                hint=parsed_hint or _diagnostic_hint(code, clean_msg),
                counterexample=cex,
                unsat_core=_parse_unsat_core(cex),
            )
        )
    for fail in getattr(res, "refinement_failures", []) or []:
        cex_raw = fail.get("counterexample")
        cex = {str(k): str(v) for k, v in cex_raw.items()} if isinstance(cex_raw, dict) else {}
        scope = str(fail.get("scope") or "")
        items.append(
            _make_item(
                code=str(fail.get("code") or "LXD001"),
                stage="refinement",
                severity="error",
                file=file_name,
                system=str(getattr(res, "impl_system", "") or ""),
                symbol=scope,
                message=str(fail.get("message") or "refinement failed"),
                hint=f"Adjust collapse choices for `{scope}` so the realization strictly refines `{getattr(res, 'spec_system', '')}`.",
                counterexample=cex,
                unsat_core=_parse_unsat_core(cex),
            )
        )
    ok = bool(getattr(res, "ok", False))
    return {
        "schema": REPAIR_SCHEMA,
        "ok": ok,
        "action_required": _choose_action(items, ok=ok),
        "items": items,
    }


def build_merge_repair(result: Any) -> Dict[str, Any]:
    """Build a `skylang.repair.v1` payload for `skylang merge` (single- or multi-contract)."""
    verdict = getattr(getattr(result, "verdict", None), "value", str(getattr(result, "verdict", "")))
    results_map = getattr(result, "results", None)
    if isinstance(results_map, dict):
        items: List[Dict[str, Any]] = []
        default_sys = str(getattr(result, "system", "") or "")
        for _scope_key, child in sorted(results_map.items()):
            child_rep = build_merge_repair(child)
            items.extend(child_rep["items"])
        for fail in getattr(result, "failures", []) or []:
            items.append(
                _make_item(
                    code=str(getattr(fail, "code", "LXW000")),
                    stage="world_merge",
                    severity="error",
                    system=default_sys,
                    symbol=default_sys,
                    status=verdict,
                    message=str(getattr(fail, "message", "")),
                    hint="Align system names, contract names, and observation profiles across base, ours, and theirs before merging.",
                )
            )
        ok = verdict == "clean" and not items
        return {
            "schema": REPAIR_SCHEMA,
            "ok": ok,
            "action_required": "none" if ok else "resolve_semantic_merge",
            "items": items,
        }

    scope = dict(getattr(result, "scope", {}) or {})
    system = str(scope.get("system") or "")
    contract = str(scope.get("contract") or "")
    items = []

    if verdict == "exclusive":
        witnesses = [w.as_dict() for w in getattr(result, "witnesses", []) or []]
        w0 = witnesses[0] if witnesses else {}
        items.append(
            _make_item(
                code="LXW008",
                stage="world_merge",
                severity="error",
                system=system,
                contract=contract,
                symbol=f"{system}/{contract}" if system and contract else contract,
                status="exclusive",
                message=(
                    f"Branches admit no common observable world for {system}/{contract}"
                ),
                hint="Reconcile mutually exclusive guards or postconditions across ours and theirs under the selected observation profile.",
                witness=w0,
            )
        )
    for fail in getattr(result, "failures", []) or []:
        items.append(
            _make_item(
                code=str(getattr(fail, "code", "LXW000")),
                stage="world_merge",
                severity="error",
                system=system,
                contract=contract,
                symbol=f"{system}/{contract}" if system and contract else contract,
                status=verdict,
                message=str(getattr(fail, "message", "")),
                hint="Align contract names, input parameter names, and observation axes across base, ours, and theirs before merging.",
            )
        )
    ok = verdict == "clean" and not items
    return {
        "schema": REPAIR_SCHEMA,
        "ok": ok,
        "action_required": "none" if ok else "resolve_semantic_merge",
        "items": items,
    }
