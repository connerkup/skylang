"""Honesty lock for the product TCB MVP spec.

Locks: spec exists; names the triad; names E3; names fixture paths;
refuses Z3 / Python LXBVM as product TCB; canned emit ≠ produce;
G2 Call2; W compiles (not only runs). W landed for sealed mvp;
not full host retirement / full Lark.
See docs/TCB_MVP.md.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "TCB_MVP.md"
IDENTITY = ROOT / "docs" / "SKYLANG_STACK_IDENTITY.md"
ROADMAP = ROOT / "docs" / "ROADMAP.md"
FULL = ROOT / "docs" / "FULL_ROADMAP_TO_HOST_RETIREMENT.md"
AGENTS = ROOT / "AGENTS.md"


def _spec() -> str:
    assert SPEC.is_file(), "docs/TCB_MVP.md must exist"
    return SPEC.read_text(encoding="utf-8")


def test_tcb_mvp_spec_exists_and_w_landed():
    text = _spec()
    assert "Product TCB MVP" in text
    assert "**W landed**" in text
    assert "This spec ≠ Clay→ELF landed as *full* host AOT retirement" in text
    assert "A–F landed ≠ TCB MVP witnessed" in text
    assert "W sealed-mvp compile ≠ full Loom grammar" in text


def test_tcb_mvp_spec_names_the_triad():
    text = _spec()
    assert "Loom → Forge → Clay → machine" in text
    assert "mvp.lx (Loom)" in text
    assert "mvp.z (Forge)" in text
    assert "Y0 trees (Clay)" in text
    assert "tiny kernel" in text


def test_tcb_mvp_spec_names_e3():
    text = _spec()
    assert "(**E3**)" in text or "**E3**" in text
    assert "by construction" in text
    assert "Mouth E — E3 locked" in text
    assert "does not `import z3`" in text or "does not import z3" in text


def test_tcb_mvp_spec_names_fixture_paths():
    text = _spec()
    assert "bootstrap/y0/mvp/mvp.lx" in text
    assert "bootstrap/y0/mvp/mvp.z" in text
    assert "kernel/hret2_run" in text
    assert "eval **42**" in text or "eval 42" in text


def test_tcb_mvp_spec_refuses_z3_and_lxbvm_as_product_tcb():
    text = _spec()
    assert "Out of the MVP TCB" in text
    assert "Python LXBVM as executor" in text
    assert "Z3 / certificates / foreign solver" in text
    assert "N3-complete LXB AOT-in-Y as a product goal" in text
    assert "Internal LXB encoding ≠ product LXBVM" in text
    assert "no** `import z3`" in text or "no `import z3`" in text
    assert "no** Python LXBVM" in text or "no Python LXBVM" in text
    assert "host scaffolds" in text.lower()
    assert "Z3-in-Y" in text
    assert "full Lark" in text or "language_x.lark" in text


def test_tcb_mvp_canned_emit_is_not_produce():
    text = _spec()
    assert "canned emit ≠ produce" in text or "Canned emit ≠ produce" in text
    assert "lx_clay_emit" in text
    assert "z_clay_emit" in text
    assert "shape-gate + canned n1d" in text
    assert "**G0**" in text
    assert "**G1**" in text
    assert "fast_add" in text


def test_tcb_mvp_g2_is_call2_machine_bearing():
    text = _spec()
    assert "**G2**" in text
    assert "Call2" in text
    assert "fast_add(20, 22)" in text
    assert "G2 Call2 ≠ N3 LXB parity" in text


def test_tcb_mvp_w_compiles_not_only_runs():
    text = _spec()
    assert "**W**" in text or "W (TCB MVP witnessed)" in text
    assert "**compiles**" in text
    assert "F1 runs a prebuilt ELF ≠ W compiles" in text
    assert "no `VirtualMachine`" in text
    assert "no `parse_clay`" in text
    assert "Produce then peel" in text or "produce, then peel" in text


def test_tcb_mvp_living_maps_point_next_at_hold_densify():
    ident = IDENTITY.read_text(encoding="utf-8")
    assert "**Next:** hold densify" in ident
    assert "TCB_MVP.md" in ident
    assert "Z3-in-Y" in ident
    assert "LXBVM-in-Y" in ident
    assert "G2 Call2" in ident
    assert "compiles" in ident
    assert "**W**" in ident or "W sealed" in ident or "W**" in ident

    roadmap = ROADMAP.read_text(encoding="utf-8")
    assert "**Next:** hold densify" in roadmap or "hold densify" in roadmap
    assert "TCB_MVP.md" in roadmap
    assert "Call2" in roadmap or "G2" in roadmap
    assert "compiles" in roadmap
    assert "**W landed**" in roadmap or "W landed" in roadmap

    full = FULL.read_text(encoding="utf-8")
    assert "hold densify" in full
    assert "TCB_MVP.md" in full
    assert "not a replica of host Lark / Z3 / LXBVM" in full.lower() or "Not a host-stack replica" in full
    assert "Do not replay" in full or "not a replay" in full
    assert "W landed" in full or "tarball **compiles**" in full

    agents = AGENTS.read_text(encoding="utf-8")
    assert "**Next:** hold densify" in agents
    assert "docs/TCB_MVP.md" in agents
    assert "Do **not** replay" in agents or "Do not replay" in agents
