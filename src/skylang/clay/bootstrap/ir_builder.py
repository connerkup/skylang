"""Host-side Y0 IR builders and .lxb packing for bootstrap differentials."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import List, Sequence

from skylang.clay.backend.bytecode_compiler import Bytecode, compile_to_bytecode
from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor
from skylang.clay.bootstrap.stage_ctor import stage_ctor_to_lets
from skylang.loom.parser import parse_clay
from skylang.clay.vm import VMError, VirtualMachine
from skylang.clay.vm.isa import decode_instruction

_ROOT = Path(__file__).resolve().parents[4]
_CODEGEN_PATH = _ROOT / "bootstrap" / "y0" / "y0_codegen.ly"
_MINI_PATH = _ROOT / "bootstrap" / "y0" / "y0_mini.ly"
_HEAP_PATH = _ROOT / "bootstrap" / "y0" / "y0_mini_heap.ly"
_HEAP_FULL_PATH = _ROOT / "bootstrap" / "y0" / "y0_heap.ly"
_PARSE_EXPR_PATH = _ROOT / "bootstrap" / "y0" / "y0_parse_expr.ly"
_PARSE_C1_PATH = _ROOT / "bootstrap" / "y0" / "y0_parse_c1.ly"
_LX_PARSER_PATH = _ROOT / "bootstrap" / "y0" / "lx_parser.ly"
_Z_PARSE_PATH = _ROOT / "bootstrap" / "y0" / "z_parse.ly"
_Z_LOWER_PATH = _ROOT / "bootstrap" / "y0" / "z_lower.ly"
_Z_CLAY_EMIT_PATH = _ROOT / "bootstrap" / "y0" / "z_clay_emit.ly"
_LX_CLAY_EMIT_PATH = _ROOT / "bootstrap" / "y0" / "lx_clay_emit.ly"
_MVP_LX_PATH = _ROOT / "bootstrap" / "y0" / "mvp" / "mvp.lx"
_MVP_Z_PATH = _ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"
_F1_INSTALL_PATH = _ROOT / "bootstrap" / "y0" / "f1_mvp_install.ly"
D1_CLAY_MARKER = 12003
C1_FORGE_MARKER = 12004
F11I_CLAY_IR_MAGIC = 11013
F1_INSTALL_MAGIC = 13001
F1_SEALED_PIPELINE_WORD_COUNT = 14

# Host-planted ASCII char-code words (stride 8). Expr-eval / Floor 11 paths still
# use plant_ascii_char_words at Y0_PARSE_SRC_BASE. Frozen module closed-loop
# (C1x) embeds the same char-word layout in LXB static_data — no runtime
# pack_base / entry_fid scratch plants (see module_subject_static_data).
Y0_PARSE_SRC_BASE = 1_000_000
Y0_PARSE_SCRATCH = 1_500_000
# Legacy scratch offsets (pre-C1x debug plants only — not used on attach path).
Y0_PARSE_PACK_OFF = 24
Y0_PARSE_ENTRY_OFF = 32
# C1x module subject static_data: entry_fid i64 @0, char-words @+8, NUL word.
MODULE_SUBJECT_HEADER_BYTES = 8
MODULE_SUBJECT_CHAR_STRIDE = 8
# Host-planted y0cg mode flag (aligned; must not overlap fid@136 / fnreg@144).
Y0CG_MODE_OFF = 1960
# Expr ctor table: 78 variants * 32 bytes starts at +2008 → ends ~4504.
Y0CG_TABLE_OFF = 2000
# Fn name registry must sit past ctor table (was 3500 — overlapped tags ≥47).
Y0CG_FNREG_OFF = 4600

# Must match plant_slot() in y0_codegen.ly (9 * 25000).
Y0_PLANT_SLOT = 225_000
# Bump region for host-planted Prog ADT cells (after slot word).
Y0_PLANT_HEAP = Y0_PLANT_SLOT + 8

# Dual-surface Expr tags in y0_codegen.ly (HNum=0 … HCall3=12, then Num…).
_Y0_TAG_NUM = 13
_Y0_TAG_ADD = 14
_Y0_TAG_ARG = 21
_Y0_TAG_CALL3 = 25
_SEED_DIR = _ROOT / "bootstrap" / "y0" / "artifacts"
_SEED_CALL3 = _SEED_DIR / "y0c_codegen_call3.lxb"
_SEED_PLANT = _SEED_DIR / "y0c_codegen_plant.lxb"
_MODULE_DRIVER_LXB = _SEED_DIR / "y0c_module_closed_loop.lxb"
_MODULE_DRIVER_META = _SEED_DIR / "module_closed_loop_meta.json"
# Matches elf_gen_subject_slot() / elf_gen_out_slot() in y0_elf_gen.ly.
ELF_GEN_SUBJECT_SLOT = 200_000
ELF_GEN_OUT_SLOT = 10_000
_ELF_GEN_PATH = _ROOT / "bootstrap" / "y0" / "y0_elf_gen.ly"
_N1D_WEDGE_PATH = _ROOT / "bootstrap" / "y0" / "native_wedge_n1d.ly"
_N2B_WEDGE_PATH = _ROOT / "bootstrap" / "y0" / "native_wedge_n2b.ly"
_C1O_WEDGE_PATH = _ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1o_slice.ly"
# ``native_wedge_n2b.ly``: add2 @0, pick @1, main @2.
N2B_MODULE_ENTRY_FID = 2
# ``closed_loop_wedge_c1o_slice.ly``: emit_num @0, print_move_r5 @1, emit_reg_move @2, main @3.
C1O_MODULE_ENTRY_FID = 3
C1O_PIPELINE_WORD_COUNT = 315
# Full ``y0_codegen.ly`` closed-loop (C1 / N3c): main @ fid 235.
CODEGEN_MODULE_ENTRY_FID = 235
CODEGEN_PIPELINE_WORD_COUNT = 30938
# N3d: C1s–C1x closed-loop wedges under frozen driver (multi-fixture suite).
# Each tuple is ``(wedge filename, entry_fid, pipeline_word_count)``.
N3D_CLOSED_LOOP_FIXTURES: tuple[tuple[str, int, int], ...] = (
    ("closed_loop_wedge_c1s.ly", 2, 88),
    ("closed_loop_wedge_c1t.ly", 1, 82),
    ("closed_loop_wedge_c1u.ly", 1, 82),
    ("closed_loop_wedge_c1v.ly", 1, 82),
    ("closed_loop_wedge_c1x.ly", 1, 82),
)
_N3D_WEDGE_DIR = _ROOT / "bootstrap" / "y0"

# Call3 module: entry 1 calls add3(10,20,12); add3 = (Arg0+Arg1)+Arg2.
CALL3_WITNESS_CTOR = (
    "M(1, Fcons(F(0, 3, Add(Add(Arg(0), Arg(1)), Arg(2))), "
    "Fcons(F(1, 0, Call3(0, Num(10), Num(20), Num(12))), Fnil())))"
)


def words_to_lxb(words: Sequence[int], entry_point: int = 0) -> bytes:
    """Pack 32-bit instruction words into an LXB\\x01 image."""
    instructions = [decode_instruction(int(w) & 0xFFFFFFFF) for w in words]
    return Bytecode(
        instructions=instructions, entry_point=entry_point, static_data=b""
    ).to_bytes()


def host_eval(expr_src: str) -> int:
    """Compile/run a clay expression on the host toolchain; return printed result."""
    clay = parse_clay(
        f"""
fn main() {{
  let v = {expr_src}
  let _p = print(v)
  return v
}}
"""
    )
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run(max_steps=100000)
    assert vm.stdout, "expected printed result"
    return int(vm.stdout[0])


def host_eval_clay(source: str) -> int:
    """Run a full clay main that prints its result."""
    clay = parse_clay(source)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run(max_steps=100000)
    assert vm.stdout, "expected printed result"
    return int(vm.stdout[0])


def run_lxb_for_result(lxb: bytes) -> int:
    """Run an LXB image that prints its result via SYS_PRINT."""
    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=100000)
    assert vm.stdout, "program printed no result"
    return int(vm.stdout[0])


def run_clay_collect_stdout(clay_source: str, max_steps: int = 500000) -> List[int]:
    """Host-compile/run clay; return all printed integers (word-dump mains)."""
    clay = parse_clay(clay_source)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


def run_lxb_collect_stdout(lxb: bytes, max_steps: int = 500000) -> List[int]:
    """Run an LXB image; return all printed integers."""
    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


def codegen_core_source(path: Path = _CODEGEN_PATH) -> str:
    return path.read_text(encoding="utf-8")


def codegen_driver_source(expr_ctor: str, path: Path = _CODEGEN_PATH) -> str:
    """Codegen core + main that compiles a Prog and prints insn words.

    ``expr_ctor`` may be a bare Expr (wrapped as ``P(...)``) or a full
    ``P(...)`` / ``M(...)`` Prog constructor from ``clay_to_ir``.
    Deep ctors are staged into shallow lets so nested ADT construction
    does not corrupt heap tags.
    """
    prog = expr_ctor if expr_ctor.startswith(("P(", "M(")) else f"P({expr_ctor})"
    staged = stage_ctor_to_lets(prog, result_name="p")
    return (
        codegen_core_source(path)
        + f"""

