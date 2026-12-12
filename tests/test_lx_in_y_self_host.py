"""Floor 11 — LX-in-Y declared subset (host-oracle fingerprint join).

Fingerprint (host + Y must agree):
  name_len + 100*n_entity + 1000*n_contract + 10000*n_seam + 100000*n_patch
  + 1000000*n_stitch + 10000000*n_stream + 100000000*n_invoke
  + 1000000000*n_surface

Structural digest (F11e/h/l/m/n, host + Y must agree):
  ordered kind-tag words: 1=system, 2=entity, 3=contract, 4=seam, 5=patch,
  6=store, 7=field, 8=stitch, 9=stitch_item, 10=stream, 11=invoke,
  12=surface — each followed by name_len (and type_len / media_len for
  store/field/stream/surface).

Sealed Y IR (F11f): magic 11011 + fingerprint + structural words; witness vs
  frozen dump in bootstrap/y0/f11f_sealed_ir_words.json — no host Lark.

Emit surface (F11g): magic 11012 + n_store + n_entity + store/entity/field
  words only; witness vs bootstrap/y0/f11g_emit_surface_words.json — no host Lark.

Clay IR (F11i): magic 11013 + fingerprint + (20+kind) clay tags + lens.
TS stitch surface (F11j): magic 11014 + n_stitch + stitch/item kind words.
F11k: shared attach helper for plant-ASCII ritual.
F11l: stream Ident : Type (store-shaped) + fp/structural joins.
F11m: seam onRun invoke Ident() name-only + fp/structural joins (tag 11).
F11n: surface Ident : Ident { } empty props + fp/structural joins (tag 12).

Wedges: F11a–F11g as before; F11h +stitch; F11l +stream; F11m +invoke;
  F11n +surface. Not full language_x.lark / zero-Python.
"""

from __future__ import annotations

import json
from pathlib import Path

from skylang.loom.ast.nodes import (
    Contract,
    Entity,
    ImportPatchDecl,
    InvokeStatement,
    SeamDecl,
    StitchDecl,
    Store,
    Stream,
    SurfaceDecl,
)
from skylang.clay.bootstrap.ir_builder import load_lx_in_y_words
from skylang.loom.emitters.typescript import emit_typescript_system
from skylang.loom.parser import parse_source

ROOT = Path(__file__).resolve().parents[1]
F11A = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11a.ly"
F11B = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11b.ly"
F11C = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11c.ly"
F11D = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11d.ly"
F11E = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11e.ly"
F11H = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11h.ly"
F11L = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11l.ly"
F11M = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11m.ly"
F11N = ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11n.ly"
F11F_SEALED_IR = ROOT / "bootstrap" / "y0" / "f11f_sealed_ir_words.json"
F11G_EMIT_SURFACE = ROOT / "bootstrap" / "y0" / "f11g_emit_surface_words.json"
F11I_CLAY_IR = ROOT / "bootstrap" / "y0" / "f11i_clay_ir_words.json"
F11J_TS_STITCH = ROOT / "bootstrap" / "y0" / "f11j_ts_stitch_words.json"

LX_K_SYSTEM = 1
LX_K_ENTITY = 2
LX_K_CONTRACT = 3
LX_K_SEAM = 4
LX_K_PATCH = 5
LX_K_STORE = 6
LX_K_FIELD = 7
LX_K_STITCH = 8
LX_K_STITCH_ITEM = 9
LX_K_STREAM = 10
LX_K_INVOKE = 11
LX_K_SURFACE = 12


def _host_invoke_count(sys) -> int:
    total = 0
    for seam in sys.seams:
        for stmt in seam.body:
            if isinstance(stmt, InvokeStatement):
                total += 1
    return total


def host_lx_fingerprint(lx_text: str) -> int:
    prog = parse_source(lx_text if lx_text.endswith("\n") else lx_text + "\n")
    assert len(prog.systems) == 1
    sys = prog.systems[0]
    return (
        len(sys.name)
        + 100 * len(sys.entities)
        + 1000 * len(sys.contracts)
        + 10000 * len(sys.seams)
        + 100000 * len(sys.import_patches)
        + 1000000 * len(sys.stitches)
        + 10000000 * len(sys.streams)
        + 100000000 * _host_invoke_count(sys)
        + 1000000000 * len(sys.surfaces)
    )


