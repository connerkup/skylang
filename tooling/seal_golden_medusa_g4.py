#!/usr/bin/env python3
"""Seal Medusa G4 Plane A — available Call2 words + named compile seed (oracle once).

  PYTHONPATH=src python tooling/seal_golden_medusa_g4.py

Honesty: host module pipeline + parse_clay + aot_compiler build artifacts once.
Witness paths only OS-exec ``g4_available_compile_seed.elf``.
Not Floor 11 densify / not golden.lx on machine path / not Medusa parity.
"""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from golden_medusa_g4 import (  # noqa: E402
    CLAY_PATH,
    G4_ENTRY_FID,
    G4_EVAL,
    PLANE_A,
    SEED_ELF,
    SEED_META,
    WORDS_PATH,
    sealed_g4_words_sha256,
)


CLAY = """fn available(a0, a1) {
return (a0 - a1)
}
fn main() {
return available(50, 8)
}
"""


def main() -> None:
    from skylang.clay.bootstrap.ir_builder import (
        ELF_GEN_SUBJECT_SLOT,
        build_h1_elf_gen_native_seed,
        run_lxb_for_result,
        run_y0_self_host_module_pipeline_words,
        words_to_lxb,
    )

    PLANE_A.mkdir(parents=True, exist_ok=True)
    CLAY_PATH.write_text(CLAY, encoding="utf-8")

    words = run_y0_self_host_module_pipeline_words(CLAY, G4_ENTRY_FID)
    assert run_lxb_for_result(words_to_lxb(words)) == G4_EVAL

    sha = sealed_g4_words_sha256(words)
    WORDS_PATH.write_text(
        json.dumps(
            {
                "kind": "golden-medusa-g4-available-call2-insn-words",
                "entry_fid": G4_ENTRY_FID,
                "eval": G4_EVAL,
                "semantics": "available = stockedQuantity - reservedQuantity",
                "fixture_args": {"stockedQuantity": 50, "reservedQuantity": 8},
                "words_sha256": sha,
                "words": words,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    seed = build_h1_elf_gen_native_seed(words)
    SEED_ELF.write_bytes(seed)
    SEED_ELF.chmod(0o755)
    SEED_META.write_text(
        json.dumps(
            {
                "kind": "golden-medusa-g4-available-compile-seed",
                "source": (
                    "bootstrap/y0/y0_elf_gen.ly + "
                    "examples/golden_medusa/plane_a/available_call2_insn_words.json"
                ),
                "host_arch": platform.machine(),
                "bytes": len(seed),
                "subject_slot": ELF_GEN_SUBJECT_SLOT,
                "word_count": len(words),
                "words_sha256": sha,
                "entry_fid": G4_ENTRY_FID,
                "eval": G4_EVAL,
                "honesty": (
                    "Host module pipeline + parse_clay + aot_compiler built this "
                    "ELF once. Native main compiles sealed available Call2 words "
                    "to an eval-42 product ELF on stdout. Not Floor 11 densify / "
                    "not golden.lx on machine path / not Medusa parity."
                ),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        f"wrote {CLAY_PATH.relative_to(ROOT)}, "
        f"{WORDS_PATH.relative_to(ROOT)}, "
        f"{SEED_ELF.relative_to(ROOT)} ({len(seed)} bytes) "
        f"sha256={sha[:12]}…"
    )


if __name__ == "__main__":
    main()
