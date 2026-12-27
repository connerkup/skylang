"""End-to-end tests for v1.8 browser Wasm importer, multi-target previews, site, Academy, and registry deploy kit."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"
WASM_PATH = ROOT / "rust" / "target" / "wasm32-unknown-unknown" / "release" / "skylang_wasm.wasm"
ACADEMY_DIR = ROOT / "academy"
IMPORT_PRESETS_TS = ACADEMY_DIR / "src" / "importPresets.ts"
IMPORT_WORKSPACE_TSX = ACADEMY_DIR / "src" / "components" / "ImportWorkspace.tsx"
TSC_JS = ACADEMY_DIR / "node_modules" / "typescript" / "bin" / "tsc"
SITE_DIR = ROOT / "site"
DEPLOY_DIR = ROOT / "services" / "registry" / "deploy"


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


def test_site_and_deploy_kit_have_clean_copy_and_required_files():
    for path in (
        SITE_DIR / "index.html",
        SITE_DIR / "demo.js",
        SITE_DIR / "styles.css",
        IMPORT_PRESETS_TS,
        IMPORT_WORKSPACE_TSX,
        DEPLOY_DIR / "Dockerfile",
        DEPLOY_DIR / "docker-compose.yml",
        DEPLOY_DIR / "fly.toml",
        ROOT / "services" / "registry" / "README.md",
    ):
        assert path.is_file(), f"missing {path}"
        text = path.read_text(encoding="utf-8")
        assert "\u2014" not in text, f"em dash found in {path}"

    html = (SITE_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="import"' in html
    assert 'data-pg-scenario="guard"' in html
    assert 'data-pg-tab="rust"' in html
    assert 'data-pg-tab="go"' in html
    assert "v1.8.0" in html


def test_wasm_import_multitarget_and_v18_guard_execution(tmp_path: Path):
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
            str(IMPORT_PRESETS_TS),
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

    presets_js = (compiled_dir / "importPresets.js").resolve().as_uri()
    runner = tmp_path / "verify_v18_wasm.mjs"
    runner.write_text(
        f"""
import fs from "node:fs";
import assert from "node:assert/strict";
import {{ IMPORT_PRESETS }} from {json.dumps(presets_js)};

const bytes = fs.readFileSync({json.dumps(wasm_path.resolve().as_posix())});
const {{ instance }} = await WebAssembly.instantiate(bytes, {{}});
const exp = instance.exports;
const mem = () => new Uint8Array(exp.memory.buffer);
const dec = new TextDecoder();
const enc = new TextEncoder();

function callPacked(fn, text) {{
  const buf = enc.encode(text);
  const ptr = exp.wasm_alloc(buf.length);
  if (buf.length > 0) mem().set(buf, ptr);
  const packed = BigInt(fn(ptr, buf.length));
  exp.wasm_dealloc(ptr, buf.length);
  const outPtr = Number(packed >> 32n);
  const outLen = Number(packed & 0xffffffffn);
  const out = dec.decode(mem().slice(outPtr, outPtr + outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(out);
}}

// 1. Every Academy import preset verifies E3 and emits Rust + Go previews when re-analyzed
assert.equal(IMPORT_PRESETS.length, 3);
for (const p of IMPORT_PRESETS) {{
  const imp = callPacked(exp.wasm_import, JSON.stringify({{
    kind: p.id,
    source: p.source,
    name: p.systemName,
  }}));
  assert.equal(imp.ok, true, `${{p.id}} import ok: ${{imp.error}}`);
  assert.equal(imp.verified_e3, true, `${{p.id}} verified_e3`);
  assert.ok(imp.source_lx.length > 20, `${{p.id}} source_lx empty`);
  assert.ok(Array.isArray(imp.lift_plan), `${{p.id}} lift_plan array`);

  const recheck = callPacked(exp.wasm_analyze, imp.source_lx);
  assert.equal(recheck.passed, true, `${{p.id}} re-analyze passed`);
  assert.equal(recheck.cert_verification?.oracle_count, 0, `${{p.id}} zero oracle`);
  assert.ok(recheck.emitted_rust?.includes("Router"), `${{p.id}} rust preview`);
  assert.ok(recheck.emitted_go?.includes("package main"), `${{p.id}} go preview`);
}}

// 2. Invalid kind fails closed cleanly
const badImp = callPacked(exp.wasm_import, JSON.stringify({{ kind: "xml", source: "<x/>" }}));
assert.equal(badImp.ok, false);
assert.equal(badImp.verified_e3, false);

// 3. v1.8 error/guard/uses/default principal: buggy halts with empty Rust/Go; fixed passes & runs
const guardFixed = `system GuardedVault {{
  dof: 1
  error NotFound
  error Forbidden
  error BadAmount
  error InsufficientFunds
  principal Operator {{
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)
  }}
  default principal Operator
  entity Vault {{
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }}
  store Db: Relational<Vault>
  policy org_approver on Vault: actor.orgId == row.orgId && actor.role == Approver
  guard ApproverGuard(amt: Quantity) {{
    ensure caller.role == Approver else reject(Forbidden)
    ensure amt >= 1 && amt <= 10000 else reject(BadAmount)
  }}
  contract Withdraw(id: UUID, amount: Quantity) uses ApproverGuard(amount) {{
    guarantee: Atomic
    onExecute {{
      v = Db.get(Vault, id) else reject(NotFound)
      ensure caller.orgId == v.orgId else reject(Forbidden)
      let next_bal: Quantity = v.balance - amount
      ensure next_bal >= 0 else reject(InsufficientFunds)
      v.balance = next_bal
      Db.save(v)
    }}
  }}
}}`;
const guardBuggy = guardFixed.replace(" uses ApproverGuard(amount)", "");

const badRes = callPacked(exp.wasm_analyze, guardBuggy);
assert.equal(badRes.passed, false);
assert.equal(badRes.emitted_rust, "");
assert.equal(badRes.emitted_go, "");

const goodRes = callPacked(exp.wasm_analyze, guardFixed);
assert.equal(goodRes.passed, true);
assert.equal(goodRes.cert_verification?.oracle_count, 0);
assert.ok(goodRes.emitted_rust.includes("axum") && goodRes.emitted_rust.includes("PgPool"));
assert.ok(goodRes.emitted_go.includes("package main") && goodRes.emitted_go.includes("pgxpool"));

const execRes = callPacked(exp.wasm_execute, JSON.stringify({{
  source: guardBuggy,
  contract: "Withdraw",
  state: {{ Vault: [{{ id: "v-1", orgId: "org-1", balance: 500 }}] }},
  args: {{
    caller: {{ id: "actor-1", orgId: "org-1", role: "Approver" }},
    id: "v-1",
    amount: 100,
  }},
  allow_unverified: true,
}}));
assert.equal(execRes.ok, true, `guard buggy unit test failed: ${{execRes.error}}`);

console.log("V18_WASM_IMPORT_AND_TARGETS_OK");
""",
        encoding="utf-8",
    )
    proc = subprocess.run([node, str(runner)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "V18_WASM_IMPORT_AND_TARGETS_OK" in proc.stdout
