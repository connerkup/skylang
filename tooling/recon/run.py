#!/usr/bin/env python3
"""Driver: clone → detect → classify → report.

Never vendors third-party source into the language_x tree. Candidate records
are shape-only (no source text).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from classify import annotate, summarize
from clone import clone_repo, load_manifest
from detect_python import detect_repo as detect_python_repo
from paths import (
    CANDIDATES_PATH,
    CACHE_DIR,
    CLONES_DIR,
    GROUND_TRUTH_PATH,
    REPORT_PATH,
)


def detect_typescript_repo(root: Path, *, repo: str, framework: str, domain: str) -> dict:
    script = Path(__file__).resolve().parent / "detect_ts.mjs"
    proc = subprocess.run(
        ["node", str(script), str(root), repo, framework, domain],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {
            "repo": repo,
            "language": "typescript",
            "files_scanned": 0,
            "parse_failures": 1,
            "candidates": [],
            "error": proc.stderr.strip()[:500],
        }
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "repo": repo,
            "language": "typescript",
            "files_scanned": 0,
            "parse_failures": 1,
            "candidates": [],
            "error": "invalid json from detect_ts.mjs",
        }
    return {
        "repo": repo,
        "language": "typescript",
        "files_scanned": payload.get("files_scanned", 0),
        "parse_failures": payload.get("parse_failures", 0),
        "candidates": payload.get("candidates", []),
    }


def evaluate_ground_truth(annotated_by_id: dict) -> dict:
    if not GROUND_TRUTH_PATH.exists():
        return {"n": 0, "note": "ground_truth.jsonl not present"}
    labels = []
    for line in GROUND_TRUTH_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        labels.append(json.loads(line))
    # Each label: {candidate_id, is_txn_mutator: bool, notes?}
    # Also supports {repo, path, qualname, lineno, is_txn_mutator} for manual ids.
    tp = fp = tn = fn = 0
    matched = 0
    details = []
    detector_ids = set(annotated_by_id)
    for lab in labels:
        cid = lab.get("candidate_id")
        if not cid and {"repo", "path", "qualname", "lineno"} <= set(lab):
            # Recompute the same digest the detectors use.
            import hashlib

            raw = f"{lab['repo']}:{lab['path']}:{lab['qualname']}:{lab['lineno']}"
            cid = hashlib.sha1(raw.encode()).hexdigest()[:16]
        predicted = cid in detector_ids if cid else False
        actual = bool(lab["is_txn_mutator"])
        matched += 1
        if predicted and actual:
            tp += 1
        elif predicted and not actual:
            fp += 1
        elif not predicted and actual:
            fn += 1
        else:
            tn += 1
        details.append(
            {
                "candidate_id": cid,
                "predicted": predicted,
                "actual": actual,
                "notes": lab.get("notes", ""),
            }
        )
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    return {
        "n": matched,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": None if precision is None else round(precision, 4),
        "recall": None if recall is None else round(recall, 4),
        "details": details,
    }


def framework_domain_mix(entries: list, annotated: list) -> dict:
    repo_meta = {e["repo"]: e for e in entries}
    by_framework = Counter()
    by_domain = Counter()
    by_language = Counter()
    repos_with_hits = Counter()
    for a in annotated:
        by_framework[a["framework"]] += 1
        by_domain[a["domain"]] += 1
        by_language[a["language"]] += 1
        repos_with_hits[a["repo"]] += 1
    return {
        "repos": [
            {
                "repo": e["repo"],
                "sha": e["sha"],
                "license": e["license"],
                "language": e["language"],
                "framework": e["framework"],
                "domain": e["domain"],
                "candidates": repos_with_hits.get(e["repo"], 0),
            }
            for e in entries
        ],
        "by_framework": dict(by_framework),
        "by_domain": dict(by_domain),
        "by_language": dict(by_language),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run liftability recon")
    parser.add_argument("--skip-clone", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Limit repos processed")
    parser.add_argument("--repo", action="append", default=[], help="Only these repos")
    args = parser.parse_args(argv)

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    CLONES_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    entries = load_manifest()
    if args.repo:
        wanted = set(args.repo)
        entries = [e for e in entries if e["repo"] in wanted]
    if args.limit:
        entries = entries[: args.limit]

    all_candidates = []
    scan_stats = []
    for entry in entries:
        print(f"== {entry['repo']} @ {entry['sha'][:12]} ==", flush=True)
        if not args.skip_clone:
            try:
                root = clone_repo(entry)
            except Exception as exc:  # noqa: BLE001
                print(f"  clone failed: {exc}", file=sys.stderr)
                scan_stats.append(
                    {
                        "repo": entry["repo"],
                        "error": f"clone:{exc}",
                        "files_scanned": 0,
                        "parse_failures": 0,
                        "n_candidates": 0,
                    }
                )
                continue
        else:
            root = CLONES_DIR / entry["repo"].replace("/", "__")
            if not root.exists():
                print(f"  missing clone at {root}", file=sys.stderr)
                continue

        lang = entry["language"].lower()
        if lang == "python":
            result = detect_python_repo(
                root,
                repo=entry["repo"],
                framework=entry["framework"],
                domain=entry["domain"],
            )
        else:
            result = detect_typescript_repo(
                root,
                repo=entry["repo"],
                framework=entry["framework"],
                domain=entry["domain"],
            )
        n = len(result["candidates"])
        print(
            f"  files={result['files_scanned']} fails={result['parse_failures']} "
            f"candidates={n}"
        )
        scan_stats.append(
            {
                "repo": entry["repo"],
                "language": result.get("language"),
                "files_scanned": result["files_scanned"],
                "parse_failures": result["parse_failures"],
                "n_candidates": n,
                "error": result.get("error"),
            }
        )
        all_candidates.extend(result["candidates"])

    annotated = [annotate(c) for c in all_candidates]
    # Drop bulky nested shape from persisted candidates; keep shape_summary.
    CANDIDATES_PATH.write_text(
        "\n".join(json.dumps(a) for a in annotated) + ("\n" if annotated else ""),
        encoding="utf-8",
    )

    metrics = summarize(annotated)
    by_id = {a["candidate_id"]: a for a in annotated}
    ground = evaluate_ground_truth(by_id)
    mix = framework_domain_mix(entries, annotated)

    report = {
        "schema": "language_x.recon.v0.1",
        "goal": "measurement-only liftability recon; no lifting, no WorldDiff, no grammar changes",
        "unit": "transaction-scoped mutator",
        "n_repos": len(entries),
        "scan": {
            "files_scanned": sum(s["files_scanned"] for s in scan_stats),
            "parse_failures": sum(s["parse_failures"] for s in scan_stats),
            "parse_failure_rate": round(
                sum(s["parse_failures"] for s in scan_stats)
                / max(1, sum(s["files_scanned"] for s in scan_stats)),
                4,
            ),
            "repos": scan_stats,
        },
        "mix": mix,
        "metrics": metrics,
        "ground_truth": {
            k: ground[k]
            for k in ("n", "tp", "fp", "tn", "fn", "precision", "recall")
            if k in ground
        },
        "ground_truth_details": ground.get("details", []),
        "limits": [
            "Detectors are heuristic AST/shape matchers, not semantic analyzers.",
            "Branching is conservatively classified as mid_body_branch; some are pure preconditions.",
            "Framework coverage is stratified but not a random sample of GitHub.",
            "ORM write-method names are allowlisted; unusual APIs are under-counted.",
            "No .lx is generated; shape_compatible ≠ proven liftable.",
        ],
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"\nreport → {REPORT_PATH}\n"
        f"candidates={metrics['n_candidates']} "
        f"compatible={metrics['shape_compatible']} "
        f"top5={metrics['top5_singles']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
