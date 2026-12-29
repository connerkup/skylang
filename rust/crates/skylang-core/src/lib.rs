//! Zero-dependency native Rust Loom parser, E3 constructive prover, and LSP server.

pub mod ast;
#[cfg(not(target_arch = "wasm32"))]
pub mod cli;
pub mod collapse;
pub mod constructive;
pub mod contract_ir;
#[cfg(not(target_arch = "wasm32"))]
pub mod dx;
pub mod emit;
pub mod ergonomics;
pub mod fabric_scaffold;
pub mod forge_wasm;
pub mod import;
pub mod lsp;
#[cfg(not(target_arch = "wasm32"))]
pub mod mcp;
pub mod merge;
pub mod parser;
pub mod project;
pub mod smt;
#[cfg(not(target_arch = "wasm32"))]
pub mod studio;
pub mod summary;
pub mod ui_audit;
pub mod verify_surface;

#[cfg(test)]
mod tests {
    use skylang_e3::certificate::verify_proof_certificate;

    use crate::constructive::verify_program_constructive;
    use crate::parser::parse_source;

    #[test]
    fn native_parse_and_constructive_e3_roundtrip() {
        let src = r#"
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
"#;
        let prog = parse_source(src).expect("should parse");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "expected E3 pass, got {:?}", rep.diagnostics);
        let cert = rep.proof_certificate.expect("certificate emitted");
        let ir = crate::contract_ir::contract_ir(&prog);
        let chk = verify_proof_certificate(&cert, true, ir.as_ref());
        assert!(chk.ok, "certificate check failed: {}", chk.reason);
    }

    #[test]
    fn fabric_hardening_options_are_recognized() {
        let src = r#"
system Shop {
  fabric Worker (python) from "worker.py" max_payload_kb 64 breaker_failures 3 breaker_cooldown_ms 500 {
    fn run(x: Int) -> Int
  }
}
"#;
        let program = parse_source(src).expect("should parse fabric runtime options");
        assert_eq!(program.systems[0].fabrics[0].path, "worker.py");
        assert_eq!(program.systems[0].fabrics[0].max_payload_kb, Some(64));
        assert_eq!(program.systems[0].fabrics[0].breaker_failures, Some(3));
        assert_eq!(program.systems[0].fabrics[0].breaker_cooldown_ms, Some(500));
        let invalid = src.replace("max_payload_kb", "max_payload");
        let error = parse_source(&invalid).unwrap_err();
        assert_eq!(error.code, "LXF001");
        assert!(error.message.starts_with("unknown fabric option 'max_payload'; hint: "));
    }

    #[test]
    fn effect_fabric_call_never_passes_native_verification() {
        let src = r#"
system Shop {
  entity Order {
    id: UUID
    total: Int
  }
  store Db: Relational<Order>
  fabric Payments (python) from "payments.py" {
    effect fn charge(amount: Int) -> Int
  }
  contract Place(id: UUID, amount: Int) {
    guarantee: Atomic
    onExecute {
      o = Order(id: id, total: Payments.charge(amount))
      Db.save(o)
    }
  }
}
"#;
        let prog = parse_source(src).expect("effect signatures should parse");
        assert_eq!(prog.systems[0].functions[0].name, "Payments.charge");
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed && rep.halted);
        assert!(rep.proof_certificate.is_none());
        assert!(rep.diagnostics.iter().any(|d| d.code == "LXE303" && d.message.contains("`effect`")));
    }

    #[test]
    fn native_e3_catches_underflow() {
        let src = r#"
system WalletApp {
  dof: 1
  entity Wallet {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Wallet>

  contract UnsafeDebit(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      w = Db.get(Wallet, id) else reject("NF")
      w.balance = w.balance - amount
      Db.save(w)
    }
  }
}
"#;
        let prog = parse_source(src).expect("should parse");
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed, "expected E3 failure for unguarded subtraction");
        assert!(rep.halted);
    }

    #[test]
    fn parses_workflow_fabric_call_steps() {
        for src in [
            r#"system Shop {
  workflow Fulfil(orderId: UUID) {
    charge: call Payments.charge(orderId: orderId) -> receipt retries 3 timeout 10000
    confirm: invoke Confirm(orderId: receipt.id)
  }
  entity Order { id: UUID }
}"#,
            r#"system Shop:
  workflow Fulfil(orderId: UUID):
    charge: call Payments.charge(orderId: orderId) -> receipt retries 3 timeout 10000
    confirm: invoke Confirm(orderId: receipt.id)
  entity Order:
    id: UUID
"#,
        ] {
            let program = parse_source(src).expect("should parse workflow call syntax");
            let system = &program.systems[0];
            assert_eq!(system.workflows.iter().map(|w| w.name.as_str()).collect::<Vec<_>>(), vec!["Fulfil"]);
            assert_eq!(system.entities.len(), 1);
        }
    }

    // v1.3-1b: unknown declarations must not close the enclosing block or pass silently.
    #[test]
    fn unsupported_indent_members_fail_closed_without_swallowing_the_system() {
        let src = r#"
system Shop:
  dof: 1
  mystery Widget:
    binds: Quote

  seam Pricing(amount: Quantity):
    binds: Feeds
    guarantee: Idempotent

  stitch Feeds:
    | Price(amount: Quantity)
    | Halt

  workflow Fulfil(orderId: UUID):
    reserve: invoke Noop(orderId: orderId)

  entity Order:
    id: UUID
    units: Quantity
    invariant pos: units >= 1

  store Db: Relational<Order>
"#;
        let prog = parse_source(src).expect("should parse");
        let sys = &prog.systems[0];
        assert_eq!(sys.entities.len(), 1, "entity after unknown members must still be parsed");
        assert_eq!(sys.stores.len(), 1);
        assert_eq!(sys.stitches.len(), 1);
        assert_eq!(sys.seams.len(), 1);
        assert_eq!(sys.workflows.iter().map(|w| w.name.as_str()).collect::<Vec<_>>(), vec!["Fulfil"]);
        let kinds: Vec<&str> = prog.unsupported.iter().map(|u| u.construct.as_str()).collect();
        assert_eq!(
            kinds,
            vec![
                "system member `mystery` is outside the native (Rust/Wasm) subset",
                "seam `Pricing` is verified only by the Python compiler",
            ]
        );

        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed && rep.halted);
        assert!(rep.proof_certificate.is_none());
        assert!(rep.diagnostics.iter().any(|d| d.code == "LXE303"));
        assert!(rep.obligations.iter().any(|o| o.invariant == "e3.external_boundary"));
    }

    #[test]
    fn unsupported_brace_and_top_level_members_fail_closed() {
        let src = r#"
system Shop {
  stream Events: Outbox<Order>
  entity Order {
    id: UUID
    units: Int
    invariant pos: units >= 0
  }
  store Db: Relational<Order>
}
fabrics {
  python: "./py"
}
"#;
        let prog = parse_source(src).expect("should parse");
        assert_eq!(prog.systems[0].entities.len(), 1);
        assert_eq!(prog.systems[0].streams.len(), 1);
        let kinds: Vec<&str> = prog.unsupported.iter().map(|u| u.construct.as_str()).collect();
        assert_eq!(
            kinds,
            vec!["top-level `fabrics` is outside the native (Rust/Wasm) subset"]
        );
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed);
        assert!(rep.diagnostics.iter().any(|d| d.code == "LXR002" && d.message.contains("Outbox")));
    }

    #[test]
    fn stream_stitch_and_top_level_fabrics_verify_cleanly() {
        let src = r#"
fabrics TypeScript
system Shop {
  entity Order {
    id: UUID
    units: Int
    invariant pos: units >= 0
  }
  store Db: Relational<Order>
  stream Events: EventQueue<Order>
  stitch OrderEvents {
    Created(id: UUID)
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        assert_eq!(prog.fabrics, vec!["TypeScript".to_string()]);
        assert_eq!(prog.systems[0].streams.len(), 1);
        assert_eq!(prog.systems[0].stitches.len(), 1);
        assert!(prog.unsupported.is_empty(), "{:?}", prog.unsupported);
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "{:?}", rep.diagnostics);

        let bad_payload = src.replace("EventQueue<Order>", "EventQueue<Missing>");
        let bad_rep = verify_program_constructive(&parse_source(&bad_payload).expect("parse"));
        assert!(!bad_rep.passed);
        assert!(bad_rep.diagnostics.iter().any(|d| d.code == "LXR001" && d.message.contains("Missing")));

        let bad_seam = src.replace("  }\n}", "  }\n  seam Ingress() binds Ghost { onRun { x = 1 } }\n}");
        let bad_seam_rep = verify_program_constructive(&parse_source(&bad_seam).expect("parse"));
        assert!(!bad_seam_rep.passed);
        assert!(bad_seam_rep.diagnostics.iter().any(|d| d.code == "LXR001" && d.message.contains("Ghost")));
    }

    #[test]
    fn loops_comprehensions_and_wave_expressions_parse_and_fail_closed() {
        let src = r#"
system Sched {
  record Item { qty: Int }
  entity Slot {
    id: UUID
    startSlot: Int
    endSlot: Int
    invariant no_overlap pairwise (a, b): a.endSlot <= b.startSlot || b.endSlot <= a.startSlot
    invariant valid: (startSlot >= 0) ==> (endSlot >= startSlot)
  }
  store Db: Relational<Slot>
  contract Batch(id: UUID, items: List<Item, 4>, a: Int, b: Int) {
    guarantee: Atomic
    onExecute {
      ensure b > 0 && a % b == 0 else reject("DIV")
      let bonus: Int = if a > 0 then 1 else 0
      let first: Int = items[0].qty
      ensure forall(items, it => it.qty >= 0) else reject("NEG")
      ensure exists(items, it => it.qty > 0) else reject("ZERO")
      let total: Int = sum(it.qty for it in items if it.qty > 0)
      let cnt: Int = count(it for it in items if it.qty > 0)
      rows = Db.where(Slot, r => r.startSlot >= 0, limit: 8)
      let rem: Int = 3
      while rem > 0 invariant rem >= 0 decreases rem {
        set rem = rem - 1
      }
      for it in items {
        set rem = rem + 0
      }
      s = Slot(id: id, startSlot: bonus, endSlot: first + total + cnt + rem)
      Db.save(s)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed && rep.halted);
        assert!(rep.diagnostics.iter().any(|d| d.code == "LXE303" && d.message.contains("pairwise")));
        assert!(rep.diagnostics.iter().any(|d| d.code == "LXE301"));
    }

    // v1.3-3: declarations. Type-only declarations are modelled and do not block a pass;
    // declarations that carry proof obligations are parsed but fail closed (LXE303).
    const DECLS_BRACE: &str = r#"
system Shop refines ShopSpec {
  record Line { units: Int, weight: Int }
  type Tier = | Standard(fee: Int) | Express(fee: Int, rush: Bool) | Pickup
  def fee(t: Tier) -> Int { 0 }
  entity Order {
    id: UUID
    owner: ref<Order>
    units: Int
    status: Enum(Open, Closed)
    unique (id, units)
    index (status)
    invariant pos: units >= 0
  }
  store Db: Relational<Order>
  contract Touch(id: UUID) {
    guarantee: Atomic
    onExecute {
      o = Db.get(Order, id) else reject("NF")
      Db.save(o)
    }
  }
}
"#;

    #[test]
    fn type_only_declarations_are_modelled_and_still_pass() {
        let prog = parse_source(DECLS_BRACE).expect("parse");
        let sys = &prog.systems[0];
        assert_eq!(sys.refines.as_deref(), Some("ShopSpec"));
        assert_eq!(sys.records[0].name, "Line");
        assert_eq!(sys.records[0].fields.len(), 2);
        let variants: Vec<(&str, usize)> = sys.adts[0].variants.iter().map(|(n, f)| (n.as_str(), f.len())).collect();
        assert_eq!(variants, vec![("Standard", 1), ("Express", 2), ("Pickup", 0)]);
        assert_eq!(sys.defs[0].name, "fee");
        assert_eq!(sys.defs[0].return_type, "Int");
        let ent = &sys.entities[0];
        assert_eq!(ent.fields[1].type_name, "Ref<Order>");
        assert_eq!(
            ent.uniques.iter().map(|u| u.fields.clone()).collect::<Vec<_>>(),
            vec![vec!["id".to_string(), "units".to_string()]]
        );
        assert_eq!(ent.indexes, vec![vec!["status".to_string()]]);
        assert!(prog.unsupported.is_empty(), "{:?}", prog.unsupported);
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "{:?}", rep.diagnostics);
    }

    #[test]
    fn obligation_bearing_declarations_parse_but_fail_closed() {
        let src = r#"
system Shop:
  refine Pct: Int where self >= 0 && self <= 50

  type Tier =
    | Standard(fee: Int)
    | Express(fee: Int)

  def fee(t: Tier) -> Int:
    match t { Standard(fee) => fee, Express(fee) => fee }

  entity Order:
    id: UUID
    owner: ref<User>
    status: Enum(Open, Shipped, Closed)
    transitions status:
      Open -> Shipped | Closed
      Shipped -> Closed
    invariant ok: true

  entity User:
    id: UUID

  store Db: Relational<Order, User>
  policy owner_only on Order.status: actor.id == row.id
  relation same_org on Order(id -> Order):
    row.id == id.id
  query Open() -> Page<Order, 16>:
    rows = Db.where(Order, row => row.status == Open, order_by: [id desc], include: [owner])
    return rows
  query Count() -> Int {
    total = Db.count(Order, row => row.status == Open)
    return total
  }
  query Amounts() -> List<Totals, 3>:
    total = Db.sum(Order, row => row.total, row => row.status == Open)
    low = Db.min(Order, row => row.total, row => row.status == Open)
    high = Db.max(Order, row => row.total, row => row.status == Open)
    groups = Db.group(Order, row => row.status == Open, by: row.owner, limit: 3, count: true, sum: row.total)
    return groups

transition V1toV2(from: Shop, to: Shop):
  onMigrate:
    for each Order o:
      o.status = Open
"#;
        let prog = parse_source(src).expect("parse");
        let sys = &prog.systems[0];
        assert_eq!(sys.refinements[0].name, "Pct");
        assert_eq!(sys.adts[0].variants.len(), 2);
        assert_eq!(sys.defs[0].name, "fee");
        assert_eq!(sys.entities.len(), 2, "indented members must not swallow the system");
        let st = &sys.entities[0].transitions[0];
        assert_eq!(st.field, "status");
        assert_eq!(
            st.rules,
            vec![
                ("Open".to_string(), vec!["Shipped".to_string(), "Closed".to_string()]),
                ("Shipped".to_string(), vec!["Closed".to_string()]),
            ]
        );
        assert_eq!(sys.policies[0].field.as_deref(), Some("status"));
        assert_eq!(sys.relations[0].bindings, vec![("id".to_string(), "Order".to_string())]);
        assert_eq!(sys.queries.iter().map(|q| q.name.as_str()).collect::<Vec<_>>(), vec!["Open", "Count", "Amounts"]);
        assert_eq!(
            prog.transitions.iter().map(|t| t.name.as_str()).collect::<Vec<_>>(),
            vec!["V1toV2"]
        );

        let kinds: Vec<&str> = prog.unsupported.iter().map(|u| u.construct.as_str()).collect();
        assert_eq!(
            kinds,
            vec![
                "relation `same_org` is verified only by the Python compiler",
                "query `Open` is verified only by the Python compiler",
                "query `Count` is verified only by the Python compiler",
                "query `Amounts` is verified only by the Python compiler",
                "migration `transition V1toV2` is verified only by the Python compiler",
            ]
        );
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed && rep.halted);
        assert_eq!(rep.diagnostics.len(), 5);
        assert!(rep.diagnostics.iter().all(|d| d.code == "LXE303"));
    }

    // v1.3-2: lexer and continuation.
    #[test]
    fn decimal_literals_are_exact_and_ranges_are_not_decimals() {
        use crate::ast::Expr;
        let src = "system S {\n  entity A {\n    id: UUID\n    price: Currency(USD)\n    xs: List<Int, 1..32>\n    invariant p: price >= 100000.00\n  }\n}\n";
        let prog = parse_source(src).expect("parse");
        let ent = &prog.systems[0].entities[0];
        assert_eq!(ent.fields.len(), 3);
        assert!(ent.fields[2].type_name.starts_with("List<Int"), "{}", ent.fields[2].type_name);
        assert!(!ent.fields[2].type_name.contains("1.3"), "`1..32` must not lex as a decimal");
        match &ent.invariants[0].expr {
            Expr::Binary(_, op, r) => {
                assert_eq!(op, ">=");
                assert!(matches!(&**r, Expr::DecimalLit(d) if d == "100000.00"));
            }
            other => panic!("unexpected {other:?}"),
        }
    }

    #[test]
    fn multi_line_params_and_construction_are_one_logical_line() {
        let src = r#"
system Shop {
  entity Order {
    id: UUID
    units: Int
    invariant pos: units >= 0
  }
  store Db: Relational<Order>
  contract Place(
    orderId: UUID,
    units: Int
  ) {
    guarantee: Atomic
    onExecute {
      ensure units >= 1 && units <= 10 else reject("U")
      o = Order(
        id: orderId,
        units: units,
      )
      Db.save(o)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        let con = &prog.systems[0].contracts[0];
        assert_eq!(con.params.len(), 2);
        assert!(con.body.iter().any(|s| matches!(s, crate::ast::Stmt::Construct { entity, .. } if entity == "Order")));
        assert!(con.body.iter().any(|s| matches!(s, crate::ast::Stmt::Save { .. })));
    }

    #[test]
    fn unknown_block_statements_skip_balanced_and_defer_to_z3() {
        let src = r#"
system Shop {
  entity Acct {
    id: UUID
    total: Int
    invariant nonneg: total >= 0
  }
  store Db: Relational<Acct>
  contract Sum(id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Acct, id) else reject("NF")
      for line in lines {
        set a.total += 1
      }
      Db.save(a)
    }
  }
  contract After(id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Acct, id) else reject("NF")
      Db.save(a)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        assert_eq!(prog.systems[0].contracts.len(), 2, "for-body brace must not end the contract");
        assert!(prog.unsupported.is_empty());
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed, "a skipped `for` must never pass");
    }

    #[test]
    fn stray_top_level_closer_terminates() {
        let prog = parse_source("system S {\n  entity A {\n    id: UUID\n  }\n}\n}\n").expect("parse");
        assert_eq!(prog.systems.len(), 1);
        assert!(!prog.unsupported.is_empty());
        assert!(!verify_program_constructive(&prog).passed);
    }

    // v1.3-4a: numeric bounds must match the Python numeric tower
    // (src/skylang/loom/semantics/numeric.py), which matches the emitted SQL/TS types.
    fn passes(src: &str) -> bool {
        verify_program_constructive(&parse_source(src).expect("parse")).passed
    }

    #[test]
    fn quantity_parameters_may_be_negative() {
        // Python: Quantity is +/-(2^53-1). Assuming >= 0 would "prove" this unsound credit.
        let src = r#"
system W {
  entity Wallet {
    id: UUID
    b: Quantity
    invariant nonneg: b >= 0
  }
  store Db: Relational<Wallet>
  contract Adjust(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      w = Db.get(Wallet, id) else reject("NF")
      ensure w.b <= 1000000 else reject("CAP")
      ensure amount <= 1000 else reject("AMT")
      w.b = w.b + amount
      Db.save(w)
    }
  }
}
"#;
        // Bounded above only: no overflow either way, so the verdict hinges on whether
        // Quantity is assumed non-negative.
        assert!(!passes(src), "a negative Quantity amount can break b >= 0");
        let guarded = src.replace("ensure amount <= 1000", "ensure amount >= 0 && amount <= 1000");
        assert!(passes(&guarded), "guarded version must still be certified");
    }

    #[test]
    fn int_is_postgres_int4() {
        // 4 * 1_000_000_000 exceeds INT (2^31 - 1) even though it fits in i64.
        let src = r#"
system C {
  entity Counter {
    id: UUID
    x: Int
    invariant nonneg: x >= 0
  }
  store Db: Relational<Counter>
  contract Scale(id: UUID, a: Int) {
    guarantee: Atomic
    onExecute {
      ensure a >= 0 && a <= 1000000000 else reject("A")
      c = Db.get(Counter, id) else reject("NF")
      c.x = a * 4
      Db.save(c)
    }
  }
}
"#;
        assert!(!passes(src), "a * 4 overflows Postgres INT");
        assert!(passes(&src.replace("a <= 1000000000", "a <= 500000000")));
    }

    #[test]
    fn currency_is_numeric_12_2_in_minor_units() {
        use crate::constructive::type_bounds;
        let max = 10_i128.pow(12) - 1;
        assert_eq!(type_bounds("Currency(USD)"), Some((Some(-max), Some(max))));
        assert_eq!(type_bounds("Quantity"), Some((Some(-(2_i128.pow(53) - 1)), Some(2_i128.pow(53) - 1))));
        assert_eq!(type_bounds("Int"), Some((Some(-(2_i128.pow(31))), Some(2_i128.pow(31) - 1))));
        assert_eq!(type_bounds("Timestamp"), Some((Some(0), Some(253_402_300_799_999))));
    }

    #[test]
    fn unmodelled_state_machine_and_policy_obligations_fail_closed() {
        // Mirrors tests/test_e3_fail_closed_unmodelled.py: these obligations must appear as
        // needs_z3, never be dropped. (`nonneg` is needs_z3 because the enum assignment is outside
        // Tier 1; Python agrees exactly on this source.)
        let src = r#"
system S {
  principal Actor {
    id: UUID
    orgId: UUID
  }
  entity Lot {
    id: UUID
    orgId: UUID
    n: Quantity
    status: Enum(Quarantined, Cleared, Rejected)
    transitions status {
      Quarantined -> Cleared | Rejected
    }
    invariant nonneg: n >= 0
  }
  store Db: Relational<Lot>
  policy tenant on Lot: actor.orgId == row.orgId
  contract Reopen(actor: Actor, id: UUID) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(Lot, id) else reject("NF")
      lot.status = Quarantined
      lot.n = 1
      Db.save(lot)
    }
  }
}
"#;
        let report = verify_program_constructive(&parse_source(src).expect("parse"));
        assert!(!report.passed);
        let got: Vec<(String, String)> = report
            .obligations
            .iter()
            .map(|o| (o.invariant.clone(), o.status.clone()))
            .collect();
        for want in [("transitions.status", "sat"), ("policy.tenant", "needs_z3"), ("nonneg", "unsat")] {
            assert!(got.contains(&(want.0.to_string(), want.1.to_string())), "{want:?} missing from {got:?}");
        }
    }

    #[test]
    fn construction_keeps_named_field_values_and_none_is_a_literal() {
        // Before: construction dropped every field value (fields: Vec::new()), so invariants of
        // a constructed row were checked against type bounds only; `none` parsed as a name.
        let src = "system S {\n  entity Lot {\n    id: UUID\n    n: Quantity\n    at: Optional<Timestamp>\n  }\n  store Db: Relational<Lot>\n  contract Make(id: UUID, q: Quantity) {\n    guarantee: Atomic\n    onExecute {\n      lot = Lot(id: id, n: q, at: none)\n      Db.save(lot)\n    }\n  }\n}\n";
        let prog = parse_source(src).expect("parse");
        let body = &prog.systems[0].contracts[0].body;
        let crate::ast::Stmt::Construct { fields, .. } = &body[0] else {
            panic!("expected construct, got {:?}", body[0]);
        };
        let names: Vec<&str> = fields.iter().map(|(n, _, _)| n.as_str()).collect();
        assert_eq!(names, ["id", "n", "at"]);
        assert!(matches!(fields[2].1, crate::ast::Expr::NullLit));
    }

    #[test]
    fn negative_constructed_value_breaks_invariant_natively() {
        let src = "system S {\n  entity Lot {\n    id: UUID\n    n: Quantity\n    invariant nonneg: n >= 0\n  }\n  store Db: Relational<Lot>\n  contract Make(id: UUID) {\n    guarantee: Atomic\n    onExecute {\n      lot = Lot(id: id, n: -5)\n      Db.save(lot)\n    }\n  }\n}\n";
        let report = verify_program_constructive(&parse_source(src).expect("parse"));
        assert!(!report.passed, "n: -5 must not satisfy n >= 0");
        assert!(report.obligations.iter().any(|o| o.invariant == "nonneg" && o.status == "sat"));
    }

    const SAVE_ROWS: &str = r#"system Saves:
  entity Item:
    id: UUID
    n: Int
  store Db: Relational<Item>
  contract SaveRows(aid: UUID, bid: UUID):
    guarantee: Atomic
    a = Db.get(Item, aid) else "NF"
    a.n = 10
    b = Item(id: bid, n: 20)
    Db.save(a, b)