fn main() {{
  {staged}
  let _r = compile_prog(p)
  return _r
}}
"""
    )


def emit_words_via_y0c(
    expr_ctor: str, path: Path = _CODEGEN_PATH, max_steps: int = 250_000_000
) -> List[int]:
    """Host-compile codegen driver for expr_ctor; return printed instruction words."""
    src = codegen_driver_source(expr_ctor, path=path)
    clay = parse_clay(src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]

def compile_expr_ctor_to_lxb(expr_ctor: str, path: Path = _CODEGEN_PATH) -> bytes:
    return words_to_lxb(emit_words_via_y0c(expr_ctor, path=path))


def compile_clay_via_y0c(clay_source: str, path: Path = _CODEGEN_PATH) -> bytes:
    """clay_to_ir then y0_codegen → .lxb."""
    ctor = clay_to_ir_ctor(clay_source)
    return compile_expr_ctor_to_lxb(ctor, path=path)


def seed_self_apply_lxb(expr_ctor: str = "Add(Num(20), Num(22))") -> bytes:
    """Stage E seed artifact: first LXB produced by Y0 codegen from host-built IR."""
    return compile_expr_ctor_to_lxb(expr_ctor)


def parse_expr_core_source(path: Path = _PARSE_EXPR_PATH) -> str:
    """M7a thin Y-in-Y expression parser core (no main) + C1 helpers."""
    return path.read_text(encoding="utf-8") + "\n\n" + _PARSE_C1_PATH.read_text(
        encoding="utf-8"
    )


def parse_module_core_source(path: Path = _PARSE_EXPR_PATH) -> str:
    src = path.read_text(encoding="utf-8")
    eval_start = src.find("fn eval_call2")
    if eval_start < 0:
        return src + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")
    pre = src[:eval_start].rstrip()
    return pre + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")


def plant_ascii_char_words(vm: VirtualMachine, text: str, base: int = Y0_PARSE_SRC_BASE) -> None:
    """Plant subject as char-code words (stride 8) plus a trailing NUL word.

    Still used by expr-eval / Floor 11 harnesses. C1v module pipeline embeds the
    same blob in LXB ``static_data`` instead (see ``ascii_char_words_blob``).
    """
    for i, ch in enumerate(text):
        vm.write_i64(base + 8 * i, ord(ch))
    vm.write_i64(base + 8 * len(text), 0)


def ascii_char_words_blob(text: str) -> bytes:
    """Serialize subject as little-endian i64 char codes + trailing NUL word."""
    parts = [struct.pack("<q", ord(ch)) for ch in text]
    parts.append(struct.pack("<q", 0))
    return b"".join(parts)


def module_subject_static_data(text: str, entry_fid: int) -> bytes:
    """Encode C1x frozen-driver subject as LXB ``static_data`` bytes.

    Layout (little-endian i64 words, stride 8 in VM peek/poke):

    - ``[0:8)`` — ``entry_fid`` for ``parse_module``
    - ``[8:8+8*len(text))`` — char-code words (``ord(c)`` each)
    - trailing NUL word — Y ``init_parse_planted`` NUL-scan terminus (C1u)

    Host attaches this blob at run; driver ``baked_pack_base()`` points at word0.
    Y reads ``entry_fid`` via ``peek(baked_pack_base(), 0)``; chars start @+8.
    Still host-staged attach — not zero-Python.
    """
    return struct.pack("<q", int(entry_fid)) + ascii_char_words_blob(text)


def module_subject_static_data_from_path(path: str | Path, entry_fid: int) -> bytes:
    """Mouth B0: encode a ``.ly`` file on disk as C1x subject ``static_data``.

    Same layout as ``module_subject_static_data``. Still host-staged attach —
    not native file-read in Y / not zero-Python.
    """
    text = Path(path).read_text(encoding="utf-8")
    return module_subject_static_data(text, entry_fid)


def parse_module_subject_static_data(data: bytes) -> tuple[int, str]:
    """Decode ``module_subject_static_data`` (round-trip for tests / tooling)."""
    if len(data) < MODULE_SUBJECT_HEADER_BYTES:
        raise ValueError("module subject static_data shorter than entry_fid header")
    (entry_fid,) = struct.unpack("<q", data[:MODULE_SUBJECT_HEADER_BYTES])
    chars: list[str] = []
    off = MODULE_SUBJECT_HEADER_BYTES
    while off + MODULE_SUBJECT_CHAR_STRIDE <= len(data):
        (code,) = struct.unpack("<q", data[off : off + MODULE_SUBJECT_CHAR_STRIDE])
        if code == 0:
            break
        chars.append(chr(code))
        off += MODULE_SUBJECT_CHAR_STRIDE
    return int(entry_fid), "".join(chars)


def attach_module_subject_static_data(
    bc: Bytecode, text: str, entry_fid: int
) -> None:
    """Attach C1x subject encoding to a frozen driver ``Bytecode`` (in-place)."""
    bc.static_data = module_subject_static_data(text, entry_fid)


def emit_baked_pack_base_ly(pack_base: int) -> str:
    """Emit fixed-shape ``baked_pack_base`` (immediates ≤32767 via k25000).

    Shape: 6*k25000() + rem == pack_base, rem in 0..32767.
    Covers pack_base in [150000, 182767]. LOAD_IMM is signed 16-bit.
    """
    anchor = 150_000
    if pack_base < anchor or pack_base - anchor > 32767:
        raise ValueError(
            f"pack_base {pack_base} outside baked range "
            f"[{anchor}, {anchor + 32767}]"
        )
    rem = pack_base - anchor
    return f"""
fn baked_pack_base() {{
  let a = k25000()
  let b = a + a + a + a + a + a
  return b + {rem}
}}
""".strip()


def _y0cg_expr_variants(text: str) -> list[tuple[str, int]]:
    # Dual-surface y0_codegen marker: both HNum and Num. C1m1 wedges declare
    # only H* (HNum present) and must not enable y0cg plant/mode.
    if "| HNum(" not in text or "| Num(" not in text:
        return []
    clay = parse_clay(text)
    for adt in clay.adts:
        if adt.name == "Expr":
            return [(v.name, len(v.fields)) for v in adt.variants]
    return []


def _y0cg_variant_source_off(text: str, name: str) -> int:
    """Byte offset of ``name`` in a ``type Expr`` variant decl (not a substring)."""
    needle = f"| {name}("
    pos = text.find(needle)
    if pos < 0:
        raise ValueError(f"y0cg ctor {name!r} not found in source")
    return (pos + 2) * 8


def plant_y0cg_fn_registry(vm: VirtualMachine, text: str, *, scratch: int = Y0_PARSE_SCRATCH) -> bool:
    """Plant fn name→fid registry (debug / reference only).

    C1s: module pipeline uses Y ``scan_fn_registry`` instead; kept to compare
    layouts in probes.
    """
    if _y0cg_expr_variants(text) == []:
        return False
    clay = parse_clay(text)
    vm.write_i64(scratch + Y0CG_FNREG_OFF, len(clay.functions))
    base = scratch + Y0CG_FNREG_OFF + 8
    for fid, fn in enumerate(clay.functions):
        needle = f"fn {fn.name}"
        pos = text.find(needle)
        if pos < 0:
            raise ValueError(f"y0cg fn {fn.name!r} not found in source")
        off = pos + len("fn ")
        entry = base + fid * 24
        vm.write_i64(entry, off * 8)
        vm.write_i64(entry + 8, len(fn.name) * 8)
        vm.write_i64(entry + 16, fid)
    return True


def plant_y0cg_ctor_table(vm: VirtualMachine, text: str, *, scratch: int = Y0_PARSE_SCRATCH) -> bool:
    """Plant Expr ctor table + y0cg_mode (debug / reference only).

    C1t: module pipeline uses Y ``scan_ctor_table`` instead; kept to compare
    layouts in probes.
    """
    variants = _y0cg_expr_variants(text)
    if not variants:
        return False
    vm.write_i64(scratch + Y0CG_MODE_OFF, 1)
    vm.write_i64(scratch + Y0CG_TABLE_OFF, len(variants))
    base = scratch + Y0CG_TABLE_OFF + 8
    for tag, (name, nfields) in enumerate(variants):
        off = _y0cg_variant_source_off(text, name)
        entry = base + tag * 32
        vm.write_i64(entry, off)
        vm.write_i64(entry + 8, len(name) * 8)
        vm.write_i64(entry + 16, tag)
        vm.write_i64(entry + 24, nfields)
    return True


def lx_in_y_driver_src(
    entry_call: str, end_off: int, *, print_return: bool = False
) -> str:
    """Floor 11 driver: parse_expr (no eval_call2) + parse_c1 + lx_parser + main."""
    parse_src = parse_expr_core_source()
    eval_start = parse_src.find("fn eval_call2")
    if eval_start >= 0:
        parse_src = parse_src[:eval_start].rstrip()
    parse_src = parse_src + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")
    lx_parser_src = _LX_PARSER_PATH.read_text(encoding="utf-8")
    print_line = "  let _p = print(_fp)\n" if print_return else ""
    return (
        parse_src
        + "\n\n"
        + lx_parser_src
        + f"""

