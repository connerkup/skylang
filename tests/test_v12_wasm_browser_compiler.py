"""Node/V8 WebAssembly tests for zero-dependency `skylang-wasm` (`v1.2-1`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"
WASM_PATH = ROOT / "rust" / "target" / "wasm32-unknown-unknown" / "release" / "skylang_wasm.wasm"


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


def test_skylang_wasm_has_zero_external_crates():
    cargo_toml = (ROOT / "rust" / "crates" / "skylang-wasm" / "Cargo.toml").read_text(encoding="utf-8")
    after_deps = cargo_toml.split("[dependencies]", 1)[1].strip().splitlines()
    deps = [ln.strip() for ln in after_deps if ln.strip()]
    assert len(deps) == 2
    assert deps[0].startswith("skylang-e3 = {") and 'path = "../skylang-e3"' in deps[0], deps
    assert deps[1].startswith("skylang-core = {") and 'path = "../skylang-core"' in deps[1], deps


def test_wasm_compiler_and_verifier_in_node_v8(tmp_path: Path):
    wasm_path = _ensure_wasm()
    runner = tmp_path / "wasm_test.mjs"
    runner.write_text(
        f"""
import fs from "node:fs";

const bytes = fs.readFileSync({json.dumps(wasm_path.resolve().as_posix())});
const {{ instance }} = await WebAssembly.instantiate(bytes, {{}});
const exp = instance.exports;
const mem = () => new Uint8Array(exp.memory.buffer);
const dec = new TextDecoder();
const enc = new TextEncoder();

function readPacked(u64) {{
  const ptr = Number(u64 >> 32n);
  const len = Number(u64 & 0xffffffffn);
  const text = dec.decode(mem().slice(ptr, ptr + len));
  exp.wasm_dealloc(ptr, len);
  return JSON.parse(text);
}}

function analyze(src) {{
  const b = enc.encode(src);
  const ptr = exp.wasm_alloc(b.length);
  mem().set(b, ptr);
  const u64 = exp.wasm_analyze(ptr, b.length);
  exp.wasm_dealloc(ptr, b.length);
  return readPacked(u64);
}}

function verifyCert(certStr, strict) {{
  const b = enc.encode(certStr);
  const ptr = exp.wasm_alloc(b.length);
  mem().set(b, ptr);
  const u64 = exp.wasm_verify_cert(ptr, b.length, strict ? 1 : 0);
  exp.wasm_dealloc(ptr, b.length);
  return readPacked(u64);
}}

function hover(src, line, col) {{
  const b = enc.encode(src);
  const ptr = exp.wasm_alloc(b.length);
  mem().set(b, ptr);
  const u64 = exp.wasm_hover(ptr, b.length, line, col);
  exp.wasm_dealloc(ptr, b.length);
  return readPacked(u64);
}}

function seedState(src) {{
  const b = enc.encode(src);
  const ptr = exp.wasm_alloc(b.length);
  mem().set(b, ptr);
  const u64 = exp.wasm_seed_state(ptr, b.length);
  exp.wasm_dealloc(ptr, b.length);
  return readPacked(u64);
}}

function execTx(req) {{
  const b = enc.encode(JSON.stringify(req));
  const ptr = exp.wasm_alloc(b.length);
  mem().set(b, ptr);
  const u64 = exp.wasm_execute(ptr, b.length);
  exp.wasm_dealloc(ptr, b.length);
  return readPacked(u64);
}}

// 1. Valid Wallet.Credit + diff-bound Reserve
const validSrc = `system WalletApp:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    reserved: Quantity
    invariant nonneg: balance >= 0
    invariant cover: balance >= reserved
  store Db: Relational<Wallet>

  contract Reserve(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    require amount <= 1000 else "BIG_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.reserved <= 1000000 else "CAP"
    require w.balance - w.reserved >= amount else "INSUFFICIENT"
    w.reserved = w.reserved + amount
    Db.save(w)
`;
const rOk = analyze(validSrc);
if (!rOk.passed || rOk.halted) throw new Error("expected valid Reserve to pass: " + JSON.stringify(rOk));
if (!rOk.cert_verification?.ok) throw new Error("cert_verification failed: " + JSON.stringify(rOk.cert_verification));
if (!rOk.emitted_sql.includes("CREATE TABLE wallets") || !rOk.emitted_sql.includes("CHECK")) {{
  throw new Error("unexpected SQL: " + rOk.emitted_sql);
}}
if (!rOk.emitted_ts.includes("forUpdate()")) throw new Error("unexpected TS: " + rOk.emitted_ts);

