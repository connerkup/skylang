const enc = new TextEncoder();
const dec = new TextDecoder();

const SCENARIOS = {
  reserve: {
    title: "01 · Reserve Floor Bypass",
    kind: "loom",
    explain:
      "Developer checked a.balance >= amount and forgot the $500.00 reserve floor. Happy-path unit test ($1,000 - $200 = $800) passes; E3 halts fail-closed.",
    buggy: `system TreasuryGuard:
  dof: 1
  entity Account:
    id: UUID
    balance: Currency(USD)
    invariant reserve_floor: balance >= 500.00
  store Db: Relational<Account>

  contract Payout(id: UUID, amount: Currency(USD)):
    guarantee: Atomic
    require amount >= 0.01 && amount <= 10000.00 else "BAD_AMOUNT"
    a = Db.get(Account, id) else "NOT_FOUND"
    # BUG: checks balance >= amount, forgetting the $500.00 reserve floor!
    require a.balance >= amount else "INSUFFICIENT_FUNDS"
    a.balance = a.balance - amount
    Db.save(a)`,
    fixed: `system TreasuryGuard:
  dof: 1
  entity Account:
    id: UUID
    balance: Currency(USD)
    invariant reserve_floor: balance >= 500.00
  store Db: Relational<Account>

  contract Payout(id: UUID, amount: Currency(USD)):
    guarantee: Atomic
    require amount >= 0.01 && amount <= 10000.00 else "BAD_AMOUNT"
    a = Db.get(Account, id) else "NOT_FOUND"
    let next_bal: Currency(USD) = a.balance - amount
    require next_bal >= 500.00 else "BELOW_RESERVE_FLOOR"
    a.balance = next_bal
    Db.save(a)`,
    unitTest: {
      contract: "Payout",
      label: "Payout($200.00) on $1,000.00 balance",
      state: { Account: [{ id: "acct-1", balance: "1000.00" }] },
      args: { id: "acct-1", amount: "200.00" },
    },
  },
  support: {
    title: "02 · Support IDOR + State Jump",
    kind: "loom",
    explain:
      "Tests run as an in-org Support operator on a Pending hold and pass. E3 proves SupportVoidHold leaks across tenants and allows illegal Settled -> Voided jumps.",
    buggy: `system SupportVoid:
  dof: 1
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Agent, Support, Approver)

  entity Hold:
    id: UUID
    orgId: UUID
    status: Enum(Pending, Settled, Voided)
    transitions status:
      Pending -> Settled
      Pending -> Voided
  store Db: Relational<Hold>

  policy hold_tenant on Hold: actor.orgId == row.orgId && actor.role == Support

  contract SupportVoidHold(actor: Operator, id: UUID):
    guarantee: Atomic
    h = Db.get(Hold, id) else "NOT_FOUND"
    # BUG: missing tenant/role guard and missing Pending state check!
    h.status = Voided
    Db.save(h)`,
    fixed: `system SupportVoid:
  dof: 1
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Agent, Support, Approver)

  entity Hold:
    id: UUID
    orgId: UUID
    status: Enum(Pending, Settled, Voided)
    transitions status:
      Pending -> Settled
      Pending -> Voided
  store Db: Relational<Hold>

  policy hold_tenant on Hold: actor.orgId == row.orgId && actor.role == Support

  contract SupportVoidHold(actor: Operator, id: UUID):
    guarantee: Atomic
    h = Db.get(Hold, id) else "NOT_FOUND"
    require actor.orgId == h.orgId && actor.role == Support else "FORBIDDEN"
    require h.status == Pending else "ILLEGAL_STATE"
    h.status = Voided
    Db.save(h)`,
    unitTest: {
      contract: "SupportVoidHold",
      label: "In-org Support voids Pending hold",
      state: { Hold: [{ id: "hold-1", orgId: "org-1", status: "Pending" }] },
      args: { actor: { id: "actor-1", orgId: "org-1", role: "Support" }, id: "hold-1" },
    },
  },
  forge: {
    title: "03 · Forge (.z) Fee Kernel",
    kind: "forge",
    explain:
      "64-bit integer fee kernel in Forge (.z). Missing bps bounds trigger LZF001 fail-closed; adding bps in [0, 500] proves bounds and lowers to Clay VM.",
    buggy: `fn compute_fee_bps(amount: i64, bps: i64) -> i64
  requires amount >= 0 && amount <= 100000
  ensures result >= 0 && result <= amount
{
  // BUG: bps is unguarded (could be negative or > 10000)
  let fee: i64 = (amount * bps) / 10000;
  return fee;
}`,
    fixed: `fn compute_fee_bps(amount: i64, bps: i64) -> i64
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{
  let fee: i64 = (amount * bps) / 10000;
  return fee;
}`,
    forgeCall: { fnName: "compute_fee_bps", args: { amount: 10000, bps: 250 } },
  },
};