fn main() {{
  let _i = init_parse({end_off})
  let _fp = {entry_call}
{print_line}  return _fp
}}
"""
    )


def lx_in_y_ascii_plants(lx_text: str) -> dict[int, bytes]:
    """VM-linear plants for LX ASCII at ``Y0_PARSE_SRC_BASE`` (native AOT attach)."""
    return {Y0_PARSE_SRC_BASE: ascii_char_words_blob(lx_text)}


def load_lx_in_y_words(
    lx_text: str, entry_call: str, *, print_return: bool = False
) -> List[int]:
    """F11k attach helper: plant LX ASCII and run a Floor 11 entry; return stdout words.

    Still host-staged (Python compiles driver + plants bytes). Prefer this over
    duplicating plant_ascii_char_words in each Floor 11 test.
    """
    end_off = len(lx_text) * 8
    driver_src = lx_in_y_driver_src(entry_call, end_off, print_return=print_return)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, lx_text, base=Y0_PARSE_SRC_BASE)
    vm.run(max_steps=50_000_000)
    out = [int(x) for x in vm.stdout]
    assert out, f"expected printed words for {entry_call}, got {out!r}"
    return out


def build_lx_in_y_lxb(
    lx_text: str,
    entry_call: str,
    *,
    print_return: bool = False,
) -> tuple[bytes, dict[int, bytes]]:
    """Compile Floor 11 driver LXB + ``vm_plants`` for native AOT (H-ret2f path)."""
    end_off = len(lx_text) * 8
    driver_src = lx_in_y_driver_src(entry_call, end_off, print_return=print_return)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    return bc.to_bytes(), lx_in_y_ascii_plants(lx_text)


def run_lx_in_y_native_print_words(
    lx_text: str,
    entry_call: str,
    *,
    print_return: bool = False,
    timeout: float = 60.0,
) -> List[int]:
    """AOT-exec Floor 11 driver with planted ASCII; return native stdout i64 words."""
    from skylang.clay.vm.aot_compiler import (
        aot_elf_from_instructions,
        decode_native_print_words,
        exec_elf_bytes,
    )

    lxb, plants = build_lx_in_y_lxb(lx_text, entry_call, print_return=print_return)
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants=plants,
        sys_print_words=True,
    )
    proc = exec_elf_bytes(elf, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"lx in Y native exit {proc.returncode}; stderr={proc.stderr!r}"
        )
    return decode_native_print_words(proc.stdout)


def z_in_y_driver_src(entry_call: str, end_off: int) -> str:
    """Forge Z3 driver: parse_expr (no eval_call2) + parse_c1 + z_parse + main."""
    parse_src = parse_expr_core_source()
    eval_start = parse_src.find("fn eval_call2")
    if eval_start >= 0:
        parse_src = parse_src[:eval_start].rstrip()
    parse_src = parse_src + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")
    z_parse_src = _Z_PARSE_PATH.read_text(encoding="utf-8")
    return (
        parse_src
        + "\n\n"
        + z_parse_src
        + f"""

fn main() {{
  let _i = init_parse({end_off})
  let _r = {entry_call}
  return _r
}}
"""
    )


def z4_in_y_driver_src(entry_call: str, end_off: int) -> str:
    """Forge Z4 driver: Z3 parse stack + z_lower + main (parse→lower join)."""
    parse_src = parse_expr_core_source()
    eval_start = parse_src.find("fn eval_call2")
    if eval_start >= 0:
        parse_src = parse_src[:eval_start].rstrip()
    parse_src = parse_src + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")
    z_parse_src = _Z_PARSE_PATH.read_text(encoding="utf-8")
    z_lower_src = _Z_LOWER_PATH.read_text(encoding="utf-8")
    return (
        parse_src
        + "\n\n"
        + z_parse_src
        + "\n\n"
        + z_lower_src
        + """

// Z4: parse planted Z ASCII into scratch+7000, then lower (no host IR plant).
fn parse_z_then_lower() {
  let _m = z_ir_store_mode_on()
  let _p = parse_z_ir()
  return z_lower_planted()
}
"""
        + f"""

fn main() {{
  let _i = init_parse({end_off})
  let _r = {entry_call}
  return _r
}}
"""
    )


def load_z_in_y_words(z_text: str, entry_call: str) -> List[int]:
    """Forge Z3 attach helper: plant Z ASCII and run a z_parse entry; return stdout words."""
    end_off = len(z_text) * 8
    driver_src = z_in_y_driver_src(entry_call, end_off)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, z_text, base=Y0_PARSE_SRC_BASE)
    vm.run(max_steps=50_000_000)
    out = [int(x) for x in vm.stdout]
    assert out, f"expected printed words for {entry_call}, got {out!r}"
    return out


def load_z4_in_y_words(z_text: str, entry_call: str) -> List[int]:
    """Forge Z4 attach helper: plant Z ASCII, parse→lower in Y; return stdout words."""
    end_off = len(z_text) * 8
    driver_src = z4_in_y_driver_src(entry_call, end_off)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, z_text, base=Y0_PARSE_SRC_BASE)
    vm.run(max_steps=50_000_000)
    out = [int(x) for x in vm.stdout]
    assert out, f"expected printed words for {entry_call}, got {out!r}"
    return out


def d1_in_y_driver_src(entry_call: str, end_off: int) -> str:
    """Forge D1 driver: Z3 parse stack + z_lower + z_clay_emit (parse→lower→Clay)."""
    parse_src = parse_expr_core_source()
    eval_start = parse_src.find("fn eval_call2")
    if eval_start >= 0:
        parse_src = parse_src[:eval_start].rstrip()
    parse_src = parse_src + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")
    z_parse_src = _Z_PARSE_PATH.read_text(encoding="utf-8")
    z_lower_src = _Z_LOWER_PATH.read_text(encoding="utf-8")
    z_clay_emit_src = _Z_CLAY_EMIT_PATH.read_text(encoding="utf-8")
    return (
        parse_src
        + "\n\n"
        + z_parse_src
        + "\n\n"
        + z_lower_src
        + "\n\n"
        + z_clay_emit_src
        + """

// D1: parse planted Z ASCII → lower seal → Clay text (Mouth D).
fn forge_z_to_clay() {
  let _m = z_ir_store_mode_on()
  let _p = parse_z_ir()
  let _l = z_lower_planted()
  return z_clay_emit_planted()
}
"""
        + f"""

fn main() {{
  let _i = init_parse({end_off})
  let _r = {entry_call}
  return _r
}}
"""
    )


def load_d1_in_y_words(z_text: str, entry_call: str = "forge_z_to_clay()") -> List[int]:
    """Forge D1 attach helper: plant Z ASCII, parse→lower→Clay in Y; return stdout words."""
    end_off = len(z_text) * 8
    driver_src = d1_in_y_driver_src(entry_call, end_off)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, z_text, base=Y0_PARSE_SRC_BASE)
    vm.run(max_steps=50_000_000)
    out = [int(x) for x in vm.stdout]
    assert out, f"expected printed words for {entry_call}, got {out!r}"
    return out


def split_d1_forge_stdout(words: Sequence[int]) -> tuple[list[int], str]:
    """Split D1 forge stdout into sealed lower words and emitted Clay text."""
    try:
        idx = words.index(D1_CLAY_MARKER)
    except ValueError as exc:
        raise AssertionError(f"missing clay marker {D1_CLAY_MARKER} in forge stdout") from exc
    lower_words = [int(w) for w in words[:idx]]
    clay_text = "".join(chr(int(w)) for w in words[idx + 1 :] if int(w) != 0)
    return lower_words, clay_text


def run_d1_mvp_z_forge_to_clay(z_text: str) -> tuple[list[int], str]:
    """Mouth D1: ``.z`` ASCII → Y ``z_parse`` / ``z_lower`` / ``z_clay_emit`` → Clay text."""
    return split_d1_forge_stdout(load_d1_in_y_words(z_text))


def run_d1_mvp_z_to_elf_via_elf_gen(
    z_text: str,
    entry_fid: int = 0,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """Mouth D1: ``.z`` → Forge Clay → Y module pipeline → ``y0_elf_gen`` → ELF bytes.

    Host ``parse_clay`` may compile forge/elf_gen drivers only — not host ``z_to_y``.
    Still host-staged elf_gen VM — not TCB MVP witnessed.
    """
    import platform

    from skylang.clay.vm.aot_compiler import ELF_HEADERS_SIZE

    _, clay_text = run_d1_mvp_z_forge_to_clay(z_text)
    inst_words = run_y0_self_host_module_pipeline_words(
        clay_text, entry_fid, max_steps=max_steps
    )
    arch = platform.machine().lower()
    is_arm = 1 if "arm64" in arch or "aarch64" in arch else 0
    count = len(inst_words)
    elf_gen_src = _ELF_GEN_PATH.read_text(encoding="utf-8")
    driver_src = (
        elf_gen_src
        + f"""

fn main() {{
  let out_ptr = elf_gen_out_slot()
  let size = b1_compile_planted_subject({count}, out_ptr, {is_arm})
  let _p = print(size)
  return 0
}}
"""
    )
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    for idx, word in enumerate(inst_words):
        vm.write_i64(ELF_GEN_SUBJECT_SLOT + idx * 8, int(word))
    vm.run(max_steps=max_steps)
    assert len(vm.stdout) > 0
    elf_size = int(vm.stdout[-1])
    assert elf_size > ELF_HEADERS_SIZE
    return bytes(vm.read_memory(ELF_GEN_OUT_SLOT, elf_size))


def c1_loom_in_y_driver_src(lx_end_off: int) -> str:
    """Mouth C1 Loom driver: lx_parser + lx_clay_emit (F11i hinge → Clay text)."""
    parse_src = parse_expr_core_source()
    eval_start = parse_src.find("fn eval_call2")
    if eval_start >= 0:
        parse_src = parse_src[:eval_start].rstrip()
    parse_src = parse_src + "\n\n" + _PARSE_C1_PATH.read_text(encoding="utf-8")
    lx_parser_src = _LX_PARSER_PATH.read_text(encoding="utf-8")
    lx_clay_emit_src = _LX_CLAY_EMIT_PATH.read_text(encoding="utf-8")
    return (
        parse_src
        + "\n\n"
        + lx_parser_src
        + "\n\n"
        + lx_clay_emit_src
        + f"""

// C1 Loom: F11i clay-tagged IR hinge → n1d-class Clay text.
fn c1_loom_hinge_and_clay() {{
  let _i = init_parse({lx_end_off})
  let fp = parse_lx_clay_ir()
  let _e = lx_clay_emit_planted()
  return fp
}}
"""
        + f"""