// 2. Unguarded UnsafeDebit -> LXV001
const badDebit = analyze(`system S:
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
`);
if (badDebit.passed || !badDebit.diagnostics.some((d) => d.code === "LXV001")) {{
  throw new Error("expected LXV001 on UnsafeDebit: " + JSON.stringify(badDebit));
}}

// 3. dof: 0 -> LXD002
const dofZero = analyze(`system Zero:\n  dof: 0\n  entity E:\n    id: UUID\n  store Db: Relational<E>\n`);
if (dofZero.passed || !dofZero.diagnostics.some((d) => d.code === "LXD002")) {{
  throw new Error("expected LXD002: " + JSON.stringify(dofZero));
}}

// 4. Syntax error -> LXP001
const synErr = analyze(`system Broken {{\n  entity (\n}}\n`);
if (synErr.passed || !synErr.diagnostics.some((d) => d.code === "LXP001")) {{
  throw new Error("expected LXP001: " + JSON.stringify(synErr));
}}

// 5. Tampered cert -> ok: false
const certObj = structuredClone(rOk.proof_certificate);
certObj.certificate_sha256 = "sha256:" + "0".repeat(64);
const tamRes = verifyCert(JSON.stringify(certObj), true);
if (tamRes.ok) throw new Error("tampered cert should fail");

// 6. Hover on Reserve & Wallet
const hCon = hover(validSrc, 10, 12);
if (!hCon?.markdown?.includes("Reserve")) throw new Error("hover failed: " + JSON.stringify(hCon));

// 7. Slice 1A: transitions + policy + refine + elif + Currency(USD) + SQL/TS/Symbols/Hover
const slice1aSrc = `system Treasury:
  dof: 1
  principal Actor:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  refine PosAmount: Currency(USD) where self >= 0.01 && self <= 5000.00

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    count: Int
    qty: Quantity
    st: Enum(Open, Closed)
    transitions st:
      Open -> Closed
    invariant nonneg: balance >= 0.00

  store Db: Relational<Account>
  policy tenant on Account: actor.orgId == row.orgId || actor.role == Admin
  policy close_role on Account.st: actor.role == Admin

  contract Update(actor: Actor, id: UUID, delta: PosAmount, mode: Int):
    guarantee: Atomic
    a = Db.get(Account, id) else "NF"
    require actor.orgId == a.orgId || actor.role == Admin else "TENANT"
    require actor.role == Admin else "ROLE"
    require a.st == Open else "CLOSED"
    require mode >= 0 && mode <= 2 else "MODE"
    if (mode == 0):
      require a.balance <= 10000.00 else "CAP"
      a.balance += delta
    elif (mode == 1):
      a.balance += 0.00
    else:
      a.st = Closed
    Db.save(a)
`;
const r1a = analyze(slice1aSrc);
if (!r1a.passed || r1a.halted) throw new Error("Slice 1A expected pass: " + JSON.stringify(r1a));
if (!r1a.cert_verification?.ok) throw new Error("Slice 1A cert verify failed: " + JSON.stringify(r1a.cert_verification));
const w1a = verifyCert(JSON.stringify(r1a.proof_certificate), true);
if (!w1a.ok) throw new Error("wasm_verify_cert failed on Slice 1A: " + JSON.stringify(w1a));
if (!r1a.emitted_sql.includes("NUMERIC(12, 2)") || !r1a.emitted_sql.includes("NUMERIC(16, 0)") || !r1a.emitted_sql.includes("count INT") || !r1a.emitted_sql.includes("CHECK (st IN ('Open', 'Closed'))")) {{
  throw new Error("SQL preview mismatch: " + r1a.emitted_sql);
}}
if (!r1a.emitted_ts.includes("// policy tenant") || !r1a.emitted_ts.includes("// transitions Account.st")) {{
  throw new Error("TS preview missing hints: " + r1a.emitted_ts);
}}
const symKinds = new Set((r1a.symbols[0]?.children || []).map((c) => c.kind));
for (const want of ["principal", "refine", "policy", "transitions"]) {{
  if (!symKinds.has(want)) throw new Error("missing symbol kind " + want + " in " + JSON.stringify(r1a.symbols));
}}
const hPol = hover(slice1aSrc, 22, 11);
if (!hPol?.markdown?.includes("policy")) throw new Error("policy hover missing: " + JSON.stringify(hPol));
const hDof = hover(slice1aSrc, 1, 3);
if (!hDof?.markdown?.includes("Degrees of Freedom")) throw new Error("dof keyword hover missing: " + JSON.stringify(hDof));

