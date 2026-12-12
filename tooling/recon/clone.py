#!/usr/bin/env python3
"""Scratch-clone driver for the liftability recon.

Clones pinned SHAs into ~/.cache/lx-recon/clones/. Never writes third-party
source into the language_x repository.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from paths import CACHE_DIR, CLONES_DIR, MANIFEST_PATH


def load_manifest(path: Path = MANIFEST_PATH) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        rows.append(json.loads(line))
    return rows


def clone_repo(entry: dict, *, force: bool = False) -> Path:
    owner_repo = entry["repo"]
    sha = entry["sha"]
    dest = CLONES_DIR / owner_repo.replace("/", "__")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not force:
        # Ensure we are on the pinned commit.
        head = subprocess.check_output(
            ["git", "-C", str(dest), "rev-parse", "HEAD"], text=True
        ).strip()
        if head.startswith(sha) or sha.startswith(head):
            return dest
        subprocess.check_call(["git", "-C", str(dest), "fetch", "--depth", "1", "origin", sha])
        subprocess.check_call(["git", "-C", str(dest), "checkout", "--detach", sha])
        return dest

    if dest.exists() and force:
        subprocess.check_call(["rm", "-rf", str(dest)])

    url = f"https://github.com/{owner_repo}.git"
    # Shallow clone of the pinned SHA via fetch after init — works even when
    # the SHA is not a branch tip.
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(["git", "init", "-q", str(dest)])
    subprocess.check_call(
        ["git", "-C", str(dest), "remote", "add", "origin", url]
    )
    subprocess.check_call(
        ["git", "-C", str(dest), "fetch", "--depth", "1", "origin", sha],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.check_call(
        ["git", "-C", str(dest), "checkout", "--detach", "FETCH_HEAD"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clone recon manifest repos")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    CLONES_DIR.mkdir(parents=True, exist_ok=True)
    entries = load_manifest()
    if args.limit:
        entries = entries[: args.limit]
    ok = 0
    for entry in entries:
        print(f"cloning {entry['repo']}@{entry['sha'][:12]} …", flush=True)
        try:
            path = clone_repo(entry, force=args.force)
            print(f"  → {path}")
            ok += 1
        except subprocess.CalledProcessError as exc:
            print(f"  FAILED: {exc}", file=sys.stderr)
    print(f"cloned {ok}/{len(entries)}")
    return 0 if ok == len(entries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