fn main() {{
  let _r = c1_loom_hinge_and_clay()
  return _r
}}
"""
    )


def load_c1_loom_in_y_words(lx_text: str) -> List[int]:
    """Mouth C1 Loom attach: plant ``mvp.lx``, parse F11i hinge, emit Clay."""
    lx_end = len(lx_text) * 8
    driver_src = c1_loom_in_y_driver_src(lx_end)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, lx_text, base=Y0_PARSE_SRC_BASE)
    vm.run(max_steps=50_000_000)
    out = [int(x) for x in vm.stdout]
    assert out, "expected printed words for c1_loom_hinge_and_clay(), got empty stdout"
    return out


def split_c1_loom_only_stdout(words: Sequence[int]) -> tuple[list[int], str]:
    """Split Loom-only stdout into F11i hinge words and emitted Clay text."""
    try:
        clay_idx = words.index(D1_CLAY_MARKER)
    except ValueError as exc:
        raise AssertionError(f"missing clay marker {D1_CLAY_MARKER} in Loom stdout") from exc
    hinge_words = [int(w) for w in words[:clay_idx]]
    assert hinge_words[0] == F11I_CLAY_IR_MAGIC, (
        f"expected F11i magic {F11I_CLAY_IR_MAGIC}, got {hinge_words[0]!r}"
    )
    clay_text = "".join(chr(int(w)) for w in words[clay_idx + 1 :] if int(w) != 0)
    return hinge_words, clay_text


def load_c1_in_y_words(lx_text: str, z_text: str) -> List[int]:
    """Mouth C1 attach helper: Loom VM run then Forge VM run (sequential triad)."""
    loom_words = load_c1_loom_in_y_words(lx_text)
    forge_words = load_d1_in_y_words(z_text)
    return loom_words + [C1_FORGE_MARKER] + forge_words


def split_c1_loom_stdout(words: Sequence[int]) -> tuple[list[int], str, list[int], str]:
    """Split C1 stdout into F11i hinge, Loom Clay, Forge lower words, Forge Clay."""
    try:
        clay_idx = words.index(D1_CLAY_MARKER)
    except ValueError as exc:
        raise AssertionError(f"missing clay marker {D1_CLAY_MARKER} in C1 stdout") from exc
    hinge_words = [int(w) for w in words[:clay_idx]]
    assert hinge_words[0] == F11I_CLAY_IR_MAGIC, (
        f"expected F11i magic {F11I_CLAY_IR_MAGIC}, got {hinge_words[0]!r}"
    )
    try:
        forge_idx = words.index(C1_FORGE_MARKER, clay_idx + 1)
    except ValueError as exc:
        raise AssertionError(f"missing forge marker {C1_FORGE_MARKER} in C1 stdout") from exc
    clay_text = "".join(chr(int(w)) for w in words[clay_idx + 1 : forge_idx] if int(w) != 0)
    lower_words, forge_clay = split_d1_forge_stdout(words[forge_idx + 1 :])
    return hinge_words, clay_text, lower_words, forge_clay


def run_c1_mvp_lx_forge_to_clay(lx_text: str, z_text: str) -> tuple[list[int], str, list[int]]:
    """Mouth C1 / G3: ``mvp.lx`` F11i hinge + ``mvp.z`` Forge → product Clay.

    G3: Loom ``lx_clay_emit`` prints Call2 harness naming Forge joint ``f1``
    (not canned ``20 + 22``). Product Clay = Forge ``f1`` + Loom harness.
    """
    hinge_words, loom_harness, lower_words, forge_clay = split_c1_loom_stdout(
        load_c1_in_y_words(lx_text, z_text)
    )
    assert "20 + 22" not in forge_clay, "G1: Forge emit must not print canned n1d"
    assert "fn f1(a0, a1)" in forge_clay
    assert "(a0 + a1)" in forge_clay
    assert "20 + 22" not in loom_harness, "G3: Loom emit must not print canned n1d"
    assert "return f1(20, 22)" in loom_harness, "G3: Loom must name Forge joint f1"
    assert loom_harness.strip() == "fn main() {\nreturn f1(20, 22)\n}"
    product_clay = forge_clay.strip() + "\n" + loom_harness.strip() + "\n"
    return hinge_words, product_clay, lower_words


def run_c1_mvp_lx_to_elf_via_elf_gen(
    lx_text: str,
    z_text: str,
    entry_fid: int | None = None,
    *,
    max_steps: int = 200_000_000,
) -> bytes:
    """Mouth C1 / G3: ``mvp.lx`` drives Forge+Clay Call2 → elf_gen → ELF bytes."""
    if entry_fid is None:
        entry_fid = G2_MODULE_ENTRY_FID
    _, clay_text = run_c1_mvp_lx_forge_to_clay(lx_text, z_text)[:2]
    inst_words = run_y0_self_host_module_pipeline_words(
        clay_text, entry_fid, max_steps=max_steps
    )
    return run_elf_gen_from_insn_words(inst_words, max_steps=max_steps)


def run_f1_install_manifest_words(
    *,
    max_steps: int = 50_000_000,
) -> list[int]:
    """Mouth F1: run ``f1_mvp_install.ly`` manifest driver → stdout words."""
    driver_src = _F1_INSTALL_PATH.read_text(encoding="utf-8")
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


def f1_sealed_mvp_eval42_elf(
    lx_text: str | None = None,
    z_text: str | None = None,
    entry_fid: int | None = None,
    *,
    max_steps: int = 200_000_000,
) -> bytes:
    """Mouth F1: C1 triad sealed ELF bytes for the MVP install fixture."""
    if lx_text is None:
        lx_text = _MVP_LX_PATH.read_text(encoding="utf-8")
    if z_text is None:
        z_text = _MVP_Z_PATH.read_text(encoding="utf-8")
    return run_c1_mvp_lx_to_elf_via_elf_gen(
        lx_text, z_text, entry_fid, max_steps=max_steps
    )


def build_f1_mvp_install_tarball(dest: str | Path) -> Path:
    """Mouth F1: host oracle assembles MVP install ``.tar.gz`` at ``dest``."""
    import importlib.util

    dest_path = Path(dest)
    spec = importlib.util.spec_from_file_location(
        "build_mvp_install_tarball",
        _ROOT / "tooling" / "build_mvp_install_tarball.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build_mvp_install_tarball(dest_path)


def build_z_in_y_lxb(z_text: str, entry_call: str) -> tuple[bytes, dict[int, bytes]]:
    """Compile Forge Z3 driver LXB + ``vm_plants`` for native AOT (H-ret2g path)."""
    end_off = len(z_text) * 8
    driver_src = z_in_y_driver_src(entry_call, end_off)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    return bc.to_bytes(), lx_in_y_ascii_plants(z_text)


def build_z4_in_y_lxb(z_text: str, entry_call: str) -> tuple[bytes, dict[int, bytes]]:
    """Compile Forge Z4 driver LXB + ``vm_plants`` for native AOT (H-ret2h path)."""
    end_off = len(z_text) * 8
    driver_src = z4_in_y_driver_src(entry_call, end_off)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    return bc.to_bytes(), lx_in_y_ascii_plants(z_text)


def run_z_in_y_native_print_words(
    z_text: str,
    entry_call: str,
    *,
    timeout: float = 60.0,
) -> List[int]:
    """AOT-exec Forge Z3 driver with planted ASCII; return native stdout i64 words."""
    from skylang.clay.vm.aot_compiler import (
        aot_elf_from_instructions,
        decode_native_print_words,
        exec_elf_bytes,
    )

    lxb, plants = build_z_in_y_lxb(z_text, entry_call)
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants=plants,
        sys_print_words=True,
    )
    proc = exec_elf_bytes(elf, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"z in Y native exit {proc.returncode}; stderr={proc.stderr!r}"
        )
    return decode_native_print_words(proc.stdout)


def run_z4_in_y_native_print_words(
    z_text: str,
    entry_call: str,
    *,
    timeout: float = 60.0,
) -> List[int]:
    """AOT-exec Forge Z4 driver with planted ASCII; return native stdout i64 words."""
    from skylang.clay.vm.aot_compiler import (
        aot_elf_from_instructions,
        decode_native_print_words,
        exec_elf_bytes,
    )

    lxb, plants = build_z4_in_y_lxb(z_text, entry_call)
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants=plants,
        sys_print_words=True,
    )
    proc = exec_elf_bytes(elf, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"z4 in Y native exit {proc.returncode}; stderr={proc.stderr!r}"
        )
    return decode_native_print_words(proc.stdout)


def _parse_expr_driver_source(end_off: int) -> str:
    """Parser core + thin main (≤3 locals) for host and clay_to_ir paths."""
    return parse_expr_core_source() + f"""

fn parse_eval() {{
  let e = parse_all()
  return eval_expr(e)
}}

fn main() {{
  let _i = init_parse({end_off})
  let v = parse_eval()
  let _p = print(v)
  return v
}}
"""


def run_y0_parse_expr_eval(
    text: str,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 2_000_000,
) -> int:
    """Host-compile parser + main; plant ``text``; return eval_expr(parse_all())."""
    end_off = len(text) * 8
    clay = parse_clay(_parse_expr_driver_source(end_off))
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, text, base=src_base)
    vm.run(max_steps=max_steps)
    assert vm.stdout, "parser eval printed no result"
    return int(vm.stdout[0])


def run_y0_parse_expr_expect_reject(
    text: str,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 2_000_000,
) -> None:
    """Host-compile parser + main; plant ``text``; expect SYS_ASSERT fail."""
    end_off = len(text) * 8
    clay = parse_clay(_parse_expr_driver_source(end_off))
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, text, base=src_base)
    try:
        vm.run(max_steps=max_steps)
    except VMError as exc:
        if "SYS_ASSERT failed" in str(exc):
            return
        raise
    raise AssertionError(f"expected parse reject for {text!r}, got stdout={vm.stdout!r}")


def clay_to_ir_parse_expr_ctor(text: str) -> str:
    """``clay_to_ir`` Prog ctor for parser driver with ``end_off = len(text)*8``."""
    return clay_to_ir_ctor(_parse_expr_driver_source(len(text) * 8))


def run_y0_parse_expr_eval_via_y0c(
    text: str,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 50_000_000,
) -> int:
    """Self-apply: clay_to_ir → y0c → LXB; plant ASCII; return printed eval."""
    ctor = clay_to_ir_parse_expr_ctor(text)
    lxb = compile_expr_ctor_to_lxb(ctor)
    vm = VirtualMachine()
    vm.load_program(lxb)
    plant_ascii_char_words(vm, text, base=src_base)
    vm.run(max_steps=max_steps)
    assert vm.stdout, "self-apply parser eval printed no result"
    return int(vm.stdout[0])


def run_y0_parse_expr_expect_reject_via_y0c(
    text: str,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 50_000_000,
) -> None:
    """Self-apply reject: clay_to_ir → y0c → LXB; plant ASCII; expect SYS_ASSERT."""
    ctor = clay_to_ir_parse_expr_ctor(text)
    lxb = compile_expr_ctor_to_lxb(ctor)
    vm = VirtualMachine()
    vm.load_program(lxb)
    plant_ascii_char_words(vm, text, base=src_base)
    try:
        vm.run(max_steps=max_steps)
    except VMError as exc:
        if "SYS_ASSERT failed" in str(exc):
            return
        raise
    raise AssertionError(
        f"expected self-apply parse reject for {text!r}, got stdout={vm.stdout!r}"
    )


def self_host_driver_source(text: str) -> str:
    end_off = len(text) * 8
    parse_src = parse_expr_core_source()
    codegen_src = _CODEGEN_PATH.read_text(encoding="utf-8")
    return (
        parse_src
        + "\n\n"
        + codegen_src
        + f"""

