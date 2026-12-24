"""Differential, LSP stdio, and benchmark tests for `skylang-core` / `skylang-native` (`v1.1-2`)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from skylang.kernel_e3.certificate import verify_proof_certificate
from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"

VALID_INDENT_SPEC = """\
import "helper.lx"

system WalletApp:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    require amount <= 1000 else "BIG_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amount
    Db.save(w)
"""

VALID_BRACE_SPEC = """\
system BoxApp {
  dof: 1
  entity Box {
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  }
  store Db: Relational<Box>

  contract Add(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 100 else reject("BAD_AMT")
      b = Db.get(Box, id) else reject("NF")
      ensure b.qty <= 10000 else reject("CAP")
      b.qty = b.qty + amount
      Db.save(b)
    }
  }
}
"""

BROKEN_SPEC = """\
system WalletApp:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract UnsafeDebit(id: UUID, amount: Quantity):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    w.balance = w.balance - amount
    Db.save(w)
"""


def _ensure_rust_native() -> Path:
    ext = ".exe" if os.name == "nt" else ""
    bin_path = ROOT / "rust" / "target" / "release" / f"skylang-native{ext}"
    if not bin_path.is_file():
        proc = subprocess.run(
            ["cargo", "build", "--release", "--manifest-path", str(RUST_MANIFEST), "--bin", "skylang-native"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
    assert bin_path.is_file()
    return bin_path


def _frame(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


def _read_msg(stream: Any) -> dict[str, Any]:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            raise EOFError("unexpected EOF reading native LSP header")
        s = line.decode("ascii", errors="replace").strip()
        if s == "":
            break
        if ":" in s:
            k, v = s.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    length = int(headers["content-length"])
    body = stream.read(length)
    assert len(body) == length
    return json.loads(body.decode("utf-8"))


def _read_until_id(stream: Any, req_id: int) -> dict[str, Any]:
    while True:
        msg = _read_msg(stream)
        if msg.get("id") == req_id:
            return msg


def _read_notification(stream: Any, method: str) -> dict[str, Any]:
    while True:
        msg = _read_msg(stream)
        if msg.get("method") == method:
            return msg


def test_skylang_core_only_depends_on_skylang_e3():
    cargo_toml = (ROOT / "rust" / "crates" / "skylang-core" / "Cargo.toml").read_text(encoding="utf-8")
    deps = [ln.strip() for ln in cargo_toml.split("[dependencies]", 1)[1].strip().splitlines() if ln.strip()]
    assert len(deps) == 1 and deps[0].startswith("skylang-e3 = {") and 'path = "../skylang-e3"' in deps[0], deps


def test_differential_e3_constructive_parity_python_vs_rust(tmp_path: Path):
    bin_path = _ensure_rust_native()
    (tmp_path / "helper.lx").write_text("# helper\n", encoding="utf-8")

    # 1. Valid Pythonic indent spec -> both pass; emitted cert verified by Python & Rust
    p_indent = tmp_path / "valid_indent.lx"
    p_indent.write_text(VALID_INDENT_SPEC, encoding="utf-8")
    cert_out = tmp_path / "native_cert.json"

    py_ok = compile_source(VALID_INDENT_SPEC, source_dir=tmp_path, run_surfaces=False, no_z3=True)
    rs_ok_proc = subprocess.run(
        [str(bin_path), "check", str(p_indent), "--json", "--emit-cert", str(cert_out)],
        capture_output=True,
        text=True,
    )
    assert rs_ok_proc.returncode == 0, rs_ok_proc.stderr + rs_ok_proc.stdout
    rs_ok = json.loads(rs_ok_proc.stdout)
    assert py_ok.halted is False and rs_ok["passed"] is True
    assert cert_out.is_file()
    py_cert_chk = verify_proof_certificate(json.loads(cert_out.read_text(encoding="utf-8")), require_no_oracle=True)
    assert py_cert_chk.ok is True

    # 2. Valid brace spec -> both pass
    p_brace = tmp_path / "valid_brace.lx"
    p_brace.write_text(VALID_BRACE_SPEC, encoding="utf-8")
    py_b = compile_source(VALID_BRACE_SPEC, run_surfaces=False, no_z3=True)
    rs_b_proc = subprocess.run([str(bin_path), "check", str(p_brace), "--json"], capture_output=True, text=True)
    assert py_b.halted is False and rs_b_proc.returncode == 0

    # 3. Broken invariant -> both fail closed
    p_bad = tmp_path / "bad.lx"
    p_bad.write_text(BROKEN_SPEC, encoding="utf-8")
    py_bad = compile_source(BROKEN_SPEC, run_surfaces=False, no_z3=True)
    rs_bad_proc = subprocess.run([str(bin_path), "check", str(p_bad), "--json"], capture_output=True, text=True)
    rs_bad = json.loads(rs_bad_proc.stdout)
    assert py_bad.halted is True and rs_bad_proc.returncode == 2 and rs_bad["passed"] is False

    # 4. Syntax error -> both emit LXP001
    p_syn = tmp_path / "syn.lx"
    p_syn.write_text("system Broken {\n  entity (\n}\n", encoding="utf-8")
    py_syn = compile_source("system Broken {\n  entity (\n}\n", run_surfaces=False, no_z3=True)
    rs_syn_proc = subprocess.run([str(bin_path), "check", str(p_syn), "--json"], capture_output=True, text=True)
    rs_syn = json.loads(rs_syn_proc.stdout)
    assert py_syn.halted is True and rs_syn_proc.returncode == 2
    assert any(d["code"] == "LXP001" for d in rs_syn["diagnostics"])


def test_native_rust_lsp_stdio_lifecycle(tmp_path: Path):
    bin_path = _ensure_rust_native()
    helper = tmp_path / "helper.lx"
    helper.write_text("# helper\n", encoding="utf-8")
    main_lx = tmp_path / "main.lx"
    main_lx.write_text(VALID_INDENT_SPEC, encoding="utf-8")
    uri = main_lx.resolve().as_uri()

    proc = subprocess.Popen(
        [str(bin_path), "lsp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write(
            _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}})
        )
        proc.stdin.flush()
        init = _read_until_id(proc.stdout, 1)
        assert init["result"]["serverInfo"]["name"] == "skylang-native-lsp"
        assert init["result"]["capabilities"]["hoverProvider"] is True

        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "initialized", "params": {}}))
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": uri, "text": VALID_INDENT_SPEC}},
                }
            )
        )
        proc.stdin.flush()
        diags_ok = _read_notification(proc.stdout, "textDocument/publishDiagnostics")
        assert diags_ok["params"]["diagnostics"] == []

        # hover on Credit (line 10, col 12)
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/hover",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 12}},
                }
            )
        )
        proc.stdin.flush()
        hov = _read_until_id(proc.stdout, 2)
        assert "Credit" in hov["result"]["contents"]["value"]

        # definition on import "helper.lx" (line 0, col 10)
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "textDocument/definition",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 0, "character": 10}},
                }
            )
        )
        proc.stdin.flush()
        defn = _read_until_id(proc.stdout, 3)
        assert defn["result"] and defn["result"][0]["uri"].lower().endswith("helper.lx")

        # documentSymbol
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "textDocument/documentSymbol",
                    "params": {"textDocument": {"uri": uri}},
                }
            )
        )
        proc.stdin.flush()
        syms = _read_until_id(proc.stdout, 4)
        assert syms["result"][0]["name"] == "WalletApp"

        # completion
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "textDocument/completion",
                    "params": {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 0}},
                }
            )
        )
        proc.stdin.flush()
        comp = _read_until_id(proc.stdout, 5)
        labels = {c["label"] for c in comp["result"]}
        assert {"contract", "Wallet", "Credit"} <= labels

        # didChange broken spec -> diagnostic published
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didChange",
                    "params": {"textDocument": {"uri": uri}, "contentChanges": [{"text": BROKEN_SPEC}]},
                }
            )
        )
        proc.stdin.flush()
        bad_note = _read_notification(proc.stdout, "textDocument/publishDiagnostics")
        assert len(bad_note["params"]["diagnostics"]) >= 1

        proc.stdin.write(_frame({"jsonrpc": "2.0", "id": 6, "method": "shutdown", "params": None}))
        proc.stdin.flush()
        _read_until_id(proc.stdout, 6)
        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "exit", "params": None}))
        proc.stdin.flush()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_native_bench_subcommand(tmp_path: Path):
    bin_path = _ensure_rust_native()
    (tmp_path / "helper.lx").write_text("# h\n", encoding="utf-8")
    p = tmp_path / "bench.lx"
    p.write_text(VALID_INDENT_SPEC, encoding="utf-8")
    proc = subprocess.run(
        [str(bin_path), "bench", str(p), "--iterations", "5", "--json"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    stats = json.loads(proc.stdout)
    assert stats["iterations"] == 5
    assert stats["median_ms"] >= 0.0


def test_native_multifile_project_check_and_errors(tmp_path: Path):
    bin_path = _ensure_rust_native()
    proj = tmp_path / "wallet_proj"
    proj.mkdir()
    (proj / "entities.lx").write_text(
        """system MultiWallet:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>
