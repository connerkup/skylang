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
  guard: {
    title: "04 · Agent Guardrail (v1.8 Guard)",
    kind: "loom",
    explain:
      "AI agent refactored Withdraw using v1.8 error, guard, and default principal, but accidentally dropped `uses ApproverGuard(amount)` from the contract header. Happy-path test passes; E3 halts fail-closed on org_approver before emitting SQL, TS, Rust, or Go.",
    buggy: `system GuardedVault {
  dof: 1
  error NotFound
  error Forbidden
  error BadAmount
  error InsufficientFunds
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)
  }
  default principal Operator
  entity Vault {
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  policy org_approver on Vault: actor.orgId == row.orgId && actor.role == Approver
  guard ApproverGuard(amt: Quantity) {
    ensure caller.role == Approver else reject(Forbidden)
    ensure amt >= 1 && amt <= 10000 else reject(BadAmount)
  }
  // BUG: agent dropped \`uses ApproverGuard(amount)\` from contract header!
  contract Withdraw(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      v = Db.get(Vault, id) else reject(NotFound)
      ensure caller.orgId == v.orgId else reject(Forbidden)
      let next_bal: Quantity = v.balance - amount
      ensure next_bal >= 0 else reject(InsufficientFunds)
      v.balance = next_bal
      Db.save(v)
    }
  }
}`,
    fixed: `system GuardedVault {
  dof: 1
  error NotFound
  error Forbidden
  error BadAmount
  error InsufficientFunds
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)
  }
  default principal Operator
  entity Vault {
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  policy org_approver on Vault: actor.orgId == row.orgId && actor.role == Approver
  guard ApproverGuard(amt: Quantity) {
    ensure caller.role == Approver else reject(Forbidden)
    ensure amt >= 1 && amt <= 10000 else reject(BadAmount)
  }
  contract Withdraw(id: UUID, amount: Quantity) uses ApproverGuard(amount) {
    guarantee: Atomic
    onExecute {
      v = Db.get(Vault, id) else reject(NotFound)
      ensure caller.orgId == v.orgId else reject(Forbidden)
      let next_bal: Quantity = v.balance - amount
      ensure next_bal >= 0 else reject(InsufficientFunds)
      v.balance = next_bal
      Db.save(v)
    }
  }
}`,
    unitTest: {
      contract: "Withdraw",
      label: "Same-org Approver withdraws 100 from 500 vault",
      state: { Vault: [{ id: "v-1", orgId: "org-1", balance: 500 }] },
      args: {
        caller: { id: "actor-1", orgId: "org-1", role: "Approver" },
        id: "v-1",
        amount: 100,
      },
    },
  },
};