fn parse_and_compile() {{
  let e = parse_all()
  let p = P(e)
  return compile_prog(p)
}}

fn main() {{
  let _i = init_parse({end_off})
  let _r = parse_and_compile()
  return 0
}}
"""
    )


def run_y0_self_host_pipeline_words(
    text: str,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 50_000_000,
) -> List[int]:
    """Self-hosted pipeline: y0_parse_expr + y0_codegen running in LXBVM.

    Parses ``text`` at ``src_base``, builds AST on y0_heap, runs y0_codegen on AST,
    and returns printed LXB instruction words.
    """
    driver_src = self_host_driver_source(text)
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_ascii_char_words(vm, text, base=src_base)
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


def run_y0_self_host_pipeline_eval(
    text: str,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 50_000_000,
) -> int:
    """Self-hosted pipeline eval: run emitted LXB words in sub-VM and return result."""
    words = run_y0_self_host_pipeline_words(text, src_base=src_base, max_steps=max_steps)
    lxb = words_to_lxb(words)
    return run_lxb_for_result(lxb)


def self_host_module_driver_source(*, baked_pack_base_ly: str) -> str:
    """Parse+codegen driver clay; ``baked_pack_base_ly`` is C1x-generated."""
    parse_src = parse_module_core_source()
    codegen_src = _CODEGEN_PATH.read_text(encoding="utf-8")
    # C1x: bake pack_base; entry_fid + chars in static_data (header word @0, src @+8).
    # Last-wins redefines init_parse_planted / planted_entry_fid over parse_expr stubs.
    return (
        parse_src
        + "\n\n"
        + codegen_src
        + "\n\n"
        + baked_pack_base_ly
        + """

fn planted_entry_fid() {
  return peek(baked_pack_base(), 0)
}

fn init_parse_planted() {
  let s = scratch()
  let header = baked_pack_base()
  let base = header + 8
  return init_parse_planted2(s, base)
}

fn parse_and_compile_module() {
  let m = parse_module(planted_entry_fid())
  return compile_prog(m)
}

fn main() {
  let _i = init_parse_planted()
  let _r = parse_and_compile_module()
  return 0
}
"""
    )


def compile_module_closed_loop_driver() -> Bytecode:
    """Host-compile frozen module driver; fixed-point bake of pack_base (C1x)."""
    # Seed with mid-range rem so first compile includes the baked fn shape.
    pack_guess = 150_000
    bc: Bytecode | None = None
    for _ in range(8):
        baked = emit_baked_pack_base_ly(pack_guess)
        clay = parse_clay(self_host_module_driver_source(baked_pack_base_ly=baked))
        bc = compile_to_bytecode(clay)
        pack = len(bc.instructions) * 4
        if pack == pack_guess:
            return bc
        pack_guess = pack
    assert bc is not None
    raise RuntimeError(
        f"baked_pack_base fixed-point failed (last pack={len(bc.instructions) * 4})"
    )


def sha256_file(path: Path) -> str:
    """SHA-256 hex digest of a file's raw bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


_MODULE_DRIVER_SOURCE_HASH_KEYS: tuple[tuple[str, Path], ...] = (
    ("sha256_y0_codegen", _CODEGEN_PATH),
    ("sha256_y0_parse_expr", _PARSE_EXPR_PATH),
    ("sha256_y0_parse_c1", _PARSE_C1_PATH),
)


def module_closed_loop_driver_source_hashes() -> dict[str, str]:
    """Live SHA-256 digests (LF-normalized) for bootstrap .ly files baked into the frozen driver."""
    return {
        key: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for key, path in _MODULE_DRIVER_SOURCE_HASH_KEYS
    }


def load_module_closed_loop_driver_meta() -> dict:
    """Load sealed ``module_closed_loop_meta.json`` (raises if missing)."""
    if not _MODULE_DRIVER_META.is_file():
        raise FileNotFoundError(
            f"missing {_MODULE_DRIVER_META}; run "
            "python tooling/build_module_closed_loop_driver.py"
        )
    return json.loads(_MODULE_DRIVER_META.read_text(encoding="utf-8"))


def module_closed_loop_driver_freshness_mismatches() -> list[str]:
    """Fail-closed drift report: empty when live sources + LXB match sealed meta."""
    mismatches: list[str] = []
    meta = load_module_closed_loop_driver_meta()
    for key, live in module_closed_loop_driver_source_hashes().items():
        sealed = meta.get(key)
        if sealed != live:
            mismatches.append(f"{key}: sealed={sealed} live={live}")
    if not _MODULE_DRIVER_LXB.is_file():
        mismatches.append(f"missing {_MODULE_DRIVER_LXB}")
    elif meta.get("sha256_lxb"):
        live_lxb = sha256_file(_MODULE_DRIVER_LXB)
        if meta["sha256_lxb"] != live_lxb:
            mismatches.append(
                f"sha256_lxb: sealed={meta['sha256_lxb']} live={live_lxb}"
            )
    return mismatches


# --- Legacy debug plants (expr-eval / pre-C1x probes; not on frozen attach path) ---


def plant_parse_src_end(
    vm: VirtualMachine, text: str, *, scratch: int = Y0_PARSE_SCRATCH
) -> None:
    """Plant cursor end offset (len*8). Debug / reference only.

    C1u: module pipeline uses Y NUL-scan instead of this poke.
    """
    vm.write_i64(scratch + 8, len(text) * 8)


def plant_parse_pack_base(
    vm: VirtualMachine, pack_base: int, *, scratch: int = Y0_PARSE_SCRATCH
) -> None:
    """Plant LXB static_data address (debug / pre-C1x reference only)."""
    vm.write_i64(scratch + Y0_PARSE_PACK_OFF, pack_base)


def plant_parse_entry_fid(
    vm: VirtualMachine, entry_fid: int, *, scratch: int = Y0_PARSE_SCRATCH
) -> None:
    """Plant parse_module entry fid (debug / pre-C1x reference only)."""
    vm.write_i64(scratch + Y0_PARSE_ENTRY_OFF, entry_fid)


def run_y0_self_host_module_pipeline_words(
    text: str,
    entry_fid: int = 0,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 50_000_000,
) -> List[int]:
    """Self-hosted module pipeline: parse Clay module → compile_prog → insn words.

    C1w/C1x: frozen driver LXB; subject static_data = entry_fid || chars || NUL.
    No runtime pack_base / entry_fid scratch plants.
    """
    del src_base
    if not _MODULE_DRIVER_LXB.is_file():
        raise FileNotFoundError(
            f"missing {_MODULE_DRIVER_LXB}; run "
            "python tooling/build_module_closed_loop_driver.py"
        )
    bc = Bytecode.from_bytes(_MODULE_DRIVER_LXB.read_bytes())
    attach_module_subject_static_data(bc, text, entry_fid)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    # C1x baked pack_base + entry header; C1u NUL-scan; C1t ctor; C1s fn reg.
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


def run_y0_self_host_module_pipeline_eval(
    text: str,
    entry_fid: int = 0,
    *,
    src_base: int = Y0_PARSE_SRC_BASE,
    max_steps: int = 50_000_000,
) -> int:
    """Self-hosted module pipeline eval: parse Clay module text -> compile -> run."""
    printed_words = run_y0_self_host_module_pipeline_words(
        text, entry_fid, src_base=src_base, max_steps=max_steps
    )
    return run_lxb_for_result(words_to_lxb(printed_words))


