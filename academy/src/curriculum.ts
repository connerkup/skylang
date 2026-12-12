import type { Lesson, SandboxTemplate } from "./types";

export const LESSONS: Lesson[] = [
  // --- TRACK 0: HELLO, SKYLANG! ---
  {
    id: "0-1-hello-world",
    track: 0,
    trackTitle: "Hello, SkyLang!",
    number: "0.1",
    title: "Hello, World! (Your First App)",
    tagline: "Read your first Loom file in plain English, add one field, and run it live in the browser.",
    durationMin: 2,
    conceptSummary:
      "Think of a `system` as one tiny backend module: an `entity` defines your database table columns, `store` gives it Postgres storage, and a `contract` is an API action that safely updates a row.",
    whyItMatters:
      "There is no magic boilerplate (`dof` isn't even needed yet!). Change one line here and inspect the `SQL + TS`, `Live Run`, and `Outline` tabs to watch Postgres tables, TypeScript types, and an executable store stay in sync.",
    syntaxSnippet: `system HelloWorld:\n  entity Greeting:\n    id: UUID\n    message: String\n  store Db: Relational<Greeting>`,
    codeBreakdown: [
      { token: "system HelloWorld:", meaning: "Groups your tables (entities) and API actions (contracts) into one verifiable app." },
      { token: "entity Greeting:", meaning: "Defines a database table named Greeting; each indented line below it is a typed column." },
      { token: "id: UUID / message: String", meaning: "Column names followed by their types (`UUID` unique ID, `String` plain text)." },
      { token: "store Db: Relational<Greeting>", meaning: "Gives contracts a handle (`Db`) to read and save `Greeting` rows in PostgreSQL." },
      { token: "contract SayHello(id: UUID, text: String):", meaning: "An API action that loads one Greeting by `id` (`Db.get`), updates `message`, and saves it (`Db.save`)." },
      { token: 'else "NOT_FOUND"', meaning: "Returns error code NOT_FOUND and aborts cleanly if no row exists with that `id`." },
    ],
    starterCode: `system HelloWorld:
  entity Greeting:
    id: UUID
    message: String
    # Step 1: Add \`author: String\` on the next line!
  store Db: Relational<Greeting>

  contract SayHello(id: UUID, text: String):
    g = Db.get(Greeting, id) else "NOT_FOUND"
    g.message = text
    Db.save(g)
`,
    solutionCode: `system HelloWorld:
  entity Greeting:
    id: UUID
    message: String
    author: String
  store Db: Relational<Greeting>

  contract SayHello(id: UUID, text: String):
    g = Db.get(Greeting, id) else "NOT_FOUND"
    g.message = text
    Db.save(g)
`,
    hints: [
      "Click directly below `message: String` (indented 4 spaces) and type `author: String`.",
      "Then click `Run Contract` in the `Live Run` panel on the right to execute `SayHello` against the in-browser seeded table!",
    ],
    checks: [
      { id: "pass", label: "App compiles with zero errors", evaluate: (r) => r.passed && Boolean(r.cert_verification?.ok) },
      {
        id: "added_author",
        label: "Added `author: String` to Greeting (check SQL + TS tab!)",
        evaluate: (r, s) => s.includes("author: String") && r.emitted_sql.includes("author"),
      },
      { id: "ran_hello", label: "Ran `SayHello` in the Live Run tab", evaluate: (_r, _s, ctx) => Boolean(ctx.liveRunTested) },
    ],
  },
  {
    id: "0-2-first-rule",
    track: 0,
    trackTitle: "Hello, SkyLang!",
    number: "0.2",
    title: "Rules That Can Never Break (invariant)",
    tagline: "Write one rule (`count >= 0`) and watch SkyLang catch a subtraction bug before code runs.",
    durationMin: 2,
    expectStarterFail: true,
    conceptSummary:
      "An `invariant` is a law that must always be true for every database row. Notice the red `LXV001` error right now: `SubtractOne` tries `c.count - 1` without checking whether `c.count` is already `0`.",
    whyItMatters:
      "Most bugs in AI-written or rushed backend code happen when someone forgets one edge-case `if` check. Here the compiler refuses to build until every action proves your rule holds.",
    syntaxSnippet: `invariant never_negative: count >= 0\n...\nrequire c.count >= 1 else "ALREADY_ZERO"`,
    codeBreakdown: [
      { token: "count: Int", meaning: "A 32-bit whole-number column named `count`." },
      { token: "invariant never_negative: count >= 0", meaning: "A rule named `never_negative`: Postgres adds a CHECK constraint and SkyLang proves no contract can violate it." },
      { token: 'require c.count >= 1 else "ALREADY_ZERO"', meaning: 'Guard check: stops the action with `"ALREADY_ZERO"` unless `c.count` is at least 1.' },
      { token: "LXV001", meaning: "Verification failure code meaning a path could violate an invariant or arithmetic bound." },
    ],
    starterCode: `system CounterApp:
  entity Counter:
    id: UUID
    count: Int
    invariant never_negative: count >= 0
  store Db: Relational<Counter>

  contract SubtractOne(id: UUID):
    c = Db.get(Counter, id) else "NOT_FOUND"
    # SkyLang caught a bug! What if c.count is already 0?
    # Add: require c.count >= 1 else "ALREADY_ZERO"
    c.count = c.count - 1
    Db.save(c)
`,
    solutionCode: `system CounterApp:
  entity Counter:
    id: UUID
    count: Int
    invariant never_negative: count >= 0
  store Db: Relational<Counter>

  contract SubtractOne(id: UUID):
    c = Db.get(Counter, id) else "NOT_FOUND"
    require c.count >= 1 else "ALREADY_ZERO"
    c.count = c.count - 1
    Db.save(c)
`,
    hints: [
      "You need to prove `c.count - 1 >= 0`, which means checking `c.count >= 1` first.",
      'Add `require c.count >= 1 else "ALREADY_ZERO"` right above `c.count = c.count - 1`.',
    ],
    checks: [
      { id: "pass", label: "Guard added — SkyLang proved count never goes negative", evaluate: (r) => r.passed && r.diagnostics.length === 0 && Boolean(r.cert_verification?.ok) },
      { id: "has_require", label: "Guards subtraction with `require c.count >= 1`", evaluate: (_, s) => s.includes("require c.count >= 1") },
    ],
  },
  {
    id: "0-3-safe-addition",
    track: 0,
    trackTitle: "Hello, SkyLang!",
    number: "0.3",
    title: "Overflow Caps & guarantee: Atomic",
    tagline: "Prevent 32-bit integer overflow when adding and make every contract all-or-nothing.",
    durationMin: 3,
    expectStarterFail: true,
    conceptSummary:
      "`Int` is a 32-bit integer capped at 2,147,483,647. Adding `1` without an upper cap could wrap or overflow `Int`! Adding `require c.count <= 10000` proves `c.count + 1` always fits, while `guarantee: Atomic` keeps database writes all-or-nothing.",
    whyItMatters:
      "You only add guards for facts you want enforced (`c.count >= 1` for subtraction, an upper cap for addition). Click any keyword in the editor to see its plain-English meaning in the status bar.",
    syntaxSnippet: `guarantee: Atomic\nrequire c.count <= 10000 else "MAX_COUNT"`,
    codeBreakdown: [
      { token: "guarantee: Atomic", meaning: "All database reads/writes in this contract succeed together or roll back cleanly if any `require` fails." },
      { token: "Int", meaning: "Signed 32-bit integer (-2,147,483,648 to 2,147,483,647; PostgreSQL INT)." },
      { token: "Quantity", meaning: "Larger 53-bit whole number (±9,007,199,254,740,991) safe across Postgres and JavaScript JSON." },
      { token: "Currency(USD)", meaning: "Exact fixed-point money in cents (e.g. `12.50`), eliminating floating-point rounding bugs." },
    ],
    starterCode: `system CounterApp:
  entity Counter:
    id: UUID
    count: Int
    invariant never_negative: count >= 0
  store Db: Relational<Counter>

  contract Increment(id: UUID):
    guarantee: Atomic
    c = Db.get(Counter, id) else "NOT_FOUND"
    # Int maxes out at 2,147,483,647. Add a cap before adding 1:
    # require c.count <= 10000 else "MAX_COUNT"
    c.count = c.count + 1
    Db.save(c)
`,
    solutionCode: `system CounterApp:
  entity Counter:
    id: UUID
    count: Int
    invariant never_negative: count >= 0
  store Db: Relational<Counter>

  contract Increment(id: UUID):
    guarantee: Atomic
    c = Db.get(Counter, id) else "NOT_FOUND"
    require c.count <= 10000 else "MAX_COUNT"
    c.count = c.count + 1
    Db.save(c)
`,
    hints: [
      "SkyLang does not know how large `c.count` already is in the database unless you check an upper bound first.",
      'Add `require c.count <= 10000 else "MAX_COUNT"` right before `c.count = c.count + 1`.',
    ],
    checks: [
      { id: "pass", label: "Upper cap added — overflow proven impossible", evaluate: (r) => r.passed && r.diagnostics.length === 0 && Boolean(r.cert_verification?.ok) },
      { id: "has_atomic", label: "Keeps `guarantee: Atomic` transaction safety", evaluate: (_, s) => s.includes("guarantee: Atomic") },
    ],
  },

  // --- TRACK 1: LOOM FOUNDATIONS ---
  {
    id: "1-1-first-system",
    track: 1,
    trackTitle: "Loom Foundations",
    number: "1.1",
    title: "Your First System & Entity",
    tagline: "Declare a persistent domain entity backed by a relational PostgreSQL store.",
    durationMin: 3,
    conceptSummary:
      "Every SkyLang specification begins with a `system` block that bounds your backend's entities, stores, and contracts. Instead of writing migrations and TypeScript models separately, you declare an `entity` once and bind it to `Relational<Entity>`.",
    whyItMatters:
      "When schemas and application code drift apart, production deploys fail on missing columns or wrong types. SkyLang emits SQL DDL and typed TypeScript interfaces from one verified source of truth.",
    syntaxSnippet: `system LedgerSys:\n  entity Account:\n    id: UUID\n    balance: Quantity\n    invariant nonneg: balance >= 0\n  store Db: Relational<Account>`,
    codeBreakdown: [
      { token: "system LedgerSys:", meaning: "Top-level container for this ledger backend." },
      { token: "entity Account:", meaning: "Relational table `Account` with typed fields and row invariants." },
      { token: "balance: Quantity", meaning: "53-bit integer column for whole-unit balances." },
      { token: "invariant nonneg: balance >= 0", meaning: "Named law enforced in Postgres (CHECK constraint) and proved across all contracts." },
      { token: "store Db: Relational<Account>", meaning: "Binds variable `Db` to the PostgreSQL table backing `Account`." },
    ],
    starterCode: `system LedgerSys:
  entity Account:
    id: UUID
    # TODO: Add balance: Quantity and invariant nonneg: balance >= 0
  store Db: Relational<Account>
`,
    solutionCode: `system LedgerSys:
  entity Account:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Account>
`,
    hints: [
      "Add `balance: Quantity` indented under `entity Account:`.",
      "Add `invariant nonneg: balance >= 0` directly below `balance: Quantity`.",
    ],
    checks: [
      { id: "pass", label: "System compiles with zero errors", evaluate: (r) => r.passed },
      {
        id: "has_sql_chk",
        label: "Emitted SQL contains CHECK constraint on balance",
        evaluate: (r) => r.emitted_sql.includes("CHECK") && r.emitted_sql.includes("balance"),
      },
    ],
  },
  {
    id: "1-2-bounded-types",
    track: 1,
    trackTitle: "Loom Foundations",
    number: "1.2",
    title: "Bounded Types & First Contract",
    tagline: "Write a transactional contract that reads, checks, and saves state atomically.",
    durationMin: 4,
    conceptSummary:
      "Contracts describe atomic state transitions. Using `Db.get(Entity, id)` fetches a locked row, `require` enforces business preconditions before mutating fields, and `Db.save(row)` persists the updated entity.",
    whyItMatters:
      "Unbounded integers and missing row locks lead to race conditions and silent overflows. Every `Quantity` in Loom is statically bounded to `±(2^53 - 1)` (safe in Postgres and JSON), and `Db.get` emits `SELECT ... FOR UPDATE` in PostgreSQL.",
    syntaxSnippet: `contract Credit(id: UUID, amount: Quantity):\n  guarantee: Atomic\n  require amount >= 1 else "BAD_AMT"\n  require amount <= 1000 else "MAX_AMT"`,
    codeBreakdown: [
      { token: "contract Credit(id: UUID, amount: Quantity):", meaning: "Declares an API endpoint / transaction taking a wallet ID and quantity." },
      { token: "guarantee: Atomic", meaning: "Ensures every read/write runs inside one atomic SQL transaction." },
      { token: "w = Db.get(Wallet, id) else \"NF\"", meaning: "Loads and locks the `Wallet` row, or returns error `\"NF\"` if missing." },
      { token: "w.balance = w.balance + amount; Db.save(w)", meaning: "Updates the field in memory and persists it back to the database." },
    ],
    starterCode: `system WalletApp:
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    require amount <= 1000 else "MAX_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    # TODO: Add amount to w.balance and call Db.save(w)
`,
    solutionCode: `system WalletApp:
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    require amount <= 1000 else "MAX_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amount
    Db.save(w)
`,
    hints: [
      "Mutate the wallet balance with `w.balance = w.balance + amount`.",
      "Finish the contract with `Db.save(w)` so the SQL/TS emitters persist the change.",
    ],
    checks: [
      { id: "pass", label: "Contract verified by E3", evaluate: (r) => r.passed && r.obligations_count >= 1 },
      { id: "mutates", label: "Updates w.balance and saves w", evaluate: (_, s) => s.includes("w.balance + amount") && s.includes("Db.save(w)") },
    ],
  },
  {
    id: "1-3-catch-underflow",
    track: 1,
    trackTitle: "Loom Foundations",
    number: "1.3",
    title: "Catching Your First Underflow (LXV001)",
    tagline: "See SkyLang fail closed on an unguarded debit — then guard it properly.",
    durationMin: 4,
    expectStarterFail: true,
    conceptSummary:
      "Notice the red `LXV001` diagnostic right now! `Debit` subtracts `amount` from `w.balance`, which could drive `balance` negative and violate `invariant nonneg: balance >= 0`. SkyLang refuses to emit code until you prove safety.",
    whyItMatters:
      "Negative-balance exploits in ledgers, gift cards, and inventory happen when a developer or AI agent forgets a single `>=` precondition. Here, the compiler catches it at edit time.",
    syntaxSnippet: `require w.balance >= amount else "INSUFFICIENT"`,
    codeBreakdown: [
      { token: 'require amount >= 1 else "BAD_AMT"', meaning: "Rejects zero or negative debit requests up front." },
      { token: 'require w.balance >= amount else "INSUFFICIENT"', meaning: "Proves `w.balance - amount >= 0`, clearing the `LXV001` error." },
    ],
    starterCode: `system WalletApp:
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Debit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    # BUG: Missing balance >= amount check triggers LXV001!
    w.balance = w.balance - amount
    Db.save(w)
`,
    solutionCode: `system WalletApp:
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Debit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance >= amount else "INSUFFICIENT"
    w.balance = w.balance - amount
    Db.save(w)
`,
    hints: [
      "Add a `require` guard checking `w.balance >= amount` before subtracting.",
      'Write `require w.balance >= amount else "INSUFFICIENT"` right above `w.balance = w.balance - amount`.',
    ],
    checks: [
      { id: "pass", label: "Underflow fixed and verified (LXV001 cleared)", evaluate: (r) => r.passed && r.diagnostics.length === 0 },
      { id: "has_cert", label: "E3 proof_cert.json verified", evaluate: (r) => Boolean(r.cert_verification?.ok) },
    ],
  },

  // --- TRACK 2: CONSTRUCTIVE E3 PROOFS ---
  {
    id: "2-1-require-guards",
    track: 2,
    trackTitle: "Constructive E3 Proofs",
    number: "2.1",
    title: "Guarding State with require",
    tagline: "Tighten abstract intervals so E3 proves multi-step invariants without Z3.",
    durationMin: 4,
    expectStarterFail: true,
    conceptSummary:
      "The Constructive E3 kernel uses interval arithmetic (`[lo, hi]`) and difference bounds instead of an external SMT solver. Every `require` statement narrows variable intervals along the execution path.",
    whyItMatters:
      "Zero-Z3 constructive proofs run in ~0.05 ms and produce tiny, auditable proof witnesses that can be verified by a 600-line Rust binary without trusting a giant C++ solver.",
    syntaxSnippet: `require qty >= 1 else "MIN"\nrequire stock.onHand >= qty else "OUT_OF_STOCK"`,
    starterCode: `system Warehouse:
  dof: 1
  entity Stock:
    id: UUID
    onHand: Quantity
    invariant nonneg: onHand >= 0
  store Db: Relational<Stock>

  contract Ship(id: UUID, qty: Quantity):
    guarantee: Atomic
    require qty >= 1 else "MIN"
    s = Db.get(Stock, id) else "NF"
    # TODO: Guard against shipping more than s.onHand
    s.onHand = s.onHand - qty
    Db.save(s)
`,
    solutionCode: `system Warehouse:
  dof: 1
  entity Stock:
    id: UUID
    onHand: Quantity
    invariant nonneg: onHand >= 0
  store Db: Relational<Stock>

  contract Ship(id: UUID, qty: Quantity):
    guarantee: Atomic
    require qty >= 1 else "MIN"
    s = Db.get(Stock, id) else "NF"
    require s.onHand >= qty else "OUT_OF_STOCK"
    s.onHand = s.onHand - qty
    Db.save(s)
`,
    hints: [
      "E3 needs to know `s.onHand - qty >= 0` before the subtraction.",
      'Add `require s.onHand >= qty else "OUT_OF_STOCK"` before `s.onHand = s.onHand - qty`.',
    ],
    checks: [
      { id: "pass", label: "All E3 obligations proved constructively", evaluate: (r) => r.passed && r.obligations_count >= 1 },
    ],
  },
  {
    id: "2-2-overflow-bounds",
    track: 2,
    trackTitle: "Constructive E3 Proofs",
    number: "2.2",
    title: "Preventing Arithmetic Overflow",
    tagline: "Bound both operands of an addition so 64-bit integer overflow is impossible.",
    durationMin: 4,
    expectStarterFail: true,
    conceptSummary:
      "In `TopUp`, `balance` is `Quantity` (`[0, i64::MAX]`). Adding `amount` (`[1, i64::MAX]`) without upper bounds creates an interval whose upper endpoint exceeds `i64::MAX`, triggering an overflow diagnostic.",
    whyItMatters:
      "Silent integer wrap-around is a classic financial bug. SkyLang checks upper bounds mechanically on every `+`, `-`, and `*`.",
    syntaxSnippet: `require amount <= 10000 else "MAX_TOPUP"\nrequire acc.balance <= 1000000 else "MAX_BAL"`,
    starterCode: `system Bank:
  dof: 1
  entity Account:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Account>

  contract TopUp(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "MIN"
    acc = Db.get(Account, id) else "NF"
    # BUG: Unbounded addition overflows i64! Add upper bounds on amount and acc.balance.
    acc.balance = acc.balance + amount
    Db.save(acc)
`,
    solutionCode: `system Bank:
  dof: 1
  entity Account:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Account>

  contract TopUp(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "MIN"
    require amount <= 10000 else "MAX_TOPUP"
    acc = Db.get(Account, id) else "NF"
    require acc.balance <= 1000000 else "MAX_BAL"
    acc.balance = acc.balance + amount
    Db.save(acc)
`,
    hints: [
      "Add an upper bound on `amount`, such as `require amount <= 10000 else \"MAX_TOPUP\"`.",
      "Also add an upper bound on `acc.balance`, e.g. `require acc.balance <= 1000000 else \"MAX_BAL\"`.",
    ],
    checks: [
      { id: "pass", label: "Addition proven overflow-free", evaluate: (r) => r.passed && r.diagnostics.length === 0 },
    ],
  },
  {
    id: "2-3-tamper-proof-certs",
    track: 2,
    trackTitle: "Constructive E3 Proofs",
    number: "2.3",
    title: "Tamper-Proof Certificates (proof_cert.json)",
    tagline: "Inspect the SHA-256 certificate and test the zero-dep Rust verifier's tamper rejection.",
    durationMin: 3,
    conceptSummary:
      "Every verified E3 compilation emits a canonical `skylang.proof_cert.v2` JSON document. It carries the contract IR of your source, from which the checker derives every obligation; each obligation carries an independent constructive witness (`interval_bound`, `ir_farkas`, etc.) and SHA-256 digest.",
    whyItMatters:
      "You don't have to trust the compiler or Z3 when deploying. Open the **Certificate** tab on the right and click **Tamper Root Hash** or **Forge Witness** to watch `skylang-e3` reject forged proofs in real time.",
    syntaxSnippet: `skylang verify-cert dist/proof_cert.json --native --strict-no-oracle`,
    starterCode: `system CertDemo:
  dof: 1
  entity Vault:
    id: UUID
    chips: Quantity
    invariant nonneg: chips >= 0
  store Db: Relational<Vault>

  contract Mint(id: UUID, qty: Quantity):
    guarantee: Atomic
    require qty >= 1 else "MIN"
    require qty <= 500 else "MAX"
    v = Db.get(Vault, id) else "NF"
    require v.chips <= 50000 else "CAP"
    v.chips = v.chips + qty
    Db.save(v)
`,
    solutionCode: `system CertDemo:
  dof: 1
  entity Vault:
    id: UUID
    chips: Quantity
    invariant nonneg: chips >= 0
  store Db: Relational<Vault>

  contract Mint(id: UUID, qty: Quantity):
    guarantee: Atomic
    require qty >= 1 else "MIN"
    require qty <= 500 else "MAX"
    v = Db.get(Vault, id) else "NF"
    require v.chips <= 50000 else "CAP"
    v.chips = v.chips + qty
    Db.save(v)
`,
    hints: [
      "Open the Certificate tab in the right-hand Inspector.",
      "Click any Tamper Lab button (e.g. 'Tamper Root Hash') to test fail-closed verification.",
    ],
    checks: [
      { id: "pass", label: "Valid certificate emitted & verified", evaluate: (r) => Boolean(r.cert_verification?.ok) },
      { id: "tamper", label: "Tested Tamper Lab in the Certificate tab", evaluate: (_, __, ctx) => ctx.tamperTested },
    ],
  },

  // --- TRACK 3: BRANCHING, RELATIONS & DOF ---
  {
    id: "3-1-branching",
    track: 3,
    trackTitle: "Branching & Relations",
    number: "3.1",
    title: "Path-Sensitive Branching (if / else)",
    tagline: "Refine intervals separately in then/else branches and join them safely.",
    durationMin: 4,
    expectStarterFail: true,
    conceptSummary:
      "Inside an `if condition:` block, E3 refines the `then` environment assuming `condition` is true, and the `else` environment assuming `condition` is false, then joins both post-states.",
    whyItMatters:
      "Conditional fee/discount logic often breaks invariants only on one branch (like when `discount > total`). Path-sensitive analysis checks every branch automatically.",
    syntaxSnippet: `if w.balance >= fee:\n  w.balance = w.balance - fee\nelse:\n  w.balance = 0`,
    starterCode: `system FeeEngine:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract ChargeFee(id: UUID, fee: Quantity):
    guarantee: Atomic
    require fee >= 1 else "BAD_FEE"
    require fee <= 500 else "MAX_FEE"
    w = Db.get(Wallet, id) else "NF"
    # BUG: Unconditional subtraction fails when w.balance < fee!
    # Wrap in: if w.balance >= fee: ... else: w.balance = 0
    w.balance = w.balance - fee
    Db.save(w)
`,
    solutionCode: `system FeeEngine:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract ChargeFee(id: UUID, fee: Quantity):
    guarantee: Atomic
    require fee >= 1 else "BAD_FEE"
    require fee <= 500 else "MAX_FEE"
    w = Db.get(Wallet, id) else "NF"
    if w.balance >= fee:
      w.balance = w.balance - fee
    else:
      w.balance = 0
    Db.save(w)
`,
    hints: [
      "Replace the direct subtraction with `if w.balance >= fee:` followed by `w.balance = w.balance - fee`.",
      "Add an `else:` branch that clamps `w.balance = 0`.",
    ],
    checks: [
      { id: "pass", label: "Both branches preserve nonneg invariant", evaluate: (r) => r.passed && r.diagnostics.length === 0 },
      { id: "has_if", label: "Uses conditional if / else", evaluate: (_, s) => s.includes("if ") && s.includes("else:") },
    ],
  },
  {
    id: "3-2-difference-bounds",
    track: 3,
    trackTitle: "Branching & Relations",
    number: "3.2",
    title: "Difference Bounds (balance >= reserved)",
    tagline: "Prove relational invariants between two fields using symbolic difference bounds.",
    durationMin: 5,
    expectStarterFail: true,
    conceptSummary:
      "Entity invariants often relate two fields, such as `balance >= reserved`. E3 tracks relational differences `(balance - reserved)` alongside individual intervals so guarded reservations preserve the invariant.",
    whyItMatters:
      "Checking `reserved >= 0` and `balance >= 0` individually is not enough to prevent double-spending reserved funds. Relational difference bounds prove `balance >= reserved` end-to-end.",
    syntaxSnippet: `require w.balance - w.reserved >= amount else "INSUFFICIENT"\nw.reserved = w.reserved + amount`,
    starterCode: `system Escrow:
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
    require amount <= 1000 else "MAX_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.reserved <= 1000000 else "CAP"
    # BUG: Missing check that free balance (w.balance - w.reserved) covers amount!
    w.reserved = w.reserved + amount
    Db.save(w)
`,
    solutionCode: `system Escrow:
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
    require amount <= 1000 else "MAX_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.reserved <= 1000000 else "CAP"
    require w.balance - w.reserved >= amount else "INSUFFICIENT"
    w.reserved = w.reserved + amount
    Db.save(w)
`,
    hints: [
      "You need to prove `w.balance - (w.reserved + amount) >= 0`.",
      'Add `require w.balance - w.reserved >= amount else "INSUFFICIENT"` before updating `w.reserved`.',
    ],
    checks: [
      { id: "pass", label: "Relational invariant cover (balance >= reserved) proven", evaluate: (r) => r.passed && r.obligations_count >= 2 },
    ],
  },
  {
    id: "3-3-dof-envelope",
    track: 3,
    trackTitle: "Branching & Relations",
    number: "3.3",
    title: "Degrees of Freedom (dof: 0 vs dof: k)",
    tagline: "Understand optional `dof` — why it defaults to 1, why `dof: 0` halts, and how `outcomes` express design freedom.",
    durationMin: 3,
    expectStarterFail: true,
    conceptSummary:
      "`dof` ('Degrees of Freedom') is optional and defaults to `1` — meaning your spec describes one exact, deterministic backend behavior. Setting `dof: 0` means over-constrained / impossible (`LXD002`), while `dof: k` on a contract lets an architect leave `k` explicit `outcomes` open until `skylang collapse` picks one.",
    whyItMatters:
      "Most normal systems omit `dof` (leaving it at `1`). When requirements contradict each other or you intentionally leave an engineering decision open across `outcomes: Fast, Normal`, `dof` tracks that choice mechanically.",
    syntaxSnippet: `system Triage:\n  dof: 1\n  contract Route(id: UUID, prio: Quantity):\n    dof: 2\n    outcomes: Fast, Normal`,
    codeBreakdown: [
      { token: "dof: 1 (default when omitted)", meaning: "One unique, concrete implementation — standard setting for normal apps." },
      { token: "dof: 0", meaning: "Over-constrained / zero valid worlds; compiler halts immediately with LXD002." },
      { token: "dof: 2 + outcomes: Fast, Normal", meaning: "Leaves 2 explicit named branches open at contract level until `skylang collapse`." },
    ],
    starterCode: `system Triage:
  # BUG: dof: 0 means overspecified / empty world set (LXD002)!
  # Change dof to 1 and verify the contract passes.
  dof: 0
  entity Ticket:
    id: UUID
    prio: Quantity
    invariant nonneg: prio >= 0
  store Db: Relational<Ticket>

  contract SetPriority(id: UUID, prio: Quantity):
    dof: 2
    outcomes: Fast, Normal
    guarantee: Atomic
    require prio >= 0 && prio <= 100 else "BAD_PRIO"
    t = Db.get(Ticket, id) else "NF"
    t.prio = prio
    Db.save(t)
`,
    solutionCode: `system Triage:
  dof: 1
  entity Ticket:
    id: UUID
    prio: Quantity
    invariant nonneg: prio >= 0
  store Db: Relational<Ticket>

  contract SetPriority(id: UUID, prio: Quantity):
    dof: 2
    outcomes: Fast, Normal
    guarantee: Atomic
    require prio >= 0 && prio <= 100 else "BAD_PRIO"
    t = Db.get(Ticket, id) else "NF"
    t.prio = prio
    Db.save(t)
`,
    hints: [
      "Look at the `LXD002` diagnostic at line 4 (`dof: 0`).",
      "Change `dof: 0` on `system Triage` to `dof: 1`.",
    ],
    checks: [
      { id: "pass", label: "System DoF collapses cleanly (LXD002 cleared)", evaluate: (r) => r.passed && r.diagnostics.length === 0 },
    ],
  },

  // --- TRACK 4: PRODUCTION STACK ---
  {
    id: "4-1-principals-rbac",
    track: 4,
    trackTitle: "Production Stack",
    number: "4.1",
    title: "Principals & RBAC Authorization",
    tagline: "Bind HS256 JWT principals directly to contracts so auth checks cannot be forgotten.",
    durationMin: 4,
    conceptSummary:
      "Declaring a `principal Operator` and passing `actor: Operator` into a contract automatically wires HS256 JWT middleware in `skylang build`'s emitted Express server and enforces role checks.",
    whyItMatters:
      "Broken object-level and role-level authorization is the #1 OWASP API vulnerability. In SkyLang, auth is part of the verified contract signature.",
    syntaxSnippet: `principal Operator:\n  userId: UUID\n  role: String\ncontract AdminMint(actor: Operator, id: UUID, amt: Quantity):`,
    starterCode: `system Treasury:
  dof: 1
  principal Operator:
    userId: UUID
    role: String
  entity Vault:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Vault>

  contract AdminCredit(actor: Operator, id: UUID, amt: Quantity):
    guarantee: Atomic
    # TODO: Add require actor.role == "admin" else "FORBIDDEN"
    require amt >= 1 else "MIN"
    require amt <= 1000 else "MAX"
    v = Db.get(Vault, id) else "NF"
    require v.balance <= 1000000 else "CAP"
    v.balance = v.balance + amt
    Db.save(v)
`,
    solutionCode: `system Treasury:
  dof: 1
  principal Operator:
    userId: UUID
    role: String
  entity Vault:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Vault>

  contract AdminCredit(actor: Operator, id: UUID, amt: Quantity):
    guarantee: Atomic
    require actor.role == "admin" else "FORBIDDEN"
    require amt >= 1 else "MIN"
    require amt <= 1000 else "MAX"
    v = Db.get(Vault, id) else "NF"
    require v.balance <= 1000000 else "CAP"
    v.balance = v.balance + amt
    Db.save(v)
`,
    hints: [
      "Add an authorization precondition checking `actor.role == \"admin\"`.",
      'Insert `require actor.role == "admin" else "FORBIDDEN"` inside `AdminCredit`.',
    ],
    checks: [
      { id: "pass", label: "Contract compiles cleanly", evaluate: (r) => r.passed },
      { id: "has_rbac", label: "Enforces actor.role == \"admin\"", evaluate: (_, s) => s.includes('actor.role == "admin"') },
    ],
  },
  {
    id: "4-2-brace-vs-indent",
    track: 4,
    trackTitle: "Production Stack",
    number: "4.2",
    title: "Brace vs Pythonic Loom Syntax",
    tagline: "Translate a Pythonic indentation spec into canonical brace (`{ ... }`) Loom syntax.",
    durationMin: 4,
    conceptSummary:
      "Loom supports two equivalent surface syntaxes: Pythonic indentation (`:` blocks with `require`) and brace syntax (`{ ... }` blocks with `onExecute { ensure ... else reject(...) }`). Both lower to the exact same AST and E3 prover.",
    whyItMatters:
      "Teams coming from TypeScript/Rust often prefer braces; teams coming from Python prefer indentation. You can read and maintain both effortlessly.",
    syntaxSnippet: `system BoxApp {\n  dof: 1\n  contract Add(id: UUID, amt: Quantity) {\n    guarantee: Atomic\n    onExecute {\n      ensure amt >= 1 else reject("MIN")\n    }\n  }\n}`,
    starterCode: `system BoxApp {
  dof: 1
  entity Box {
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  }
  store Db: Relational<Box>

  contract Add(id: UUID, amt: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amt >= 1 && amt <= 100 else reject("BAD_AMT")
      b = Db.get(Box, id) else reject("NF")
      # TODO: ensure b.qty <= 10000 else reject("CAP")
      b.qty = b.qty + amt
      Db.save(b)
    }
  }
}
`,
    solutionCode: `system BoxApp {
  dof: 1
  entity Box {
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  }
  store Db: Relational<Box>

  contract Add(id: UUID, amt: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amt >= 1 && amt <= 100 else reject("BAD_AMT")
      b = Db.get(Box, id) else reject("NF")
      ensure b.qty <= 10000 else reject("CAP")
      b.qty = b.qty + amt
      Db.save(b)
    }
  }
}
`,
    hints: [
      "Inside `onExecute { ... }`, use `ensure ... else reject(\"...\")`.",
      'Add `ensure b.qty <= 10000 else reject("CAP")` before `b.qty = b.qty + amt`.',
    ],
    checks: [
      { id: "pass", label: "Brace-syntax contract passes E3", evaluate: (r) => r.passed && r.obligations_count >= 1 },
      { id: "brace", label: "Uses brace syntax", evaluate: (_, s) => s.includes("{") && s.includes("onExecute") },
    ],
  },
  {
    id: "4-3-multi-contract",
    track: 4,
    trackTitle: "Production Stack",
    number: "4.3",
    title: "Multi-Contract State Machines",
    tagline: "Verify Deposit, Reserve, and Release simultaneously over one shared entity.",
    durationMin: 5,
    expectStarterFail: true,
    conceptSummary:
      "Every contract in a system must preserve every invariant of every entity it touches. If `Deposit` passes, `Reserve` passes, and `Release` breaks `reserved >= 0`, the whole build halts.",
    whyItMatters:
      "Adding a new endpoint months later cannot silently violate an invariant assumed by existing contracts.",
    syntaxSnippet: `contract Release(id: UUID, amt: Quantity):\n  require w.reserved >= amt else "OVER_RELEASE"\n  w.reserved = w.reserved - amt`,
    starterCode: `system MultiOps:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    reserved: Quantity
    invariant nonneg: balance >= 0
    invariant res_nonneg: reserved >= 0
    invariant cover: balance >= reserved
  store Db: Relational<Wallet>

  contract Deposit(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 1000 else "MAX"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amt
    Db.save(w)

  contract Release(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    w = Db.get(Wallet, id) else "NF"
    # BUG: Unchecked subtraction from w.reserved!
    w.reserved = w.reserved - amt
    Db.save(w)
`,
    solutionCode: `system MultiOps:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    reserved: Quantity
    invariant nonneg: balance >= 0
    invariant res_nonneg: reserved >= 0
    invariant cover: balance >= reserved
  store Db: Relational<Wallet>

  contract Deposit(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 1000 else "MAX"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amt
    Db.save(w)

  contract Release(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    w = Db.get(Wallet, id) else "NF"
    require w.reserved >= amt else "OVER_RELEASE"
    w.reserved = w.reserved - amt
    Db.save(w)
`,
    hints: [
      "Check the diagnostic banner at the top of `Live Run` to see why `Release` fails.",
      'Add `require w.reserved >= amt else "OVER_RELEASE"` before `w.reserved = w.reserved - amt`.',
    ],
    checks: [
      { id: "pass", label: "All 6 obligations across Deposit & Release proven", evaluate: (r) => r.passed && r.obligations_count >= 6 },
    ],
  },

  // --- TRACK 5: CAPSTONE ---
  {
    id: "5-1-capstone",
    track: 5,
    trackTitle: "Capstone",
    number: "5.1",
    title: "AI-Agent PR Review: Fix the Broken Escrow",
    tagline: "Fix 3 realistic AI-generated bugs in an Escrow system until E3 proves every contract.",
    durationMin: 6,
    expectStarterFail: true,
    conceptSummary:
      "An AI coding agent generated `EscrowControl`, but introduced three classic bugs: (1) `dof: 0`, (2) missing overflow caps in `Fund`, and (3) missing `w.balance - w.reserved >= amt` in `Hold`. Fix all three!",
    whyItMatters:
      "This is the real-world SkyLang workflow: let an agent draft fast, let E3/Z3 mechanically gate every PR, and ship with a cryptographic `proof_cert.json`.",
    syntaxSnippet: `# 1) dof: 1\n# 2) require w.balance <= 1000000 else "CAP"\n# 3) require w.balance - w.reserved >= amt else "INSUFFICIENT"`,
    starterCode: `system EscrowControl:
  # Bug 1: Overspecified DoF
  dof: 0
  entity EscrowAccount:
    id: UUID
    balance: Quantity
    reserved: Quantity
    invariant nonneg: balance >= 0
    invariant cover: balance >= reserved
  store Db: Relational<EscrowAccount>

  contract Fund(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    # Bug 2: Missing upper bounds on amt and w.balance
    w = Db.get(EscrowAccount, id) else "NF"
    w.balance = w.balance + amt
    Db.save(w)

  contract Hold(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 5000 else "MAX"
    w = Db.get(EscrowAccount, id) else "NF"
    require w.reserved <= 1000000 else "CAP"
    # Bug 3: Missing free-balance guard (w.balance - w.reserved >= amt)
    w.reserved = w.reserved + amt
    Db.save(w)
`,
    solutionCode: `system EscrowControl:
  dof: 1
  entity EscrowAccount:
    id: UUID
    balance: Quantity
    reserved: Quantity
    invariant nonneg: balance >= 0
    invariant cover: balance >= reserved
  store Db: Relational<EscrowAccount>

  contract Fund(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 50000 else "MAX_FUND"
    w = Db.get(EscrowAccount, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amt
    Db.save(w)

  contract Hold(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 5000 else "MAX"
    w = Db.get(EscrowAccount, id) else "NF"
    require w.reserved <= 1000000 else "CAP"
    require w.balance - w.reserved >= amt else "INSUFFICIENT"
    w.reserved = w.reserved + amt
    Db.save(w)
`,
    hints: [
      "Fix `dof: 0` -> `dof: 1` first so the contracts run verification.",
      "Add upper bounds (`amt <= 50000`, `w.balance <= 1000000`) in `Fund`, and `require w.balance - w.reserved >= amt else \"INSUFFICIENT\"` in `Hold`.",
    ],
    checks: [
      { id: "pass", label: "All contracts pass E3 with zero diagnostics", evaluate: (r) => r.passed && r.obligations_count >= 4 },
      { id: "cert", label: "Signed proof_cert.json verified strictly", evaluate: (r) => Boolean(r.cert_verification?.ok) },
    ],
  },
  {
    id: "6-1-currency-refinements",
    track: 6,
    trackTitle: "Loom v1.3 & Live Execution",
    number: "6.1",
    title: "Exact Currency(USD) & Refinements",
    tagline: "Eliminate IEEE-754 cent rounding bugs with exact fixed-point Currency and refine types.",
    durationMin: 4,
    expectStarterFail: true,
    conceptSummary:
      "Currency(USD) compiles to 64-bit minor units (cents) with NUMERIC(12, 2) SQL emission. Combine refine types (where self >= 0.01 && self <= 2500.00) with if / elif / else paths.",
    whyItMatters:
      "Financial ledgers cannot silently round 0.10 + 0.20 != 0.30, and every branch in elif chains must still satisfy every entity invariant.",
    syntaxSnippet: `refine TxAmount: Currency(USD) where self >= 0.01 && self <= 2500.00\nif (tier == 0):\n  v.balance += amount\nelif (tier == 1):\n  require v.balance >= amount else "INSUFFICIENT"`,
    starterCode: `system CurrencyVault:
  dof: 1
  refine TxAmount: Currency(USD) where self >= 0.01 && self <= 2500.00

  entity Vault:
    id: UUID
    balance: Currency(USD)
    invariant nonneg: balance >= 0.00

  store Db: Relational<Vault>

  contract Adjust(id: UUID, amount: TxAmount, tier: Int):
    guarantee: Atomic
    require tier >= 0 && tier <= 2 else "TIER"
    v = Db.get(Vault, id) else "NF"
    if (tier == 0):
      require v.balance <= 50000.00 else "CAP"
      v.balance += amount
    elif (tier == 1):
      # Bug: missing v.balance >= amount guard before debit!
      v.balance -= amount
    else:
      v.balance += 0.00
    Db.save(v)
`,
    solutionCode: `system CurrencyVault:
  dof: 1
  refine TxAmount: Currency(USD) where self >= 0.01 && self <= 2500.00

  entity Vault:
    id: UUID
    balance: Currency(USD)
    invariant nonneg: balance >= 0.00

  store Db: Relational<Vault>

  contract Adjust(id: UUID, amount: TxAmount, tier: Int):
    guarantee: Atomic
    require tier >= 0 && tier <= 2 else "TIER"
    v = Db.get(Vault, id) else "NF"
    if (tier == 0):
      require v.balance <= 50000.00 else "CAP"
      v.balance += amount
    elif (tier == 1):
      require v.balance >= amount else "INSUFFICIENT"
      v.balance -= amount
    else:
      v.balance += 0.00
    Db.save(v)
`,
    hints: [
      "The elif (tier == 1) branch subtracts `amount` (up to 2500.00) from `v.balance`, triggering an LXV001 underflow.",
      'Add `require v.balance >= amount else "INSUFFICIENT"` inside the `elif (tier == 1):` block before `v.balance -= amount`.',
    ],
    checks: [
      { id: "pass", label: "All branches & refinement types verified by E3", evaluate: (r) => r.passed && Boolean(r.cert_verification?.ok) },
      { id: "v13_kw", label: "Uses Currency(USD), refine, and elif", evaluate: (_, s) => s.includes("Currency(USD)") && s.includes("refine ") && s.includes("elif ") },
    ],
  },
  {
    id: "6-2-transitions-policy",
    track: 6,
    trackTitle: "Loom v1.3 & Live Execution",
    number: "6.2",
    title: "State Machines & Tenant Policies",
    tagline: "Verify lifecycle transitions (Open -> Closed) and fail-closed tenant/role policies natively.",
    durationMin: 5,
    expectStarterFail: true,
    conceptSummary:
      "v1.3 binds `transitions` and `policy` declarations directly into the E3 proof certificate. Every mutation of a governed field must be statically dominated by guards proving both legal state transition and policy authorization.",
    whyItMatters:
      "Closed accounts must never reopen and non-admins must never close another tenant's account — proved statically rather than hoped for in middleware.",
    syntaxSnippet: `transitions st:\n  Open -> Closed\npolicy tenant on Account: actor.orgId == row.orgId || actor.role == Admin\npolicy close_role on Account.st: actor.role == Admin`,
    starterCode: `system TreasuryControl:
  dof: 1
  principal Actor:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    st: Enum(Open, Closed)
    transitions st:
      Open -> Closed
    invariant nonneg: balance >= 0.00

  store Db: Relational<Account>
  policy tenant on Account: actor.orgId == row.orgId || actor.role == Admin
  policy close_role on Account.st: actor.role == Admin

  contract CloseAccount(actor: Actor, id: UUID):
    guarantee: Atomic
    a = Db.get(Account, id) else "NF"
    require actor.orgId == a.orgId || actor.role == Admin else "TENANT"
    # Bug 1: missing role == Admin guard required by policy close_role
    # Bug 2: tries illegal Closed -> Open transition
    require a.st == Closed else "NOT_CLOSED"
    a.st = Open
    Db.save(a)
`,
    solutionCode: `system TreasuryControl:
  dof: 1
  principal Actor:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    st: Enum(Open, Closed)
    transitions st:
      Open -> Closed
    invariant nonneg: balance >= 0.00

  store Db: Relational<Account>
  policy tenant on Account: actor.orgId == row.orgId || actor.role == Admin
  policy close_role on Account.st: actor.role == Admin

  contract CloseAccount(actor: Actor, id: UUID):
    guarantee: Atomic
    a = Db.get(Account, id) else "NF"
    require actor.orgId == a.orgId || actor.role == Admin else "TENANT"
    require actor.role == Admin else "ROLE"
    require a.st == Open else "CLOSED"
    a.st = Closed
    Db.save(a)
`,
    hints: [
      'Policy `close_role` requires `require actor.role == Admin else "ROLE"` before mutating `a.st`.',
      'Change `require a.st == Closed else "NOT_CLOSED"` to `require a.st == Open else "CLOSED"` and set `a.st = Closed`.',
    ],
    checks: [
      { id: "pass", label: "Transition & policies proven in E3", evaluate: (r) => r.passed && Boolean(r.cert_verification?.ok) },
      { id: "ts_hints", label: "Emits policy and transitions guards in TypeScript", evaluate: (r) => r.emitted_ts.includes("// policy") && r.emitted_ts.includes("// transitions") },
    ],
  },
  {
    id: "6-3-live-run-atomic",
    track: 6,
    trackTitle: "Loom v1.3 & Live Execution",
    number: "6.3",
    title: "Live Run & Atomic Rollback",
    tagline: "Seed deterministic tables and execute contracts interactively inside skylang-wasm.",
    durationMin: 4,
    conceptSummary:
      "Every verified Loom system can be seeded and stepped transactionally right inside the Live Run tab. Failing `require` or `ensure` checks roll back all mutations atomically while preserving full execution traces.",
    whyItMatters:
      "Watch proofs meet runtime reality: execute valid credits, trigger an `INSUFFICIENT` debit rollback, and confirm rows never go negative.",
    syntaxSnippet: `# Switch to the Live Run tab -> Run Credit or Debit\nrequire w.balance >= amount else "INSUFFICIENT"`,
    starterCode: `system LiveWallet:
  dof: 1
  refine CashAmt: Currency(USD) where self >= 0.01 && self <= 5000.00

  entity Wallet:
    id: UUID
    balance: Currency(USD)
    invariant nonneg: balance >= 0.00

  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: CashAmt):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 50000.00 else "CAP"
    w.balance += amount
    Db.save(w)

  contract Debit(id: UUID, amount: CashAmt):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    require w.balance >= amount else "INSUFFICIENT"
    w.balance -= amount
    Db.save(w)
`,
    solutionCode: `system LiveWallet:
  dof: 1
  refine CashAmt: Currency(USD) where self >= 0.01 && self <= 5000.00

  entity Wallet:
    id: UUID
    balance: Currency(USD)
    invariant nonneg: balance >= 0.00

  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: CashAmt):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 50000.00 else "CAP"
    w.balance += amount
    Db.save(w)

  contract Debit(id: UUID, amount: CashAmt):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    require w.balance >= amount else "INSUFFICIENT"
    w.balance -= amount
    Db.save(w)
`,
    hints: [
      "Use the `Live Run` panel on the right (already open by default).",
      "Click `Run Contract` with `Credit` (then try `Debit` with an amount larger than `balance` to observe atomic rollback).",
    ],
    checks: [
      { id: "pass", label: "System verified by E3", evaluate: (r) => r.passed && Boolean(r.cert_verification?.ok) },
      { id: "ran_live", label: "Executed at least one transaction in Live Run", evaluate: (_r, _s, ctx) => Boolean(ctx.liveRunTested) },
    ],
  },
  {
    id: "6-4-spliit-ledger-preview",
    track: 6,
    trackTitle: "Loom v1.3 & Live Execution",
    number: "6.4",
    title: "Mini Spliit: Group Expense Ledger",
    tagline: "Model a group expense tab with tenant scoping, Currency(USD), and settlement transitions.",
    durationMin: 6,
    expectStarterFail: true,
    conceptSummary:
      "Real apps compose all v1.3 primitives together: `Member` principals, refined `ShareAmt` cents, `Tab` state machines (`Open -> Settled`), `group_scope` policies, and arithmetic settlement contracts.",
    whyItMatters:
      "This exact Loom pattern anchors multi-user ledger apps like Spliit — once E3 proves it, SQL migrations, TypeScript bindings, and live simulation follow from one source.",
    syntaxSnippet: `policy group_scope on Tab: actor.groupId == row.groupId || actor.role == Admin\ntransitions status:\n  Open -> Settled`,
    starterCode: `system SplitLedger:
  dof: 1
  principal Member:
    id: UUID
    groupId: UUID
    role: Enum(Member, Admin)

  refine ShareAmt: Currency(USD) where self >= 0.01 && self <= 2000.00

  entity Tab:
    id: UUID
    groupId: UUID
    owed: Currency(USD)
    status: Enum(Open, Settled)
    transitions status:
      Open -> Settled
    invariant nonneg: owed >= 0.00

  store Db: Relational<Tab>
  policy group_scope on Tab: actor.groupId == row.groupId || actor.role == Admin

  contract AddExpense(actor: Member, id: UUID, share: ShareAmt):
    guarantee: Atomic
    t = Db.get(Tab, id) else "NF"
    require actor.groupId == t.groupId || actor.role == Admin else "GROUP"
    require t.status == Open else "SETTLED"
    require t.owed <= 10000.00 else "CAP"
    t.owed += share
    Db.save(t)

  contract SettleTab(actor: Member, id: UUID, payment: ShareAmt, closeAfter: Int):
    guarantee: Atomic
    require closeAfter >= 0 && closeAfter <= 1 else "MODE"
    t = Db.get(Tab, id) else "NF"
    # Bug 1: missing group_scope policy check
    require t.status == Open else "SETTLED"
    # Bug 2: missing over-payment guard (t.owed >= payment)
    t.owed -= payment
    if (closeAfter == 1):
      t.status = Settled
    Db.save(t)
`,
    solutionCode: `system SplitLedger:
  dof: 1
  principal Member:
    id: UUID
    groupId: UUID
    role: Enum(Member, Admin)

  refine ShareAmt: Currency(USD) where self >= 0.01 && self <= 2000.00

  entity Tab:
    id: UUID
    groupId: UUID
    owed: Currency(USD)
    status: Enum(Open, Settled)
    transitions status:
      Open -> Settled
    invariant nonneg: owed >= 0.00

  store Db: Relational<Tab>
  policy group_scope on Tab: actor.groupId == row.groupId || actor.role == Admin

  contract AddExpense(actor: Member, id: UUID, share: ShareAmt):
    guarantee: Atomic
    t = Db.get(Tab, id) else "NF"
    require actor.groupId == t.groupId || actor.role == Admin else "GROUP"
    require t.status == Open else "SETTLED"
    require t.owed <= 10000.00 else "CAP"
    t.owed += share
    Db.save(t)

  contract SettleTab(actor: Member, id: UUID, payment: ShareAmt, closeAfter: Int):
    guarantee: Atomic
    require closeAfter >= 0 && closeAfter <= 1 else "MODE"
    t = Db.get(Tab, id) else "NF"
    require actor.groupId == t.groupId || actor.role == Admin else "GROUP"
    require t.status == Open else "SETTLED"
    require t.owed >= payment else "OVERPAY"
    t.owed -= payment
    if (closeAfter == 1):
      t.status = Settled
    Db.save(t)
`,
    hints: [
      'Copy the tenant guard `require actor.groupId == t.groupId || actor.role == Admin else "GROUP"` into `SettleTab`.',
      'Add `require t.owed >= payment else "OVERPAY"` before `t.owed -= payment`.',
    ],
    checks: [
      { id: "pass", label: "AddExpense & SettleTab proven in E3", evaluate: (r) => r.passed && r.obligations_count >= 4 && Boolean(r.cert_verification?.ok) },
      { id: "spliit_v13", label: "Preserves transitions status & group_scope policy", evaluate: (_, s) => s.includes("transitions status:") && s.includes("policy group_scope") },
    ],
  },
  {
    id: "7-1-forge-kernels",
    lang: "forge",
    track: 7,
    trackTitle: "Forge & Clay Systems Stack",
    number: "7.1",
    title: "Forge (.z) Kernels & Lowering to Clay",
    tagline: "Prove ratio postconditions with constructive bounds, run in Live Run, and lower to Clay.",
    durationMin: 5,
    expectStarterFail: true,
    conceptSummary:
      "Forge (.z) is SkyLang's systems kernel tier sitting above Clay (.ly). `requires` / `ensures` obligations prove bounded arithmetic and ratio lemmas (`(amount * bps) / 10000 <= amount`) constructively and lower directly into Clay + 16-register VM assembly.",
    whyItMatters:
      "High-throughput fee math, bin packing, and hardware MMIO drivers demand verified tight bounds without runtime allocation overhead.",
    syntaxSnippet: `fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity\n  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500\n  ensures result >= 0 && result <= amount`,
    starterCode: `fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
  requires amount >= 0 && amount <= 100000 && bps >= 0
  ensures result >= 0 && result <= amount
{
  let fee: Quantity = (amount * bps) / 10000;
  return fee;
}
`,
    solutionCode: `fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{
  let fee: Quantity = (amount * bps) / 10000;
  return fee;
}
`,
    hints: [
      "Notice `bps >= 0` has no upper bound, so `bps` could exceed 10000 and make `fee > amount` (LZF001).",
      "Append `&& bps <= 500` to the `requires` line to prove `result <= amount`.",
    ],
    checks: [
      { id: "forge_pass", label: "Forge obligations proved without LZF001", evaluate: (_r, _s, ctx) => Boolean(ctx.forge?.passed && ctx.forge.obligations_count >= 2) },
      { id: "lowered_clay", label: "Lowered cleanly to executable Clay (.ly)", evaluate: (_r, _s, ctx) => Boolean(ctx.forge?.emitted_clay && ctx.forge.emitted_clay.includes("fn ")) },
    ],
  },
  {
    id: "7-2-clay-vm-heap",
    lang: "clay",
    track: 7,
    trackTitle: "Forge & Clay Systems Stack",
    number: "7.2",
    title: "Clay (.ly) VM Loops & Guards",
    tagline: "Guard Clay VM helpers with ensure, execute fuel-bounded loops, and inspect 16-reg VM ISA.",
    durationMin: 5,
    conceptSummary:
      "Clay (.ly) compiles down to SkyLang's deterministic 16-register thin-frame VM (`CALL`, `SUB`, `ADD`, linear word arena `heap_ptr`/`mem_alloc`/`poke`/`peek`). Runtime `ensure` guards reject invalid arguments cleanly with zero panics.",
    whyItMatters:
      "Understanding how Forge kernels lower into Clay thin frames lets you inspect exact instruction sequences and fuel consumption in the browser.",
    syntaxSnippet: `fn sum_to(n) {\n  ensure n >= 1 else reject("NON_POSITIVE")\n  ...\n}`,
    starterCode: `fn sum_to(n) {
  let total = 0
  let i = 1
  while i <= n {
    total += i
    i += 1
  }
  print(total)
  return total
}

fn main() {
  return sum_to(10)
}
`,
    solutionCode: `fn sum_to(n) {
  ensure n >= 1 else reject("NON_POSITIVE")
  let total = 0
  let i = 1
  while i <= n {
    total += i
    i += 1
  }
  print(total)
  return total
}

fn main() {
  return sum_to(10)
}
`,
    hints: [
      'Add `ensure n >= 1 else reject("NON_POSITIVE")` as the first line inside `sum_to(n)`.',
      "Click `Run` in the `Live Run` tab to execute `main()` on the fuel-bounded Clay VM (and check `VM ISA` to see `CALL`).",
    ],
    checks: [
      { id: "clay_ok", label: "Clay VM compiles & emits CALL disassembly", evaluate: (_r, _s, ctx) => Boolean(ctx.clay?.passed && ctx.clay.emitted_vm_asm.includes("CALL")) },
      { id: "has_ensure", label: "Guards sum_to(n) with ensure", evaluate: (_r, s) => s.includes("ensure ") },
      { id: "ran_clay", label: "Executed function in Clay Live Run", evaluate: (_r, _s, ctx) => Boolean(ctx.liveRunTested) },
    ],
  },
];