// Negative Slice 1A checks in Wasm
const badTr = analyze(
  slice1aSrc
    .replace("require a.st == Open", "require a.st == Closed")
    .replace("a.st = Closed", "a.st = Open")
);
if (badTr.passed || !badTr.diagnostics.some((d) => d.code === "LXV001")) throw new Error("bad transition should fail: " + JSON.stringify(badTr));
const badPol = analyze(
  slice1aSrc
    .replace("require actor.orgId == a.orgId || actor.role == Admin", "require true")
    .replace('require actor.role == Admin else "ROLE"', 'require true else "ROLE"')
);
if (badPol.passed) throw new Error("unguarded policy should fail: " + JSON.stringify(badPol));
const badRef = analyze(slice1aSrc.replace("a.balance += 0.00", "let bad_amt: PosAmount = -0.50"));
if (badRef.passed || !badRef.diagnostics.some((d) => d.code === "LXV001")) throw new Error("bad refine should fail: " + JSON.stringify(badRef));
const badElif = analyze(slice1aSrc.replace("a.balance += 0.00", "a.balance = -1.00"));
if (badElif.passed || !badElif.diagnostics.some((d) => d.code === "LXV001")) throw new Error("bad elif should fail: " + JSON.stringify(badElif));

// 8. Slice 1B: schema, wasm_seed_state, wasm_execute, trace, diff & atomic rollback
if (!rOk.schema || rOk.schema.contracts[0]?.name !== "Reserve") throw new Error("missing schema on validSrc: " + JSON.stringify(rOk.schema));
if (!r1a.schema || r1a.schema.principals.length !== 1 || r1a.schema.policies.length !== 2) throw new Error("missing slice1a schema: " + JSON.stringify(r1a.schema));

const wSeed = seedState(validSrc);
if (!wSeed.ok || !wSeed.tables?.Wallet?.length) throw new Error("wallet seed failed: " + JSON.stringify(wSeed));
const wRun1 = execTx({{ source: validSrc, contract: "Reserve", state: wSeed.tables, args: {{ id: "wallet-1", amount: 25 }} }});
if (!wRun1.ok || wRun1.state.Wallet[0].reserved !== 25 || wRun1.trace.length === 0 || wRun1.diff.length !== 1) {{
  throw new Error("valid Reserve run failed: " + JSON.stringify(wRun1));
}}
const wRej = execTx({{ source: validSrc, contract: "Reserve", state: wRun1.state, args: {{ id: "wallet-1", amount: 999 }} }});
if (wRej.ok || wRej.error_kind !== "reject" || wRej.code !== "INSUFFICIENT" || wRej.state.Wallet[0].reserved !== 25) {{
  throw new Error("expected INSUFFICIENT rollback: " + JSON.stringify(wRej));
}}

const unsafeSrc = validSrc + `\n  contract UnsafeDebit(id: UUID, amount: Quantity):\n    guarantee: Atomic\n    w = Db.get(Wallet, id) else "NF"\n    w.balance = w.balance - amount\n    Db.save(w)\n`;
const wInv = execTx({{ source: unsafeSrc, contract: "UnsafeDebit", state: wRun1.state, args: {{ id: "wallet-1", amount: 500 }}, allow_unverified: true }});
if (wInv.ok || wInv.error_kind !== "invariant" || !wInv.error.includes("nonneg") || wInv.state.Wallet[0].balance !== 100) {{
  throw new Error("expected invariant rollback on UnsafeDebit: " + JSON.stringify(wInv));
}}