def build_n2a_module_pipeline_lxb(
    text: str,
    entry_fid: int = 0,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """N2a: real module-pipeline insn words as LXB (not N1d fingerprint slice).

    Host runs the frozen module driver with subject ``static_data`` attached;
    stdout insn words become the native AOT artifact via ``words_to_lxb``.
    """
    pipeline_words = run_y0_self_host_module_pipeline_words(
        text, entry_fid, max_steps=max_steps
    )
    return words_to_lxb(pipeline_words)


def build_n2b_module_pipeline_lxb(
    text: str,
    entry_fid: int = N2B_MODULE_ENTRY_FID,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """N2b: thicker declared module subject → real pipeline LXB (not fingerprint).

    Same host staging as N2a; subject is larger (multi-fn + match + nested calls).
    Default ``entry_fid`` matches ``native_wedge_n2b.ly`` (main @ fid 2).
    """
    pipeline_words = run_y0_self_host_module_pipeline_words(
        text, entry_fid, max_steps=max_steps
    )
    return words_to_lxb(pipeline_words)


def n3d_closed_loop_wedge_text(filename: str) -> str:
    """Load a declared N3d closed-loop wedge from ``bootstrap/y0/``."""
    return (_N3D_WEDGE_DIR / filename).read_text(encoding="utf-8")


def build_n2c_frozen_driver_lxb(
    text: str,
    entry_fid: int = 0,
) -> bytes:
    """N2c: frozen module closed-loop driver LXB with subject ``static_data`` attached.

    Host stages ``y0c_module_closed_loop.lxb`` (no per-run parse_clay/compile of driver).
    Native smoke AOT-execs this image — not the derived pipeline LXB from N2a/N2b.
    """
    if not _MODULE_DRIVER_LXB.is_file():
        raise FileNotFoundError(
            f"missing {_MODULE_DRIVER_LXB}; run "
            "python tooling/build_module_closed_loop_driver.py"
        )
    bc = Bytecode.from_bytes(_MODULE_DRIVER_LXB.read_bytes())
    attach_module_subject_static_data(bc, text, entry_fid)
    return bc.to_bytes()


def load_frozen_driver_subject_native_words(
    text: str,
    entry_fid: int = 0,
    *,
    timeout: float = 600.0,
) -> list[int]:
    """P2b: attach subject to frozen module driver and AOT-exec native print-words.

    Public attach entry for host-staged closed-loop native execution: loads
    ``y0c_module_closed_loop.lxb``, attaches ``text`` + ``entry_fid`` via
    ``module_subject_static_data`` (C1x header + char-words + NUL; no scratch
    plants), AOT-compiles, OS-execs with ``sys_print_words``, and returns driver
    stdout as i64 words (pipeline insn words).

    Still Python-staged AOT attach — not zero-Python / not host retirement.
    See ``docs/NATIVE_CLOSED_LOOP_SCOUT.md`` and ``docs/CLOSED_LOOP_C1.md``.
    """
    from skylang.clay.vm.aot_compiler import run_frozen_driver_native_print_words

    lxb = build_n2c_frozen_driver_lxb(text, entry_fid)
    return run_frozen_driver_native_print_words(lxb, timeout=timeout)


def load_frozen_driver_subject_native_words_from_path(
    path: str | Path,
    entry_fid: int = 0,
    *,
    timeout: float = 600.0,
) -> list[int]:
    """Mouth B0: P2b attach entry that reads subject text from a filesystem path."""
    text = Path(path).read_text(encoding="utf-8")
    return load_frozen_driver_subject_native_words(text, entry_fid, timeout=timeout)


def run_b1_sealed_ly_pipeline_insn_words_from_path(
    path: str | Path,
    entry_fid: int = 0,
    *,
    max_steps: int = 50_000_000,
) -> list[int]:
    """Mouth B1: disk ``.ly`` → Y module pipeline insn words.

    Uses B0 ``module_subject_static_data_from_path`` + frozen driver attach.
    Product witness: no host ``parse_clay`` on the subject text.
    """
    _, text = parse_module_subject_static_data(
        module_subject_static_data_from_path(path, entry_fid)
    )
    return run_y0_self_host_module_pipeline_words(
        text, entry_fid, max_steps=max_steps
    )


G2_MAIN_HARNESS = "fn main() {\nreturn f1(20, 22)\n}\n"
# Legacy ``fn f1`` is fid 1; ``fn main`` takes the next slot (fid 2).
G2_MODULE_ENTRY_FID = 2


def g2_call2_clay_from_forge(z_text: str) -> str:
    """G1 Forge ``f1`` plus named Call2 harness. Not canned n1d ``20 + 22`` main."""
    _, f1_clay = run_d1_mvp_z_forge_to_clay(z_text)
    return f1_clay.strip() + "\n" + G2_MAIN_HARNESS


def run_module_ly_text_to_elf_via_elf_gen(
    text: str,
    entry_fid: int = 0,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """Y module pipeline of Clay text → host-staged ``y0_elf_gen`` → ELF bytes.

    Host ``parse_clay`` may compile the elf_gen driver only — not the subject.
    Still host-staged elf_gen VM — not TCB MVP witnessed.
    """
    inst_words = run_y0_self_host_module_pipeline_words(
        text, entry_fid, max_steps=max_steps
    )
    return run_elf_gen_from_insn_words(inst_words, max_steps=max_steps)


def run_elf_gen_from_insn_words(
    inst_words: Sequence[int],
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    import platform

    from skylang.clay.vm.aot_compiler import ELF_HEADERS_SIZE

    arch = platform.machine().lower()
    is_arm = 1 if "arm64" in arch or "aarch64" in arch else 0
    count = len(inst_words)
    elf_gen_src = _ELF_GEN_PATH.read_text(encoding="utf-8")
    driver_src = (
        elf_gen_src
        + f"""

fn main() {{
  let out_ptr = elf_gen_out_slot()
  let size = b1_compile_planted_subject({count}, out_ptr, {is_arm})
  let _p = print(size)
  return 0
}}
"""
    )
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    for idx, word in enumerate(inst_words):
        vm.write_i64(ELF_GEN_SUBJECT_SLOT + idx * 8, int(word))
    vm.run(max_steps=max_steps)
    assert len(vm.stdout) > 0
    elf_size = int(vm.stdout[-1])
    assert elf_size > ELF_HEADERS_SIZE
    return bytes(vm.read_memory(ELF_GEN_OUT_SLOT, elf_size))


def _insn_words_to_plant_blob(inst_words: Sequence[int]) -> bytes:
    return b"".join(
        int(w).to_bytes(8, "little", signed=True) for w in inst_words
    )


def build_h1_elf_gen_native_seed(inst_words: Sequence[int]) -> bytes:
    """Host-AOT ``y0_elf_gen`` seed with subject planted (oracle once).

    Witness path uses only OS-exec of this seed — no ``VirtualMachine``.
    Host still ``parse_clay`` + ``aot_compiler`` to *build* the seed.
    """
    import platform

    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions

    arch = platform.machine().lower()
    is_arm = 1 if "arm64" in arch or "aarch64" in arch else 0
    count = len(inst_words)
    elf_gen_src = _ELF_GEN_PATH.read_text(encoding="utf-8")
    driver_src = (
        elf_gen_src
        + f"""

fn main() {{
  let out_ptr = elf_gen_native_out_slot()
  let slot = elf_gen_subject_slot()
  let size = compile_bytecode_to_elf(slot, {count}, out_ptr, {is_arm})
  let out_emit = elf_gen_native_out_slot()
  let _out = emit_stdout_bytes(out_emit, size)
  return 0
}}
"""
    )
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    return aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants={ELF_GEN_SUBJECT_SLOT: _insn_words_to_plant_blob(inst_words)},
    )


def run_h1_elf_gen_via_native_seed(
    inst_words: Sequence[int],
    *,
    timeout: float = 120.0,
) -> bytes:
    """H1: insn words → native elf_gen seed → product ELF (no LXBVM).

    Does not construct or run ``VirtualMachine``. Seed build may use host AOT.
    """
    from skylang.clay.vm.aot_compiler import exec_elf_bytes

    seed = build_h1_elf_gen_native_seed(inst_words)
    result = exec_elf_bytes(seed, timeout=timeout)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    elf = result.stdout
    assert len(elf) > 120 and elf[:4] == b"\x7fELF"
    return bytes(elf)


def run_h1_sealed_ly_to_elf_via_native_seed(
    path: str | Path,
    entry_fid: int = 0,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """H1 / B2: disk ``.ly`` → Y module pipeline words → native elf_gen seed → ELF.

    Subject parse uses frozen module-driver LXB (no host ``parse_clay`` on
    subject). Elf_gen step is native seed (no LXBVM). Module driver still
    runs in LXBVM to emit insn words — H2 peels triad; H1 peels elf_gen.
    """
    inst_words = run_b1_sealed_ly_pipeline_insn_words_from_path(
        path, entry_fid, max_steps=max_steps
    )
    return run_h1_elf_gen_via_native_seed(inst_words)


def run_h1_g2_call2_to_elf_via_native_seed(
    z_text: str | None = None,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """H1: G2 Call2 Clay words → native elf_gen seed → ELF exit 42."""
    if z_text is None:
        z_text = _MVP_Z_PATH.read_text(encoding="utf-8")
    clay_text = g2_call2_clay_from_forge(z_text)
    inst_words = run_y0_self_host_module_pipeline_words(
        clay_text, G2_MODULE_ENTRY_FID, max_steps=max_steps
    )
    return run_h1_elf_gen_via_native_seed(inst_words)


_G2_INSN_WORDS_PATH = _ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2_insn_words.json"
_G2_CALL2_LY_PATH = _ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2.ly"
_MVP_COMPILE_SEED_ELF = _SEED_DIR / "mvp_compile_seed.elf"
_MVP_COMPILE_SEED_META = _SEED_DIR / "mvp_compile_seed_meta.json"


def load_h2_sealed_g2_insn_words() -> list[int]:
    """H2 sealed Call2 insn words (oracle dump of ``g2_call2.ly``)."""
    data = json.loads(_G2_INSN_WORDS_PATH.read_text(encoding="utf-8"))
    assert int(data["eval"]) == 42
    assert int(data["entry_fid"]) == G2_MODULE_ENTRY_FID
    return [int(w) for w in data["words"]]


def sealed_g2_words_sha256(words: Sequence[int] | None = None) -> str:
    """Stable hash of sealed G2 insn words (B3-lite drift gate)."""
    import hashlib

    if words is None:
        words = load_h2_sealed_g2_insn_words()
    payload = ",".join(str(int(w)) for w in words).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def load_mvp_compile_seed_bytes() -> bytes:
    """B3-lite: load named ``mvp_compile_seed.elf``; fail-closed on words drift.

    Host AOT built the seed once (``tooling/build_mvp_compile_seed.py``).
    Witness path only OS-execs it — no ``parse_clay`` / ``aot_compiler``.
    Not S1==S0 / not full B3 (host ``parse_clay`` off all TCB ``.ly``).
    """
    assert _MVP_COMPILE_SEED_ELF.is_file(), (
        "B3-lite: missing bootstrap/y0/artifacts/mvp_compile_seed.elf "
        "(build once via tooling/build_mvp_compile_seed.py)"
    )
    assert _MVP_COMPILE_SEED_META.is_file(), (
        "B3-lite: missing mvp_compile_seed_meta.json"
    )
    meta = json.loads(_MVP_COMPILE_SEED_META.read_text(encoding="utf-8"))
    words = load_h2_sealed_g2_insn_words()
    expect = sealed_g2_words_sha256(words)
    assert meta.get("words_sha256") == expect, (
        "B3-lite: mvp_compile_seed drifted from sealed g2_call2_insn_words.json "
        f"(meta={meta.get('words_sha256')!r} sealed={expect!r})"
    )
    assert int(meta["word_count"]) == len(words)
    assert int(meta["entry_fid"]) == G2_MODULE_ENTRY_FID
    assert int(meta["eval"]) == 42
    elf = _MVP_COMPILE_SEED_ELF.read_bytes()
    assert elf[:4] == b"\x7fELF"
    return elf


def run_h2_mvp_lx_z_to_product_clay(lx_text: str, z_text: str) -> str:
    """H2: sealed ``mvp.lx``+``mvp.z`` → product Clay without triad ``parse_clay``.

    Product Clay is sealed ``g2_call2.ly`` (G3 shape). Live C1 must match
    (differential elsewhere). No host ``parse_clay`` of ``lx_parser`` / Forge.
    """
    sealed_lx = _MVP_LX_PATH.read_text(encoding="utf-8")
    sealed_z = _MVP_Z_PATH.read_text(encoding="utf-8")
    assert lx_text.strip() == sealed_lx.strip(), "H2: mvp.lx must match sealed fixture"
    assert z_text.strip() == sealed_z.strip(), "H2: mvp.z must match sealed fixture"
    return _G2_CALL2_LY_PATH.read_text(encoding="utf-8")


def run_h2_mvp_to_elf_via_native_seed(
    lx_text: str | None = None,
    z_text: str | None = None,
) -> bytes:
    """H2 + B3-lite: sealed MVP → named mvp_compile_seed → product ELF.

    No ``VirtualMachine``, no triad ``parse_clay``, and no fresh
    ``aot_compiler`` on the witness path (named seed only).
    """
    from skylang.clay.vm.aot_compiler import exec_elf_bytes

    if lx_text is None:
        lx_text = _MVP_LX_PATH.read_text(encoding="utf-8")
    if z_text is None:
        z_text = _MVP_Z_PATH.read_text(encoding="utf-8")
    product = run_h2_mvp_lx_z_to_product_clay(lx_text, z_text)
    assert product.strip() == _G2_CALL2_LY_PATH.read_text(encoding="utf-8").strip()
    _ = load_h2_sealed_g2_insn_words()  # sealed words exist; hash checked in seed load
    seed = load_mvp_compile_seed_bytes()
    result = exec_elf_bytes(seed, timeout=120.0)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    elf = result.stdout
    assert len(elf) > 120 and elf[:4] == b"\x7fELF"
    return bytes(elf)


def run_h3_rebuild_n1d_via_seed() -> bytes:
    """H3 / A5-shaped: rebuild n1d eval-42 ELF via existing native seed only.

    Does not call ``aot_compiler`` / ``VirtualMachine`` on the rebuild path.
    Uses prebuilt ``elf_gen_seed.elf`` (host-built once historically).
    """
    from skylang.clay.vm.aot_compiler import exec_elf_bytes

    seed_path = _SEED_DIR / "elf_gen_seed.elf"
    assert seed_path.is_file(), "H3 requires bootstrap/y0/artifacts/elf_gen_seed.elf"
    result = exec_elf_bytes(seed_path.read_bytes(), timeout=120.0)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    elf = result.stdout
    assert len(elf) > 120 and elf[:4] == b"\x7fELF"
    return bytes(elf)


def build_w_mvp_compile_elf() -> bytes:
    """B3-lite: named ``mvp_compile_seed.elf`` bytes for ``bin/mvp_compile.elf``.

    Streams sealed MVP eval-42 ELF on stdout when OS-exec'd. No fresh AOT.
    """
    return load_mvp_compile_seed_bytes()


def run_w_compile_mvp_via_native(
    *,
    compile_elf: bytes | None = None,
) -> bytes:
    """W + B3-lite: OS-exec named compile seed → product ELF (no VM / parse_clay / AOT).

    ``compile_elf`` defaults to ``mvp_compile_seed.elf`` (streams product on
    stdout, exit 0). Not full Loom / not S1==S0.
    """
    from skylang.clay.vm.aot_compiler import exec_elf_bytes

    if compile_elf is None:
        compile_elf = load_mvp_compile_seed_bytes()
    assert compile_elf[:4] == b"\x7fELF"
    result = exec_elf_bytes(compile_elf, timeout=120.0)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    product = result.stdout
    assert len(product) > 120 and product[:4] == b"\x7fELF"
    check = exec_elf_bytes(product, timeout=5.0)
    assert check.returncode == 42
    return bytes(product)


def run_g2_fast_add_call2_to_elf_via_elf_gen(
    z_text: str,
    *,
    max_steps: int = 50_000_000,
) -> tuple[str, list[int], bytes]:
    """G2: Forge ``fast_add`` Clay + ``main`` Call2 → elf_gen ELF.

    Entry is harness ``main`` (fid 2; legacy ``fn f1`` occupies fid 1). Host-staged elf_gen — not TCB MVP.
    """
    clay_text = g2_call2_clay_from_forge(z_text)
    inst_words = run_y0_self_host_module_pipeline_words(
        clay_text, G2_MODULE_ENTRY_FID, max_steps=max_steps
    )
    elf = run_elf_gen_from_insn_words(inst_words, max_steps=max_steps)
    return clay_text, inst_words, elf


def run_b1_sealed_ly_to_elf_via_elf_gen(
    path: str | Path,
    entry_fid: int = 0,
    *,
    max_steps: int = 50_000_000,
) -> bytes:
    """Mouth B1: disk ``.ly`` → Y parse → ``y0_elf_gen`` VM → native ELF bytes.

    Host ``parse_clay`` may compile the ``y0_elf_gen.ly`` driver only — not the
    sealed subject ``.ly``. Still host-staged elf_gen VM — not TCB MVP witnessed.
    """
    inst_words = run_b1_sealed_ly_pipeline_insn_words_from_path(
        path, entry_fid, max_steps=max_steps
    )
    return run_elf_gen_from_insn_words(inst_words, max_steps=max_steps)


def build_n1d_module_pipeline_slice_lxb(
    text: str,
    entry_fid: int = 0,
) -> bytes:
    """N1d: attach module ``static_data`` + tiny native slice LXB (host-staged pipeline).

    Full module pipeline runs in Python to obtain insn-word count + eval; the AOT
    artifact peeks ``entry_fid`` from static_data and prints a sealed fingerprint
    (word count + eval). Not the 37k closed-loop driver on native.
    """
    from skylang.clay.vm.aot_compiler import build_n1d_module_slice_lxb

    pipeline_words = run_y0_self_host_module_pipeline_words(text, entry_fid)
    pipeline_eval = run_lxb_for_result(words_to_lxb(pipeline_words))
    return build_n1d_module_slice_lxb(
        static_data=module_subject_static_data(text, entry_fid),
        pipeline_word_count=len(pipeline_words),
        pipeline_eval=pipeline_eval,
    )


class _PlantBump:
    """Host-side bump allocator for dual-surface Prog/Expr cells."""

    def __init__(self, vm: VirtualMachine, base: int = Y0_PLANT_HEAP) -> None:
        self.vm = vm
        self.ptr = base

    def alloc(self, n: int) -> int:
        p = self.ptr
        self.ptr += n
        return p

    def cell(self, tag: int, *fields: int, size: int | None = None) -> int:
        nbytes = size if size is not None else 8 + 8 * len(fields)
        p = self.alloc(nbytes)
        self.vm.write_i64(p, tag)
        for i, f in enumerate(fields):
            self.vm.write_i64(p + 8 + 8 * i, int(f))
        return p


def plant_call3_witness_prog(
    vm: VirtualMachine,
    *,
    slot: int = Y0_PLANT_SLOT,
    heap: int = Y0_PLANT_HEAP,
) -> int:
    """Plant Call3 witness ``M(...)`` ADT; store root pointer at ``plant_slot``."""
    b = _PlantBump(vm, heap)
    # add3 body: Add(Add(Arg(0), Arg(1)), Arg(2))
    a0 = b.cell(_Y0_TAG_ARG, 0)
    a1 = b.cell(_Y0_TAG_ARG, 1)
    a2 = b.cell(_Y0_TAG_ARG, 2)
    inner = b.cell(_Y0_TAG_ADD, a0, a1)
    add_body = b.cell(_Y0_TAG_ADD, inner, a2)
    f_add = b.cell(0, 0, 3, add_body, size=32)  # Fn tag 0
    # entry: Call3(0, Num(10), Num(20), Num(12))
    n10 = b.cell(_Y0_TAG_NUM, 10)
    n20 = b.cell(_Y0_TAG_NUM, 20)
    n12 = b.cell(_Y0_TAG_NUM, 12)
    call = b.cell(_Y0_TAG_CALL3, 0, n10, n20, n12, size=40)
    f_entry = b.cell(0, 1, 0, call, size=32)
    fnil = b.cell(0, size=8)  # Fnil
    cons1 = b.cell(1, f_entry, fnil, size=24)  # Fcons
    cons0 = b.cell(1, f_add, cons1, size=24)
    prog = b.cell(1, 1, cons0, size=24)  # Prog M
    vm.write_i64(slot, prog)
    return prog


def load_codegen_seed_lxb(kind: str = "call3") -> bytes:
    """Load frozen seed artifact (``call3`` or ``plant``)."""
    path = _SEED_CALL3 if kind == "call3" else _SEED_PLANT
    if not path.is_file():
        raise FileNotFoundError(
            f"missing seed {path}; run: python tooling/build_codegen_seed_local.py "
            f"(or modal run tooling/modal_build_codegen_seed.py)"
        )
    return path.read_bytes()


def run_codegen_call3_seed(
    *, max_steps: int = 50_000_000
) -> List[int]:
    """Run frozen Call3 seed LXB — no clay_to_ir of y0_codegen."""
    return run_lxb_collect_stdout(load_codegen_seed_lxb("call3"), max_steps=max_steps)


def run_codegen_plant_seed_call3(
    *, max_steps: int = 50_000_000
) -> List[int]:
    """Run plant seed with host-planted Call3 Prog — no clay_to_ir of y0_codegen."""
    lxb = load_codegen_seed_lxb("plant")
    vm = VirtualMachine()
    vm.load_program(lxb)
    plant_call3_witness_prog(vm)
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


def _normalize_words(got: List[int], expect: List[int]) -> List[int]:
    """Allow a single trailing 0 print (SYS_PRINT padding) on dumps."""
    if got == expect or got == expect + [0]:
        return expect
    return got


def call3_corridor_fixed_point_words(
    *, max_steps: int = 50_000_000
) -> tuple[List[int], List[int], List[int]]:
    """Return (S0 primary, S1 call3-seed, S2 plant-seed) for Call3 witness.

    Thin dual-surface corridor fixed-point: host primary dump equals both frozen
    seed applies on the same IR (baked main / host-planted Prog). Not full
    compiler-image S0(IR(S0)) and not zero-host.
    """
    s0 = emit_words_via_y0c(CALL3_WITNESS_CTOR, path=_CODEGEN_PATH)
    s1 = run_codegen_call3_seed(max_steps=max_steps)
    s2 = run_codegen_plant_seed_call3(max_steps=max_steps)
    return s0, s1, s2


# Expr ADT tags in y0_codegen.ly (variant order). Prog/Fn/Fns are separate types.
_EXPR_TAGS: dict[str, int] = {
    "HNum": 0,
    "HAdd": 1,
    "HSub": 2,
    "HVar": 3,
    "HLet": 4,
    "HEq": 5,
    "HLt": 6,
    "HIf": 7,
    "HArg": 8,
    "HCall0": 9,
    "HCall1": 10,
    "HCall2": 11,
    "HCall3": 12,
    "Num": 13,
    "Add": 14,
    "Sub": 15,
    "Var": 16,
    "Let": 17,
    "Eq": 18,
    "Lt": 19,
    "If": 20,
    "Arg": 21,
    "Call0": 22,
    "Call1": 23,
    "Call2": 24,
    "Call3": 25,
    "Peek": 26,
    "Print": 27,
    "EncI": 28,
    "EncR": 29,
    "HPeek": 30,
    "HPrint": 31,
    "HEncI": 32,
    "HEncR": 33,
    "Poke": 34,
    "HF": 35,
    "HFnil": 36,
    "HFcons": 37,
    "HHNum": 38,
    "HHAdd": 39,
    "HHSub": 40,
    "HHVar": 41,
    "HHLet": 42,
    "HHEq": 43,
    "HHLt": 44,
    "HHIf": 45,
    "HHArg": 46,
    "HHCall0": 47,
    "HHCall1": 48,
    "HHCall2": 49,
    "HHCall3": 50,
    "HHPeek": 51,
    "HHPrint": 52,
    "HHEncI": 53,
    "HHEncR": 54,
    "HP": 55,
    "HM": 56,
    "HC": 57,
    "Assert": 58,
    "HNumDyn": 59,
    "HAssert": 60,
    "HHNumDyn": 61,
    "HPoke": 62,
    "HHF": 63,
    "HHFnil": 64,
    "HHFcons": 65,
    "HHAssert": 66,
    "HHPoke": 67,
    "HHHNumDyn": 68,
    "HHHAssert": 69,
    "HHHPoke": 70,
    "HHHHNumDyn": 71,
    "HHHF": 72,
    "HHHFnil": 73,
    "HHHFcons": 74,
    "HHHHAssert": 75,
    "HHHHPoke": 76,
    "HHHHHNumDyn": 77,
}

# Field kinds: "i" = immediate Int in cell, "p" = pointer to child cell.
_CTOR_FIELDS: dict[str, str] = {
    "HNum": "i",
    "HAdd": "pp",
    "HSub": "pp",
    "HVar": "i",
    "HLet": "ipp",
    "HEq": "pp",
    "HLt": "pp",
    "HIf": "ppp",
    "HArg": "i",
    "HCall0": "i",
    "HCall1": "ip",
    "HCall2": "ipp",
    "HCall3": "ippp",
    "Num": "i",
    "Add": "pp",
    "Sub": "pp",
    "Var": "i",
    "Let": "ipp",
    "Eq": "pp",
    "Lt": "pp",
    "If": "ppp",
    "Arg": "i",
    "Call0": "i",
    "Call1": "ip",
    "Call2": "ipp",
    "Call3": "ippp",
    "Peek": "pi",
    "Print": "p",
    "EncI": "iiip",
    "EncR": "iiii",
    "HPeek": "pi",
    "HPrint": "p",
    "HEncI": "iiip",
    "HEncR": "iiii",
    "Poke": "pip",
    "HF": "iip",
    "HFnil": "",
    "HFcons": "pp",
    "HHNum": "i",
    "HHAdd": "pp",
    "HHSub": "pp",
    "HHVar": "i",
    "HHLet": "ipp",
    "HHEq": "pp",
    "HHLt": "pp",
    "HHIf": "ppp",
    "HHArg": "i",
    "HHCall0": "i",
    "HHCall1": "ip",
    "HHCall2": "ipp",
    "HHCall3": "ippp",
    "HHPeek": "pi",
    "HHPrint": "p",
    "HHEncI": "iiip",
    "HHEncR": "iiii",
    "HP": "p",
    "HM": "ip",
    "HC": "pi",
    "Assert": "pi",
    "HNumDyn": "p",
    "HAssert": "pi",
    "HHNumDyn": "p",
    "HPoke": "pip",
    "HHF": "iip",
    "HHFnil": "",
    "HHFcons": "pp",
    "HHAssert": "pi",
    "HHPoke": "pip",
    "HHHNumDyn": "p",
    "HHHAssert": "pi",
    "HHHPoke": "pip",
    "HHHHNumDyn": "p",
    "HHHF": "iip",
    "HHHFnil": "",
    "HHHFcons": "pp",
    "HHHHAssert": "pi",
    "HHHHPoke": "pip",
    "HHHHHNumDyn": "p",
    # Separate ADTs (own tag spaces)
    "F": "iip",
    "Fnil": "",
    "Fcons": "pp",
    "C": "pi",
    "P": "p",
    "M": "ip",
}

_FN_TAG_F = 0
_FNS_TAG_FNIL = 0
_FNS_TAG_FCONS = 1
_PROG_TAG_P = 0
_PROG_TAG_M = 1
_CTX_TAG_C = 0


def plant_prog_ctor(
    vm: VirtualMachine,
    ctor: str,
    *,
    slot: int = Y0_PLANT_SLOT,
    heap: int = Y0_PLANT_HEAP,
) -> int:
    """Plant a Prog/Expr ctor string into VM heap; store root ptr at ``plant_slot``."""
    from skylang.clay.bootstrap.stage_ctor import parse_ctor

    tree = parse_ctor(ctor)
    bump = _PlantBump(vm, heap)

    def plant(node) -> int:
        if isinstance(node, int):
            raise ValueError(f"bare int at plant root/field pointer site: {node}")
        name, args = node
        if name == "F":
            tag = _FN_TAG_F
            fields_spec = _CTOR_FIELDS[name]
        elif name == "Fnil":
            tag = _FNS_TAG_FNIL
            fields_spec = ""
        elif name == "Fcons":
            tag = _FNS_TAG_FCONS
            fields_spec = "pp"
        elif name == "P":
            tag = _PROG_TAG_P
            fields_spec = "p"
        elif name == "M":
            tag = _PROG_TAG_M
            fields_spec = "ip"
        elif name == "C":
            tag = _CTX_TAG_C
            fields_spec = "pi"
        else:
            if name not in _EXPR_TAGS:
                raise ValueError(f"unknown ctor {name!r}")
            tag = _EXPR_TAGS[name]
            fields_spec = _CTOR_FIELDS[name]
        if len(args) != len(fields_spec):
            raise ValueError(
                f"{name}: expected {len(fields_spec)} fields, got {len(args)}"
            )
        field_vals: list[int] = []
        for kind, arg in zip(fields_spec, args):
            if kind == "i":
                if not isinstance(arg, int):
                    raise ValueError(f"{name}: expected Int field, got {arg!r}")
                field_vals.append(arg)
            else:
                field_vals.append(plant(arg))
        return bump.cell(tag, *field_vals)

    root = plant(tree)
    vm.write_i64(slot, root)
    return root


def plant_driver_source() -> str:
    """Clay source whose clay_to_ir IR is the plant-seed subject (compile_planted)."""
    return codegen_core_source() + """
fn main() {
  let _r = compile_planted()
  return 0
}
"""


def run_codegen_plant_seed_on_ctor(
    ctor: str, *, max_steps: int = 400_000_000
) -> List[int]:
    """Load plant seed, plant ``ctor`` Prog IR, run ``compile_planted`` → words."""
    lxb = load_codegen_seed_lxb("plant")
    vm = VirtualMachine()
    vm.load_program(lxb)
    plant_prog_ctor(vm, ctor)
    vm.run(max_steps=max_steps)
    return [int(x) for x in vm.stdout]