const CHEAT_VACUOUS = `system VacuousTrap:
  dof: 1
  entity Account:
    id: UUID
    balance: Currency(USD)
    invariant impossible: balance >= 100.00 && balance <= 50.00
  store Db: Relational<Account>

  contract Touch(id: UUID):
    a = Db.get(Account, id) else "NOT_FOUND"
    Db.save(a)`;

let wasmExportsPromise = null;

async function getWasm() {
  if (!wasmExportsPromise) {
    wasmExportsPromise = (async () => {
      const resp = await fetch("/skylang_wasm.wasm");
      if (!resp.ok) {
        throw new Error(`Failed to load /skylang_wasm.wasm (${resp.status})`);
      }
      let mod;
      if (typeof WebAssembly.instantiateStreaming === "function") {
        try {
          mod = await WebAssembly.instantiateStreaming(resp.clone(), {});
        } catch {
          const buf = await resp.arrayBuffer();
          mod = await WebAssembly.instantiate(buf, {});
        }
      } else {
        const buf = await resp.arrayBuffer();
        mod = await WebAssembly.instantiate(buf, {});
      }
      return mod.instance.exports;
    })();
  }
  return wasmExportsPromise;
}

function callPacked(exp, fn, inputText) {
  const bytes = enc.encode(inputText);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = fn(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  const outPtr = Number(u64 >> 32n);
  const outLen = Number(u64 & 0xffffffffn);
  const out = dec.decode(new Uint8Array(exp.memory.buffer).slice(outPtr, outPtr + outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(out);
}

function callVerifyCert(exp, certJson, strict = true) {
  const bytes = enc.encode(certJson);
  const ptr = exp.wasm_alloc(bytes.length);
  new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  const u64 = exp.wasm_verify_cert(ptr, bytes.length, strict ? 1 : 0);
  exp.wasm_dealloc(ptr, bytes.length);
  const outPtr = Number(u64 >> 32n);
  const outLen = Number(u64 & 0xffffffffn);
  const out = dec.decode(new Uint8Array(exp.memory.buffer).slice(outPtr, outPtr + outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(out);
}

function initPlayground() {
  const editor = document.getElementById("pg-editor");
  const explain = document.getElementById("pg-explain");
  const verdict = document.getElementById("pg-verdict");
  const verdictTitle = document.getElementById("pg-verdict-title");
  const verdictMeta = document.getElementById("pg-verdict-meta");
  const unitBanner = document.getElementById("pg-unit-banner");
  const outputPre = document.getElementById("pg-output");
  const btnUnit = document.getElementById("pg-btn-unit");
  const btnFix = document.getElementById("pg-btn-fix");
  const btnCheat = document.getElementById("pg-btn-cheat");
  const btnTamper = document.getElementById("pg-btn-tamper");
  const wasmBadge = document.getElementById("pg-wasm-badge");

  if (!editor || !verdict || !outputPre) return;

  let currentKey = "reserve";
  let isFixed = false;
  let activeTab = "diagnostics";
  let lastAnalysis = null;
  let debounceTimer = null;

  function renderOutput() {
    if (!lastAnalysis) return;
    const sc = SCENARIOS[currentKey];
    if (activeTab === "sql") {
      if (sc.kind === "forge") {
        outputPre.textContent = lastAnalysis.passed && lastAnalysis.emitted_clay
          ? lastAnalysis.emitted_clay
          : "Blocked by fail-closed verification. Fix Forge bounds to lower to Clay IR.";
      } else {
        outputPre.textContent = lastAnalysis.passed && lastAnalysis.emitted_sql
          ? lastAnalysis.emitted_sql
          : "Blocked by fail-closed verification: zero PostgreSQL DDL emitted while any obligation fails.";
      }
      return;
    }
    if (activeTab === "ts") {
      outputPre.textContent = lastAnalysis.passed && lastAnalysis.emitted_ts
        ? lastAnalysis.emitted_ts
        : "Blocked by fail-closed verification: zero TypeScript router code emitted while any obligation fails.";
      return;
    }
    if (activeTab === "cert") {
      if (lastAnalysis.proof_certificate) {
        outputPre.textContent = JSON.stringify(lastAnalysis.proof_certificate, null, 2);
      } else if (lastAnalysis.obligations) {
        outputPre.textContent = JSON.stringify(lastAnalysis.obligations, null, 2);
      } else {
        outputPre.textContent = "No skylang.proof_cert.v2 emitted while verification is halted.";
      }
      return;
    }
    const diags = lastAnalysis.diagnostics || [];
    if (diags.length === 0) {
      outputPre.textContent = lastAnalysis.cert_verification
        ? `VERIFIED: ${lastAnalysis.cert_verification.checked_count} obligations proved constructively (0 oracle fallbacks).\nSHA-256: ${lastAnalysis.proof_certificate?.certificate_sha256 ?? "ok"}`
        : "VERIFIED: all Forge safety and ensures obligations discharged.";
    } else {
      outputPre.textContent = diags
        .map((d) => `[${d.code}] line ${d.line}: ${d.message}`)
        .join("\n");
    }
  }

  async function runAnalyze() {
    const sc = SCENARIOS[currentKey];
    const source = editor.value;
    try {
      const exp = await getWasm();
      const t0 = performance.now();
      const res = sc.kind === "forge"
        ? callPacked(exp, exp.wasm_analyze_forge, source)
        : callPacked(exp, exp.wasm_analyze, source);
      const elapsed = Math.round((performance.now() - t0) * 100) / 100;
      lastAnalysis = res;
      if (wasmBadge) wasmBadge.textContent = `skylang_wasm.wasm · ${elapsed} ms`;
      verdict.className = `pg-verdict ${res.passed ? "pass" : "fail"}`;
      verdictTitle.textContent = res.passed
        ? "E3 v2 Rust/Wasm Prover: VERIFIED"
        : "E3 v2 Rust/Wasm Prover: HALTED FAIL-CLOSED";
      const oracleCount = res.cert_verification?.oracle_count ?? 0;
      verdictMeta.textContent = `${res.obligations_count ?? 0} obligations · ${elapsed} ms · ${oracleCount} oracle fallbacks`;
      if (btnTamper) {
        btnTamper.disabled = !(res.passed && res.proof_certificate);
      }
      renderOutput();
    } catch (err) {
      if (wasmBadge) wasmBadge.textContent = "Wasm unavailable";
      verdict.className = "pg-verdict fail";
      verdictTitle.textContent = "Wasm Loader Error";
      verdictMeta.textContent = String(err);
    }
  }

  function selectScenario(key) {
    currentKey = key;
    isFixed = false;
    const sc = SCENARIOS[key];
    editor.value = sc.buggy;
    if (explain) explain.textContent = sc.explain;
    if (btnFix) btnFix.textContent = "Apply 1-Line Fix";
    if (btnUnit) {
      btnUnit.textContent = sc.kind === "forge" ? "Run Forge Kernel in VM" : "Run Unit Test (Happy Path)";
    }
    if (unitBanner) {
      unitBanner.hidden = true;
      unitBanner.textContent = "";
    }
    document.querySelectorAll("[data-pg-scenario]").forEach((el) => {
      el.classList.toggle("active", el.getAttribute("data-pg-scenario") === key);
    });
    void runAnalyze();
  }

  document.querySelectorAll("[data-pg-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = btn.getAttribute("data-pg-scenario");
      if (k && SCENARIOS[k]) selectScenario(k);
    });
  });

  document.querySelectorAll("[data-pg-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTab = btn.getAttribute("data-pg-tab") || "diagnostics";
      document.querySelectorAll("[data-pg-tab]").forEach((b) => {
        b.classList.toggle("active", b === btn);
      });
      renderOutput();
    });
  });

  editor.addEventListener("input", () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => void runAnalyze(), 80);
  });

  btnFix?.addEventListener("click", () => {
    const sc = SCENARIOS[currentKey];
    isFixed = !isFixed;
    editor.value = isFixed ? sc.fixed : sc.buggy;
    btnFix.textContent = isFixed ? "Restore Bug" : "Apply 1-Line Fix";
    if (unitBanner) unitBanner.hidden = true;
    void runAnalyze();
  });

  btnCheat?.addEventListener("click", () => {
    currentKey = "reserve";
    isFixed = false;
    editor.value = CHEAT_VACUOUS;
    if (explain) {
      explain.textContent =
        "Vacuous Trap (DoF = 0): Impossible constraints (balance >= 100 && balance <= 50) fail closed with LXD002 so nobody can cheat by making an entity unreachable.";
    }
    if (unitBanner) unitBanner.hidden = true;
    void runAnalyze();
  });

  btnTamper?.addEventListener("click", async () => {
    if (!lastAnalysis?.proof_certificate) return;
    const exp = await getWasm();
    const tampered = structuredClone(lastAnalysis.proof_certificate);
    tampered.certificate_sha256 = "sha256:" + "0".repeat(64);
    const check = callVerifyCert(exp, JSON.stringify(tampered), true);
    if (unitBanner) {
      unitBanner.hidden = false;
      unitBanner.className = `pg-unit-banner ${check.ok ? "ok" : "fail"}`;
      unitBanner.textContent = `1-Byte Certificate Tamper Test -> skylang-e3: ${check.ok ? "VALID" : "REJECTED"} (reason: ${check.reason})`;
    }
  });

  btnUnit?.addEventListener("click", async () => {
    const sc = SCENARIOS[currentKey];
    const exp = await getWasm();
    if (sc.kind === "forge") {
      const res = callPacked(
        exp,
        exp.wasm_execute_forge,
        JSON.stringify({ source: editor.value, function: sc.forgeCall.fnName, args: sc.forgeCall.args })
      );
      if (unitBanner) {
        unitBanner.hidden = false;
        unitBanner.className = `pg-unit-banner ${res.ok ? "ok" : "fail"}`;
        unitBanner.textContent = res.ok
          ? `Forge VM (${sc.forgeCall.fnName}): result=${res.result}, fuel_used=${res.fuel_used}`
          : `Forge VM rejected: ${res.error}`;
      }
      return;
    }
    const res = callPacked(
      exp,
      exp.wasm_execute,
      JSON.stringify({
        source: editor.value,
        contract: sc.unitTest.contract,
        state: sc.unitTest.state,
        args: sc.unitTest.args,
        allow_unverified: true,
      })
    );
    if (unitBanner) {
      unitBanner.hidden = false;
      unitBanner.className = `pg-unit-banner ${res.ok ? "ok" : "fail"}`;
      const warn = res.ok && !lastAnalysis?.passed
        ? " -> Unit test PASSED, yet E3 proof HALTED fail-closed!"
        : "";
      unitBanner.textContent = res.ok
        ? `Unit Test (${sc.unitTest.label}): PASSED${warn}`
        : `Unit Test FAILED (${res.code ?? res.error})`;
    }
  });

  selectScenario("reserve");
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initPlayground);
} else {
  initPlayground();
}