const tSeed = seedState(slice1aSrc);
if (!tSeed.ok || !tSeed.default_actor || !tSeed.tables?.Account?.length) throw new Error("treasury seed failed: " + JSON.stringify(tSeed));
const tRun1 = execTx({{
  source: slice1aSrc,
  contract: "Update",
  state: tSeed.tables,
  args: {{ actor: tSeed.default_actor, id: "account-1", delta: "12.50", mode: 0 }},
}});
if (!tRun1.ok || tRun1.state.Account[0].balance !== "112.50") {{
  throw new Error("Currency Update failed: " + JSON.stringify(tRun1));
}}
const tClose = execTx({{
  source: slice1aSrc,
  contract: "Update",
  state: tRun1.state,
  args: {{ actor: tSeed.default_actor, id: "account-1", delta: "1.00", mode: 2 }},
}});
if (!tClose.ok || tClose.state.Account[0].st !== "Closed") throw new Error("Close transition failed: " + JSON.stringify(tClose));

const reopenSrc = slice1aSrc + `\n  contract Reopen(actor: Actor, id: UUID):\n    guarantee: Atomic\n    a = Db.get(Account, id) else "NF"\n    a.st = Open\n    Db.save(a)\n`;
const tBadTr = execTx({{ source: reopenSrc, contract: "Reopen", state: tClose.state, args: {{ actor: tSeed.default_actor, id: "account-1" }} }});
if (tBadTr.ok || tBadTr.error_kind !== "transition") throw new Error("expected runtime transition error: " + JSON.stringify(tBadTr));

const memberActor = {{ id: "m1", orgId: "org-1", role: "Member" }};
const tBadPol = execTx({{
  source: slice1aSrc,
  contract: "Update",
  state: tRun1.state,
  args: {{ actor: memberActor, id: "account-2", delta: "1.00", mode: 1 }},
}});
if (tBadPol.ok || (tBadPol.error_kind !== "reject" && tBadPol.error_kind !== "policy") || tBadPol.state.Account[0].balance !== "112.50") {{
  throw new Error("expected Member cross-tenant rejection: " + JSON.stringify(tBadPol));
}}

const tBadRef = execTx({{
  source: slice1aSrc,
  contract: "Update",
  state: tRun1.state,
  args: {{ actor: tSeed.default_actor, id: "account-1", delta: "0.00", mode: 0 }},
}});
if (tBadRef.ok || tBadRef.error_kind !== "arg_validation") throw new Error("expected arg_validation on PosAmount 0.00: " + JSON.stringify(tBadRef));

console.log("WASM_OK");
""",
        encoding="utf-8",
    )

    node_bin = shutil.which("node") or "node"
    proc = subprocess.run([node_bin, str(runner)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "WASM_OK" in proc.stdout


def test_wasm_forge_and_clay_in_node_v8(tmp_path: Path):
    """Verify Slice 1C Forge (.z) and Clay (.ly) Wasm exports end-to-end inside Node/V8."""
    assert WASM_PATH.exists(), f"missing wasm artifact at {WASM_PATH}"

    runner = tmp_path / "run_forge_clay_wasm.mjs"
    runner.write_text(
        f"""
import fs from "node:fs";

const bytes = fs.readFileSync({json.dumps(str(WASM_PATH))});
const {{ instance }} = await WebAssembly.instantiate(bytes, {{}});
const exp = instance.exports;
const enc = new TextEncoder();
const dec = new TextDecoder();

