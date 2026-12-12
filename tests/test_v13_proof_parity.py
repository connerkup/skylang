"""v1.3-4b proof-parity ratchet: Python E3 kernel (`--no-z3`) vs native `skylang-native check`.

Hard invariants (never relax):
1. Native never proves an obligation the Python E3 kernel does not prove (`rust_only_proved`).
2. Native never passes a file the Python compiler halts on before verification.

The EXPECTED table is a ratchet: shrink differences as slices land, update it in the same PR.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, example_files  # noqa: E402
from proof_parity import compare_file  # noqa: E402

pytestmark = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")

_AGREE = {"status": "agree"}
# Python halts in resolution/lowering when these are compiled alone: project sub-modules
# missing declarations from sibling modules when checked outside their entry `main.lx`,
# and examples that only compile through the .ly projection path. Native resolution checks
# (LXR001/LXR002/LXS001) are not ported yet.
_PY_HALTS = {"status": "incomparable"}

EXPECTED = {
    "examples/ecommerce/ECommerceStore.lx": _AGREE,
    "examples/golden_medusa/golden.lx": _AGREE,
    "examples/golden_medusa/plane_a/reserve_hinge.lx": _PY_HALTS,
    "examples/grid_control_tower/catalog.lx": _PY_HALTS,
    "examples/grid_control_tower/credit_ledger.lx": _PY_HALTS,
    "examples/grid_control_tower/depot_qc.lx": _PY_HALTS,
    "examples/grid_control_tower/fulfillment.lx": _PY_HALTS,
    # v1.3-5: resolved multi-file project (98/98 modeled obligations agree); only
    # `e3.external_boundary` (forge joint) is Python-only, and native fails closed via LXE303.
    "examples/grid_control_tower/main.lx": {
        "status": "differ",
        "python_only_keys": ["HeliosGridControlTower/HeliosGridControlTower/e3.external_boundary"],
    },
    "examples/laser_forge/FulfillmentCore.lx": _AGREE,
    "examples/laser_forge/migration.lx": _AGREE,
    "examples/laser_forge/worlddiff/base.lx": _AGREE,
    "examples/laser_forge/worlddiff/ours.lx": _AGREE,
    "examples/laser_forge/worlddiff/theirs.lx": _AGREE,
    # Native does not model forge joints / workflows yet, so it lacks the
    # `e3.external_boundary` obligation (the file still fails natively via LXE303).
    "examples/multi_fabric_showcase/main.lx": {
        "status": "differ",
        "python_only_keys": ["MultiFabricShowcase/MultiFabricShowcase/e3.external_boundary"],
    },
    "examples/polyglot_control_plane/ledger.lx": _AGREE,
    # v1.3-5: resolved multi-file project (4/4 modeled obligations agree); only
    # `e3.external_boundary` (forge/fabric joint) is Python-only, and native fails closed via LXE303.
    "examples/polyglot_control_plane/main.lx": {
        "status": "differ",
        "python_only_keys": ["HeliosControlPlane/HeliosControlPlane/e3.external_boundary"],
    },
    "examples/proof_potent_v1/ProofPotentV1.lx": _AGREE,
    "examples/realworld_app/RealWorldApp.lx": _PY_HALTS,
    "examples/space_defender_game/SpaceDefender.lx": _PY_HALTS,
    "examples/web_surface_mvp/WebSurfaceMvp.lx": _AGREE,
}

_DIFF_KEYS = ("rust_only_proved", "python_only_proved", "other_status_diff", "python_only_keys", "rust_only_keys")


@pytest.fixture(scope="module")
def rows():
    return {p.relative_to(ROOT).as_posix(): compare_file(p) for p in example_files()}


def test_expected_covers_every_example(rows):
    assert sorted(rows) == sorted(EXPECTED)


def test_native_never_proves_what_python_does_not(rows):
    offenders = {f: r["rust_only_proved"] for f, r in rows.items() if r.get("rust_only_proved")}
    assert not offenders, f"native certified obligations the Python E3 kernel does not: {offenders}"


def test_native_never_passes_a_file_python_halts_on(rows):
    for rel, r in rows.items():
        if r["status"] != "incomparable" or not r["python_error"].startswith("halted"):
            continue
        out = subprocess.run([str(NATIVE_BIN), "check", str(ROOT / rel), "--json"], capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert json.loads(out.stdout)["passed"] is False, f"native passes {rel}, which Python rejects: {r['python_error']}"


@pytest.mark.parametrize("rel", sorted(EXPECTED))
def test_proof_parity_ratchet(rows, rel):
    r, want = rows[rel], EXPECTED[rel]
    assert r["status"] == want["status"], (rel, r)
    for k in _DIFF_KEYS:
        if k in r:
            assert r[k] == want.get(k, []), (rel, k, r[k])
