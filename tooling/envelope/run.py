"""Build the Language X vocabulary envelope report.

Cross-references the construct taxonomy against three sources of truth: Python's
ASDL node set (read live from the running interpreter), TypeScript's SyntaxKind
enumeration (read from the vendored compiler API), and the recon frequency data.

The report is measurement and bookkeeping only. It introduces no syntax and
changes no compiler behaviour.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Dict, List, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))

from taxonomy import (  # noqa: E402
    CONSTRUCTS,
    DECIDABILITY,
    OUTSIDE_MODEL_CLASS,
    TARGETS,
    TRANSFER,
    VERSION_DEPENDENT_NODES,
)

ROOT = Path(__file__).resolve().parents[2]
TSCHECK = ROOT / "tooling" / "tscheck"
RECON_REPORT = ROOT / "recon" / "report.json"
RECON_CANDIDATES = Path.home() / ".cache" / "lx-recon" / "candidates.jsonl"
RECON_CANDIDATES_LABEL = "~/.cache/lx-recon/candidates.jsonl"
OUT = ROOT / "envelope" / "report.json"

SCHEMA = "language_x.envelope.v0.1"


def python_node_kinds() -> Dict[str, List[str]]:
    """Python's normative statement and expression node set, read from `ast`.

    This mirrors Parser/Python.asdl. Reading it live means the checklist cannot
    drift from the language it claims to cover.

    Only *direct* subclasses of `stmt` and `expr` count. Older interpreters also
    expose deprecated shims such as `ast.Num` and `ast.Str`, which subclass
    `Constant` rather than `expr` and are not node kinds in their own right.
    """

    def concrete(base) -> List[str]:
        names = []
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            for name in dir(ast):
                if name.startswith("_"):
                    continue
                node = getattr(ast, name, None)
                if isinstance(node, type) and node.__bases__ == (base,):
                    names.append(name)
        return sorted(names)

    return {
        "statements": concrete(ast.stmt),
        "expressions": concrete(ast.expr),
    }


def ts_syntax_kinds() -> Dict[str, object]:
    script = (
        'const ts = require("typescript");'
        "const names = Object.keys(ts.SyntaxKind).filter(k => isNaN(Number(k)));"
        'console.log(JSON.stringify({version: ts.version, total: names.length, names}));'
    )
    try:
        completed = subprocess.run(
            ["node", "-e", script],
            cwd=TSCHECK,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "error": str(exc)}
    payload = json.loads(completed.stdout)
    payload["available"] = True
    return payload


def recon_frequency() -> Dict[str, int]:
    if not RECON_REPORT.is_file():
        return {}
    report = json.loads(RECON_REPORT.read_text(encoding="utf-8"))
    return report.get("metrics", {}).get("blocking_frequency", {})


def refine_blocking(row: dict) -> Set[str]:
    """Resolve the recon's coarse labels against the taxonomy's finer classes.

    The recon predates the bounded/unbounded split and emits a single `iteration`
    label. The doctrine treats those two cases as opposites — a fold over a
    declared collection preserves totality, a `while` loop forfeits it — so
    costing the merged label charged every fold as though it were unbounded, and
    made the totality stance look 25 points more expensive than it is.

    The refinement reads the candidate's own shape rather than guessing:
    `while` anywhere means the extent is driven by control flow.
    """

    observed = set(row.get("blocking", []))
    if "iteration" in observed:
        observed.discard("iteration")
        counts = (row.get("shape_summary") or {}).get("stmt_counts") or {}
        observed.add(
            "unbounded_iteration" if counts.get("while", 0) else "bounded_fold"
        )
    return observed


def liftability_ceiling() -> Dict[str, object]:
    """How much real code the taxonomy's inadmissible classes actually account for.

    Computed from the recon's per-candidate blocking sets rather than from the
    aggregate frequency table, because the classes overlap heavily: a candidate
    blocked by four constructs is counted once here and four times there. Summing
    frequencies overstates the ceiling badly, which is exactly the mistake this
    function exists to stop anyone making by hand.

    Reports per decidability class rather than per construct so that the figure
    tracks the taxonomy automatically. `sole_blocker_for` is the honest measure of
    a class's independent cost: candidates nothing else was blocking.
    """

    if not RECON_CANDIDATES.is_file():
        return {"available": False, "reason": f"{RECON_CANDIDATES_LABEL} not present"}

    rows = [
        json.loads(line)
        for line in RECON_CANDIDATES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    blocking: List[Set[str]] = [refine_blocking(row) for row in rows]
    total = len(rows)
    if not total:
        return {"available": False, "reason": "no candidate records"}

    cost_order = list(DECIDABILITY)
    class_of: Dict[str, str] = {}
    for construct in CONSTRUCTS:
        if construct.recon_class:
            class_of[construct.recon_class] = construct.decidability

    def share(count: int) -> float:
        return round(count / total, 4)

    def blocks(recon_classes: Set[str]) -> int:
        return sum(1 for observed in blocking if observed & recon_classes)

    by_decidability: Dict[str, object] = {}
    for decidability in cost_order:
        members = {
            name for name, klass in class_of.items() if klass == decidability
        }
        if not members:
            continue
        cheaper = {
            name
            for name, klass in class_of.items()
            if cost_order.index(klass) < cost_order.index(decidability)
        }
        touching = [observed for observed in blocking if observed & members]
        by_decidability[decidability] = {
            "recon_classes": sorted(members),
            "blocks": len(touching),
            "share": share(len(touching)),
            # Candidates whose every blocker sits in this class: what admitting
            # the class alone would unlock.
            "sole_blocker_for": sum(
                1 for observed in blocking if observed and observed <= members
            ),
            # High overlap with a cheaper class means the frequency is partly
            # demand for that cheaper construct wearing this one's name.
            "also_blocked_by_something_cheaper": sum(
                1 for observed in touching if observed & cheaper
            ),
        }

    def roll_up(classes: Set[str], note: str) -> Dict[str, object]:
        members = {name for name, klass in class_of.items() if klass in classes}
        count = blocks(members)
        return {
            "decidability_classes": sorted(classes),
            "recon_classes": sorted(members),
            "blocks": count,
            "share": share(count),
            "sole_blocker_for": sum(
                1 for observed in blocking if observed and observed <= members
            ),
            "note": note,
        }

    # Per construct rather than per tier. A class's `blocks` count says how often
    # it appears; `sole_blocker_for` says how much it costs on its own, and the two
    # diverge wildly: branching_divergent appears in 253 candidates but is the only
    # thing standing in the way of 10.
    by_recon_class = {
        name: {
            "blocks": sum(1 for observed in blocking if name in observed),
            "sole_blocker_for": sum(1 for observed in blocking if observed == {name}),
        }
        for name in sorted(class_of)
    }

    raw_iteration = sum(1 for row in rows if "iteration" in row.get("blocking", []))
    unmapped = sorted({name for observed in blocking for name in observed} - set(class_of))
    return {
        "available": True,
        "source": RECON_CANDIDATES_LABEL,
        "n_candidates": total,
        # How the recon's single `iteration` label was split. Published because
        # the split is the difference between totality looking cheap and looking
        # ruinous, so it should not be buried in a helper.
        "refinements": {
            "iteration": {
                "raw_candidates": raw_iteration,
                "bounded_fold": by_recon_class.get("bounded_fold", {}).get("blocks", 0),
                "unbounded_iteration": by_recon_class.get("unbounded_iteration", {}).get(
                    "blocks", 0
                ),
                "basis": "while count in the candidate's own shape_summary",
            }
        },
        "by_recon_class": by_recon_class,
        "by_decidability": by_decidability,
        # Reported apart from each other on purpose. Rolling a policy exclusion
        # into a modelling ceiling is the conflation this whole classification
        # exists to undo, and it inflates the ceiling by a third.
        "needs_a_different_model_class": roll_up(
            {"requires_interleaving", "requires_external_spec"},
            "The defensible ceiling: candidates Language X cannot reach without "
            "either a concurrent semantics or a specification of the far side of "
            "an external call.",
        ),
        "excluded_by_policy": roll_up(
            {"deliberately_unmodeled"},
            "Not a ceiling. These are reachable in principle; Language X "
            "declines to model them.",
        ),
        "unmapped_blocking_classes": unmapped,
    }


def check_coverage(kinds: Dict[str, List[str]]) -> Dict[str, object]:
    """Every Python statement and expression kind must map to some construct.

    This is what separates the envelope from the recon taxonomy: an unassigned
    node kind is a hole the report names rather than a category nobody thought of.
    """
    assigned: Dict[str, List[str]] = {}
    for construct in CONSTRUCTS:
        for node in construct.python_nodes:
            assigned.setdefault(node, []).append(construct.id)

    required: Set[str] = set(kinds["statements"]) | set(kinds["expressions"])
    unassigned = sorted(required - set(assigned))
    absent = {node for node in assigned if not hasattr(ast, node)}
    # An absent name is version drift if it is declared as such, and a typo
    # otherwise. Only the latter is a defect.
    unknown = sorted(absent - VERSION_DEPENDENT_NODES)
    duplicated = {
        node: owners for node, owners in sorted(assigned.items()) if len(owners) > 1
    }
    return {
        "required_kinds": len(required),
        "assigned_kinds": len(required) - len(unassigned),
        "complete": not unassigned and not unknown,
        "unassigned": unassigned,
        "unknown_node_names": unknown,
        "absent_in_this_interpreter": sorted(absent & VERSION_DEPENDENT_NODES),
        "shared_kinds": duplicated,
    }


def build() -> dict:
    kinds = python_node_kinds()
    frequency = recon_frequency()
    ts_kinds = ts_syntax_kinds()
    ts_names = set(ts_kinds.get("names", []))
    ceiling = liftability_ceiling()
    sole: Dict[str, object] = ceiling.get("by_recon_class", {}) or {}

    rows = []
    for construct in CONSTRUCTS:
        independent = sole.get(construct.recon_class or "")
        # The aggregate blocking table has no entry for a class the recon never
        # emitted, so refined classes take their frequency from the per-candidate
        # records instead. Without this the split would silently zero them out.
        measured = frequency.get(construct.recon_class or "")
        if measured is None and independent:
            measured = independent["blocks"]
        rows.append(
            {
                "id": construct.id,
                "summary": construct.summary,
                "admitted": construct.admitted,
                "decidability": construct.decidability,
                "decidability_note": DECIDABILITY[construct.decidability],
                "transfer": construct.transfer,
                "python_nodes": sorted(construct.python_nodes),
                "ts_kinds": sorted(construct.ts_kinds),
                "ts_kinds_unrecognised": sorted(
                    kind for kind in construct.ts_kinds if ts_names and kind not in ts_names
                ),
                "sql_surface": construct.sql_surface,
                "recon_class": construct.recon_class,
                "recon_frequency": measured,
                "recon_sole_blocker_for": (
                    independent["sole_blocker_for"] if independent else None
                ),
                "notes": construct.notes,
            }
        )

    admitted = [row for row in rows if row["admitted"]]
    candidates = [row for row in rows if not row["admitted"]]

    # Ordering candidates by decidability cost rather than by frequency is the
    # whole point of the envelope: the two orders disagree sharply.
    cost_order = list(DECIDABILITY)
    by_cost = sorted(
        candidates,
        key=lambda row: (
            cost_order.index(row["decidability"]),
            -(row["recon_frequency"] or 0),
        ),
    )
    by_frequency = sorted(
        (row for row in candidates if row["recon_frequency"]),
        key=lambda row: -row["recon_frequency"],
    )

    return {
        "schema": SCHEMA,
        "goal": (
            "enumerate the vocabulary envelope over three axes: decidability, "
            "proof transfer, and recon frequency"
        ),
        "sources": {
            "python": {
                "version": sys.version.split()[0],
                "statement_kinds": len(kinds["statements"]),
                "expression_kinds": len(kinds["expressions"]),
                "statements": kinds["statements"],
                "expressions": kinds["expressions"],
            },
            "typescript": {
                key: value for key, value in ts_kinds.items() if key != "names"
            },
            "recon": {
                "present": bool(frequency),
                "path": str(RECON_REPORT.relative_to(ROOT)),
            },
        },
        "legend": {
            "decidability": DECIDABILITY,
            "transfer": TRANSFER,
            "targets": list(TARGETS),
            "outside_model_class": sorted(OUTSIDE_MODEL_CLASS),
        },
        "coverage": check_coverage(kinds),
        "liftability_ceiling": ceiling,
        "counts": {
            "constructs": len(rows),
            "admitted": len(admitted),
            "candidates": len(candidates),
        },
        "constructs": rows,
        "candidate_order_by_decidability_cost": [
            {
                "id": row["id"],
                "decidability": row["decidability"],
                "recon_frequency": row["recon_frequency"],
            }
            for row in by_cost
        ],
        "candidate_order_by_recon_frequency": [
            {
                "id": row["id"],
                "recon_frequency": row["recon_frequency"],
                "decidability": row["decidability"],
            }
            for row in by_frequency
        ],
        "limits": [
            "Coverage is exhaustive over Python's ASDL only; TypeScript and SQL "
            "surfaces are mapped but not exhaustively enumerated.",
            "Node counts are specific to the interpreter that generated this "
            "report, since Python's ASDL grows between releases. Coverage is "
            "rechecked live on whichever interpreter runs the harness.",
            "Decidability classes are assigned by analysis, not measured by "
            "running the solver on each construct.",
            "Recon frequency carries all the sampling limits stated in "
            "docs/RECON_V0.1.md and is the weakest of the three axes.",
            "A construct marked admitted is admitted for the statement forms "
            "Language X has today, not for every use the target languages allow.",
            "No decidability class asserts that a construct has no logical "
            "model. Modelability is a property of a construct paired with a "
            "model class, so the expensive classes state which model would be "
            "needed, not that none exists.",
            "The liftability ceiling needs the recon candidate cache, which is "
            "not committed. Without it that section reports unavailable and the "
            "rest of the report is unaffected.",
        ],
    }


def main() -> int:
    report = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    coverage = report["coverage"]
    print(f"wrote {OUT.relative_to(ROOT)}")
    print(
        f"constructs: {report['counts']['constructs']} "
        f"({report['counts']['admitted']} admitted, "
        f"{report['counts']['candidates']} candidates)"
    )
    print(
        f"python ASDL coverage: {coverage['assigned_kinds']}/"
        f"{coverage['required_kinds']} complete={coverage['complete']}"
    )
    if coverage["unassigned"]:
        print("unassigned node kinds:", ", ".join(coverage["unassigned"]))
    if coverage["unknown_node_names"]:
        print("unknown node names:", ", ".join(coverage["unknown_node_names"]))
    return 0 if coverage["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
