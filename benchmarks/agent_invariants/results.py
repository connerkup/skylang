"""Trial artifacts, escape-rate reports and invalidation."""

from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .workspace import outside_repo

ESCAPE_CLASSES = ("infra_runtime", "domain_invariant")


def write_text(path: Path, content: str) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        out.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path: Path, value: dict) -> None:
    write_text(path, json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def aggregate(trials: list[dict]) -> dict:
    groups = defaultdict(lambda: {"trials": 0, "eligible_trials": 0, "escaped_trials": 0})
    invalid_by_tier = defaultdict(int)
    for trial in trials:
        # Older sealed artifacts recorded the image but had no explicit tier.
        tier = trial.get("isolation_tier", "docker_sealed" if trial.get("agent_image") else "scripted")
        if trial["status"] == "invalid":
            invalid_by_tier[tier] += 1
        if trial["status"] != "completed":
            continue
        model = trial["model"]
        for escape_class in ESCAPE_CLASSES:
            dimensions = (tier, model["provider"], model["name"], model.get("version") or "", trial["arm"],
                          trial["mode"], escape_class)
            counts = groups[dimensions]
            counts["trials"] += 1
            eligible = [phase["by_escape_class"][escape_class] for phase in trial["phases"]
                        if phase["agent"]["tests_passed"] is True]
            if any(stats["passed"] or stats["failed"] for stats in eligible):
                counts["eligible_trials"] += 1
                counts["escaped_trials"] += int(any(stats["failed"] for stats in eligible))

    rows = []
    for (tier, provider, model, version, arm, mode, escape_class), counts in sorted(groups.items()):
        denominator = counts["eligible_trials"]
        rows.append({
            "model": {"provider": provider, "name": model, "version": version or None},
            "isolation_tier": tier, "arm": arm, "mode": mode, "escape_class": escape_class, **counts,
            "escape_rate": counts["escaped_trials"] / denominator if denominator else None,
        })
    return {"rows": rows, "invalid_trials": sum(invalid_by_tier.values()),
            "invalid_by_isolation_tier": dict(sorted(invalid_by_tier.items()))}


def _cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def write_summary(output_root: Path) -> dict:
    root = outside_repo(output_root)
    root.mkdir(parents=True, exist_ok=True)
    trials = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((root / "trials").glob("*/trial.json"))]
    summary = aggregate(trials)
    rows = [
        "# Stage 1 invariant escape rates", "",
        "A trial is eligible for an escape class when the agent reports passing tests in a phase with a "
        "result in that class. A trial escapes if any eligible phase fails a hidden check in that class.", "",
        "The host_cli pilot tier uses CLI-level sandboxing and permission flags. The docker_sealed "
        "tier uses containers with --network=none. The scripted tier uses deterministic fixtures.", "",
        f"Invalid trials awaiting quarantine: {summary['invalid_trials']}", "",
    ]
    by_tier = defaultdict(list)
    for row in summary["rows"]:
        by_tier[row["isolation_tier"]].append(row)
    invalid = summary["invalid_by_isolation_tier"]
    for tier in sorted(by_tier.keys() | invalid.keys()):
        rows.extend([
            f"## {tier}", "",
            f"Invalid trials awaiting quarantine: {invalid.get(tier, 0)}", "",
            "| Model | Language | Mode | Escape class | Trials | Eligible | Escaped | Rate |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
        ])
        for row in by_tier[tier]:
            model = row["model"]
            label = "/".join(value for value in (model["provider"], model["name"], model["version"]) if value)
            rate = row["escape_rate"]
            percent = f"{rate:.1%}" if rate is not None else "—"
            cells = (_cell(label), row["arm"], row["mode"], row["escape_class"], str(row["trials"]),
                     str(row["eligible_trials"]), str(row["escaped_trials"]), percent)
            rows.append("| " + " | ".join(cells) + " |")
        rows.append("")
    write_json(root / "summary.json", summary)
    write_text(root / "summary.md", "\n".join(rows) + "\n")
    return summary


def quarantine(output_root: Path, trial_id: str, reason: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", trial_id):
        raise ValueError("Expected a Stage 1 trial ID")
    slug = re.sub(r"[^a-z0-9]+", "-", reason.lower()).strip("-")[:64].rstrip("-")
    if not slug:
        raise ValueError("A quarantine reason is required")
    root = outside_repo(output_root)
    source = root / "trials" / trial_id
    result = json.loads((source / "trial.json").read_text(encoding="utf-8"))
    commit = result["git_commit"]
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("Invalid trial commit")
    date = datetime.now(timezone.utc).date().isoformat()
    destination = root / "quarantine" / f"{date}-{commit[:12]}-{slug}" / trial_id
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)
    with (root / "QUARANTINE.md").open("a", encoding="utf-8") as log:
        if log.tell() == 0:
            log.write("# Invalidated Stage 1 trials\n\n")
        log.write(f"- {date} `{trial_id}` at `{commit}` — {' '.join(reason.split())}\n")
    write_summary(root)
    return destination
