#!/usr/bin/env python3
"""Verify release version consistency across Python, Rust, VS Code, Academy, and Studio manifests."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]


def _extract_toml_version(text: str, section: str) -> str:
    m = re.search(rf"(?ms)^\[{re.escape(section)}\]\s*.*?\bversion\s*=\s*\"([^\"]+)\"", text)
    if not m:
        raise ValueError(f"missing version in [{section}]")
    return m.group(1)


def collect_versions(root: Path = ROOT) -> dict[str, str]:
    py_toml = (root / "pyproject.toml").read_text(encoding="utf-8")
    py_init = (root / "src" / "skylang" / "__init__.py").read_text(encoding="utf-8")
    rs_toml = (root / "rust" / "Cargo.toml").read_text(encoding="utf-8")
    rs_core = (root / "rust" / "crates" / "skylang-core" / "Cargo.toml").read_text(encoding="utf-8")
    rs_wasm = (root / "rust" / "crates" / "skylang-wasm" / "Cargo.toml").read_text(encoding="utf-8")

    init_m = re.search(r'^__version__\s*=\s*"([^"]+)"', py_init, re.M)
    if not init_m:
        raise ValueError("missing __version__ in src/skylang/__init__.py")
    core_dep_m = re.search(r'^skylang-e3\s*=\s*\{[^}]*\bversion\s*=\s*"([^"]+)"', rs_core, re.M)
    wasm_e3_m = re.search(r'^skylang-e3\s*=\s*\{[^}]*\bversion\s*=\s*"([^"]+)"', rs_wasm, re.M)
    wasm_core_m = re.search(r'^skylang-core\s*=\s*\{[^}]*\bversion\s*=\s*"([^"]+)"', rs_wasm, re.M)

    versions = {
        "pyproject.toml": _extract_toml_version(py_toml, "project"),
        "src/skylang/__init__.py": init_m.group(1),
        "rust/Cargo.toml": _extract_toml_version(rs_toml, "workspace.package"),
        "rust/crates/skylang-core/Cargo.toml(skylang-e3)": core_dep_m.group(1) if core_dep_m else "<missing>",
        "rust/crates/skylang-wasm/Cargo.toml(skylang-e3)": wasm_e3_m.group(1) if wasm_e3_m else "<missing>",
        "rust/crates/skylang-wasm/Cargo.toml(skylang-core)": wasm_core_m.group(1) if wasm_core_m else "<missing>",
    }
    for rel in (
        "editors/vscode/package.json",
        "academy/package.json",
        "studio/package.json",
        "packaging/npx/package.json",
    ):
        versions[rel] = str(json.loads((root / rel).read_text(encoding="utf-8")).get("version", ""))
    brew_text = (root / "packaging" / "homebrew" / "skylang.rb").read_text(encoding="utf-8")
    brew_m = re.search(r'^\s*version\s+"([^"]+)"', brew_text, re.M)
    versions["packaging/homebrew/skylang.rb"] = brew_m.group(1) if brew_m else "<missing>"
    return versions


def check_versions(tag: str | None = None, root: Path = ROOT) -> dict[str, str]:
    versions = collect_versions(root)
    distinct = set(versions.values())
    if len(distinct) != 1 or "<missing>" in distinct or "" in distinct:
        raise ValueError(f"version mismatch across release manifests: {versions}")
    ver = next(iter(distinct))
    if tag is not None:
        expected = tag.removeprefix("v")
        if ver != expected:
            raise ValueError(f"release tag {tag!r} does not match manifest version {ver!r}")
    return versions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check SkyLang release manifest version parity.")
    parser.add_argument("--tag", default=None, help="Optional git tag (e.g. v1.3.0) to compare against manifests")
    args = parser.parse_args(argv)
    try:
        versions = check_versions(tag=args.tag)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    ver = next(iter(versions.values()))
    print(f"ok: {len(versions)} manifests aligned at {ver}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