function callStr(fnName, payload) {{
  const raw = enc.encode(payload);
  const ptr = exp.wasm_alloc(raw.length);
  new Uint8Array(exp.memory.buffer, ptr, raw.length).set(raw);
  const packed = exp[fnName](ptr, raw.length);
  exp.wasm_dealloc(ptr, raw.length);
  const outPtr = Number(packed >> 32n);
  const outLen = Number(packed & 0xffffffffn);
  const text = dec.decode(new Uint8Array(exp.memory.buffer, outPtr, outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(text);
}}

// 1. clearing_math.z verifies, executes settled_fee, and lowers to executable Clay
const clearingSrc = `fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{{
  let fee: Quantity = (amount * bps) / 10000;
  return fee;
}}`;
const clearingAnalysis = callStr("wasm_analyze_forge", clearingSrc);
if (!clearingAnalysis.passed || !clearingAnalysis.emitted_clay) {{
  throw new Error("clearing_math forge analysis failed: " + JSON.stringify(clearingAnalysis));
}}
const clearingExec = callStr("wasm_execute_forge", JSON.stringify({{
  source: clearingSrc,
  function: "settled_fee",
  args: {{ amount: 10000, bps: 250 }},
  fuel: 10000,
}}));
if (!clearingExec.ok || clearingExec.result !== 250) {{
  throw new Error("clearing_math forge execution mismatch: " + JSON.stringify(clearingExec));
}}
const clearingClayExec = callStr("wasm_execute_clay", JSON.stringify({{
  source: clearingAnalysis.emitted_clay,
  function: "f1",
  args: [10000, 250],
  fuel: 10000,
}}));
if (!clearingClayExec.ok || clearingClayExec.result !== 250) {{
  throw new Error("clearing_math lowered clay execution mismatch: " + JSON.stringify(clearingClayExec));
}}

// 2. packing.z pack_crates & tier_quote_minor verify and execute
const packingSrc = `module helios.packing
pub fn pack_crates(units: i64, unit_weight_kg: i64, max_crate_kg: i64) -> i64
  requires units >= 1 && units <= 10000 && unit_weight_kg >= 1 && unit_weight_kg <= 10000 && max_crate_kg >= unit_weight_kg && max_crate_kg <= 100000
  ensures result >= 1 && result <= units
{{
  let eff_cap: i64 = max_crate_kg / unit_weight_kg;
  return ((units - 1) / eff_cap) + 1;
}}

pub fn tier_quote_minor(units: i64, unit_price_minor: i64, discount_bps: i64) -> i64
  requires units >= 1 && units <= 10000 && unit_price_minor >= 1 && unit_price_minor <= 50000000 && discount_bps >= 0 && discount_bps <= 2500
  ensures result >= 0 && result <= units * unit_price_minor
{{
  let gross: i64 = units * unit_price_minor;
  let discount: i64 = (gross * discount_bps) / 10000;
  return gross - discount;
}}`;
const packAnalysis = callStr("wasm_analyze_forge", packingSrc);
if (!packAnalysis.passed) {{
  throw new Error("packing.z forge analysis failed: " + JSON.stringify(packAnalysis));
}}
const packExec = callStr("wasm_execute_forge", JSON.stringify({{
  source: packingSrc,
  function: "pack_crates",
  args: {{ units: 25, unit_weight_kg: 10, max_crate_kg: 100 }},
}}));
if (!packExec.ok || packExec.result !== 3) {{
  throw new Error("pack_crates mismatch: " + JSON.stringify(packExec));
}}
const quoteExec = callStr("wasm_execute_forge", JSON.stringify({{
  source: packingSrc,
  function: "tier_quote_minor",
  args: {{ units: 10, unit_price_minor: 500, discount_bps: 1000 }},
}}));
if (!quoteExec.ok || quoteExec.result !== 4500) {{
  throw new Error("tier_quote_minor mismatch: " + JSON.stringify(quoteExec));
}}

// 3. Buggy Forge division fails closed with LZF001
const buggySrc = `fn bad_div(a: i64, b: i64) -> i64
  requires a >= 0 && b >= 0
{{
  return a / b;
}}`;
const buggyAnalysis = callStr("wasm_analyze_forge", buggySrc);
if (buggyAnalysis.passed || !buggyAnalysis.diagnostics.some((d) => d.code === "LZF001")) {{
  throw new Error("expected LZF001 fail-closed on unguarded division: " + JSON.stringify(buggyAnalysis));
}}

// 4. Clay available_call2 analyzes, emits SUB+CALL VM ISA, and executes to 42
const claySrc = `fn available(a0, a1) {{
  return (a0 - a1)
}}

fn main() {{
  return available(50, 8)
}}`;
const clayAnalysis = callStr("wasm_analyze_clay", claySrc);
if (!clayAnalysis.passed || !clayAnalysis.emitted_vm_asm.includes("SUB") || !clayAnalysis.emitted_vm_asm.includes("CALL")) {{
  throw new Error("clay analysis / VM asm failed: " + JSON.stringify(clayAnalysis));
}}
const clayExec = callStr("wasm_execute_clay", JSON.stringify({{
  source: claySrc,
  function: "main",
  args: [],
  fuel: 1000,
}}));
if (!clayExec.ok || clayExec.result !== 42) {{
  throw new Error("clay main() expected 42: " + JSON.stringify(clayExec));
}}

// 5. Clay infinite loop returns out_of_fuel
const loopClay = `fn main() {{
  let i = 0
  while 1 {{
    i += 1
  }}
  return i
}}`;
const loopExec = callStr("wasm_execute_clay", JSON.stringify({{
  source: loopClay,
  function: "main",
  args: [],
  fuel: 50,
}}));
if (loopExec.ok || loopExec.error_kind !== "out_of_fuel") {{
  throw new Error("expected out_of_fuel on infinite Clay loop: " + JSON.stringify(loopExec));
}}

console.log("FORGE_CLAY_WASM_OK");
""",
        encoding="utf-8",
    )

    node_bin = shutil.which("node") or "node"
    proc = subprocess.run([node_bin, str(runner)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "FORGE_CLAY_WASM_OK" in proc.stdout


def test_wasm_multifile_virtual_file_map_in_node_v8(tmp_path: Path):
    """Verify v1.3-5 virtual file map Wasm exports (analyze, hover, seed, execute) in Node/V8."""
    wasm_path = _ensure_wasm()
    gct_dir = ROOT / "examples" / "grid_control_tower"
    gct_files = {p.name: p.read_text(encoding="utf-8") for p in sorted(gct_dir.glob("*.lx"))}

    runner = tmp_path / "run_multifile_wasm.mjs"
    runner.write_text(
        f"""
import fs from "node:fs";

const bytes = fs.readFileSync({json.dumps(wasm_path.resolve().as_posix())});
const {{ instance }} = await WebAssembly.instantiate(bytes, {{}});
const exp = instance.exports;
const enc = new TextEncoder();
const dec = new TextDecoder();

function callJson(fnName, obj) {{
  const raw = enc.encode(JSON.stringify(obj));
  const ptr = exp.wasm_alloc(raw.length);
  new Uint8Array(exp.memory.buffer, ptr, raw.length).set(raw);
  const packed = exp[fnName](ptr, raw.length);
  exp.wasm_dealloc(ptr, raw.length);
  const outPtr = Number(packed >> 32n);
  const outLen = Number(packed & 0xffffffffn);
  const text = dec.decode(new Uint8Array(exp.memory.buffer, outPtr, outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(text);
}}

const ledgerSrc = `system MultiWallet:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>
`;

const mainSrc = `import "./ledger.lx"

system MultiWallet:
  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 1000 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance += amount
    Db.save(w)
`;

const files = {{ "ledger.lx": ledgerSrc, "main.lx": mainSrc }};
const res = callJson("wasm_analyze_project", {{ entry: "main.lx", files }});
if (!res.passed || res.halted) throw new Error("expected multi-file pass: " + JSON.stringify(res));
if (!res.cert_verification?.ok) throw new Error("expected cert_verification ok: " + JSON.stringify(res.cert_verification));
if (JSON.stringify(res.modules) !== JSON.stringify(["ledger.lx", "main.lx"])) {{
  throw new Error("unexpected module order: " + JSON.stringify(res.modules));
}}
if (res.origin_file?.["entity:Wallet"] !== "ledger.lx" || res.origin_file?.["contract:Credit"] !== "main.lx") {{
  throw new Error("unexpected origin_file: " + JSON.stringify(res.origin_file));
}}
if (!res.emitted_sql.includes("CREATE TABLE wallets") || !res.emitted_ts.includes("forUpdate()")) {{
  throw new Error("missing SQL/TS preview on merged project");
}}

// Cross-file hover on Wallet inside main.lx (0-based line 6, col 16)
const hov = callJson("wasm_hover_project", {{ entry: "main.lx", file: "main.lx", line: 6, col: 16, files }});
if (!hov?.markdown?.includes("Wallet") || !hov.markdown.includes("ledger.lx")) {{
  throw new Error("cross-file hover failed: " + JSON.stringify(hov));
}}

// Multi-file Live Run seed + execute + rollback
const seeded = callJson("wasm_seed_project", {{ entry: "main.lx", files }});
if (!seeded.ok || !seeded.tables?.Wallet?.length) throw new Error("seed project failed: " + JSON.stringify(seeded));
const execOk = callJson("wasm_execute", {{
  entry: "main.lx",
  files,
  contract: "Credit",
  state: seeded.tables,
  args: {{ id: "wallet-1", amount: 50 }},
}});
if (!execOk.ok || execOk.state.Wallet[0].balance !== 150) throw new Error("exec project failed: " + JSON.stringify(execOk));

const execBad = callJson("wasm_execute", {{
  entry: "main.lx",
  files,
  contract: "Credit",
  state: execOk.state,
  args: {{ id: "wallet-1", amount: 0 }},
}});
if (execBad.ok || execBad.code !== "BAD_AMT" || execBad.state.Wallet[0].balance !== 150) {{
  throw new Error("expected BAD_AMT rollback: " + JSON.stringify(execBad));
}}

// Negative cases: missing import (LXP001), cyclic import (LXP001), duplicate entity (LXR001)
const miss = callJson("wasm_analyze_project", {{ entry: "main.lx", files: {{ "main.lx": mainSrc }} }});
if (miss.passed || !miss.diagnostics.some((d) => d.code === "LXP001")) {{
  throw new Error("expected LXP001 on missing import: " + JSON.stringify(miss));
}}
const cyc = callJson("wasm_analyze_project", {{
  entry: "a.lx",
  files: {{
    "a.lx": 'import "./b.lx"\\nsystem S {{ entity E {{ id: UUID }} }}',
    "b.lx": 'import "./a.lx"\\nsystem S {{ store Db: Relational<E> }}',
  }},
}});
if (cyc.passed || !cyc.diagnostics.some((d) => d.code === "LXP001")) {{
  throw new Error("expected LXP001 on cycle: " + JSON.stringify(cyc));
}}
const dup = callJson("wasm_analyze_project", {{
  entry: "main.lx",
  files: {{
    "a.lx": "system S {{ entity E {{ id: UUID }} }}",
    "main.lx": 'import "./a.lx"\\nsystem S {{ entity E {{ id: UUID }} }}',
  }},
}});
if (dup.passed || !dup.diagnostics.some((d) => d.code === "LXR001")) {{
  throw new Error("expected LXR001 on duplicate entity: " + JSON.stringify(dup));
}}

// Real grid_control_tower 5-module workspace resolves all 5 modules and fails closed (LXE303)
const gctFiles = {json.dumps(gct_files)};
const gct = callJson("wasm_analyze_project", {{ entry: "main.lx", files: gctFiles }});
if (gct.passed || !gct.halted) throw new Error("grid_control_tower must fail closed natively: " + JSON.stringify(gct));
if (gct.modules?.length !== 5) throw new Error("expected 5 gct modules: " + JSON.stringify(gct.modules));
if (!gct.diagnostics.some((d) => d.code === "LXE303")) throw new Error("expected LXE303 on gct: " + JSON.stringify(gct.diagnostics));

console.log("MULTIFILE_WASM_OK");
""",
        encoding="utf-8",
    )

    node_bin = shutil.which("node") or "node"
    proc = subprocess.run([node_bin, str(runner)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "MULTIFILE_WASM_OK" in proc.stdout
