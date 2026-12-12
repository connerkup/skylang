"""Tests for the 5-act Laser Forge flagship showcase."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SHOWCASE = ROOT / "examples" / "laser_forge" / "run_showcase.py"


def test_laser_forge_showcase_runs_all_five_acts():
    proc = subprocess.run(
        [sys.executable, str(SHOWCASE)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    for act in (
        "## Act 1:",
        "## Act 2:",
        "## Act 3:",
        "## Act 4:",
        "## Act 5:",
        "WorldDiff 3-way merge verdict: exclusive",
        "all 5 acts passed",
    ):
        assert act in out, f"missing {act!r} in:\n{out}"
