#!/usr/bin/env python3
"""B3-lite — named native seed for sealed G2 Call2 → MVP compile (host AOT once).

  python tooling/build_mvp_compile_seed.py

Honesty: host ``parse_clay`` + ``aot_compiler`` still *build* this seed.
Witness paths only OS-exec ``mvp_compile_seed.elf`` (no fresh AOT).
Not S1==S0 / not full B3 / not Lark retirement.
"""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ART = ROOT / "bootstrap" / "y0" / "artifacts"
SEED_ELF = ART / "mvp_compile_seed.elf"
SEED_META = ART / "mvp_compile_seed_meta.json"


def main() -> None:
    from skylang.clay.bootstrap.ir_builder import (
        ELF_GEN_SUBJECT_SLOT,
        G2_MODULE_ENTRY_FID,
        build_h1_elf_gen_native_seed,
        load_h2_sealed_g2_insn_words,
        sealed_g2_words_sha256,
    )

    words = load_h2_sealed_g2_insn_words()
    elf = build_h1_elf_gen_native_seed(words)
    ART.mkdir(parents=True, exist_ok=True)
    SEED_ELF.write_bytes(elf)
    SEED_ELF.chmod(0o755)
    meta = {
        "kind": "b3-lite-mvp-compile-seed",
        "source": "bootstrap/y0/y0_elf_gen.ly + sealed g2_call2_insn_words.json",
        "host_arch": platform.machine(),
        "bytes": len(elf),
        "subject_slot": ELF_GEN_SUBJECT_SLOT,
        "word_count": len(words),
        "words_sha256": sealed_g2_words_sha256(words),
        "entry_fid": G2_MODULE_ENTRY_FID,
        "eval": 42,
        "s1_eq_s0": False,
        "honesty": (
            "Host parse_clay + aot_compiler built this ELF once. Native main "
            "runs compile_bytecode_to_elf on sealed G2 Call2 words and streams "
            "the eval-42 product ELF to stdout. Not S1==S0 / not full B3 / "
            "not Lark retirement."
        ),
    }
    SEED_META.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {SEED_ELF} ({len(elf)} bytes) sha256={meta['words_sha256'][:12]}…")


if __name__ == "__main__":
    main()
