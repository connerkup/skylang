"""v1.3-1 frontend parity ratchet: Python Loom frontend vs zero-dep Rust `skylang-native`.

`EXPECTED` records, for every `examples/**/*.lx`, where the Rust frontend stands today.
The test requires an exact match, so:

- a regression (a file getting worse) fails the test, and
- an improvement also fails until `EXPECTED` is updated, which keeps this table the
  honest, reviewed record of parity. Entries may only move toward ("match", set()).

Run `python tooling/frontend_parity.py` for the full human-readable report.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Dict, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))

import frontend_parity as fp  # noqa: E402

RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"

MATCH, MISMATCH, RUST_ERR = fp.STATUS_MATCH, fp.STATUS_MISMATCH, fp.STATUS_RUST_PARSE_ERROR

_OK = (MATCH, set())

# v1.3-3: every example matches the Python frontend's declaration summary. Constructs
# whose proofs are Python-only still fail closed natively (LXE303); see
# test_native_check_never_passes_a_file_it_does_not_fully_model.
EXPECTED: Dict[str, Tuple[str, Set[str]]] = {
    "examples/ecommerce/ECommerceStore.lx": _OK,
    "examples/golden_medusa/golden.lx": _OK,
    "examples/golden_medusa/plane_a/reserve_hinge.lx": _OK,
    "examples/grid_control_tower/catalog.lx": _OK,
    "examples/grid_control_tower/credit_ledger.lx": _OK,
    "examples/grid_control_tower/depot_qc.lx": _OK,
    "examples/grid_control_tower/fulfillment.lx": _OK,
    "examples/grid_control_tower/main.lx": _OK,
    "examples/laser_forge/FulfillmentCore.lx": _OK,
    "examples/laser_forge/migration.lx": _OK,
    "examples/laser_forge/worlddiff/base.lx": _OK,
    "examples/laser_forge/worlddiff/ours.lx": _OK,
    "examples/laser_forge/worlddiff/theirs.lx": _OK,
    "examples/multi_fabric_showcase/main.lx": _OK,
    "examples/polyglot_control_plane/ledger.lx": _OK,
    "examples/polyglot_control_plane/main.lx": _OK,
    "examples/proof_potent_v1/ProofPotentV1.lx": _OK,
    "examples/realworld_app/RealWorldApp.lx": _OK,
    "examples/space_defender_game/SpaceDefender.lx": _OK,
    "examples/web_surface_mvp/WebSurfaceMvp.lx": _OK,
}


def _build_native() -> Path:
    # Always (incrementally) rebuild so a stale binary never masks a parser change.
    proc = subprocess.run(
        ["cargo", "build", "--release", "--manifest-path", str(RUST_MANIFEST), "--bin", "skylang-native"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert fp.NATIVE_BIN.is_file()
    return fp.NATIVE_BIN


def _actual(native_bin: Path) -> Dict[str, Tuple[str, Set[str]]]:
    out: Dict[str, Tuple[str, Set[str]]] = {}
    for path in fp.example_files():
        r = fp.compare_file(path, native_bin)
        paths = set(r["detail"].split(", ")) if r["status"] == MISMATCH else set()
        out[path.relative_to(ROOT).as_posix()] = (r["status"], paths)
    return out


def test_frontend_parity_ratchet():
    actual = _actual(_build_native())
    assert set(actual) == set(EXPECTED), "examples changed: update EXPECTED"
    changed = {k: (EXPECTED[k], actual[k]) for k in EXPECTED if EXPECTED[k] != actual[k]}
    assert not changed, "parity moved (expected -> actual); update EXPECTED if this is progress:\n" + "\n".join(
        f"  {k}: {e} -> {a}" for k, (e, a) in sorted(changed.items())
    )


def test_native_check_never_passes_a_file_it_does_not_fully_model():
    """v1.3-1b fail-closed invariant: a native pass implies structural parity with Python."""
    import json

    native_bin = _build_native()
    for path in fp.example_files():
        proc = subprocess.run(
            [str(native_bin), "check", str(path), "--json"],
            capture_output=True,
            text=True,
            timeout=fp.NATIVE_TIMEOUT_S,
        )
        if json.loads(proc.stdout).get("passed"):
            status = fp.compare_file(path, native_bin)["status"]
            assert status == MATCH, f"{path.name}: native check passed but parity is {status}"


def test_python_frontend_parses_every_example():
    for path in fp.example_files():
        fp.python_summary(path.read_text(encoding="utf-8"))


def test_summary_schema_keys_agree_on_a_matching_file():
    path = ROOT / "examples" / "polyglot_control_plane" / "ledger.lx"
    py = fp.python_summary(path.read_text(encoding="utf-8"))
    rs, err = fp.rust_summary(path, _build_native())
    assert rs is not None, err
    assert py == rs
    assert py["schema"] == fp.SCHEMA
