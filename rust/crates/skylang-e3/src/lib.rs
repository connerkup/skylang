//! Zero-dependency constructive proof certificate verifier for SkyLang (E3).

pub mod certificate;
pub mod json;
pub mod rat;
pub mod sha256;

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use crate::certificate::{
        build_proof_certificate, verify_proof_certificate, verify_witness, TIER_CERTIFICATE,
        TIER_CONSTRUCTION, TIER_Z3_ORACLE,
    };
    use crate::json::{parse_json, to_canonical_json, JsonValue};

    fn entry(
        contract: &str,
        entity: &str,
        inv: &str,
        tier: &str,
        witness_json: &str,
    ) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("contract".to_string(), JsonValue::Str(contract.to_string()));
        m.insert("entity".to_string(), JsonValue::Str(entity.to_string()));
        m.insert("invariant".to_string(), JsonValue::Str(inv.to_string()));
        m.insert("formula".to_string(), JsonValue::Str("qty >= 0".to_string()));
        m.insert("status".to_string(), JsonValue::Str("unsat".to_string()));
        m.insert("proof_tier".to_string(), JsonValue::Str(tier.to_string()));
        m.insert("witness".to_string(), parse_json(witness_json).unwrap());
        JsonValue::Object(m)
    }

    /// Entity `E` with invariants i1..i9, and contracts C1..C9 that each look up an `E`
    /// (no writes, so nothing is required; every `Ci/E/ij` is bindable).
    fn test_ir(system: &str) -> JsonValue {
        let invs: Vec<String> = (1..=9).map(|i| format!(r#"["i{i}",["bool",true]]"#)).collect();
        let cons: Vec<String> = (1..=9)
            .map(|i| format!(r#"{{"name":"C{i}","params":[],"body":[["lookup","x","E",["int",1]]]}}"#))
            .collect();
        parse_json(&format!(
            r#"{{"schema":"skylang.contract_ir.v1.4","system":"{system}","principals":[],"refinements":[],"entities":[{{"name":"E","fields":[],"invariants":[{}],"transitions":[]}}],"functions":[],"policies":[],"contracts":[{}]}}"#,
            invs.join(","),
            cons.join(",")
        ))
        .unwrap()
    }

    #[test]
    fn verify_all_nine_witness_kinds_and_tamper_rejection() {
        let entries = vec![
            entry(
                "C1",
                "E",
                "i1",
                TIER_CERTIFICATE,
                r#"{"kind":"ir_farkas","cases":[]}"#,
            ),
            entry(
                "C2",
                "E",
                "i2",
                TIER_CONSTRUCTION,
                r#"{"kind":"interval_bound","derived":{"lo":0,"hi":10},"goal":{"lo":0,"hi":100}}"#,
            ),
            entry(
                "C3",
                "E",
                "i3",
                TIER_CONSTRUCTION,
                r#"{"kind":"difference_bound","diff_lo":2,"goal_min":0}"#,
            ),
            entry(
                "C4",
                "E",
                "i4",
                TIER_CONSTRUCTION,
                r#"{"kind":"interval_eval","env":{"a":[-5,-1],"b":[2,2]},"expr":["/",["var","a"],["var","b"]],"goal":{"lo":-3,"hi":0}}"#,
            ),
            entry(
                "C5",
                "E",
                "i5",
                TIER_CONSTRUCTION,
                r#"{"kind":"finite_state","allowed_edges":[["Open","Closed"]],"checked_edges":[["Open","Closed"],["Open","Open"]]}"#,
            ),
            entry(
                "C6",
                "E",
                "i6",
                TIER_CONSTRUCTION,
                r#"{"kind":"inductive_loop","base":{"kind":"interval_bound","derived":{"lo":0,"hi":0},"goal":{"lo":0}},"step":{"kind":"difference_bound","diff_lo":0,"goal_min":0},"decreases":{"kind":"interval_bound","derived":{"lo":1,"hi":5},"goal":{"lo":1}}}"#,
            ),
            entry(
                "C7",
                "E",
                "i7",
                TIER_CONSTRUCTION,
                r#"{"kind":"congruence_case","cases":[{"guard":"x == 1","witness":{"kind":"interval_bound","derived":{"lo":1,"hi":1},"goal":{"lo":0}}}]}"#,
            ),
            entry(
                "C8",
                "E",
                "i8",
                TIER_CONSTRUCTION,
                r#"{"kind":"case_split","branches":[{"kind":"interval_bound","derived":{"lo":0,"hi":1},"goal":{"lo":0}}]}"#,
            ),
        ];

        let cert = build_proof_certificate("TestSys", entries, test_ir("TestSys"));
        let roundtrip = parse_json(&to_canonical_json(&cert)).unwrap();
        let res = verify_proof_certificate(&roundtrip, true, Some(&test_ir("TestSys")));
        assert!(res.ok, "expected ok, got {}", res.reason);
        assert_eq!(res.checked_count, 8);
        assert_eq!(res.oracle_count, 0);

        // Tamper root hash -> fail closed
        let mut tampered = roundtrip.as_object().unwrap().clone();
        tampered.insert(
            "certificate_sha256".to_string(),
            JsonValue::Str("sha256:0000".to_string()),
        );
        assert!(!verify_proof_certificate(&JsonValue::Object(tampered), false, None).ok);

        // z3_oracle rejected under require_no_oracle=true
        let cert_oracle = build_proof_certificate(
            "OracleSys",
            vec![entry("C9", "E", "i9", TIER_Z3_ORACLE, r#"{"kind":"z3_oracle"}"#)],
            test_ir("OracleSys"),
        );
        assert!(verify_proof_certificate(&cert_oracle, false, None).ok);
        assert!(!verify_proof_certificate(&cert_oracle, true, None).ok);
    }

    const BOUND: &str = r#"{"kind":"interval_bound","derived":{"lo":0,"hi":1},"goal":{"lo":0}}"#;

    fn ir_with(body: &str) -> JsonValue {
        parse_json(&format!(
            r#"{{"schema":"skylang.contract_ir.v1.4","system":"S","principals":[],"refinements":[],"entities":[{{"name":"E","fields":[["q","Int"]],"invariants":[["a",["bool",true]],["b",["bool",true]]],"transitions":[]}}],"functions":[],"policies":[],"contracts":[{{"name":"C","params":[],"body":{body}}}]}}"#
        ))
        .unwrap()
    }

    fn check(ir: JsonValue, entries: Vec<JsonValue>) -> String {
        verify_proof_certificate(&build_proof_certificate("S", entries, ir), false, None).reason
    }

    #[test]
    fn source_binding_derives_obligations_from_the_ir() {
        let write = r#"[["lookup","x","E",["int",1]],["assign","x.q","=",["int",1]]]"#;
        let both = || vec![entry("C", "E", "a", TIER_CONSTRUCTION, BOUND), entry("C", "E", "b", TIER_CONSTRUCTION, BOUND)];
        assert_eq!(check(ir_with(write), both()), "ok");
        // A written entity's invariant left out of the certificate.
        let r = check(ir_with(write), vec![entry("C", "E", "a", TIER_CONSTRUCTION, BOUND)]);
        assert!(r.contains("omits obligation C/E/b"), "{r}");
        // A claim the IR does not imply (unknown invariant) needs the oracle tier.
        let mut extra = both();
        extra.push(entry("C", "arithmetic", "div_zero", TIER_CERTIFICATE, BOUND));
        assert!(check(ir_with(write), extra).contains("not derivable"));
        let mut extra_oracle = both();
        extra_oracle.push(entry("C", "arithmetic", "div_zero", TIER_Z3_ORACLE, r#"{"kind":"z3_oracle"}"#));
        assert_eq!(check(ir_with(write), extra_oracle), "ok");
        // Overflow is derivable and bound: unbound interval_bound is rejected, ir_farkas passes.
        let mut ovf_bad = both();
        ovf_bad.push(entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, BOUND));
        assert!(check(ir_with(write), ovf_bad).contains("requires ir_farkas"));
        let mut overflow = both();
        overflow.push(entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, r#"{"kind":"ir_farkas","cases":[[0,0,1],[0,0,1]]}"#));
        assert_eq!(check(ir_with(write), overflow), "ok");
        // ["other"] anywhere in the contract closes it to non-oracle witnesses.
        let other = r#"[["lookup","x","E",["int",1]],["if",["bool",true],[["other"]],[]],["assign","x.q","=",["int",1]]]"#;
        assert!(check(ir_with(other), both()).contains("not derivable"));
        // A field write through a name that is not an entity binding closes the contract too.
        let alias = r#"[["lookup","x","E",["int",1]],["let","y",null,["name","x"]],["assign","y.q","=",["int",1]]]"#;
        assert!(check(ir_with(alias), both()).contains("not derivable"));
        // A name rebound in one branch and written in the other writes every entity it named.
        let mut two = ir_with(r#"[["lookup","x","E",["int",1]],["if",["bool",true],[["lookup","x","F",["int",2]]],[["assign","x.q","=",["int",1]]]]]"#);
        if let JsonValue::Object(m) = &mut two {
            if let Some(JsonValue::Array(es)) = m.get_mut("entities") {
                es.push(parse_json(r#"{"name":"F","fields":[],"invariants":[["c",["bool",true]]],"transitions":[]}"#).unwrap());
            }
        }
        let required = crate::certificate::derive_obligations(&two).unwrap().0;
        assert!(required.contains(&("C".to_string(), "E".to_string(), "a".to_string())));
        assert!(required.contains(&("C".to_string(), "F".to_string(), "c".to_string())));
        // The certificate must carry the IR of the source it is checked against.
        let cert = build_proof_certificate("S", both(), ir_with(write));
        let other_src = ir_with(r#"[["construct","x","E",[]]]"#);
        assert!(!verify_proof_certificate(&cert, false, Some(&other_src)).ok);
        assert!(verify_proof_certificate(&cert, false, Some(&ir_with(write))).ok);
    }

    #[test]
    fn unbound_farkas_is_refused() {
        let w = parse_json(
            r#"{"kind":"farkas_linear","variables":["x"],"constraints":[{"coeffs":{"x":"1"},"rhs":"-1"}],"multipliers":["1"]}"#,
        )
        .unwrap();
        assert!(verify_witness(&w).is_err());
        assert!(verify_witness(&parse_json(r#"{"kind":"ir_farkas","cases":[]}"#).unwrap()).is_err());
    }

    /// `C(n: Int)`: `ensure n >= 0`, look up `x: E`, `x.q <op> <rhs>`; `E.nonneg` is `q >= 0`.
    fn farkas_ir(op: &str, rhs: &str) -> JsonValue {
        parse_json(&format!(
            r#"{{"schema":"skylang.contract_ir.v1.4","system":"S","principals":[],"refinements":[],"entities":[{{"name":"E","fields":[["q","Int"]],"invariants":[["nonneg",["bin",">=",["name","q"],["int",0]]]],"transitions":[]}}],"functions":[["M.f",[["a","Int"]],"Int",[],[["bin",">=",["name","result"],["int",0]]]]],"policies":[],"contracts":[{{"name":"C","params":[["n","Int"]],"body":[["ensure",["bin",">=",["name","n"],["int",0]]],["lookup","x","E",["int",1]],["assign","x.q","{op}",{rhs}]]}}]}}"#
        ))
        .unwrap()
    }

    #[test]
    fn ir_farkas_binds_rows_to_the_source() {
        let w = r#"{"kind":"ir_farkas","cases":[[0,0,1,0,0,1,1]]}"#;
        let with = |e: JsonValue, assumes: &str| {
            let mut m = e.as_object().unwrap().clone();
            m.insert("assumes".to_string(), parse_json(assumes).unwrap());
            JsonValue::Object(m)
        };
        let ok = |ir: JsonValue, e: JsonValue| verify_proof_certificate(&build_proof_certificate("S", vec![e], ir), false, None).reason;
        // q' = q + n, with n >= 0 and q >= 0: refuted by ensure + pre-invariant + negated goal.
        assert_eq!(ok(farkas_ir("+=", r#"["name","n"]"#), entry("C", "E", "nonneg", TIER_CERTIFICATE, w)), "ok");
        // The same multipliers against a different source (q' = q - n) are not a refutation.
        let r = ok(farkas_ir("-=", r#"["name","n"]"#), entry("C", "E", "nonneg", TIER_CERTIFICATE, w));
        assert!(r.contains("not a refutation"), "{r}");
        // A callee's ensures can be used, and the obligation must say it assumes the callee.
        let call = farkas_ir("+=", r#"["call","M.f",[["name","n"]]]"#);
        let wc = r#"{"kind":"ir_farkas","cases":[[0,0,0,0,0,1,0,0,1,1]]}"#;
        let r = ok(call.clone(), entry("C", "E", "nonneg", TIER_CERTIFICATE, wc));
        assert!(r.contains("witness uses [\"M.f\"]"), "{r}");
        assert_eq!(ok(call.clone(), with(entry("C", "E", "nonneg", TIER_CERTIFICATE, wc), r#"["M.f"]"#)), "ok");
        // Without a certified `M.f` ensures, --strict-no-oracle refuses the assumption.
        let cert = build_proof_certificate("S", vec![with(entry("C", "E", "nonneg", TIER_CERTIFICATE, wc), r#"["M.f"]"#)], call);
        assert!(verify_proof_certificate(&cert, true, None).reason.contains("whose ensures is not certified"));
    }

    #[test]
    fn ir_farkas_binds_overflow_to_the_source() {
        let ovf_ir = |extra_let: &str, op: &str, rhs: &str| {
            let body = format!(
                r#"[["ensure",["bin",">=",["name","n"],["int",0]]],["ensure",["bin","<=",["name","n"],["int",10]]],["lookup","x","E",["int",1]],["ensure",["bin","<=",["name","q_cap"],["int",100]]],["ensure",["bin","<=",["field",["name","x"],"q"],["name","q_cap"]]]{extra_let},["assign","x.q","{op}",{rhs}]]"#
            );
            parse_json(&format!(
                r#"{{"schema":"skylang.contract_ir.v1.4","system":"S","principals":[],"refinements":[],"entities":[{{"name":"E","fields":[["q","Int"]],"invariants":[["nonneg",["bin",">=",["name","q"],["int",0]]]],"transitions":[]}}],"functions":[["M.f",[["a","Int"]],"Int",[],[["bin",">=",["name","result"],["int",0]],["bin","<=",["name","result"],["int",5]]]]],"policies":[],"contracts":[{{"name":"C","params":[["n","Int"],["q_cap","Int"],["big","Quantity"]],"body":{body}}}]}}"#
            ))
            .unwrap()
        };
        let ok = |ir: JsonValue, e: JsonValue| verify_proof_certificate(&build_proof_certificate("S", vec![e], ir), false, None).reason;
        let inv_w = r#"{"kind":"ir_farkas","cases":[[0,0,0,0,0,0,1,0,0,0,1,0,0,1]]}"#;
        let ovf_w = r#"{"kind":"ir_farkas","cases":[[0,0,0,0,0,0,1,0,0,0,1,0,0,1],[0,0,0,0,0,0,0,1,0,0,0,1,1,1]]}"#;
        let good = ovf_ir("", "+=", r#"["name","n"]"#);
        assert_eq!(ok(good.clone(), entry("C", "E", "nonneg", TIER_CERTIFICATE, inv_w)), "ok");
        // Combining inv + overflow works when both use the IR-derived rows.
        let both = vec![
            entry("C", "E", "nonneg", TIER_CERTIFICATE, inv_w),
            entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, ovf_w),
        ];
        assert_eq!(verify_proof_certificate(&build_proof_certificate("S", both.clone(), good), false, None).reason, "ok");
        // Removing the upper cap on `n` breaks the overflow refutation.
        let uncapped = parse_json(&to_canonical_json(&ovf_ir("", "+=", r#"["name","n"]"#)).replace(r#"["int",10]"#, r#"["int",2147483647]"#)).unwrap();
        assert!(verify_proof_certificate(&build_proof_certificate("S", both.clone(), uncapped), false, None).reason.contains("not a refutation"));
        // Narrowing `let narrow: Int = big` fails with the Int-bounded multipliers.
        let narrow = ovf_ir(r#",["let","narrow","Int",["name","big"]]"#, "+=", r#"["name","n"]"#);
        assert!(verify_proof_certificate(&build_proof_certificate("S", both, narrow), false, None).reason.contains("needs"));
        // Nonlinear arithmetic (`n * n`) fails closed on overflow derivation.
        let nonlin = ovf_ir("", "=", r#"["bin","*",["name","n"],["name","n"]]"#);
        let r = verify_proof_certificate(
            &build_proof_certificate("S", vec![entry("C", "E", "nonneg", TIER_Z3_ORACLE, r#"{"kind":"z3_oracle"}"#), entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, ovf_w)], nonlin),
            false,
            None,
        ).reason;
        assert!(r.contains("linear value"), "{r}");
        // Unbound interval_bound on overflow is rejected.
        let r = verify_proof_certificate(
            &build_proof_certificate("S", vec![entry("C", "E", "nonneg", TIER_Z3_ORACLE, r#"{"kind":"z3_oracle"}"#), entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, BOUND)], ovf_ir("", "+=", r#"["name","n"]"#)),
            false,
            None,
        ).reason;
        assert!(r.contains("requires ir_farkas"), "{r}");
        // Callee assumption in overflow is enforced.
        let with_assumes = |e: JsonValue, assumes: &str| {
            let mut m = e.as_object().unwrap().clone();
            m.insert("assumes".to_string(), parse_json(assumes).unwrap());
            JsonValue::Object(m)
        };
        let call_ovf = ovf_ir("", "+=", r#"["call","M.f",[["name","n"]]]"#);
        let call_w = r#"{"kind":"ir_farkas","cases":[[0,0,0,0,0,0,0,0,0,0,1,0,0,0,0,1,0,1],[0,0,0,0,0,0,0,0,0,0,0,1,1,0,0,0,1,1]]}"#;
        let nonneg_or = entry("C", "E", "nonneg", TIER_Z3_ORACLE, r#"{"kind":"z3_oracle"}"#);
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![nonneg_or.clone(), entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, call_w)], call_ovf.clone()), false, None).reason;
        assert!(r.contains("witness uses [\"M.f\"]"), "{r}");
        assert_eq!(verify_proof_certificate(&build_proof_certificate("S", vec![nonneg_or, with_assumes(entry("C", "arithmetic", "overflow", TIER_CERTIFICATE, call_w), r#"["M.f"]"#)], call_ovf), false, None).reason, "ok");
    }

    #[test]
    fn ir_transitions_and_ir_policy_bind_to_the_source() {
        let mk_ir = |guard: &str, body_extra: &str, pol_expr: &str| {
            parse_json(&format!(
                r#"{{"schema":"skylang.contract_ir.v1.4","system":"S","principals":[["Actor",[["id","UUID"],["orgId","UUID"],["role","Enum(Member,Admin)"]]]],"refinements":[],"entities":[{{"name":"E","fields":[["id","UUID"],["orgId","UUID"],["n","Int"],["st","Enum(Open,Frozen,Closed)"]],"invariants":[],"transitions":[["st",[["Open","Closed"]]]]}}],"functions":[],"policies":[["tenant","E",null,{pol_expr}],["edit_n","E","n",["bin","==",["field",["name","actor"],"role"],["name","Admin"]]]],"contracts":[{{"name":"C","params":[["actor","Actor"],["id","UUID"]],"body":[["lookup","e","E",["name","id"]],["ensure",{guard}],["assign","e.st","=",["name","Closed"]],["assign","e.n","+=",["int",1]]{body_extra}]}}]}}"#
            ))
            .unwrap()
        };
        let pol_ok = r#"["bin","||",["bin","==",["field",["name","actor"],"orgId"],["field",["name","row"],"orgId"]],["bin","==",["field",["name","actor"],"role"],["name","Admin"]]]"#;
        let guard_ok = r#"["bin","&&",["bin","==",["field",["name","e"],"st"],["name","Open"]],["bin","==",["field",["name","actor"],"role"],["name","Admin"]]]"#;
        let ir = mk_ir(guard_ok, "", pol_ok);
        let obs = vec![
            entry("C", "E", "transitions.st", TIER_CONSTRUCTION, r#"{"kind":"ir_transitions"}"#),
            entry("C", "E", "policy.tenant", TIER_CONSTRUCTION, r#"{"kind":"ir_policy"}"#),
            entry("C", "E", "policy.edit_n", TIER_CONSTRUCTION, r#"{"kind":"ir_policy"}"#),
        ];
        assert_eq!(verify_proof_certificate(&build_proof_certificate("S", obs.clone(), ir.clone()), true, None).reason, "ok");

        // Wrong guard / disallowed edge breaks ir_transitions.
        let bad_tr = mk_ir(r#"["bin","==",["field",["name","actor"],"role"],["name","Admin"]]"#, "", pol_ok);
        let r = verify_proof_certificate(&build_proof_certificate("S", obs.clone(), bad_tr), true, None).reason;
        assert!(r.contains("disallowed transition"), "{r}");

        // Wrong witness kind for transitions.* or policy.* is refused.
        let bad_w = vec![
            entry("C", "E", "transitions.st", TIER_CONSTRUCTION, r#"{"kind":"interval_bound","derived":{"lo":1,"hi":1},"goal":{"lo":1,"hi":1}}"#),
            obs[1].clone(),
            obs[2].clone(),
        ];
        let r = verify_proof_certificate(&build_proof_certificate("S", bad_w, ir.clone()), true, None).reason;
        assert!(r.contains("requires ir_transitions"), "{r}");

        let bad_pw = vec![obs[0].clone(), obs[1].clone(), entry("C", "E", "policy.edit_n", TIER_CONSTRUCTION, r#"{"kind":"interval_bound","derived":{"lo":1,"hi":1},"goal":{"lo":1,"hi":1}}"#)];
        let r = verify_proof_certificate(&build_proof_certificate("S", bad_pw, ir.clone()), true, None).reason;
        assert!(r.contains("requires ir_policy"), "{r}");

        // Tampered policy or unguarded lookup fails.
        let unguarded = mk_ir(r#"["bin","==",["field",["name","e"],"st"],["name","Open"]]"#, "", pol_ok);
        let r = verify_proof_certificate(&build_proof_certificate("S", obs.clone(), unguarded), true, None).reason;
        assert!(r.contains("policy"), "{r}");

        // Missing principal fails.
        let no_prin = parse_json(&to_canonical_json(&ir).replace(r#"["actor","Actor"],"#, "")).unwrap();
        let r = verify_proof_certificate(&build_proof_certificate("S", obs.clone(), no_prin), true, None).reason;
        assert!(r.contains("principal"), "{r}");

        // Tampered IR (adding unproved admin role requirement) fails.
        let tampered = mk_ir(guard_ok, "", r#"["bin","==",["field",["name","actor"],"role"],["name","Member"]]"#);
        let r = verify_proof_certificate(&build_proof_certificate("S", obs, tampered), true, None).reason;
        assert!(r.contains("policy tenant not proved"), "{r}");
    }

    #[test]
    fn ir_non_vacuity_checks_concrete_rows_and_rejects_tampering() {
        let mk_ir = |min_qty: i128| {
            parse_json(&format!(
                r#"{{"schema":"skylang.contract_ir.v1.4","system":"S","principals":[],"refinements":[["PosPrice","Currency(USD)",["bin",">",["name","self"],["dec","0.00"]]]],"entities":[{{"name":"Org","fields":[["id","UUID"]],"invariants":[]}},{{"name":"Item","fields":[["id","UUID"],["orgId","UUID"],["price","PosPrice"],["qty","Quantity"],["status","Enum(Draft,Active)"],["tags","List<String>"],["note","Optional<String>"]],"invariants":[["min_qty",["bin",">=",["name","qty"],["int",{min_qty}]]],["active_note",["bin","||",["bin","!=",["name","status"],["name","Active"]],["field",["name","note"],"isSome"]]]]}}],"relations":[["org_match","Item",[["orgId","Org"]],["bin","==",["field",["name","row"],"orgId"],["field",["name","orgId"],"id"]]]],"functions":[],"policies":[],"contracts":[]}}"#
            ))
            .unwrap()
        };
        let ir = mk_ir(1);
        let ent_ok = entry(
            "S",
            "Item",
            "non_vacuity.entity",
            TIER_CONSTRUCTION,
            r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Draft","tags":[],"note":null}}}"#,
        );
        let rel_ok = entry(
            "S",
            "Item",
            "non_vacuity.relation.org_match",
            TIER_CONSTRUCTION,
            r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Active","tags":[],"note":"ok"},"orgId":{"id":"u0"}}}"#,
        );
        assert_eq!(verify_proof_certificate(&build_proof_certificate("S", vec![ent_ok.clone(), rel_ok.clone()], ir.clone()), true, None).reason, "ok");

        // 1. Violating entity invariant fails.
        let bad_qty = entry("S", "Item", "non_vacuity.entity", TIER_CONSTRUCTION, r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":0,"status":"Draft","tags":[],"note":null}}}"#);
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![bad_qty], ir.clone()), true, None).reason;
        assert!(r.contains("invariant"), "{r}");

        let bad_active = entry("S", "Item", "non_vacuity.entity", TIER_CONSTRUCTION, r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Active","tags":[],"note":null}}}"#);
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![bad_active], ir.clone()), true, None).reason;
        assert!(r.contains("invariant"), "{r}");

        // 2. Violating refinement fails.
        let bad_ref = entry("S", "Item", "non_vacuity.entity", TIER_CONSTRUCTION, r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":0,"qty":1,"status":"Draft","tags":[],"note":null}}}"#);
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![bad_ref], ir.clone()), true, None).reason;
        assert!(r.contains("refinement"), "{r}");

        // 3. Out-of-bounds type / invalid enum / non-empty list / missing field fail.
        for bad_w in [
            r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":9007199254740999,"status":"Draft","tags":[],"note":null}}}"#,
            r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Nope","tags":[],"note":null}}}"#,
            r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Draft","tags":["x"],"note":null}}}"#,
            r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Draft","tags":[]}}}"#,
        ] {
            let e = entry("S", "Item", "non_vacuity.entity", TIER_CONSTRUCTION, bad_w);
            assert!(!verify_proof_certificate(&build_proof_certificate("S", vec![e], ir.clone()), true, None).ok);
        }

        // 4. FK link mismatch fails.
        let bad_fk = entry("S", "Item", "non_vacuity.relation.org_match", TIER_CONSTRUCTION, r#"{"kind":"ir_non_vacuity","rows":{"row":{"id":"u0","orgId":"u0","price":100,"qty":1,"status":"Draft","tags":[],"note":null},"orgId":{"id":"u1"}}}"#);
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![bad_fk], ir.clone()), true, None).reason;
        assert!(r.contains("foreign key link"), "{r}");

        // 5. Relation predicate failure fails.
        let mut bad_pred_ir = ir.clone();
        if let JsonValue::Object(ref mut m) = bad_pred_ir {
            m.insert("relations".to_string(), parse_json(r#"[["org_match","Item",[["orgId","Org"]],["bin","!=",["field",["name","row"],"orgId"],["field",["name","orgId"],"id"]]]]"#).unwrap());
        }
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![rel_ok], bad_pred_ir), true, None).reason;
        assert!(r.contains("relation org_match predicate failed"), "{r}");

        // 6. Wrong witness kind on non_vacuity obligation fails.
        let wrong_w = entry("S", "Item", "non_vacuity.entity", TIER_CONSTRUCTION, BOUND);
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![wrong_w], ir), true, None).reason;
        assert!(r.contains("requires ir_non_vacuity"), "{r}");

        // 7. Nested ir_non_vacuity inside case_split fails.
        let nested = parse_json(r#"{"kind":"case_split","branches":[{"kind":"ir_non_vacuity","rows":{}}]}"#).unwrap();
        let r = verify_witness(&nested).unwrap_err();
        assert!(r.contains("whole obligation"), "{r}");

        // 8. Edited IR tightening qty >= 5 breaks the qty=1 witness.
        let r = verify_proof_certificate(&build_proof_certificate("S", vec![ent_ok], mk_ir(5)), true, None).reason;
        assert!(r.contains("invariant"), "{r}");
    }
}
