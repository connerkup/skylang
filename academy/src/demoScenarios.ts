export interface DemoUnitTestConfig {
  contract: string;
  label: string;
  state: Record<string, Record<string, unknown>[]>;
  args: Record<string, unknown>;
}

export interface DemoForgeSpec {
  fnName: string;
  args: Record<string, number>;
  buggyCode: string;
  fixedCode: string;
}

export interface DemoScenario {
  id: string;
  number: string;
  title: string;
  subtitle: string;
  whyTestsMissIt: string;
  fixSummary: string;
  entryFile: string;
  buggyFiles: Record<string, string>;
  fixedFiles: Record<string, string>;
  unitTest: DemoUnitTestConfig;
  forge?: DemoForgeSpec;
}

export const CHEAT_VACUOUS_SOURCE = `system VacuousTrap:
  dof: 1
  entity Account:
    id: UUID
    balance: Currency(USD)
    invariant impossible: balance >= 100.00 && balance <= 50.00
  store Db: Relational<Account>

  contract Touch(id: UUID):
    a = Db.get(Account, id) else "NOT_FOUND"
    Db.save(a)
`;

export const DEMO_SCENARIOS: DemoScenario[] = [
  {
    id: "reserve-floor",
    number: "01",
    title: "Passes Tests, Fails Proof",
    subtitle: "Reserve Floor Bypass",
    whyTestsMissIt:
      "The developer checked `a.balance >= amount` and forgot the $500 reserve floor invariant. A happy-path unit test (`$1000 - $200 = $800`) passes cleanly, while E3 halts fail-closed before any SQL or TypeScript is emitted.",
    fixSummary: "Compute `next_bal` and require `next_bal >= 500.00` before saving.",
    entryFile: "main.lx",
    buggyFiles: {
      "main.lx": `system TreasuryGuard:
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
    Db.save(a)
`,
    },
    fixedFiles: {
      "main.lx": `system TreasuryGuard:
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
    Db.save(a)
`,
    },
    unitTest: {
      contract: "Payout",
      label: "Payout($200.00) on $1,000.00 balance",
      state: {
        Account: [{ id: "acct-1", balance: "1000.00" }],
      },
      args: { id: "acct-1", amount: "200.00" },
    },
  },
  {
    id: "support-idor-state",
    number: "02",
    title: "Support Endpoint Drift",
    subtitle: "IDOR + Illegal State Jump",
    whyTestsMissIt:
      "Happy-path tests run as an in-org `Support` operator against a `Pending` hold and pass. E3 proves that an unguarded `SupportVoidHold` leaks across tenants (`policy`) and allows illegal `Settled -> Voided` jumps (`transitions`).",
    fixSummary: "Enforce `actor.orgId == h.orgId && actor.role == Support` and `h.status == Pending`.",
    entryFile: "main.lx",
    buggyFiles: {
      "main.lx": `system SupportVoid:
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
    Db.save(h)
`,
    },
    fixedFiles: {
      "main.lx": `system SupportVoid:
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
    Db.save(h)
`,
    },
    unitTest: {
      contract: "SupportVoidHold",
      label: "In-org Support voids Pending hold",
      state: {
        Hold: [{ id: "hold-1", orgId: "org-1", status: "Pending" }],
      },
      args: {
        actor: { id: "actor-1", orgId: "org-1", role: "Support" },
        id: "hold-1",
      },
    },
  },
  {
    id: "multifile-forge",
    number: "03",
    title: "Multi-File + Forge Kernel",
    subtitle: "Cross-Module Drift & Verified Wasm",
    whyTestsMissIt:
      "Multi-file Loom projects (`import \"./policy.lx\"`) verify policies and invariants across module boundaries in Wasm, paired with a Forge `.z` fee kernel that fails closed (`LZF001`) until `bps` bounds are proved before lowering to Clay.",
    fixSummary: "Add `require acct.balance >= amount` in `main.lx` and `bps` bounds in `fee.z`.",
    entryFile: "main.lx",
    buggyFiles: {
      "policy.lx": `system TreasuryNet:
  dof: 1
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    invariant solvent: balance >= 0.00

  store Db: Relational<Account>
  policy org_approver on Account: actor.orgId == row.orgId && actor.role == Approver
`,
      "main.lx": `import "./policy.lx"

system TreasuryNet:
  contract Debit(actor: Operator, id: UUID, amount: Currency(USD)):
    guarantee: Atomic
    require amount >= 0.01 && amount <= 10000.00 else "BAD_AMOUNT"
    acct = Db.get(Account, id) else "NOT_FOUND"
    require actor.orgId == acct.orgId && actor.role == Approver else "FORBIDDEN"
    # BUG: missing balance >= amount guard across imported Account invariant!
    acct.balance = acct.balance - amount
    Db.save(acct)
`,
    },
    fixedFiles: {
      "policy.lx": `system TreasuryNet:
  dof: 1
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    invariant solvent: balance >= 0.00

  store Db: Relational<Account>
  policy org_approver on Account: actor.orgId == row.orgId && actor.role == Approver
`,
      "main.lx": `import "./policy.lx"

system TreasuryNet:
  contract Debit(actor: Operator, id: UUID, amount: Currency(USD)):
    guarantee: Atomic
    require amount >= 0.01 && amount <= 10000.00 else "BAD_AMOUNT"
    acct = Db.get(Account, id) else "NOT_FOUND"
    require actor.orgId == acct.orgId && actor.role == Approver else "FORBIDDEN"
    require acct.balance >= amount else "INSUFFICIENT_FUNDS"
    acct.balance = acct.balance - amount
    Db.save(acct)
`,
    },
    unitTest: {
      contract: "Debit",
      label: "Approver debits $50.00 from $250.00 account",
      state: {
        Account: [{ id: "acct-1", orgId: "org-1", balance: "250.00" }],
      },
      args: {
        actor: { id: "actor-1", orgId: "org-1", role: "Approver" },
        id: "acct-1",
        amount: "50.00",
      },
    },
    forge: {
      fnName: "compute_fee_bps",
      args: { amount: 10000, bps: 250 },
      buggyCode: `fn compute_fee_bps(amount: i64, bps: i64) -> i64
  requires amount >= 0 && amount <= 100000
  ensures result >= 0 && result <= amount
{
  // BUG: bps is unguarded (could be negative or > 10000)
  let fee: i64 = (amount * bps) / 10000;
  return fee;
}
`,
      fixedCode: `fn compute_fee_bps(amount: i64, bps: i64) -> i64
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{
  let fee: i64 = (amount * bps) / 10000;
  return fee;
}
`,
    },
  },
];
