"""P2b+: host-peel attach API for frozen module closed-loop driver."""

from __future__ import annotations

import platform
import sys
from unittest.mock import patch

import pytest

from skylang.clay.bootstrap.ir_builder import (
    Y0_PARSE_ENTRY_OFF,
    Y0_PARSE_PACK_OFF,
    Y0_PARSE_SCRATCH,
    Y0_PARSE_SRC_BASE,
    _N1D_WEDGE_PATH,
    build_n2c_frozen_driver_lxb,
    load_frozen_driver_subject_native_words,
    module_subject_static_data,
    n3d_closed_loop_wedge_text,
    parse_module_subject_static_data,
    run_lxb_for_result,
    run_y0_self_host_module_pipeline_words,
    words_to_lxb,
)
from skylang.clay.vm.aot_compiler import sealed_stdout_fingerprint
from skylang.clay.vm.interpreter import VirtualMachine


def _residual_plant_guard(*_args, **_kwargs):
    raise AssertionError("residual host plant called on frozen-driver attach path")


def test_p2b_load_driver_subject_native_words():
    """P2b: public attach entry — frozen driver + tiny subject → native print-words.

    Exercises ``load_frozen_driver_subject_native_words`` (not the lower-level
    build/run pair directly). Tiny ``native_wedge_n1d.ly`` subject; native stdout
    matches Python ``VirtualMachine``. Still host-staged AOT — not zero-Python.
    """
    wedge = _N1D_WEDGE_PATH.read_text(encoding="utf-8")
    entry_fid = 0

    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, entry_fid)
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42

    vm = VirtualMachine()
    vm.load_program(build_n2c_frozen_driver_lxb(wedge, entry_fid))
    vm.run(max_steps=50_000_000)
    expected = [int(x) for x in vm.stdout]
    assert len(expected) == len(pipeline_words)

    if sys.platform != "linux" or platform.machine().lower() not in {"aarch64", "arm64"}:
        pytest.skip("native frozen-driver ELF execution targets Linux aarch64")
    native = load_frozen_driver_subject_native_words(wedge, entry_fid, timeout=120.0)
    assert native == expected
    assert native[:3] == expected[:3]
    assert sealed_stdout_fingerprint(native) == sealed_stdout_fingerprint(expected)


def test_p2c_subject_encoding_no_residual_scratch_plants():
    """P2c: C1x subject static_data encoding; no host scratch plants on attach path.

    Uses ``closed_loop_wedge_c1x.ly`` peel fixture. Host attaches
    ``entry_fid || char-words || NUL`` only — not ``plant_ascii_char_words`` or
    pre-run ``plant_parse_pack_base`` / ``plant_parse_entry_fid``. Public attach
    API still matches Python VM and native. Still host-staged — not zero-Python.
    """
    wedge = n3d_closed_loop_wedge_text("closed_loop_wedge_c1x.ly")
    entry_fid = 1

    blob = module_subject_static_data(wedge, entry_fid)
    decoded_fid, decoded_text = parse_module_subject_static_data(blob)
    assert decoded_fid == entry_fid
    assert decoded_text == wedge

    lxb = build_n2c_frozen_driver_lxb(wedge, entry_fid)
    vm = VirtualMachine()
    vm.load_program(lxb)
    assert vm.read_i64(Y0_PARSE_SCRATCH + Y0_PARSE_PACK_OFF) == 0
    assert vm.read_i64(Y0_PARSE_SCRATCH + Y0_PARSE_ENTRY_OFF) == 0
    assert vm.read_i64(Y0_PARSE_SRC_BASE) == 0

    with patch(
        "skylang.clay.bootstrap.ir_builder.plant_ascii_char_words",
        side_effect=_residual_plant_guard,
    ), patch(
        "skylang.clay.bootstrap.ir_builder.plant_parse_pack_base",
        side_effect=_residual_plant_guard,
    ), patch(
        "skylang.clay.bootstrap.ir_builder.plant_parse_entry_fid",
        side_effect=_residual_plant_guard,
    ):
        pipeline_words = run_y0_self_host_module_pipeline_words(wedge, entry_fid)
        vm.run(max_steps=50_000_000)
        expected = [int(x) for x in vm.stdout]
        assert len(pipeline_words) == 82
        if sys.platform != "linux" or platform.machine().lower() not in {"aarch64", "arm64"}:
            pytest.skip("native frozen-driver ELF execution targets Linux aarch64")
        native = load_frozen_driver_subject_native_words(wedge, entry_fid, timeout=120.0)

    assert native == expected
    assert sealed_stdout_fingerprint(native) == sealed_stdout_fingerprint(expected)