const IMPORT_PRESETS = {
  sql: {
    name: "LedgerImport",
    source: `CREATE TABLE accounts (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  owner_email TEXT NOT NULL UNIQUE,
  balance BIGINT NOT NULL CHECK (balance >= 0),
  status TEXT NOT NULL CHECK (status IN ('Active', 'Frozen'))
);

CREATE TABLE transfers (
  id UUID PRIMARY KEY,
  account_id UUID NOT NULL REFERENCES accounts(id),
  amount BIGINT NOT NULL CHECK (amount > 0)
);`,
  },
  prisma: {
    name: "MultiTenantSaaS",
    source: `model Workspace {
  id        String         @id @default(uuid())
  slug      String         @unique
  seats     Int
  status    WorkspaceState @default(Active)
  invoices  Invoice[]
}

model Invoice {
  id          String    @id @default(uuid())
  workspaceId String
  amountCents Int
  paid        Boolean   @default(false)
  workspace   Workspace @relation(fields: [workspaceId], references: [id])
}

enum WorkspaceState {
  Active
  Suspended
}`,
  },
  express: {
    name: "PayoutApi",
    source: `app.post('/api/payouts', requireAuth, async (req, res) => {
  const { id, amount } = req.body;
  res.json({ ok: true });
});

app.get('/api/wallets/:id', requireAuth, async (req, res) => {
  const { id } = req.params;
  res.json({ id });
});`,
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

function formatLiftPlan(res) {
  const tasks = res.lift_plan || [];
  const invs = res.invariants_inferred || [];
  const lines = [
    `schema: ${res.schema || "skylang.lift_plan.v1"}`,
    `system: ${res.system_name || "unknown"}`,
    `verified_e3: ${Boolean(res.verified_e3)} (${res.check_obligations ?? 0} obligations)`,
    `invariants_inferred: ${invs.length}`,
    "",
  ];
  for (const inv of invs) {
    lines.push(`  invariant ${inv.entity}.${inv.name}: ${inv.expr}`);
  }
  if (invs.length > 0) lines.push("");
  if (tasks.length === 0) {
    lines.push("No follow-up lift tasks needed.");
  } else {
    lines.push(`lift_plan (${tasks.length} tasks for human or coding agent):`);
    for (const t of tasks) {
      lines.push(`  [${t.id}] ${t.priority}/${t.category} ${t.target}: ${t.reason}`);
      if (t.suggested_lx) {
        lines.push(`      suggested: ${t.suggested_lx}`);
      }
    }
  }
  return lines.join("\n");
}

function initPlaygroundAndImporter() {
  const editor = document.getElementById("pg-editor");
  const explain = document.getElementById("pg-explain");
  const verdict = document.getElementById("pg-verdict");
  const verdictTitle = document.getElementById("pg-verdict-title");
  const verdictMeta = document.getElementById("pg-verdict-meta");
  const unitBanner = document.getElementById("pg-unit-banner");
  const outputPre = document.getElementById("pg-output");
  const btnUnit = document.getElementById("pg-btn-unit");
  const btnFix = document.getElementById("pg-btn-fix");
const REGISTRY_BASE = "https://registry.skylang.dev";

async function sha256HexBrowser(text) {
  if (globalThis.crypto?.subtle) {
    const digest = await globalThis.crypto.subtle.digest("SHA-256", enc.encode(text));
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }
  return "0".repeat(64);
}

function makeUuidBrowser() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
  });
}

  const btnCheat = document.getElementById("pg-btn-cheat");
  const btnShare = document.getElementById("pg-btn-share");
  const registryBadge = document.getElementById("pg-registry-badge");
  const btnTamper = document.getElementById("pg-btn-tamper");
  const wasmBadge = document.getElementById("pg-wasm-badge");

  if (!editor || !verdict || !outputPre) return;

  let currentKey = "reserve";
  let isCustomLoom = false;
  let isFixed = false;
  let activeTab = "diagnostics";
  let lastAnalysis = null;
  let debounceTimer = null;

  function activeKind() {
    return isCustomLoom ? "loom" : SCENARIOS[currentKey].kind;
  }

  function renderOutput() {
    if (!lastAnalysis) return;
    const kind = activeKind();
    if (activeTab === "sql") {
      if (kind === "forge") {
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
    if (activeTab === "rust") {
      outputPre.textContent = lastAnalysis.passed && lastAnalysis.emitted_rust
        ? lastAnalysis.emitted_rust
        : "Blocked by fail-closed verification: zero Rust Axum code emitted while any obligation fails.";
      return;
    }
    if (activeTab === "go") {
      outputPre.textContent = lastAnalysis.passed && lastAnalysis.emitted_go
        ? lastAnalysis.emitted_go
        : "Blocked by fail-closed verification: zero Go pgx/v5 code emitted while any obligation fails.";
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
    const kind = activeKind();
    const source = editor.value;
    try {
      const exp = await getWasm();
      const t0 = performance.now();
      const res = kind === "forge"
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
    isCustomLoom = false;
    isFixed = false;
    const sc = SCENARIOS[key];
    editor.value = sc.buggy;
    if (explain) explain.textContent = sc.explain;
    if (btnFix) {
      btnFix.disabled = false;
      btnFix.textContent = "Apply 1-Line Fix";
    }
    if (btnUnit) {
      btnUnit.disabled = false;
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

  function loadImportedLoom(sourceLx, label) {
    isCustomLoom = true;
    isFixed = false;
    editor.value = sourceLx;
    if (explain) {
      explain.textContent = `Loaded imported Loom spec (${label}). Switch between PostgreSQL DDL, TypeScript, Rust (Axum), Go (pgx/v5), and Proof Cert v2.`;
    }
    if (btnFix) {
      btnFix.disabled = true;
      btnFix.textContent = "Imported Spec";
    }
    if (btnUnit) {
      btnUnit.disabled = true;
    }
    if (unitBanner) unitBanner.hidden = true;
    document.querySelectorAll("[data-pg-scenario]").forEach((el) => el.classList.remove("active"));
    activeTab = "rust";
    document.querySelectorAll("[data-pg-tab]").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-pg-tab") === "rust");
    });
    void runAnalyze();
    document.getElementById("playground")?.scrollIntoView({ behavior: "smooth", block: "start" });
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
    if (isCustomLoom) return;
    const sc = SCENARIOS[currentKey];
    isFixed = !isFixed;
    editor.value = isFixed ? sc.fixed : sc.buggy;
    btnFix.textContent = isFixed ? "Restore Bug" : "Apply 1-Line Fix";
    if (unitBanner) unitBanner.hidden = true;
    void runAnalyze();
  });

  btnCheat?.addEventListener("click", () => {
    currentKey = "reserve";
    isCustomLoom = false;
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
    if (isCustomLoom) return;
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

  btnShare?.addEventListener("click", async () => {
    const srcText = editor.value;
    if (!srcText.trim()) return;
    const origLabel = btnShare.textContent || "Share Link";
    btnShare.disabled = true;
    btnShare.textContent = "Sharing...";
    try {
      const id = makeUuidBrowser();
      const sourceHash = await sha256HexBrowser(srcText);
      const lang = !isCustomLoom && activeKind() === "forge" ? "Forge" : "Loom";
      const title = isCustomLoom
        ? "Shared Imported Snippet"
        : SCENARIOS[currentKey]?.title || "Shared Snippet";
      const resp = await fetch(`${REGISTRY_BASE}/api/sharepublicsnippet`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id,
          title,
          lang,
          sourceCode: srcText,
          sourceHash,
          verified: Boolean(lastAnalysis?.passed),
          obligationsCount: Number(lastAnalysis?.obligations_count ?? 0),
        }),
      });
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || `HTTP ${resp.status}`);
      }
      const shareUrl = `${window.location.origin}/?snippet=${encodeURIComponent(id)}#playground`;
      window.history.replaceState(null, "", `?snippet=${encodeURIComponent(id)}#playground`);
      try {
        await navigator.clipboard.writeText(shareUrl);
      } catch {}
      if (unitBanner) {
        unitBanner.hidden = false;
        unitBanner.className = "pg-unit-banner ok";
        unitBanner.textContent = `Shared via registry.skylang.dev (copied): ${shareUrl}`;
      }
    } catch (err) {
      if (unitBanner) {
        unitBanner.hidden = false;
        unitBanner.className = "pg-unit-banner fail";
        unitBanner.textContent = `Share failed: ${String(err)}`;
      }
    } finally {
      btnShare.disabled = false;
      btnShare.textContent = origLabel;
    }
  });

  if (registryBadge) {
    fetch(`${REGISTRY_BASE}/api/listpublishedreleases?limit=20`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.items) && data.items.length > 0) {
          registryBadge.textContent = `Registry Live · ${data.items.length} published`;
        } else {
          registryBadge.textContent = "Registry Live";
        }
      })
      .catch(() => {
        registryBadge.textContent = "Live Registry";
      });
  }

  const sharedSnippetId = new URLSearchParams(window.location.search).get("snippet");
  if (sharedSnippetId) {
    fetch(`${REGISTRY_BASE}/api/getsnippet?id=${encodeURIComponent(sharedSnippetId)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data && typeof data.source_code === "string" && data.source_code.length > 0) {
          if (data.lang === "Forge") {
            selectScenario("forge");
          }
          isCustomLoom = data.lang !== "Forge";
          editor.value = data.source_code;
          if (explain) {
            explain.textContent = `Loaded shared snippet from registry.skylang.dev: ${data.title || sharedSnippetId}`;
          }
          if (unitBanner) {
            unitBanner.hidden = false;
            unitBanner.className = "pg-unit-banner ok";
            unitBanner.textContent = `Loaded shared snippet: ${data.title || sharedSnippetId}`;
          }
          void runAnalyze();
          document.getElementById("playground")?.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      })
      .catch(() => {});
  } else {
    selectScenario("reserve");
  }

  // Brownfield importer section (#import)
  const impSource = document.getElementById("imp-source");
  const impVerdict = document.getElementById("imp-verdict");
  const impTitle = document.getElementById("imp-verdict-title");
  const impMeta = document.getElementById("imp-verdict-meta");
  const impOutput = document.getElementById("imp-output");
  const impBadge = document.getElementById("imp-wasm-badge");
  const impRunBtn = document.getElementById("imp-btn-run");
  const impSendBtn = document.getElementById("imp-send-prover");

  if (!impSource || !impVerdict || !impOutput) return;

  let impKind = "sql";
  let impTab = "lx";
  let lastImport = null;

  function renderImportOutput() {
    if (!lastImport) return;
    if (!lastImport.ok) {
      impOutput.textContent = `Import error: ${lastImport.error || "failed to parse source"}`;
      return;
    }
    impOutput.textContent = impTab === "plan" ? formatLiftPlan(lastImport) : lastImport.source_lx;
  }

  async function runImport() {
    const preset = IMPORT_PRESETS[impKind];
    try {
      const exp = await getWasm();
      const t0 = performance.now();
      const res = callPacked(
        exp,
        exp.wasm_import,
        JSON.stringify({ kind: impKind, source: impSource.value, name: preset.name })
      );
      const elapsed = Math.round((performance.now() - t0) * 100) / 100;
      lastImport = res;
      if (impBadge) impBadge.textContent = `wasm_import · ${elapsed} ms`;
      const ok = Boolean(res.ok && res.verified_e3);
      impVerdict.className = `imp-verdict ${ok ? "pass" : "fail"}`;
      if (res.ok) {
        impTitle.textContent = res.verified_e3
          ? `Imported ${res.system_name}: E3 VERIFIED`
          : `Imported ${res.system_name}: CHECK DIAGNOSTICS`;
        impMeta.textContent = `${res.entities_imported ?? 0} entities · ${res.contracts_imported ?? 0} contracts · ${(res.lift_plan || []).length} lift tasks · ${elapsed} ms`;
      } else {
        impTitle.textContent = "Import Failed";
        impMeta.textContent = String(res.error || "unknown error");
      }
      if (impSendBtn) impSendBtn.disabled = !(res.ok && res.source_lx);
      renderImportOutput();
    } catch (err) {
      if (impBadge) impBadge.textContent = "Wasm unavailable";
      impVerdict.className = "imp-verdict fail";
      impTitle.textContent = "Wasm Importer Error";
      impMeta.textContent = String(err);
    }
  }

  function selectImpKind(kind) {
    impKind = kind;
    impSource.value = IMPORT_PRESETS[kind].source;
    document.querySelectorAll("[data-imp-kind]").forEach((el) => {
      el.classList.toggle("active", el.getAttribute("data-imp-kind") === kind);
    });
    void runImport();
  }

  document.querySelectorAll("[data-imp-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = btn.getAttribute("data-imp-kind");
      if (k && IMPORT_PRESETS[k]) selectImpKind(k);
    });
  });

  document.querySelectorAll("[data-imp-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      impTab = btn.getAttribute("data-imp-tab") || "lx";
      document.querySelectorAll("[data-imp-tab]").forEach((b) => {
        b.classList.toggle("active", b === btn);
      });
      renderImportOutput();
    });
  });

  impRunBtn?.addEventListener("click", () => void runImport());
  impSendBtn?.addEventListener("click", () => {
    if (lastImport?.ok && lastImport.source_lx) {
      loadImportedLoom(lastImport.source_lx, `${impKind.toUpperCase()} -> ${lastImport.system_name}`);
    }
  });

  selectImpKind("sql");
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initPlaygroundAndImporter);
} else {
  initPlaygroundAndImporter();
}