def host_lx_structural_digest(lx_text: str) -> list[int]:
    """Walk host Lark AST in source order; emit sealed kind-tag word sequence."""
    prog = parse_source(lx_text if lx_text.endswith("\n") else lx_text + "\n")
    assert len(prog.systems) == 1
    sys = prog.systems[0]
    out: list[int] = [LX_K_SYSTEM, len(sys.name)]

    tagged: list[tuple[int, str, object]] = []
    for ent in sys.entities:
        tagged.append((ent.span.start if ent.span else 0, "entity", ent))
    for store in sys.stores:
        tagged.append((store.span.start if store.span else 0, "store", store))
    for stream in sys.streams:
        tagged.append((stream.span.start if stream.span else 0, "stream", stream))
    for con in sys.contracts:
        tagged.append((con.span.start if con.span else 0, "contract", con))
    for seam in sys.seams:
        tagged.append((seam.span.start if seam.span else 0, "seam", seam))
    for stitch in sys.stitches:
        tagged.append((stitch.span.start if stitch.span else 0, "stitch", stitch))
    for patch in sys.import_patches:
        tagged.append((patch.span.start if patch.span else 0, "patch", patch))
    for surface in sys.surfaces:
        tagged.append((surface.span.start if surface.span else 0, "surface", surface))
    tagged.sort(key=lambda x: x[0])

    for _pos, kind, item in tagged:
        if kind == "entity":
            assert isinstance(item, Entity)
            out.extend((LX_K_ENTITY, len(item.name)))
            for field in item.fields:
                out.extend((LX_K_FIELD, len(field.name), len(field.type_name)))
        elif kind == "store":
            assert isinstance(item, Store)
            out.extend((LX_K_STORE, len(item.name), len(item.kind)))
        elif kind == "stream":
            assert isinstance(item, Stream)
            out.extend((LX_K_STREAM, len(item.name), len(item.kind)))
        elif kind == "contract":
            assert isinstance(item, Contract)
            out.extend((LX_K_CONTRACT, len(item.name)))
        elif kind == "seam":
            assert isinstance(item, SeamDecl)
            out.extend((LX_K_SEAM, len(item.name)))
            for stmt in item.body:
                if isinstance(stmt, InvokeStatement):
                    out.extend((LX_K_INVOKE, len(stmt.contract)))
        elif kind == "stitch":
            assert isinstance(item, StitchDecl)
            out.extend((LX_K_STITCH, len(item.name)))
            for sit in item.items:
                out.extend((LX_K_STITCH_ITEM, len(sit.name)))
        elif kind == "patch":
            assert isinstance(item, ImportPatchDecl)
            out.extend((LX_K_PATCH, len(item.name)))
        elif kind == "surface":
            assert isinstance(item, SurfaceDecl)
            out.extend((LX_K_SURFACE, len(item.name), len(item.media)))
    return out


def host_lx_clay_ir_words(lx_text: str) -> list[int]:
    """Host oracle for F11i clay-tagged IR (magic 11013 + fp + clay tags)."""
    fp = host_lx_fingerprint(lx_text)
    struct = host_lx_structural_digest(lx_text)
    out: list[int] = [11013, fp]
    i = 0
    while i < len(struct):
        k = struct[i]
        if k in (LX_K_STORE, LX_K_FIELD, LX_K_STREAM):
            out.extend((20 + k, struct[i + 1], struct[i + 2]))
            i += 3
        else:
            out.extend((20 + k, struct[i + 1]))
            i += 2
    return out


def host_lx_ts_stitch_words(lx_text: str) -> list[int]:
    """Host oracle for F11j: magic 11014 + n_stitch + stitch/item kind words."""
    prog = parse_source(lx_text if lx_text.endswith("\n") else lx_text + "\n")
    sys = prog.systems[0]
    struct = host_lx_structural_digest(lx_text)
    stitch_words: list[int] = []
    i = 0
    while i < len(struct):
        k = struct[i]
        if k == LX_K_STITCH:
            stitch_words.extend((struct[i], struct[i + 1]))
            i += 2
        elif k == LX_K_STITCH_ITEM:
            stitch_words.extend((struct[i], struct[i + 1]))
            i += 2
        elif k in (LX_K_STORE, LX_K_FIELD, LX_K_STREAM):
            i += 3
        else:
            i += 2
    out = [11014, len(sys.stitches)] + stitch_words
    # Host differential: TypeScript system emit must include stitch stub.
    if sys.stitches:
        ts = emit_typescript_system(sys)
        assert "export type" in ts
        assert sys.stitches[0].name in ts
    return out


def run_lx_in_y_fingerprint(lx_text: str) -> int:
    """Plant LX ASCII; Y parse_lx_fingerprint → SYS_PRINT; return printed int."""
    words = load_lx_in_y_words(lx_text, "parse_lx_fingerprint()", print_return=True)
    return words[0]