export const SANDBOX_TEMPLATES: SandboxTemplate[] = [
  {
    id: "wallet",
    name: "Wallet Ledger",
    description: "Credit + Debit with overflow and underflow proofs.",
    code: `system WalletSandbox:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>

  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "MIN"
    require amount <= 10000 else "MAX"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance = w.balance + amount
    Db.save(w)

  contract Debit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "MIN"
    w = Db.get(Wallet, id) else "NF"
    require w.balance >= amount else "INSUFFICIENT"
    w.balance = w.balance - amount
    Db.save(w)
`,
  },
  {
    id: "inventory",
    name: "Inventory Warehouse",
    description: "Restock and Ship with non-negative stock invariant.",
    code: `system InventoryControl:
  dof: 1
  entity SKU:
    id: UUID
    onHand: Quantity
    invariant nonneg: onHand >= 0
  store Db: Relational<SKU>

  contract Restock(id: UUID, units: Quantity):
    guarantee: Atomic
    require units >= 1 else "MIN"
    require units <= 5000 else "MAX"
    s = Db.get(SKU, id) else "NF"
    require s.onHand <= 100000 else "CAP"
    s.onHand = s.onHand + units
    Db.save(s)

  contract Ship(id: UUID, units: Quantity):
    guarantee: Atomic
    require units >= 1 else "MIN"
    s = Db.get(SKU, id) else "NF"
    require s.onHand >= units else "OUT_OF_STOCK"
    s.onHand = s.onHand - units
    Db.save(s)
`,
  },
  {
    id: "escrow",
    name: "Escrow Hold & Release",
    description: "Relational balance >= reserved invariant across 3 contracts.",
    code: LESSONS.find((l) => l.id === "5-1-capstone")!.solutionCode,
  },
  {
    id: "billing",
    name: "Multi-Tenant Billing",
    description: "Principal-guarded admin credit with bounded limits.",
    code: LESSONS.find((l) => l.id === "4-1-principals-rbac")!.solutionCode,
  },
  {
    id: "v13-transitions-policy",
    name: "Treasury State Machine + Policy (v1.3)",
    description: "Lifecycle Open -> Closed transitions with tenant & admin close policies.",
    code: LESSONS.find((l) => l.id === "6-2-transitions-policy")!.solutionCode,
  },
  {
    id: "spliit-expense-ledger",
    name: "Mini Spliit Expense Ledger (v1.3)",
    description: "Group expense Tab with Currency(USD), group_scope policy, and settlement.",
    code: LESSONS.find((l) => l.id === "6-4-spliit-ledger-preview")!.solutionCode,
  },
];
