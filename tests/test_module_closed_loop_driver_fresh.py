"""P2a: fail-closed freshness gate for frozen module closed-loop driver."""

from __future__ import annotations

from skylang.clay.bootstrap.ir_builder import module_closed_loop_driver_freshness_mismatches

_REBUILD = "python tooling/build_module_closed_loop_driver.py"


def test_p2a_frozen_driver_source_hashes_match_meta():
    """Live bootstrap .ly sources and frozen LXB must match sealed meta.

    Gate is fail-closed: pytest does not rebuild the driver. After drift,
    run ``tooling/build_module_closed_loop_driver.py`` (or flex equivalent).
    """
    mismatches = module_closed_loop_driver_freshness_mismatches()
    assert not mismatches, (
        f"frozen module driver stale — rebuild: {_REBUILD}\n" + "\n".join(mismatches)
    )