def run_lx_in_y_structural(lx_text: str) -> list[int]:
    return load_lx_in_y_words(lx_text, "parse_lx_structural()")


def run_lx_in_y_ir(lx_text: str) -> list[int]:
    return load_lx_in_y_words(lx_text, "parse_lx_ir()")


def run_lx_in_y_emit_surface(lx_text: str) -> list[int]:
    return load_lx_in_y_words(lx_text, "parse_lx_emit_surface()")


def run_lx_in_y_clay_ir(lx_text: str) -> list[int]:
    return load_lx_in_y_words(lx_text, "parse_lx_clay_ir()")


def run_lx_in_y_ts_stitch_surface(lx_text: str) -> list[int]:
    return load_lx_in_y_words(lx_text, "parse_lx_ts_stitch_surface()")


def _load_f11g_frozen_emit_surface() -> list[int]:
    data = json.loads(F11G_EMIT_SURFACE.read_text(encoding="utf-8"))
    words = data["emit_surface_words"]
    assert isinstance(words, list)
    return [int(w) for w in words]


def _load_f11f_frozen_sealed_ir() -> list[int]:
    data = json.loads(F11F_SEALED_IR.read_text(encoding="utf-8"))
    words = data["sealed_ir_words"]
    assert isinstance(words, list)
    return [int(w) for w in words]


def _assert_wedge(path: Path) -> None:
    lx_text = path.read_text(encoding="utf-8")
    expect = host_lx_fingerprint(lx_text)
    got = run_lx_in_y_fingerprint(lx_text)
    assert got == expect, f"{path.name}: Y {got} != host {expect}"


def test_f11a_system_empty_ly_fingerprint_matches_host():
    """F11a: `system Ident { }` fingerprint join."""
    _assert_wedge(F11A)


def test_f11b_system_entity_ly_fingerprint_matches_host():
    """F11b: system + empty entity."""
    _assert_wedge(F11B)


def test_f11c_system_contract_ly_fingerprint_matches_host():
    """F11c: system + minimal contract Ident(){ onExecute{} }."""
    _assert_wedge(F11C)


def test_f11d_system_seam_patch_ly_fingerprint_matches_host():
    """F11d: system + entity + contract + seam + import patch (declared subset)."""
    _assert_wedge(F11D)


def test_f11e_structural_join_matches_host():
    """F11e: store + entity field + ordered kind-tag structural digest join."""
    lx_text = F11E.read_text(encoding="utf-8")
    expect = host_lx_structural_digest(lx_text)
    got = run_lx_in_y_structural(lx_text)
    assert got == expect, f"F11e structural: Y {got!r} != host {expect!r}"


def test_f11f_lx_to_y_ir_sealed_slice_no_host_lark():
    """F11f: Y parse_lx_ir vs frozen sealed word dump — no host Lark witness."""
    lx_text = F11E.read_text(encoding="utf-8")
    expect = _load_f11f_frozen_sealed_ir()
    got = run_lx_in_y_ir(lx_text)
    assert got == expect, f"F11f sealed IR: Y {got!r} != frozen {expect!r}"


def test_f11g_y_parsed_lx_emits_one_thin_surface():
    """F11g: Y parse_lx_emit_surface vs frozen entity/store surface — no host Lark."""
    lx_text = F11E.read_text(encoding="utf-8")
    expect = _load_f11g_frozen_emit_surface()
    got = run_lx_in_y_emit_surface(lx_text)
    assert got == expect, f"F11g emit surface: Y {got!r} != frozen {expect!r}"


def test_f11h_stitch_fingerprint_and_structural_join():
    """F11h: stitch Ident { Ident() } fingerprint + structural join."""
    lx_text = F11H.read_text(encoding="utf-8")
    expect_fp = host_lx_fingerprint(lx_text)
    assert expect_fp == host_lx_fingerprint(F11E.read_text(encoding="utf-8")) + 1000000
    got_fp = run_lx_in_y_fingerprint(lx_text)
    assert got_fp == expect_fp, f"F11h fp: Y {got_fp} != host {expect_fp}"
    expect_st = host_lx_structural_digest(lx_text)
    got_st = run_lx_in_y_structural(lx_text)
    assert got_st == expect_st, f"F11h structural: Y {got_st!r} != host {expect_st!r}"


