"""End-to-end verification of the 60-second interactive Demo scenarios against `skylang_wasm.wasm`."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"
WASM_PATH = ROOT / "rust" / "target" / "wasm32-unknown-unknown" / "release" / "skylang_wasm.wasm"
ACADEMY_DIR = ROOT / "academy"
DEMO_TS = ACADEMY_DIR / "src" / "demoScenarios.ts"
TSC_JS = ACADEMY_DIR / "node_modules" / "typescript" / "bin" / "tsc"
SITE_DEMO_JS = ROOT / "site" / "demo.js"


def _ensure_wasm() -> Path:
    if not WASM_PATH.is_file():
        proc = subprocess.run(
            [
                "cargo",
                "build",
                "--release",
                "--target",
                "wasm32-unknown-unknown",
                "--manifest-path",
                str(RUST_MANIFEST),
                "-p",
                "skylang-wasm",
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
    assert WASM_PATH.is_file()
    return WASM_PATH


def test_site_demo_js_syntax_and_clean_copy():
    assert SITE_DEMO_JS.is_file()
    text = SITE_DEMO_JS.read_text(encoding="utf-8")
    assert "\u2014" not in text
    node = shutil.which("node")
    assert node is not None
    proc = subprocess.run([node, "--check", str(SITE_DEMO_JS)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_academy_demo_scenarios_against_wasm(tmp_path: Path):
    assert DEMO_TS.is_file()
    assert TSC_JS.is_file(), f"Run `npm --prefix academy install` first ({TSC_JS} missing)"
    wasm_path = _ensure_wasm()
    node = shutil.which("node")
    assert node is not None

    compiled_dir = tmp_path / "compiled"
    compiled_dir.mkdir(parents=True, exist_ok=True)
    tsc_proc = subprocess.run(
        [
            node,
            str(TSC_JS),
            str(DEMO_TS),
            "--outDir",
            str(compiled_dir),
            "--module",
            "esnext",
            "--target",
            "es2022",
            "--moduleResolution",
            "bundler",
            "--skipLibCheck",
        ],
        capture_output=True,
        text=True,
    )
    assert tsc_proc.returncode == 0, tsc_proc.stderr + tsc_proc.stdout
    (compiled_dir / "package.json").write_text('{"type":"module"}\n', encoding="utf-8")

    demo_js = (compiled_dir / "demoScenarios.js").resolve().as_uri()
    runner = tmp_path / "verify_demo.mjs"
    runner.write_text(
        f"""
import fs from "node:fs";
import assert from "node:assert/strict";
import {{ DEMO_SCENARIOS, CHEAT_VACUOUS_SOURCE }} from {json.dumps(demo_js)};

const bytes = fs.readFileSync({json.dumps(wasm_path.resolve().as_posix())});
const {{ instance }} = await WebAssembly.instantiate(bytes, {{}});
const exp = instance.exports;
const mem = () => new Uint8Array(exp.memory.buffer);
const dec = new TextDecoder();
const enc = new TextEncoder();

function callStr(fn, text) {{
  const buf = enc.encode(text);
  const ptr = exp.wasm_alloc(buf.length);
  mem().set(buf, ptr);
  const packed = BigInt(fn(ptr, buf.length));
  exp.wasm_dealloc(ptr, buf.length);
  const outPtr = Number(packed >> 32n);
  const outLen = Number(packed & 0xffffffffn);
  const out = dec.decode(mem().slice(outPtr, outPtr + outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(out);
}}

function verifyCert(certObj, strict) {{
  const buf = enc.encode(JSON.stringify(certObj));
  const ptr = exp.wasm_alloc(buf.length);
  mem().set(buf, ptr);
  const packed = BigInt(exp.wasm_verify_cert(ptr, buf.length, strict ? 1 : 0));
  exp.wasm_dealloc(ptr, buf.length);
  const outPtr = Number(packed >> 32n);
  const outLen = Number(packed & 0xffffffffn);
  const out = dec.decode(mem().slice(outPtr, outPtr + outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(out);
}}

assert.equal(DEMO_SCENARIOS.length, 3);

for (const sc of DEMO_SCENARIOS) {{
  // 1. Happy-path unit test passes on the buggy code
  const execRes = callStr(exp.wasm_execute, JSON.stringify({{
    entry: sc.entryFile,
    files: sc.buggyFiles,
    contract: sc.unitTest.contract,
    state: sc.unitTest.state,
    args: sc.unitTest.args,
    allow_unverified: true,
  }}));
  assert.equal(execRes.ok, true, `${{sc.id}} unit test should pass: ${{execRes.error}}`);

  // 2. Buggy code halts fail-closed under E3
  const buggyRes = callStr(exp.wasm_analyze_project, JSON.stringify({{
    entry: sc.entryFile,
    files: sc.buggyFiles,
  }}));
  assert.equal(buggyRes.passed, false, `${{sc.id}} buggy must fail E3`);
  assert.equal(buggyRes.proof_certificate, undefined);

  // 3. Fixed code passes E3 with 0 oracle fallbacks and emits SQL + TS
  const fixedRes = callStr(exp.wasm_analyze_project, JSON.stringify({{
    entry: sc.entryFile,
    files: sc.fixedFiles,
  }}));
  assert.equal(fixedRes.passed, true, `${{sc.id}} fixed must pass E3`);
  assert.equal(fixedRes.cert_verification?.ok, true);
  assert.equal(fixedRes.cert_verification?.oracle_count, 0);
  assert.ok(fixedRes.emitted_sql.length > 20);
  assert.ok(fixedRes.emitted_ts.length > 20);

  // 4. 1-byte tamper & oracle downgrade are rejected
  const tampered = structuredClone(fixedRes.proof_certificate);
  tampered.certificate_sha256 = "sha256:" + "0".repeat(64);
  const tamRes = verifyCert(tampered, true);
  assert.equal(tamRes.ok, false, `${{sc.id}} 1-byte tamper must be rejected`);

  const oracleSpoof = structuredClone(fixedRes.proof_certificate);
  oracleSpoof.obligations[0].proof_tier = "proved_by_z3_oracle";
  oracleSpoof.obligations[0].witness = {{ kind: "z3_oracle" }};
  const orcRes = verifyCert(oracleSpoof, true);
  assert.equal(orcRes.ok, false, `${{sc.id}} oracle downgrade must be rejected`);

  if (sc.forge) {{
    const fBug = callStr(exp.wasm_analyze_forge, sc.forge.buggyCode);
    assert.equal(fBug.passed, false, `${{sc.id}} forge buggy must fail`);
    const fFix = callStr(exp.wasm_analyze_forge, sc.forge.fixedCode);
    assert.equal(fFix.passed, true, `${{sc.id}} forge fixed must pass`);
    const fExec = callStr(exp.wasm_execute_forge, JSON.stringify({{
      source: sc.forge.fixedCode,
      function: sc.forge.fnName,
      args: sc.forge.args,
    }}));
    assert.equal(fExec.ok, true, `${{sc.id}} forge VM exec must pass`);
  }}
}}

// 5. Vacuous spec cheat fails closed
const vacRes = callStr(exp.wasm_analyze, CHEAT_VACUOUS_SOURCE);
assert.equal(vacRes.passed, false);
assert.ok(vacRes.diagnostics.some((d) => d.code === "LXD002"));
console.log("ALL_DEMO_SCENARIOS_VERIFIED");
""",
        encoding="utf-8",
    )
    proc = subprocess.run([node, str(runner)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "ALL_DEMO_SCENARIOS_VERIFIED" in proc.stdout