""",
        encoding="utf-8",
    )
    (proj / "main.lx").write_text(
        """import "./entities.lx"

system MultiWallet:
  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 1000 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance += amount
    Db.save(w)
""",
        encoding="utf-8",
    )
    cert_out = tmp_path / "project_cert.json"
    proc = subprocess.run(
        [str(bin_path), "check", str(proj), "--json", "--emit-cert", str(cert_out)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    rep = json.loads(proc.stdout)
    assert rep["passed"] is True
    assert rep["halted"] is False
    assert cert_out.is_file()
    chk = verify_proof_certificate(
        json.loads(cert_out.read_text(encoding="utf-8")),
        require_no_oracle=True,
    )
    assert chk.ok is True, chk.reason

    # Missing import -> LXP001
    miss = tmp_path / "missing"
    miss.mkdir()
    (miss / "main.lx").write_text('import "./ghost.lx"\nsystem S { entity E { id: UUID } }', encoding="utf-8")
    p_miss = subprocess.run([str(bin_path), "check", str(miss), "--json"], capture_output=True, text=True)
    assert p_miss.returncode == 2
    assert any(d["code"] == "LXP001" for d in json.loads(p_miss.stdout)["diagnostics"])

    # Cyclic import -> LXP001
    cyc = tmp_path / "cycle"
    cyc.mkdir()
    (cyc / "a.lx").write_text('import "./b.lx"\nsystem S { entity E { id: UUID } }', encoding="utf-8")
    (cyc / "b.lx").write_text('import "./a.lx"\nsystem S { store Db: Relational<E> }', encoding="utf-8")
    p_cyc = subprocess.run([str(bin_path), "check", str(cyc / "a.lx"), "--json"], capture_output=True, text=True)
    assert p_cyc.returncode == 2
    assert any(d["code"] == "LXP001" for d in json.loads(p_cyc.stdout)["diagnostics"])

    # Duplicate entity across modules -> LXR001
    dup = tmp_path / "dup"
    dup.mkdir()
    (dup / "a.lx").write_text("system S { entity E { id: UUID } }", encoding="utf-8")
    (dup / "main.lx").write_text('import "./a.lx"\nsystem S { entity E { id: UUID } }', encoding="utf-8")
    p_dup = subprocess.run([str(bin_path), "check", str(dup), "--json"], capture_output=True, text=True)
    assert p_dup.returncode == 2
    assert any(d["code"] == "LXR001" for d in json.loads(p_dup.stdout)["diagnostics"])


def test_native_lsp_multifile_cross_file_hover_definition_and_live_refresh(tmp_path: Path):
    bin_path = _ensure_rust_native()
    entities_src = """system MultiApp:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>