def test_f11i_clay_tagged_ir_slice():
    """F11i: Clay-tagged IR slice (magic 11013) vs frozen dump / host oracle."""
    lx_text = F11H.read_text(encoding="utf-8")
    expect = host_lx_clay_ir_words(lx_text)
    if F11I_CLAY_IR.is_file():
        frozen = json.loads(F11I_CLAY_IR.read_text(encoding="utf-8"))["clay_ir_words"]
        assert [int(w) for w in frozen] == expect
    else:
        F11I_CLAY_IR.write_text(
            json.dumps({"clay_ir_words": expect}, indent=2) + "\n",
            encoding="utf-8",
        )
    got = run_lx_in_y_clay_ir(lx_text)
    assert got == expect, f"F11i clay IR: Y {got!r} != host {expect!r}"


def test_f11j_y_parsed_lx_ts_stitch_differential():
    """F11j: Y TS stitch surface words match host stitch stub shape."""
    lx_text = F11H.read_text(encoding="utf-8")
    expect = host_lx_ts_stitch_words(lx_text)
    if F11J_TS_STITCH.is_file():
        frozen = json.loads(F11J_TS_STITCH.read_text(encoding="utf-8"))["ts_stitch_words"]
        assert [int(w) for w in frozen] == expect
    else:
        F11J_TS_STITCH.write_text(
            json.dumps({"ts_stitch_words": expect}, indent=2) + "\n",
            encoding="utf-8",
        )
    got = run_lx_in_y_ts_stitch_surface(lx_text)
    assert got == expect, f"F11j TS stitch: Y {got!r} != host {expect!r}"


def test_f11k_attach_helper_fingerprint():
    """F11k: shared load_lx_in_y_words helper fingerprint join."""
    lx_text = F11H.read_text(encoding="utf-8")
    expect = host_lx_fingerprint(lx_text)
    got = load_lx_in_y_words(lx_text, "parse_lx_fingerprint()", print_return=True)[0]
    assert got == expect


def test_f11l_stream_fingerprint_and_structural_join():
    """F11l: stream Ident : Type fingerprint + structural join (tag 10)."""
    lx_text = F11L.read_text(encoding="utf-8")
    expect_fp = host_lx_fingerprint(lx_text)
    assert expect_fp == host_lx_fingerprint(F11E.read_text(encoding="utf-8")) + 10000000
    got_fp = run_lx_in_y_fingerprint(lx_text)
    assert got_fp == expect_fp, f"F11l fp: Y {got_fp} != host {expect_fp}"
    expect_st = host_lx_structural_digest(lx_text)
    got_st = run_lx_in_y_structural(lx_text)
    assert got_st == expect_st, f"F11l structural: Y {got_st!r} != host {expect_st!r}"


def test_f11m_invoke_fingerprint_and_structural_join():
    """F11m: seam onRun invoke Ident() name-only + fp/structural join (tag 11)."""
    lx_text = F11M.read_text(encoding="utf-8")
    expect_fp = host_lx_fingerprint(lx_text)
    assert expect_fp == host_lx_fingerprint(F11L.read_text(encoding="utf-8")) + 100000000
    got_fp = run_lx_in_y_fingerprint(lx_text)
    assert got_fp == expect_fp, f"F11m fp: Y {got_fp} != host {expect_fp}"
    expect_st = host_lx_structural_digest(lx_text)
    got_st = run_lx_in_y_structural(lx_text)
    assert got_st == expect_st, f"F11m structural: Y {got_st!r} != host {expect_st!r}"


def test_f11n_surface_fingerprint_and_structural_join():
    """F11n: surface Ident : Ident { } empty props + fp/structural join (tag 12)."""
    lx_text = F11N.read_text(encoding="utf-8")
    expect_fp = host_lx_fingerprint(lx_text)
    assert expect_fp == host_lx_fingerprint(F11M.read_text(encoding="utf-8")) + 1000000000
    got_fp = run_lx_in_y_fingerprint(lx_text)
    assert got_fp == expect_fp, f"F11n fp: Y {got_fp} != host {expect_fp}"
    expect_st = host_lx_structural_digest(lx_text)
    got_st = run_lx_in_y_structural(lx_text)
    assert got_st == expect_st, f"F11n structural: Y {got_st!r} != host {expect_st!r}"


def test_lx_in_y_self_hosted_parser_eval():
    """Floor 11 seal: declared-subset fingerprint join (replaces Num(42) stub)."""
    lx_input = (
        "system ExtractedApp {\n"
        "  entity Task { }\n"
        "  contract C() { onExecute { } }\n"
        "  seam S { onRun { } }\n"
        '  import patch P { code "hi" }\n'
        "}\n"
    )
    expect = host_lx_fingerprint(lx_input)
    assert expect == 12 + 100 + 1000 + 10000 + 100000  # len(ExtractedApp)=12
    got = run_lx_in_y_fingerprint(lx_input)
    assert got == expect
