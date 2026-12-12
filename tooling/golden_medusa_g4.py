"""Medusa G4 Plane A — loaders for sealed available Call2 slice.

W-class witness: OS-exec named ``g4_available_compile_seed.elf`` only.
Host AOT builds the seed once via ``seal_golden_medusa_g4.py``.
Does not densify Floor 11 / mvp_compile_seed / golden.lx.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
PLANE_A = ROOT / "examples" / "golden_medusa" / "plane_a"
CLAY_PATH = PLANE_A / "available_call2.ly"
WORDS_PATH = PLANE_A / "available_call2_insn_words.json"
SEED_ELF = PLANE_A / "g4_available_compile_seed.elf"
SEED_META = PLANE_A / "g4_available_compile_seed_meta.json"
HINGE_PATH = PLANE_A / "reserve_hinge.lx"
SEAL_PATH = PLANE_A / "g4_seal.json"
GOLDEN_LX = ROOT / "examples" / "golden_medusa" / "golden.lx"

# available sorts before main → entry fid 1 (unlike g2 f1+main → 2)
G4_ENTRY_FID = 1
G4_EVAL = 42


def load_g4_sealed_clay() -> str:
    return CLAY_PATH.read_text(encoding="utf-8")


def load_g4_sealed_insn_words() -> list[int]:
    data = json.loads(WORDS_PATH.read_text(encoding="utf-8"))
    assert int(data["eval"]) == G4_EVAL
    assert int(data["entry_fid"]) == G4_ENTRY_FID
    return [int(w) for w in data["words"]]


def sealed_g4_words_sha256(words: Sequence[int] | None = None) -> str:
    if words is None:
        words = load_g4_sealed_insn_words()
    payload = ",".join(str(int(w)) for w in words).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def load_g4_compile_seed_bytes() -> bytes:
    """W-class: named seed; fail-closed on sealed-words drift."""
    assert SEED_ELF.is_file(), (
        f"G4: missing {SEED_ELF.relative_to(ROOT)} "
        "(build once via tooling/seal_golden_medusa_g4.py)"
    )
    assert SEED_META.is_file(), f"G4: missing {SEED_META.relative_to(ROOT)}"
    meta = json.loads(SEED_META.read_text(encoding="utf-8"))
    words = load_g4_sealed_insn_words()
    expect = sealed_g4_words_sha256(words)
    assert meta.get("words_sha256") == expect, (
        "G4: compile seed drifted from available_call2_insn_words.json "
        f"(meta={meta.get('words_sha256')!r} sealed={expect!r})"
    )
    assert int(meta["word_count"]) == len(words)
    assert int(meta["entry_fid"]) == G4_ENTRY_FID
    assert int(meta["eval"]) == G4_EVAL
    elf = SEED_ELF.read_bytes()
    assert elf[:4] == b"\x7fELF"
    return elf


def run_g4_to_elf_via_native_seed() -> bytes:
    """G4 W-class: named seed OS-exec → product ELF (no fresh AOT / no LXBVM)."""
    from skylang.clay.vm.aot_compiler import exec_elf_bytes

    _ = load_g4_sealed_clay()
    _ = load_g4_sealed_insn_words()
    seed = load_g4_compile_seed_bytes()
    result = exec_elf_bytes(seed, timeout=120.0)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    elf = result.stdout
    assert len(elf) > 120 and elf[:4] == b"\x7fELF"
    return bytes(elf)