"#;

    #[test]
    fn save_retains_all_binding_names() {
        let prog = parse_source(SAVE_ROWS).unwrap();
        let stmt = prog.systems[0].contracts[0].body.last().unwrap();
        let crate::ast::Stmt::Save { bindings, .. } = stmt else {
            panic!("expected save, got {stmt:?}");
        };
        assert_eq!(bindings, &["a", "b"]);
        assert!(verify_program_constructive(&prog).passed);
    }

    #[test]
    fn save_with_a_non_name_argument_fails_closed() {
        let source = SAVE_ROWS.replace("Db.save(a, b)", "Db.save(a, b.n)");
        let prog = parse_source(&source).unwrap();
        let stmt = prog.systems[0].contracts[0].body.last().unwrap();
        assert!(matches!(stmt, crate::ast::Stmt::Other { .. }), "{stmt:?}");
        let report = verify_program_constructive(&prog);
        assert!(report.halted);
        assert!(report.diagnostics.iter().any(|d| d.code == "LXE303"
            && d.message.contains("save arguments must be binding names")));
    }

    #[test]
    fn saved_bindings_reject_writes_and_duplicate_saves() {
        for (stmt, message) in [
            ("a.n = 30", "cannot mutate binding a after save"),
            ("b.n = 30", "cannot mutate binding b after save"),
            ("b = Item(id: bid, n: 30)", "cannot mutate binding b after save"),
            ("Db.save(b)", "duplicate save of binding b"),
        ] {
            let prog = parse_source(&format!("{SAVE_ROWS}    {stmt}\n")).unwrap();
            let report = verify_program_constructive(&prog);
            assert!(report.halted, "{stmt}");
            assert!(report.diagnostics.iter().any(|d| d.code == "LXE303"
                && d.message.contains(message)), "{stmt}");
        }

        for (save, message) in [
            ("Db.save(a, a)", "duplicate save of binding a"),
            ("Db.save()\n    a.n = 30", "cannot mutate binding a after save"),
        ] {
            let source = SAVE_ROWS.replace("Db.save(a, b)", save);
            let report = verify_program_constructive(&parse_source(&source).unwrap());
            assert!(report.halted, "{save}");
            assert!(report.diagnostics.iter().any(|d| d.code == "LXE303"
                && d.message.contains(message)), "{save}");
        }
    }

    #[test]
    fn r1a_block_comments_and_nested_generics_parse_cleanly() {
        let src = r#"
/* Multi-line
   header comment */
system Nested {
  entity Bucket {
    id: UUID
    items: Optional<List<Int, 4>>
    cap: Optional<Currency(USD)>
    note: /* inline */ Text
    invariant ok: id != ""
  }
  store Db: Relational<Bucket>
}
"#;
        let prog = parse_source(src).expect("should parse block comments and nested generics");
        let ent = &prog.systems[0].entities[0];
        assert_eq!(ent.fields[1].type_name, "Optional<List<Int, 4>>");
        assert_eq!(ent.fields[2].type_name, "Optional<Currency>");
        assert_eq!(ent.fields[3].type_name, "Text");
    }

    #[test]
    fn r1a_errors_and_composed_guards_emit_valid_e3_cert() {
        let src = r#"
system Guarded {
  dof: 1
  error NF = "NOT_FOUND"
  error BAD_AMT = "BAD_AMOUNT"
  error CAP = "OVER_CAP"

  entity Wallet {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Wallet>

  guard Positive(x: Quantity) {
    ensure x >= 1 else reject(BAD_AMT)
    ensure x <= 1000 else reject(CAP)
  }

  guard BoundedWallet(wid: UUID, amt: Quantity) uses Positive(amt) {
    w = Db.get(Wallet, wid) else reject(NF)
    ensure w.balance <= 1000000 else reject(CAP)
  }

  contract Credit(id: UUID, amount: Quantity) uses BoundedWallet(id, amount) {
    guarantee: Atomic
    onExecute {
      w = Db.get(Wallet, id) else reject(NF)
      ensure w.balance <= 1000000 else reject(CAP)
      w.balance = w.balance + amount
      Db.save(w)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "expected E3 pass, got {:?}", rep.diagnostics);
        let cert = rep.proof_certificate.expect("certificate emitted");
        let ir = crate::contract_ir::try_contract_ir(&prog).expect("desugar").expect("ir");
        let chk = verify_proof_certificate(&cert, true, Some(&ir));
        assert!(chk.ok, "certificate check failed: {}", chk.reason);
    }

    #[test]
    fn r1a_default_principal_injects_caller_and_rejects_mixing() {
        let src = r#"
system AuthApp {
  dof: 1
  default principal Operator
  error NF
  error FORBIDDEN

  principal Operator {
    id: UUID
    orgId: UUID
  }
  entity Vault {
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  policy tenant on Vault: actor.orgId == row.orgId

  contract Credit(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 100 else reject("BAD")
      v = Db.get(Vault, id) else reject(NF)
      ensure v.orgId == caller.orgId else reject(FORBIDDEN)
      ensure v.balance <= 10000 else reject("CAP")
      v.balance = v.balance + amount
      Db.save(v)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "expected E3 pass, got {:?}", rep.diagnostics);
        let ir = crate::contract_ir::contract_ir(&prog).expect("ir");
        let cert = rep.proof_certificate.expect("cert");
        assert!(verify_proof_certificate(&cert, true, Some(&ir)).ok);

        let mixed = src.replace(
            "contract Credit(id: UUID, amount: Quantity)",
            "contract Credit(op: Operator, id: UUID, amount: Quantity)",
        );
        let mrep = verify_program_constructive(&parse_source(&mixed).expect("parse mixed"));
        assert!(mrep.halted && mrep.diagnostics.iter().any(|d| d.code == "LXR007"), "{:?}", mrep.diagnostics);
    }

    #[test]
    fn r1a_cron_retry_policy_abstract_collapse_and_db_ops() {
        let src = r#"
system OpsApp {
  dof: 1
  retry_policy Fast { retries 3 timeout 5000 }
  entity Job {
    id: UUID
    title: String
    body: Text
    attempts: Quantity
    invariant nonneg: attempts >= 0
  }
  store Db: Relational<Job>
  contract Sweep(limit: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure limit >= 1 else reject("BAD")
      rows = Db.where(Job, r => contains(r.title, "a") && starts_with(r.body, "b"), limit: 10, include: [owner], order_by: [title desc])
      cnt = Db.count(Job, r => r.attempts >= 0)
      Db.delete(rows)
    }
  }
  cron Nightly "0 3 * * *" {
    invoke Sweep(limit: 10)
  }
  collapse Pool using Fast
}
"#;
        let prog = parse_source(src).expect("parse");
        assert_eq!(prog.systems[0].retry_policies.len(), 1);
        assert_eq!(prog.systems[0].crons.len(), 1);
        assert_eq!(prog.systems[0].collapses.len(), 1);
        let body = &prog.systems[0].contracts[0].body;
        assert!(matches!(body[1], crate::ast::Stmt::Where { limit: Some(10), .. }));
        assert!(matches!(body[2], crate::ast::Stmt::Aggregate { .. }));
        assert!(matches!(body[3], crate::ast::Stmt::Delete { .. }));

        let bad_sched = src.replace("0 3 * * *", "not-a-cron");
        let rep = verify_program_constructive(&parse_source(&bad_sched).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR008"), "{:?}", rep.diagnostics);

        let missing_tgt = src.replace("invoke Sweep(limit: 10)", "invoke Missing(limit: 10)");
        let rep = verify_program_constructive(&parse_source(&missing_tgt).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR002"), "{:?}", rep.diagnostics);

        let arg_mismatch = src.replace("invoke Sweep(limit: 10)", "invoke Sweep(wrong: 10)");
        let rep = verify_program_constructive(&parse_source(&arg_mismatch).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR008"), "{:?}", rep.diagnostics);

        let dup_rp = src.replace(
            "retry_policy Fast { retries 3 timeout 5000 }",
            "retry_policy Fast { retries 3 timeout 5000 }\n  retry_policy Fast { retries 1 timeout 1000 }",
        );
        let rep = verify_program_constructive(&parse_source(&dup_rp).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR001"), "{:?}", rep.diagnostics);
    }

    #[test]
    fn r1a_cron_rejects_principal_gated_target_and_guard_errors() {
        let cron_auth = r#"
system CronAuth {
  principal Admin { id: UUID }
  entity Item { id: UUID }
  store Db: Relational<Item>
  contract Wipe(a: Admin) { guarantee: Atomic onExecute { ensure true else reject("OK") } }
  cron Bad "0 * * * *" { invoke Wipe(a: "x") }
}
"#;
        let rep = verify_program_constructive(&parse_source(cron_auth).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR008"), "{:?}", rep.diagnostics);

        let cycle = r#"
system Cyc {
  guard A(x: Int) uses B(x) { ensure x >= 0 else reject("BAD") }
  guard B(x: Int) uses A(x) { ensure x >= 0 else reject("BAD") }
  contract Run(x: Int) uses A(x) { guarantee: Atomic onExecute { ensure true else reject("OK") } }
}
"#;
        let rep = verify_program_constructive(&parse_source(cycle).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR005"), "{:?}", rep.diagnostics);

        let mut_guard = r#"
system Mut {
  entity Item { id: UUID n: Int }
  store Db: Relational<Item>
  guard Bad(id: UUID) {
    it = Db.get(Item, id) else reject("NF")
    Db.delete(it)
  }
  contract Run(id: UUID) uses Bad(id) { guarantee: Atomic onExecute { ensure true else reject("OK") } }
}
"#;
        let rep = verify_program_constructive(&parse_source(mut_guard).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR006"), "{:?}", rep.diagnostics);

        let undef_err = r#"
system ErrUndef {
  contract Run(x: Int) { guarantee: Atomic onExecute { ensure x >= 0 else reject(MISSING_ERR) } }
}
"#;
        let rep = verify_program_constructive(&parse_source(undef_err).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR002"), "{:?}", rep.diagnostics);

        let bad_args = r#"
system BadArgs {
  guard G(x: Int) { ensure x >= 0 else reject("BAD") }
  contract Run(x: Int) uses G(x, x) { guarantee: Atomic onExecute { ensure true else reject("OK") } }
}
"#;
        let rep = verify_program_constructive(&parse_source(bad_args).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR005"), "{:?}", rep.diagnostics);
    }

    #[test]
    fn r1a_abstract_contract_and_contract_modifiers_parse() {
        let src = r#"
system ModSys {
  abstract contract Template(x: Int) {
    requires x >= 0
    ensures x >= 0
  }
  entity Item { id: UUID n: Int }
  store Db: Relational<Item>
  @override
  @target(Postgres)
  contract Run(x: Int) {
    guarantee: Atomic
    onExecute {
      ensure x >= 0 else reject("NEG")
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        assert_eq!(
            prog.systems[0].abstract_contracts.iter().map(|a| a.name.as_str()).collect::<Vec<_>>(),
            vec!["Template"]
        );
        assert_eq!(prog.systems[0].contracts[0].modifiers, vec!["@override".to_string(), "@target(Postgres)".to_string()]);
        let summary = crate::summary::frontend_summary(&prog);
        let summary_json = skylang_e3::json::to_canonical_json(&summary);
        assert!(summary_json.contains(r#""abstract_contracts":["Template"]"#), "{summary_json}");
        let rep = verify_program_constructive(&prog);
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXE303"));
    }

    #[test]
    fn r1b_query_workflow_and_screen_full_ast_and_desugar() {
        let src = r#"
system FullApp {
  default principal User
  error NF = "NOT_FOUND"
  error LOW = "LOW_FUNDS"
  retry_policy Fast { retries 3 timeout 4000 }

  principal User {
    id: UUID
    orgId: UUID
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>

  guard OrgMember(aid: UUID) {
    a = Db.get(Account, aid) else reject(NF)
    ensure a.orgId == caller.orgId else reject("FORBIDDEN")
  }

  contract Debit(id: UUID, amt: Quantity) uses OrgMember(id) {
    guarantee: Atomic
    onExecute {
      ensure amt >= 1 else reject(LOW)
      a = Db.get(Account, id) else reject(NF)
      ensure a.balance >= amt else reject(LOW)
      a.balance -= amt
      Db.save(a)
    }
  }
  contract Refund(id: UUID, amt: Quantity) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject(NF)
      a.balance += amt
      Db.save(a)
    }
  }

  query ListAccounts(limit: Int) -> Page<Account, 100> uses OrgMember(caller.id) ensures true {
    rows = Db.where(Account, r => r.orgId == caller.orgId, limit: 100, order_by: [balance desc])
    return rows
  }

  workflow Transfer(id: UUID, amt: Quantity, paid: Bool) {
    if paid {
      debit: invoke Debit(id: id, amt: amt)
        compensate Refund(id: id, amt: amt)
        on outcome {
          settled => invoke Refund(id: id, amt: amt)
        }
      notify: call Mail.send(to: id) -> receipt policy Fast
    } else {
      fallback: invoke Refund(id: id, amt: amt)
    }
  }

  stitch DeskEvents {
    Submit(paid: Bool)
    Reset()
  }

  screen DeskScreen via DeskEvents {
    scope orgId
    state status: Enum(Idle, Busy, Done) = Idle
    state amt: Int = 10
    scoped state note: String = "" mirrors Account.id
    collection rows: Account
    derive ready: Bool = status == Idle && amt >= 1
    invariant safe: amt >= 1
    route status {
      Idle => "/"
      Busy => "/busy"
      Done => "/done"
    }

    when status == Idle {
      when amt >= 1 {
        on Submit(paid) {
          status = Busy
          send Transfer(id: "a1", amt: amt, paid: paid)
        }
      }
    }
    on Submit(p) {
      status = Idle
    }
    on Reset() {
      send = true
      status = Idle
    }
    on accept Transfer() {
      status = Done
    }
    on reject Transfer.LOW {
      status = Idle
    }
    on reject Transfer(code) {
      status = Idle
    }
  }
}
"#;
        let mut prog = parse_source(src).expect("parse R1-B full AST");
        let sys = &prog.systems[0];
        assert_eq!(sys.queries.len(), 1);
        assert_eq!(sys.queries[0].return_type, "Page<Account, 100>");
        assert_eq!(sys.queries[0].guards.len(), 1);
        assert_eq!(sys.queries[0].ensures.len(), 1);
        assert_eq!(sys.workflows.len(), 1);
        assert_eq!(sys.screens.len(), 1);
        let sc = &sys.screens[0];
        assert_eq!(sc.scopes.len(), 1);
        assert_eq!(sc.collections.len(), 1);
        assert_eq!(sc.routes.len(), 1);
        assert_eq!(sc.when_blocks.len(), 1);
        assert_eq!(sc.reject_cases.len(), 1);
        assert!(sc.state.iter().any(|s| s.scoped && s.mirrors.as_ref().map(|(e, f)| (e.as_str(), f.as_str())) == Some(("Account", "id"))));

        crate::ergonomics::desugar_ergonomics(&mut prog).expect("desugar R1-B");
        let sys = &prog.systems[0];
        // Query guard expanded and caller injected.
        assert!(sys.queries[0].guards.is_empty());
        assert!(sys.queries[0].params.iter().any(|p| p.name == "caller" && p.type_name == "User"));
        // Workflow retry_policy expanded and caller injected + propagated to Debit.
        assert!(sys.workflows[0].params.iter().any(|p| p.name == "caller" && p.type_name == "User"));
        if let crate::ast::WorkflowStep::If { then_steps, .. } = &sys.workflows[0].steps[0] {
            if let crate::ast::WorkflowStep::Invoke { args, .. } = &then_steps[0] {
                assert!(args.iter().any(|(k, _)| k == "caller"), "caller propagated to Debit");
            } else {
                panic!("expected invoke");
            }
            if let crate::ast::WorkflowStep::Call { policy, retries, timeout_ms, .. } = &then_steps[1] {
                assert!(policy.is_none());
                assert_eq!(*retries, 3);
                assert_eq!(*timeout_ms, Some(4000));
            } else {
                panic!("expected call");
            }
        } else {
            panic!("expected workflow if");
        }
        // Screen when_blocks and reject_cases desugared into handlers.
        assert!(sys.screens[0].when_blocks.is_empty());
        assert!(sys.screens[0].reject_cases.is_empty());
        assert!(sys.screens[0].handlers.iter().any(|h| h.kind == "reject" && h.name == "Transfer" && matches!(h.body.first(), Some(crate::ast::ScreenStmt::If { .. }))));
        assert!(sys.screens[0].handlers.iter().any(|h| h.kind == "stitch" && h.name == "Reset" && matches!(h.body.first(), Some(crate::ast::ScreenStmt::Assign { target, .. }) if target == "send")));
    }

    #[test]
    fn r1b_screen_and_cron_workflow_diagnostics() {
        // LXU101: mismatched param count across when blocks
        let lxu101 = r#"
system S {
  stitch E { Go(a: Int) }
  screen Sc via E {
    state ok: Bool = true
    when ok { on Go(a) { ok = false } }
    on Go() { ok = true }
  }
}
"#;
        let rep = verify_program_constructive(&parse_source(lxu101).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXU101"), "{:?}", rep.diagnostics);

        // LXU103: unknown reject target
        let lxu103 = r#"
system S {
  stitch E { Go() }
  screen Sc via E {
    state ok: Bool = true
    on reject NoSuch."ERR" { ok = false }
  }
}
"#;
        let rep = verify_program_constructive(&parse_source(lxu103).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXU103"), "{:?}", rep.diagnostics);

        // LXU109: unknown reject code
        let lxu109 = r#"
system S {
  contract C() { guarantee: Atomic onExecute { ensure false else reject("REAL") } }
  stitch E { Go() }
  screen Sc via E {
    state ok: Bool = true
    on reject C."FAKE" { ok = false }
  }
}
"#;
        let rep = verify_program_constructive(&parse_source(lxu109).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXU109"), "{:?}", rep.diagnostics);

        // LXU110: non-exhaustive reject cases
        let lxu110 = r#"
system S {
  contract C(x: Int) {
    guarantee: Atomic
    onExecute {
      ensure x >= 1 else reject("A")
      ensure x <= 2 else reject("B")
    }
  }
  stitch E { Go() }
  screen Sc via E {
    state ok: Bool = true
    on reject C."A" { ok = false }
  }
}
"#;
        let rep = verify_program_constructive(&parse_source(lxu110).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXU110"), "{:?}", rep.diagnostics);

        // LXR008: principal-gated workflow cron
        let cron_wf = r#"
system S {
  principal Admin { id: UUID }
  contract Ping() { guarantee: Atomic onExecute { ensure true else reject("OK") } }
  workflow W(a: Admin) { s1: invoke Ping() }
  cron Job "0 * * * *" { workflow W(a: "x") }
}
"#;
        let rep = verify_program_constructive(&parse_source(cron_wf).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR008"), "{:?}", rep.diagnostics);

        // LXR008: workflow cron arg mismatch
        let cron_args = r#"
system S {
  contract Ping() { guarantee: Atomic onExecute { ensure true else reject("OK") } }
  workflow W(n: Int) { s1: invoke Ping() }
  cron Job "0 * * * *" { workflow W(wrong: 1) }
}
"#;
        let rep = verify_program_constructive(&parse_source(cron_args).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR008"), "{:?}", rep.diagnostics);

        // LXR002: undeclared retry_policy in workflow call
        let bad_pol = r#"
system S {
  workflow W() { s1: call Ext.run(x: 1) policy Missing }
}
"#;
        let rep = verify_program_constructive(&parse_source(bad_pol).expect("parse"));
        assert!(rep.halted && rep.diagnostics.iter().any(|d| d.code == "LXR002"), "{:?}", rep.diagnostics);
    }

    #[test]
    fn r1c_complete_ast_metadata_match_patch_and_seam_desugar() {
        let src = r#"
system Full {
  dof: open
  error BAD = "ERR_BAD"
  type Mode = | Fast(w: Int) | Idle
  def score(m: Mode) -> Int {
    match m {
      Fast(w) if w > 0 => w,
      _ => 0,
    }
  }
  import patch Helper { py "def h(): return 1" ts from "./h.ts" }
  entity Slot {
    id: UUID
    a: Int
    b: Int
    status: Enum(Active, Closed)
    unique (a, b) where status == Active
    invariant disj pairwise (x, y): x.b <= y.a || y.b <= x.a
  }
  fabric Worker (python) from "./w.py" manifest "./m.json" timeout 2000 pool_size 2 memory_mb 256 max_payload_kb 64 breaker_failures 3 breaker_cooldown_ms 500 {
    unbounded fn run(n: Int) -> Int
    effect fn send(n: Int) -> Int
  }
  abstract contract Tpl(n: Int) {
    requires n >= 0
    ensures n >= 0
    dof: open
    outcomes: ok, err
  }
  stitch Ev { Ping(n: Int) }
  contract Act(n: Int) {
    guarantee: Atomic
    idempotency: n
    dof: 2
    outcomes: ok, err
    onExecute {
      linear let hold: Int = n
      p = patch { py "return n" }
      outcome ok
    }
  }
  seam Driver(limit: Int) binds Ev {
    guarantee: Idempotent
    idempotency: limit
    decreases limit
    @infinite
    @unchecked
    onRun {
      ensure limit >= 0 else reject(BAD)
      invoke Act(n: limit)
    }
    on stitch (ev) {
      match ev {
        Ping(k) => {
          ensure k >= 0 else reject(BAD)
          invoke Act(n: k)
        }
      }
    }
  }
  surface Styles: CSS { path: "s.css" }
  view Card binds Act {
    layout: CardLayout
    style: Styles.card
    input n { label: "N" }
    action go { label: "Go" }
    onError(BAD) { display: "Bad" }
    onOutcome(ok) { display: "OK" }
  }
}
transition Mig(from: Full, to: Full) {
  onMigrate {
    for each Slot s { s.a += 1 }
    patch { py "def m(): pass" }
  }
}
"#;
        let mut prog = parse_source(src).expect("parse");
        assert!(crate::ergonomics::needs_ergonomics_desugar(&prog));
        crate::ergonomics::desugar_ergonomics(&mut prog).expect("desugar");
        let sys = &prog.systems[0];
        assert!(sys.dof_open);
        assert!(matches!(sys.defs[0].body, Some(crate::ast::Expr::Match { .. })));
        assert_eq!(sys.import_patches.len(), 1);
        assert!(sys.entities[0].uniques[0].where_expr.is_some());
        assert_eq!(sys.entities[0].invariants[0].pairwise_vars, Some(("x".to_string(), "y".to_string())));
        assert!(sys.fabrics[0].functions[0].is_unbounded);
        assert!(sys.fabrics[0].functions[1].is_effect);
        assert_eq!(sys.fabrics[0].manifest_path.as_deref(), Some("./m.json"));
        assert_eq!(sys.fabrics[0].pool_size, Some(2));
        assert_eq!(sys.fabrics[0].memory_mb, Some(256));
        assert_eq!(sys.abstract_contracts[0].dof_spec, Some(crate::ast::DofSpec::Open));
        assert_eq!(sys.contracts[0].idempotency.as_deref(), Some("n"));
        assert_eq!(sys.contracts[0].dof_spec, Some(crate::ast::DofSpec::Bound(2)));
        assert_eq!(sys.surfaces[0].media, "CSS");
        assert_eq!(sys.views[0].layout.as_deref(), Some("CardLayout"));
        assert_eq!(prog.transitions[0].from_system, "Full");
        assert_eq!(prog.transitions[0].body.len(), 2);
        match &sys.seams[0].body[0] {
            crate::ast::SeamStmt::Ensure { reject, reject_is_ident, .. } => {
                assert_eq!(reject, "ERR_BAD");
                assert!(!reject_is_ident);
            }
            other => panic!("expected ensure, got {other:?}"),
        }
        let ir = crate::contract_ir::contract_ir(&prog).expect("ir");
        let ir_json = skylang_e3::json::to_canonical_json(&ir);
        assert!(ir_json.contains(r#"["other"]"#), "{ir_json}");
        let rep = verify_program_constructive(&prog);
        assert!(!rep.passed && rep.halted);
    }

    #[test]
    fn r2a_emit_sql_transition_and_openapi() {
        let src = r#"
system BillingV1 {
  def min_bal() -> Quantity { 0 }
  entity Account {
    id: UUID
    creditLimit: Currency(USD)
    invariant nonneg: creditLimit >= min_bal()
  }
  store Db: Relational<Account>
  contract Charge(requestId: UUID, acctId: UUID, amount: Currency(USD)) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      a = Db.get(Account, acctId) else reject("NO_ACCT")
      ensure amount > 0 else reject("BAD_AMT")
      a.creditLimit -= amount
      Db.save(a)
    }
  }
}
system BillingV2 {
  entity Account {
    id: UUID
    creditLimit: Currency(USD)
    creditHold: Bool
    invariant min_fac: creditLimit >= 100.00
  }
}
transition Upgrade(from: BillingV1, to: BillingV2) {
  onMigrate {
    for each Account a {
      a.creditLimit += 100.00
      a.creditHold = false
    }
  }
}
"#;
        let mut prog = parse_source(src).expect("parse");
        crate::ergonomics::desugar_ergonomics(&mut prog).expect("desugar");
        let sql = crate::emit::sql::emit_sql(&prog.systems[0]).expect("sql");
        assert!(sql.contains("CREATE TABLE accounts ("), "{sql}");
        assert!(sql.contains("CONSTRAINT nonneg CHECK (credit_limit >= 0)"), "{sql}");
        assert!(sql.contains("CREATE TABLE lx_contract_executions ("), "{sql}");
        let migs = crate::emit::sql::emit_transition_sql(&prog).expect("mig");
        let mig = migs.get("Upgrade").expect("Upgrade");
        assert!(mig.contains("BEGIN;") && mig.contains("COMMIT;"), "{mig}");
        assert!(mig.contains("UPDATE accounts SET credit_limit = credit_limit + 100.00, credit_hold = FALSE;"), "{mig}");
        let oa = crate::emit::openapi::emit_openapi_program(&prog.systems).expect("openapi");
        assert!(oa.contains("\"openapi\": \"3.0.3\""), "{oa}");
        assert!(oa.contains("\"/charge\""), "{oa}");
        assert!(oa.contains("\"NO_ACCT\""), "{oa}");
        assert!(oa.contains("\"BAD_AMT\""), "{oa}");
    }

    #[test]
    fn r2b_emit_screens_diagnostics_and_optional_enum_type_args() {
        let src = r##"
system UiApp {
  entity Order {
    id: UUID
    status: Enum(Open, Closed)
    budget: Currency(USD)
  }
  store Db: Relational<Order>
  contract Submit(orderId: UUID) {
    guarantee: Atomic
    onExecute {
      o = Db.get(Order, orderId) else reject("NF")
      Db.save(o)
    }
  }
  stitch Console {
    SelectTab(tab: Enum(List, Detail))
    RunSubmit(oid: UUID)
  }
  screen OrderScreen via Console {
    state tab: Enum(List, Detail) = List
    state noteStatus: Optional<Enum(Open, Closed)> = none
    state cap: Optional<Currency(USD)> = none
    state activeId: Optional<UUID> = none
    state mirroredStatus: Enum(Open, Closed) = Open mirrors Order.status
    derive isDetail: Bool = tab == Detail
    invariant validTab: tab == List || tab == Detail
    route tab {
      List => "#/list"
      Detail => "#/detail"
    }
    on SelectTab(next) {
      tab = next
    }
    on navigate(target) {
      tab = target
    }
    on RunSubmit(oid) {
      activeId = some(oid)
      send Submit(orderId: oid)
    }
    on accept Submit(res) {
      tab = Detail
    }
    on reject Submit(code) {
      ensure code != "" else reject("BAD")
    }
  }
}
"##;
        let mut prog = parse_source(src).expect("parse");
        crate::ergonomics::desugar_ergonomics(&mut prog).expect("desugar");
        let scr = &prog.systems[0].screens[0];
        assert_eq!(scr.state[1].type_args, vec!["Open", "Closed"]);
        assert_eq!(scr.state[2].type_args, vec!["USD"]);

        let files = crate::emit::screens::emit_screen_files(&prog.systems[0]).expect("emit screens");
        assert!(files.contains_key("screens/OrderScreen.ts"));
        assert!(files.contains_key("screens/OrderScreen.hooks.json"));
        assert!(files.contains_key("screens/react.ts"));
        assert!(files.contains_key("screens/index.ts"));
        let ts = &files["screens/OrderScreen.ts"];
        assert!(ts.contains("\"Open\" | \"Closed\" | null"), "{ts}");
        assert!(ts.contains("target: \"Submit\""), "{ts}");

        // Negative: LXU101 unknown stitch
        let bad_stitch = src.replace("via Console", "via Missing");
        let p_err = crate::emit::screens::emit_screen_files(
            &parse_source(&bad_stitch).expect("parse").systems[0],
        )
        .expect_err("expected LXU101");
        assert_eq!(p_err.code, "LXU101");

        // Negative: LXU102 unknown stitch item handler
        let bad_item = src.replace("on SelectTab(next)", "on Ghost(next)");
        let p_err = crate::emit::screens::emit_screen_files(
            &parse_source(&bad_item).expect("parse").systems[0],
        )
        .expect_err("expected LXU102");
        assert_eq!(p_err.code, "LXU102");

        // Negative: LXU103 missing reject handler
        let bad_rej = src.replace("on reject Submit(code) {\n      ensure code != \"\" else reject(\"BAD\")\n    }", "");
        let p_err = crate::emit::screens::emit_screen_files(
            &parse_source(&bad_rej).expect("parse").systems[0],
        )
        .expect_err("expected LXU103");
        assert_eq!(p_err.code, "LXU103");

        // Negative: LXU104 forbidden Db call inside screen expr
        let bad_db = src.replace("derive isDetail: Bool = tab == Detail", "derive isDetail: Bool = Db.count(Order) == 0");
        let p_err = crate::emit::screens::emit_screen_files(
            &parse_source(&bad_db).expect("parse").systems[0],
        )
        .expect_err("expected LXU104");
        assert_eq!(p_err.code, "LXU104");

        // Negative: LXU106 mirror type mismatch
        let bad_mirror = src.replace("mirrors Order.status", "mirrors Order.budget");
        let p_err = crate::emit::screens::emit_screen_files(
            &parse_source(&bad_mirror).expect("parse").systems[0],
        )
        .expect_err("expected LXU106");
        assert_eq!(p_err.code, "LXU106");
    }

    #[test]
    fn r2b_diff_systems_additive_and_narrowing_fail_closed() {
        let old_src = r#"
system App {
  entity Order {
    id: UUID
    status: Enum(Open, Closed)
    note: String
  }
}
"#;
        let additive_src = r#"
system App {
  entity Order {
    id: UUID
    status: Enum(Open, Closed, Archived)
    note: Text
    memo: Optional<String>
    index(status)
  }
  entity Tag {
    id: UUID
    label: String
  }
}
"#;
        let old_p = parse_source(old_src).expect("old");
        let add_p = parse_source(additive_src).expect("add");
        let rep = crate::emit::migrate::diff_systems_for_migration(
            &old_p.systems[0],
            &add_p.systems[0],
            3,
        )
        .expect("diff");
        assert!(rep.migration_safe, "{:?}", rep.migration_diagnostics);
        assert_eq!(rep.migration_name, "0004_schema_evolution.sql");
        assert!(rep.migration_sql.starts_with("BEGIN;"));
        assert!(rep.migration_sql.contains("ALTER TABLE orders ADD COLUMN IF NOT EXISTS memo VARCHAR(255);"));
        assert!(rep.migration_sql.contains("ALTER TABLE orders ALTER COLUMN note TYPE TEXT;"));
        assert!(rep.migration_sql.contains("CREATE TABLE tags ("));
        assert!(rep.migration_sql.contains("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);"));

        let narrow_src = r#"
system App {
  entity Order {
    id: UUID
    status: Enum(Open)
    note: String
  }
}
"#;
        let nar_p = parse_source(narrow_src).expect("narrow");
        let nrep = crate::emit::migrate::diff_systems_for_migration(
            &old_p.systems[0],
            &nar_p.systems[0],
            3,
        )
        .expect("diff narrow");
        assert!(!nrep.migration_safe);
        assert_eq!(nrep.migration_diagnostics[0].code, "LXM001");
    }

    #[test]
    fn r2c1_emit_ts_routers_queries_workflows_seams_outbox_terraform() {
        let src = r#"
system ShopApp {
  entity Order {
    id: UUID
    title: String
    total: Currency(USD)
    paid: Bool
  }
  store Db: Relational<Order>
  stream Events: Queue<String>
  contract Pay(reqId: UUID, orderId: UUID, amt: Currency(USD)) {
    guarantee: Atomic, ExactlyOnce
    idempotency: reqId
    outcomes: Paid, Skipped
    onExecute {
      o = Db.get(Order, orderId) else reject("NO_ORDER")
      ensure amt > 0 else reject("BAD_AMT")
      o.paid = true
      Db.save(o)
      Events.emit("paid")
      outcome Paid
    }
  }
  contract Cancel(orderId: UUID) {
    guarantee: Atomic
    onExecute {
      o = Db.get(Order, orderId) else reject("NO_ORDER")
      Db.delete(o)
    }
  }
  query ListOrders(q: String) -> List<Order, 20> {
    rows = Db.where(Order, r => contains(r.title, q), limit: 20, order_by: [id asc])
    return rows
  }
  workflow PayFlow(reqId: UUID, orderId: UUID, amt: Currency(USD)) {
    s1: invoke Pay(reqId: reqId, orderId: orderId, amt: amt) on outcome {
      Paid => invoke Cancel(orderId: orderId)
      Skipped => invoke Cancel(orderId: orderId)
    }
  }
  stitch OrderUi {
    Trigger(reqId: UUID, orderId: UUID, amt: Currency(USD))
  }
  seam OrderSeam(reqId: UUID, orderId: UUID, amt: Currency(USD)) binds OrderUi {
    onRun {
      invoke Pay(reqId: reqId, orderId: orderId, amt: amt)
    }
  }
}
"#;
        let mut prog = parse_source(src).expect("parse");
        crate::ergonomics::desugar_ergonomics(&mut prog).expect("desugar");
        let sys = &prog.systems[0];
        let ts = crate::emit::typescript::emit_typescript_system(sys).expect("emit ts");
        assert!(ts.contains("export const payRouter = Router();"), "{ts}");
        assert!(ts.contains("lx_contract_executions"), "{ts}");
        assert!(ts.contains("lx_outbox"), "{ts}");
        assert!(ts.contains("_lxOutcome = \"Paid\";"), "{ts}");
        assert!(ts.contains(".delete();"), "{ts}");
        assert!(ts.contains("export const listOrdersRouter = Router();"), "{ts}");
        assert!(ts.contains("export async function runPayFlowWorkflow("), "{ts}");
        assert!(ts.contains("export async function resumePendingWorkflows("), "{ts}");
        assert!(ts.contains("export class OrderSeamRunner"), "{ts}");

        let disp = crate::emit::typescript::emit_outbox_dispatcher(sys);
        assert!(disp.contains("export async function dispatchOutboxBatch("), "{disp}");
        let tf = crate::emit::typescript::emit_terraform(sys);
        assert!(tf.contains("resource \"aws_db_instance\" \"db\""), "{tf}");
        assert!(tf.contains("resource \"aws_sqs_queue\" \"events\""), "{tf}");
    }

    #[test]
    fn r2c2_build_bundle_and_lxd002_fail_closed() {
        let src = r#"
system FullStackApp {
  principal Admin {
    id: UUID
    orgId: UUID
  }
  entity Ticket {
    id: UUID
    orgId: UUID
    title: String
    closed: Bool
  }
  store Db: Relational<Ticket>
  policy tenant on read Ticket: actor.orgId == row.orgId
  contract CloseTicket(a: Admin, reqId: UUID, tid: UUID) {
    guarantee: Atomic, ExactlyOnce
    idempotency: reqId
    outcomes: Closed, AlreadyClosed
    onExecute {
      t = Db.get(Ticket, tid) else reject("NO_TICKET")
      ensure t.orgId == a.orgId else reject("FORBIDDEN")
      t.closed = true
      Db.save(t)
      outcome Closed
    }
  }
  contract Sweep() {
    guarantee: Atomic
    onExecute {
      ensure true else reject("OK")
    }
  }
  query ListTickets(a: Admin) -> Page<Ticket, 10> {
    rows = Db.where(Ticket, r => r.orgId == a.orgId, limit: 10, order_by: [id asc])
    return rows
  }
  workflow CloseFlow(a: Admin, reqId: UUID, tid: UUID) {
    s1: invoke CloseTicket(a: a, reqId: reqId, tid: tid) on outcome {
      Closed => invoke Sweep()
      AlreadyClosed => invoke Sweep()
    }
  }
  cron Nightly "0 3 * * *" {
    invoke Sweep()
  }
  stitch TicketUi {
    Close(reqId: UUID, tid: UUID)
  }
  screen TicketScreen via TicketUi {
    state busy: Bool = false
    on Close(reqId, tid) {
      busy = true
      send CloseTicket(reqId: reqId, tid: tid)
    }
    on accept CloseTicket(res) {
      busy = false
    }
    on reject CloseTicket(code) {
      busy = false
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        let bundle = crate::emit::build::emit_build_bundle(&prog, Some("{\"ok\":true}")).expect("build bundle");
        for expected in [
            "schema.sql",
            "migrations/0001_initial.sql",
            "migrations/skylang_workflow_step_results.sql",
            "openapi.json",
            "infrastructure.ts",
            "routers.ts",
            "auth.ts",
            "migrate.ts",
            "outbox_worker.ts",
            "workflow_worker.ts",
            "server.ts",
            "client.ts",
            "screens/TicketScreen.ts",
            "screens/TicketScreen.hooks.json",
            "screens/react.ts",
            "screens/index.ts",
            "package.json",
            "tsconfig.json",
            "Dockerfile",
            "docker-compose.yml",
            "proof_cert.json",
            "build_manifest.json",
        ] {
            assert!(bundle.files.contains_key(expected), "missing {expected}");
        }
        assert!(bundle.files["server.ts"].contains("requirePrincipalMiddleware"));
        assert!(bundle.files["server.ts"].contains("CRON_JOBS"));
        assert!(bundle.files["client.ts"].contains("CloseTicketClientInput"));
        assert!(bundle.files["client.ts"].contains("isCloseTicketReject"));

        let open_src = "system OpenSys { dof: open\n entity Item { id: UUID }\n }";
        let err = crate::emit::build::emit_build_bundle(&parse_source(open_src).expect("parse"), None)
            .expect_err("expected LXD002");
        assert_eq!(err.code, "LXD002");
    }

    #[test]
    fn r3_smt2_encoding_and_model_parser() {
        let old_src = r#"
system S {
  entity Vault {
    id: UUID
    balance: Int
    invariant floor: balance >= 100
  }
}
"#;
        let new_src = r#"
system S {
  entity Vault {
    id: UUID
    balance: Int
    invariant floor: balance >= 0
  }
}
"#;
        let old_p = parse_source(old_src).expect("old");
        let new_p = parse_source(new_src).expect("new");
        let empty_refs = std::collections::BTreeMap::new();
        let script = crate::smt::encode_entity_entailment_smt2(
            &old_p.systems[0].entities[0],
            &new_p.systems[0].entities[0],
            &empty_refs,
            5000,
        )
        .expect("smt2");
        assert!(script.contains("(declare-const balance Int)"), "{script}");
        assert!(script.contains("(check-sat)"), "{script}");
        assert!(script.contains("(get-model)"), "{script}");

        assert_eq!(crate::smt::parse_z3_output("unsat\n"), crate::smt::SmtStatus::Unsat);
        let sat = crate::smt::parse_z3_output(
            "sat\r\n(\r\n  (define-fun balance () Int (- 5))\r\n  (define-fun status () String \"Open\")\r\n  (define-fun active () Bool true)\r\n)\r\n",
        );
        match sat {
            crate::smt::SmtStatus::Sat(m) => {
                assert_eq!(m.get("balance").map(String::as_str), Some("-5"));
                assert_eq!(m.get("status").map(String::as_str), Some("Open"));
                assert_eq!(m.get("active").map(String::as_str), Some("true"));
            }
            other => panic!("expected Sat, got {other:?}"),
        }
        assert!(matches!(crate::smt::parse_z3_output("unknown\n"), crate::smt::SmtStatus::Unknown(_)));
    }

    #[test]
    fn r4_collapse_plan_and_program_roundtrip() {
        let spec_src = r#"
system OpenLedger {
  dof: open
  entity Account {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  abstract contract Credit(acctId: UUID, amount: Quantity) {
    requires amount >= 1 && amount <= 100
  }
}
"#;
        let prog = parse_source(spec_src).expect("parse open spec");
        let plan = crate::collapse::build_collapse_plan(&prog);
        assert_eq!(plan.spec_system, "OpenLedger");
        assert!(!plan.has_empty);
        assert_eq!(plan.open_scopes.len(), 1);
        let res = crate::collapse::collapse_program(&prog, None, Some("ConcreteLedger"));
        assert!(res.ok, "{:?}", res.diagnostics);
        assert!(res.refinement_passed);
        assert!(res.source_lx.contains("system ConcreteLedger refines OpenLedger"));
    }

    #[cfg(not(target_arch = "wasm32"))]
    #[test]
    fn r4_mcp_request_handler_and_path_confinement() {
        use skylang_e3::json::{parse_json, JsonValue};

        let root = std::env::temp_dir().join("skylang_r4_mcp_unit");
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).expect("mkdir");
        let lx = root.join("ok.lx");
        std::fs::write(
            &lx,
            "system Tiny {\n  entity Item {\n    id: UUID\n    qty: Quantity\n    invariant pos: qty >= 0\n  }\n  store Db: Relational<Item>\n}\n",
        )
        .expect("write lx");

        let init_req = parse_json(r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}"#).unwrap();
        let init_resp = crate::mcp::handle_mcp_request(&init_req, Some(&root), true).unwrap();
        assert_eq!(
            init_resp.get("result").and_then(|r| r.get("protocolVersion")).and_then(JsonValue::as_str),
            Some("2025-03-26")
        );

        let notif = parse_json(r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#).unwrap();
        assert!(crate::mcp::handle_mcp_request(&notif, Some(&root), true).is_none());

        let list_req = parse_json(r#"{"jsonrpc":"2.0","id":2,"method":"tools/list"}"#).unwrap();
        let list_resp = crate::mcp::handle_mcp_request(&list_req, Some(&root), true).unwrap();
        let tools = list_resp.get("result").and_then(|r| r.get("tools")).and_then(JsonValue::as_array).unwrap();
        assert_eq!(tools.len(), 8);

        let check_req = parse_json(r#"{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"skylang_check","arguments":{"target":"ok.lx","no_z3":true}}}"#).unwrap();
        let check_resp = crate::mcp::handle_mcp_request(&check_req, Some(&root), true).unwrap();
        let sc = check_resp.get("result").and_then(|r| r.get("structuredContent")).unwrap();
        assert_eq!(sc.get("passed").and_then(JsonValue::as_bool), Some(true));
        assert_eq!(sc.get("repair").and_then(|r| r.get("schema")).and_then(JsonValue::as_str), Some("skylang.repair.v1"));

        let esc_req = parse_json(r#"{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"skylang_check","arguments":{"target":"../escape.lx"}}}"#).unwrap();
        let esc_resp = crate::mcp::handle_mcp_request(&esc_req, Some(&root), true).unwrap();
        assert_eq!(esc_resp.get("result").and_then(|r| r.get("isError")).and_then(JsonValue::as_bool), Some(true));

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn r5_import_sql_prisma_express_compile_and_lift_plan() {
        let sql = r#"
CREATE TYPE account_status AS ENUM ('open', 'frozen', 'closed');
CREATE TABLE accounts (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  balance BIGINT NOT NULL CHECK (balance >= 0),
  status account_status NOT NULL,
  memo TEXT
);
CREATE TABLE transfers (
  id UUID PRIMARY KEY,
  account_id UUID NOT NULL REFERENCES accounts(id),
  amount BIGINT NOT NULL CHECK (amount >= 0),
  CHECK (amount <= 100000)
);
CREATE INDEX idx_transfers_account ON transfers (account_id);
CREATE UNIQUE INDEX uq_accounts_org_status ON accounts (org_id, status);
"#;
        let sql_rep = crate::import::sql::import_sql(sql, Some("SqlBank")).expect("sql import");
        assert!(sql_rep.verified_e3, "sql check failed: {:?}\n{}", sql_rep.check_diagnostics, sql_rep.source_lx);
        assert_eq!(sql_rep.entities_imported, 2);
        assert!(sql_rep.source_lx.contains("Ref<Account>"));
        assert!(sql_rep.source_lx.contains("Enum(Open, Frozen, Closed)"));
        assert!(sql_rep.source_lx.contains("balance >= 0"), "warnings={:?}\nsql_lx:\n{}", sql_rep.warnings, sql_rep.source_lx);
        assert!(sql_rep.lift_plan.iter().any(|i| i.category == "transition"));
        assert!(sql_rep.lift_plan.iter().any(|i| i.category == "policy"));

        let prisma = r#"
enum OrderState {
  Draft
  Paid
  Cancelled
}
model Customer {
  id    String  @id @default(uuid())
  email String  @unique
  orgId String
  orders Order[]
}
model Order {
  id         String     @id @default(uuid())
  customerId String
  customer   Customer   @relation(fields: [customerId], references: [id])
  total      Decimal
  score      Float
  metadata   Json?
  state      OrderState
  @@index([customerId, state])
  @@unique([customerId, id])
}
"#;
        let p_rep = crate::import::prisma::import_prisma(prisma, Some("PrismaShop")).expect("prisma import");
        assert!(p_rep.verified_e3, "prisma check failed: {:?}\n{}", p_rep.check_diagnostics, p_rep.source_lx);
        assert_eq!(p_rep.entities_imported, 2);
        assert!(p_rep.source_lx.contains("Ref<Customer>"));
        assert!(p_rep.source_lx.contains("Enum(Draft, Paid, Cancelled)"));
        assert!(p_rep.source_lx.contains("Optional<Text>"));
        assert!(p_rep.lift_plan.iter().any(|i| i.category == "type_refinement"));
        assert!(p_rep.lift_plan.iter().any(|i| i.category == "transition"));

        let express = r#"
app.get('/api/v1/orders', requireAuth, async (req, res) => {
  return res.json([]);
});
app.post('/api/v1/orders', requireAuth, async (req, res) => {
  const { customerId, total } = req.body;
  await stripe.charges.create({ amount: total });
  return res.status(201).json({ customerId });
});
router.post('/api/v1/orders/:id/approve', requireAdmin, async (req, res) => {
  return res.json({ ok: true });
});
"#;
        let e_rep = crate::import::express::import_express(express, Some("ExpressApi")).expect("express import");
        assert!(e_rep.verified_e3, "express check failed: {:?}\n{}", e_rep.check_diagnostics, e_rep.source_lx);
        assert!(e_rep.contracts_imported >= 2);
        assert!(e_rep.source_lx.contains("contract CreateOrder"));
        assert!(e_rep.source_lx.contains("contract ApproveOrder"));
        assert!(e_rep.lift_plan.iter().any(|i| i.category == "policy"));
        assert!(e_rep.lift_plan.iter().any(|i| i.category == "fabric_boundary"));
    }

    #[test]
    fn r5_hardened_sql_prisma_express_and_project_import() {
        // SQL: dollar-quoted function, ALTER TABLE replay, unnamed + CONCURRENTLY index, table FK, BETWEEN.
        let sql = r#"
CREATE FUNCTION gen_id() RETURNS TEXT AS $$
BEGIN
  RETURN 'id';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE wallets (
  id UUID PRIMARY KEY,
  balance BIGINT NOT NULL CHECK (balance >= 0),
  score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100)
);
CREATE TABLE ledger_entries (
  id UUID PRIMARY KEY,
  wallet_id UUID NOT NULL,
  amount BIGINT NOT NULL CHECK (amount >= 0),
  FOREIGN KEY (wallet_id) REFERENCES wallets(id)
);
CREATE INDEX ON ledger_entries (wallet_id);
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_wallet_score ON wallets USING btree (id, score);
ALTER TABLE wallets ADD COLUMN memo TEXT;
ALTER TABLE wallets ADD COLUMN org_id UUID NOT NULL;
"#;
        let srep = crate::import::sql::import_sql(sql, Some("HardSql")).expect("hard sql import");
        assert!(srep.verified_e3, "{:?}\n{}", srep.check_diagnostics, srep.source_lx);
        assert!(srep.source_lx.contains("Ref<Wallet>"));
        assert!(srep.source_lx.contains("score >= 0 && score <= 100"));
        assert!(srep.source_lx.contains("memo: Optional<Text>"));
        assert!(srep.source_lx.contains("orgId: UUID"));
        assert!(srep.source_lx.contains("index(walletId)"));
        assert!(srep.source_lx.contains("unique(id, score)"));

        // Prisma: @@id, scalar array String[], Unsupported, multi-file duplicate model dedup.
        let prisma = r#"
model Member {
  orgId  String
  userId String
  tags   String[]
  geo    Unsupported("geometry")?
  @@id([orgId, userId])
}
model Member {
  orgId String
}
"#;
        let prep = crate::import::prisma::import_prisma(prisma, Some("HardPrisma")).expect("hard prisma import");
        assert!(prep.verified_e3, "{:?}\n{}", prep.check_diagnostics, prep.source_lx);
        assert_eq!(prep.entities_imported, 1);
        assert!(prep.source_lx.contains("tags: Text"));
        assert!(prep.source_lx.contains("unique(orgId, userId)"));

        // Express: router.route() chaining, mount prefix, controller symbol hint, req.params/req.query.
        let express = r#"
app.use('/v1', router);
router.route('/articles/:slug')
  .get(auth.optional, articleController.getArticle)
  .patch(auth.required, (req, res) => {
    const { title } = req.body;
    return res.json({ slug: req.params.slug, title });
  })
  .delete(auth.required, articleController.deleteArticle);
"#;
        let erep = crate::import::express::import_express(express, Some("HardExpress")).expect("hard express import");
        assert!(erep.verified_e3, "{:?}\n{}", erep.check_diagnostics, erep.source_lx);
        assert!(erep.contracts_imported >= 2);
        assert!(erep.lift_plan.iter().any(|t| t.reason.contains("articleController")));

        // Combined project import: Prisma schema + Express routes bound onto real entities.
        let proj_prisma = r#"
model Article {
  id    String @id @default(uuid())
  title String
}
"#;
        let proj_rep = crate::import::import_project(None, Some(proj_prisma), Some(express), Some("FullProj"))
            .expect("project import");
        assert!(proj_rep.verified_e3, "{:?}\n{}", proj_rep.check_diagnostics, proj_rep.source_lx);
        assert_eq!(proj_rep.entities_imported, 1);
        assert!(proj_rep.source_lx.contains("entity Article"));
        assert!(proj_rep.source_lx.contains("contract UpdateArticle"));
        assert!(proj_rep.source_lx.contains("contract DeleteArticle"));
    }

    #[test]
    fn r6_emit_rust_axum_target_bundle() {
        let src = r#"
system AxumLedger {
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  contract CreateAccount(actor: Operator, id: UUID, orgId: UUID, balance: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure balance >= 0 else reject("BAD_BAL")
      a = Account(id: id, orgId: orgId, balance: balance, status: Open)
      Db.save(a)
    }
  }
  contract Transfer(actor: Operator, fromId: UUID, toId: UUID, amount: Quantity) {
    guarantee: Atomic, Idempotent
    onExecute {
      ensure amount >= 1 && amount <= 100000 else reject("BAD_AMT")
      src = Db.get(Account, fromId) else reject("NO_SRC")
      dst = Db.get(Account, toId) else reject("NO_DST")
      ensure src.balance >= amount else reject("INSUFFICIENT_FUNDS")
      ensure dst.balance <= 1000000 else reject("BAL_CAP")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src)
      Db.save(dst)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse AxumLedger");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "{:?}", rep.diagnostics);
        let cert = skylang_e3::json::to_canonical_json(&rep.proof_certificate.unwrap());
        let bundle = crate::emit::build::emit_build_bundle_for_target(
            &prog,
            Some(&cert),
            crate::emit::build::BuildTarget::Rust,
        )
        .expect("emit rust axum bundle");
        assert!(bundle.files.contains_key("Cargo.toml"));
        assert!(bundle.files.contains_key("src/lib.rs"));
        assert!(bundle.files.contains_key("src/main.rs"));
        assert!(bundle.files.contains_key("migrations/0001_initial.sql"));
        assert!(bundle.files.contains_key("openapi.json"));
        assert!(bundle.files.contains_key("client.ts"));
        assert!(bundle.files.contains_key("proof_cert.json"));
        let lib_rs = &bundle.files["src/lib.rs"];
        assert!(lib_rs.contains("ALIASED_ROW_MUTATION"));
        assert!(lib_rs.contains("verify_jwt_principal"));
        assert!(lib_rs.contains("lx_contract_executions"));
        assert!(lib_rs.contains("FOR UPDATE"));
        let manifest = &bundle.files["build_manifest.json"];
        assert!(manifest.contains("\"target\":\"rust\""));
        assert!(lib_rs.contains("/livez"));
        assert!(lib_rs.contains("/readyz"));
        assert!(lib_rs.contains("/metrics"));
        assert!(lib_rs.contains("traceparent"));

        // Expressiveness parity fixture: policy, transitions, emit/outbox, queries, workflow, cron
        let exp_src = r#"
system AxumFull {
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    transitions status {
      Open -> Frozen
    }
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  stream Events: Event<String>
  policy tenant on update Account: actor.orgId == row.orgId || actor.role == Admin
  contract Debit(actor: Operator, id: UUID, amount: Quantity) {
    guarantee: Atomic, ExactlyOnce
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      ensure a.balance >= amount else reject("LOW_BAL")
      a.balance = a.balance - amount
      Db.save(a)
      Events.emit("debited")
    }
  }
  contract Refund(actor: Operator, id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.balance = a.balance + amount
      Db.save(a)
    }
  }
  contract Freeze(actor: Operator, id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.status = Frozen
      Db.save(a)
    }
  }
  query ListAccounts(orgId: UUID) -> Page<Account, 2> {
    rows = Db.where(Account, a => a.orgId == orgId)
    return rows
  }
  query CountAccounts(orgId: UUID) -> Quantity {
    n = Db.count(Account, a => a.orgId == orgId)
    return n
  }
  workflow SafeDebit(actor: Operator, fromId: UUID, toId: UUID, amount: Quantity) {
    step1: invoke Debit(id: fromId, amount: amount) compensate Refund(id: fromId, amount: amount)
    step2: invoke Debit(id: toId, amount: amount)
  }
}
"#;
        let exp_prog = parse_source(exp_src).expect("parse AxumFull");
        let exp_bundle = crate::emit::build::emit_build_bundle_for_target(
            &exp_prog,
            None,
            crate::emit::build::BuildTarget::Rust,
        )
        .expect("emit AxumFull");
        let exp_lib = &exp_bundle.files["src/lib.rs"];
        assert!(exp_lib.contains("FORBIDDEN"));
        assert!(exp_lib.contains("INVALID_TRANSITION"));
        assert!(exp_lib.contains("lx_outbox"));
        assert!(exp_lib.contains("next_cursor"));
        assert!(exp_lib.contains("COUNT(*)::BIGINT"));
        assert!(exp_lib.contains("lx_workflow_runs"));
        assert!(exp_lib.contains("lx_workflow_steps"));
        assert!(exp_lib.contains("compensated"));
    }

    #[test]
    fn r7_emit_go_pgx_target_bundle() {
        let src = r#"
system GoLedger {
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  contract CreateAccount(actor: Operator, id: UUID, orgId: UUID, balance: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure balance >= 0 else reject("BAD_BAL")
      a = Account(id: id, orgId: orgId, balance: balance, status: Open)
      Db.save(a)
    }
  }
  contract Transfer(actor: Operator, fromId: UUID, toId: UUID, amount: Quantity) {
    guarantee: Atomic, Idempotent
    onExecute {
      ensure amount >= 1 && amount <= 100000 else reject("BAD_AMT")
      src = Db.get(Account, fromId) else reject("NO_SRC")
      dst = Db.get(Account, toId) else reject("NO_DST")
      ensure src.balance >= amount else reject("INSUFFICIENT_FUNDS")
      ensure dst.balance <= 1000000 else reject("BAL_CAP")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src)
      Db.save(dst)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse GoLedger");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "{:?}", rep.diagnostics);
        let cert = skylang_e3::json::to_canonical_json(&rep.proof_certificate.unwrap());
        let bundle = crate::emit::build::emit_build_bundle_for_target(
            &prog,
            Some(&cert),
            crate::emit::build::BuildTarget::Go,
        )
        .expect("emit go pgx bundle");
        assert!(bundle.files.contains_key("go.mod"));
        assert!(bundle.files.contains_key("main.go"));
        assert!(bundle.files.contains_key("Dockerfile"));
        assert!(bundle.files.contains_key("docker-compose.yml"));
        assert!(bundle.files.contains_key("migrations/0001_initial.sql"));
        assert!(bundle.files.contains_key("openapi.json"));
        assert!(bundle.files.contains_key("client.ts"));
        assert!(bundle.files.contains_key("proof_cert.json"));
        let main_go = &bundle.files["main.go"];
        assert!(main_go.contains("ALIASED_ROW_MUTATION"));
        assert!(main_go.contains("verifyJWTPrincipal"));
        assert!(main_go.contains("lx_contract_executions"));
        assert!(main_go.contains("FOR UPDATE"));
        assert!(main_go.contains("go-pgx"));
        let manifest = &bundle.files["build_manifest.json"];
        assert!(manifest.contains("\"target\":\"go\""));
        assert!(main_go.contains("/livez"));
        assert!(main_go.contains("/readyz"));
        assert!(main_go.contains("/metrics"));
        assert!(main_go.contains("traceparent"));

        // Expressiveness parity fixture for Go
        let exp_src = r#"
system GoFull {
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    transitions status {
      Open -> Frozen
    }
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  stream Events: Event<String>
  policy tenant on update Account: actor.orgId == row.orgId || actor.role == Admin
  contract Debit(actor: Operator, id: UUID, amount: Quantity) {
    guarantee: Atomic, ExactlyOnce
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      ensure a.balance >= amount else reject("LOW_BAL")
      a.balance = a.balance - amount
      Db.save(a)
      Events.emit("debited")
    }
  }
  contract Refund(actor: Operator, id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.balance = a.balance + amount
      Db.save(a)
    }
  }
  contract Freeze(actor: Operator, id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Account, id) else reject("NO_ACCT")
      a.status = Frozen
      Db.save(a)
    }
  }
  query ListAccounts(orgId: UUID) -> Page<Account, 2> {
    rows = Db.where(Account, a => a.orgId == orgId)
    return rows
  }
  query CountAccounts(orgId: UUID) -> Quantity {
    n = Db.count(Account, a => a.orgId == orgId)
    return n
  }
  workflow SafeDebit(actor: Operator, fromId: UUID, toId: UUID, amount: Quantity) {
    step1: invoke Debit(id: fromId, amount: amount) compensate Refund(id: fromId, amount: amount)
    step2: invoke Debit(id: toId, amount: amount)
  }
}
"#;
        let exp_prog = parse_source(exp_src).expect("parse GoFull");
        let exp_bundle = crate::emit::build::emit_build_bundle_for_target(
            &exp_prog,
            None,
            crate::emit::build::BuildTarget::Go,
        )
        .expect("emit GoFull");
        let exp_go = &exp_bundle.files["main.go"];
        assert!(exp_go.contains("FORBIDDEN"));
        assert!(exp_go.contains("INVALID_TRANSITION"));
        assert!(exp_go.contains("lx_outbox"));
        assert!(exp_go.contains("next_cursor"));
        assert!(exp_go.contains("COUNT(*)::BIGINT"));
        assert!(exp_go.contains("lx_workflow_runs"));
        assert!(exp_go.contains("lx_workflow_steps"));
        assert!(exp_go.contains("compensated"));
        let node_bundle = crate::emit::build::emit_build_bundle(&prog, Some(&cert))
            .expect("emit default node bundle");
        assert!(node_bundle.files.contains_key("server.ts"));
        assert!(!node_bundle.files.contains_key("main.go"));
        assert!(!node_bundle.files["build_manifest.json"].contains("\"target\":"));
    }

    #[test]
    fn r8_ui_audit_fabric_scaffold_merge_and_smt() {
        // UI membrane audit rules
        let bad = r#"
// fetch("/ignored-comment")
import { api } from "./client";
import { createRoot } from "react-dom/client";
export async function load() {
  await window.fetch("/api/items");
  history.pushState({}, "", "/next");
}
"#;
        let vs = crate::ui_audit::audit_ui_source("App.tsx", bad, true);
        let codes: Vec<&str> = vs.iter().map(|v| v.code).collect();
        assert_eq!(codes, vec!["LXU301", "LXU302", "LXU303"]);
        let vs_unrouted = crate::ui_audit::audit_ui_source("App.tsx", bad, false);
        let ucodes: Vec<&str> = vs_unrouted.iter().map(|v| v.code).collect();
        assert_eq!(ucodes, vec!["LXU301", "LXU302"]);

        // Fabric scaffold across all 4 languages
        for lang in ["python", "typescript", "rust", "go"] {
            let plan = crate::fabric_scaffold::plan_fabric_scaffold("Pricer", lang, "quote", true)
                .expect("scaffold plan");
            assert!(!plan.files.is_empty());
            assert!(plan.lx_snippet.contains(&format!("fabric Pricer ({lang})")));
            assert!(plan.workflow_snippet.is_some());
        }
        assert!(crate::fabric_scaffold::plan_fabric_scaffold("Pricer", "go", "func", false).is_err());

        // Semantic merge rendering
        let base = parse_source("system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    invariant p: balance >= 0\n  }\n  store Db: Relational<E>\n}\n").unwrap();
        let ours = parse_source("system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    memo: Optional<String>\n    invariant p: balance >= 0\n  }\n  store Db: Relational<E>\n}\n").unwrap();
        let theirs = parse_source("system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    tag: Optional<String>\n    invariant p: balance >= 0\n  }\n  store Db: Relational<E>\n}\n").unwrap();
        let merged = crate::merge::render_merged_system_lx(&base.systems[0], &ours.systems[0], &theirs.systems[0]).expect("render merge");
        assert!(merged.contains("memo: Optional<String>"), "merged:\n{merged}");
        assert!(merged.contains("tag: Optional<String>"), "merged:\n{merged}");
        assert!(merged.contains("invariant p: (balance >= 0)"), "merged:\n{merged}");

        // Expanded SMT encoding: transitions, policies, ensures, refinements
        let src = r#"
system Guarded {
  refine Pos: Quantity where self > 0
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Account {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    transitions status {
      Open -> Frozen
    }
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  policy tenant on update Account: actor.orgId == row.orgId || actor.role == Admin
  contract Freeze(actor: Operator, id: UUID, delta: Pos) {
    ensures delta > 0
    onExecute {
      a = Db.get(Account, id) else reject("NF")
      a.status = Frozen
      Db.save(a)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse Guarded");
        let sys = &prog.systems[0];
        let obs = crate::smt::encode_contract_obligations_smt2(sys, &sys.contracts[0], 5000)
            .expect("encode smt obligations");
        let names: Vec<&str> = obs.iter().map(|o| o.invariant.as_str()).collect();
        assert!(names.iter().any(|n| n.starts_with("transition.a.status")), "missing transition obligation: {names:?}");
        assert!(names.iter().any(|n| n.starts_with("policy.tenant.a")), "missing policy obligation: {names:?}");
        assert!(names.iter().any(|n| n.starts_with("ensures.0")), "missing ensures obligation: {names:?}");
        assert!(obs.iter().any(|o| o.script.contains("(> param_delta 0)")), "missing refinement assertion");
        let joint = crate::smt::encode_entity_joint_sat_smt2(&sys.entities[0], &sys.entities[0], &std::collections::BTreeMap::new(), 5000)
            .expect("joint sat smt");
        assert!(joint.contains("(check-sat)"));
    }

    #[test]
    fn r11_forge_wasm_and_ui_ir_json() {
        let src = r#"
module demo.pack

struct Item {
  qty: i64
  wt: i64
}

pub fn pack(units: i64, cap: i64) -> i64
  requires units >= 1 && cap >= 1
  ensures result >= 1
{
  return ((units - 1) / cap) + 1;
}

pub fn total_wt(items: *Item, len: i64) -> i64 {
  let mut acc: i64 = 0;
  for i in 0..len {
    acc = acc + (items[i].qty * items[i].wt);
  }
  return acc;
}

pub unbounded fn count_down(n: i64) -> i64
  fuel 500
{
  let mut i: i64 = n;
  while i > 0 {
    i = i - 1;
  }
  return i;
}
"#;
        let wasm = crate::forge_wasm::compile_forge_source_to_wasm(src).expect("compile forge wasm");
        assert!(wasm.starts_with(b"\x00asm\x01\x00\x00\x00"));
        assert!(wasm.windows(4).any(|w| w == b"pack"));
        assert!(wasm.windows(8).any(|w| w == b"total_wt"));
        assert!(wasm.windows(10).any(|w| w == b"count_down"));
        assert!(wasm.windows(5).any(|w| w == b"alloc"));

        let lx = r#"
system UiSys {
  stitch UiEv {
    Go()
  }
  screen UiScreen via UiEv {
    state step: Int = 0
    derive ready: Bool = step >= 0
    on Go() {
      step = step + 1
    }
  }
}
"#;
        let prog = parse_source(lx).expect("parse ui");
        let ui_ir = crate::emit::screens::emit_ui_ir_json(&prog).expect("emit ui_ir");
        assert!(ui_ir.contains("\"schema\": \"skylang.ui_ir.v0.1\""));
        assert!(ui_ir.contains("\"name\": \"UiScreen\""));
        assert!(ui_ir.contains("\"system\": \"UiSys\""));
        assert!(ui_ir.contains("\"step\""));
    }
}