"""
    main_src = """import "./entities.lx"

system MultiApp:
  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 1000 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance += amount
    Db.save(w)
"""
    entities_lx = tmp_path / "entities.lx"
    entities_lx.write_text(entities_src, encoding="utf-8")
    main_lx = tmp_path / "main.lx"
    main_lx.write_text(main_src, encoding="utf-8")
    main_uri = main_lx.resolve().as_uri()
    ent_uri = entities_lx.resolve().as_uri()

    proc = subprocess.Popen(
        [str(bin_path), "lsp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write(
            _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}})
        )
        proc.stdin.flush()
        _read_until_id(proc.stdout, 1)
        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "initialized", "params": {}}))

        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": main_uri, "text": main_src}},
                }
            )
        )
        proc.stdin.flush()
        main_diags = _read_notification(proc.stdout, "textDocument/publishDiagnostics")
        assert main_diags["params"]["diagnostics"] == []

        # Hover on imported `Wallet` inside `w = Db.get(Wallet, id)` (line index 6, character 16)
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/hover",
                    "params": {"textDocument": {"uri": main_uri}, "position": {"line": 6, "character": 16}},
                }
            )
        )
        proc.stdin.flush()
        hov = _read_until_id(proc.stdout, 2)
        assert "Wallet" in hov["result"]["contents"]["value"]
        assert "entities.lx" in hov["result"]["contents"]["value"]

        # Go-to-definition on imported `Wallet` jumps to entities.lx
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "textDocument/definition",
                    "params": {"textDocument": {"uri": main_uri}, "position": {"line": 6, "character": 16}},
                }
            )
        )
        proc.stdin.flush()
        defn = _read_until_id(proc.stdout, 3)
        assert defn["result"] and defn["result"][0]["uri"].lower().endswith("entities.lx")
        assert defn["result"][0]["range"]["start"]["line"] == 2  # `  entity Wallet:` on 0-based line 2

        # Unsaved didChange on entities.lx breaking `Wallet` -> main.lx diagnostics refresh live
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": ent_uri, "text": entities_src}},
                }
            )
        )
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didChange",
                    "params": {
                        "textDocument": {"uri": ent_uri},
                        "contentChanges": [{"text": entities_src.replace("balance >= 0", "balance >= 9999999")}],
                    },
                }
            )
        )
        proc.stdin.flush()
        # Drain notifications until we observe main_uri re-published with non-empty diagnostics
        saw_refreshed_error = False
        for _ in range(5):
            note = _read_notification(proc.stdout, "textDocument/publishDiagnostics")
            if note["params"]["uri"] == main_uri and note["params"]["diagnostics"]:
                saw_refreshed_error = True
                break
        assert saw_refreshed_error, "expected live refresh of importing main.lx diagnostics"

        proc.stdin.write(_frame({"jsonrpc": "2.0", "id": 4, "method": "shutdown", "params": None}))
        proc.stdin.flush()
        _read_until_id(proc.stdout, 4)
        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "exit", "params": None}))
        proc.stdin.flush()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_native_parse_typescript_fabric(tmp_path: Path) -> None:
    entry = tmp_path / "main.lx"
    entry.write_text(
        'system Payouts {\n'
        '  fabric Payments (typescript) from "./payments.ts" manifest "./package.json" {\n'
        '    effect fn charge(payoutId: UUID, amount: Currency(USD)) -> String\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )
    parsed = subprocess.run(
        [str(_ensure_rust_native()), "parse", str(entry), "--json"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert parsed.returncode == 0, parsed.stderr + parsed.stdout
    assert json.loads(parsed.stdout)["systems"][0]["fabrics"] == ["Payments"]


def test_native_lxe303_boundaries_and_allocverify_parse() -> None:
    native_bin = _ensure_rust_native()
    allowed_prefixes = ("query `", "relation `", "migration `transition ", "seam `")
    for path in sorted((ROOT / "examples").rglob("*.lx")):
        proc = subprocess.run(
            [str(native_bin), "check", str(path), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        data = json.loads(proc.stdout)
        for diag in data.get("diagnostics", []):
            if diag.get("code") != "LXE303":
                continue
            msg = diag.get("message", "")
            assert not any(tok in msg for tok in ("`stream`", "`fabrics`", "`stitch`")), (path, msg)
            assert msg.startswith(allowed_prefixes), f"Unexpected LXE303 in {path}: {msg}"

    av_main = ROOT / "benchmarks" / "allocverify" / "reference" / "skylang_allocverify" / "main.lx"
    if av_main.is_file():
        parsed = subprocess.run(
            [str(native_bin), "parse", str(av_main), "--project", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert parsed.returncode == 0, parsed.stderr + parsed.stdout
        pdata = json.loads(parsed.stdout)
        assert "error" not in pdata, pdata
        checked = subprocess.run(
            [str(native_bin), "check", str(av_main), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        cdata = json.loads(checked.stdout)
        assert cdata["passed"] is False and cdata["halted"] is True
