//! Tier 2 zero-Z3 proof certificate builder and independent verifier.

use std::collections::{BTreeMap, BTreeSet};

use crate::json::{canonical_hash, JsonValue};
use crate::rat::Rat;

pub const CERT_SCHEMA: &str = "skylang.proof_cert.v2";
pub const IR_SCHEMA: &str = "skylang.contract_ir.v1.5";
const ROOT_KEYS: [&str; 5] = ["schema", "system", "contract_ir", "summary", "obligations"];
pub const TIER_CONSTRUCTION: &str = "proved_by_construction";
pub const TIER_CERTIFICATE: &str = "proved_by_certificate";
pub const TIER_Z3_ORACLE: &str = "proved_by_z3_oracle";
pub const TIER_REQUIRES_Z3: &str = "requires_z3";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CertificateCheckResult {
    pub ok: bool,
    pub reason: String,
    pub checked_count: usize,
    pub oracle_count: usize,
}

impl CertificateCheckResult {
    pub fn ok_result(checked_count: usize, oracle_count: usize) -> Self {
        Self { ok: true, reason: "ok".to_string(), checked_count, oracle_count }
    }
    pub fn err_result(reason: impl Into<String>) -> Self {
        Self { ok: false, reason: reason.into(), checked_count: 0, oracle_count: 0 }
    }
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("ok".to_string(), JsonValue::Bool(self.ok));
        m.insert("reason".to_string(), JsonValue::Str(self.reason.clone()));
        m.insert("checked_count".to_string(), JsonValue::Int(self.checked_count as i128));
        m.insert("oracle_count".to_string(), JsonValue::Int(self.oracle_count as i128));
        JsonValue::Object(m)
    }
}

fn json_to_int(v: &JsonValue) -> Result<i128, String> {
    match v {
        JsonValue::Int(i) => Ok(*i),
        JsonValue::Str(s) => s.trim().parse::<i128>().map_err(|_| format!("expected integer, got {s:?}")),
        _ => Err("expected integer value".to_string()),
    }
}

fn opt_int(v: Option<&JsonValue>) -> Result<Option<i128>, String> {
    match v {
        None | Some(JsonValue::Null) => Ok(None),
        Some(other) => json_to_int(other).map(Some),
    }
}

fn obj_f<'a>(w: &'a BTreeMap<String, JsonValue>, k: &str, msg: &str) -> Result<&'a BTreeMap<String, JsonValue>, String> {
    w.get(k).and_then(JsonValue::as_object).ok_or_else(|| msg.to_string())
}

fn verify_interval_bound(w: &BTreeMap<String, JsonValue>) -> Result<(), String> {
    let derived = obj_f(w, "derived", "interval_bound missing derived or goal")?;
    let goal = obj_f(w, "goal", "interval_bound missing derived or goal")?;
    let (d_lo, d_hi) = (opt_int(derived.get("lo"))?, opt_int(derived.get("hi"))?);
    let (g_lo, g_hi) = (opt_int(goal.get("lo"))?, opt_int(goal.get("hi"))?);
    if matches!((d_lo, d_hi), (Some(dl), Some(dh)) if dl > dh) {
        return Err("interval_bound empty derived interval".to_string());
    }
    if g_lo.is_some_and(|gl| d_lo.is_none_or(|dl| dl < gl)) {
        return Err("interval_bound lower bound fails goal".to_string());
    }
    if g_hi.is_some_and(|gh| d_hi.is_none_or(|dh| dh > gh)) {
        return Err("interval_bound upper bound fails goal".to_string());
    }
    Ok(())
}

fn verify_difference_bound(w: &BTreeMap<String, JsonValue>) -> Result<(), String> {
    let diff_lo = opt_int(w.get("diff_lo"))?.ok_or_else(|| "difference_bound lower bound insufficient".to_string())?;
    let goal_min = opt_int(w.get("goal_min"))?.unwrap_or(0);
    if diff_lo < goal_min {
        return Err("difference_bound lower bound insufficient".to_string());
    }
    Ok(())
}

fn eval_iv_tree(node: &JsonValue, env: &BTreeMap<String, JsonValue>) -> Result<(i128, i128), String> {
    let arr = node.as_array().ok_or_else(|| "malformed interval_eval node".to_string())?;
    let tag = arr.first().and_then(JsonValue::as_str).ok_or_else(|| "malformed interval_eval node".to_string())?;
    match tag {
        "const" => {
            let v = json_to_int(arr.get(1).ok_or_else(|| "malformed interval_eval const".to_string())?)?;
            Ok((v, v))
        }
        "var" => {
            let name = arr.get(1).ok_or_else(|| "malformed interval_eval var".to_string())?.to_display_string();
            let b = env.get(&name).and_then(JsonValue::as_array).ok_or_else(|| format!("missing var {name:?} in env"))?;
            if b.len() < 2 { return Err(format!("malformed env interval for {name:?}")); }
            let (lo, hi) = (json_to_int(&b[0])?, json_to_int(&b[1])?);
            if lo > hi { return Err("empty env interval".to_string()); }
            Ok((lo, hi))
        }
        "+" | "-" | "*" | "/" => {
            if arr.len() < 3 { return Err(format!("malformed interval_eval op {tag:?}")); }
            let ((a_lo, a_hi), (b_lo, b_hi)) = (eval_iv_tree(&arr[1], env)?, eval_iv_tree(&arr[2], env)?);
            match tag {
                "+" => Ok((a_lo + b_lo, a_hi + b_hi)),
                "-" => Ok((a_lo - b_hi, a_hi - b_lo)),
                "*" => {
                    let ps = [a_lo * b_lo, a_lo * b_hi, a_hi * b_lo, a_hi * b_hi];
                    Ok((*ps.iter().min().unwrap(), *ps.iter().max().unwrap()))
                }
                "/" => {
                    if b_lo <= 0 { return Err("interval_eval divisor must be strictly positive".to_string()); }
                    // Python `//` is floor division (matches div_euclid for b > 0).
                    let qs = [a_lo.div_euclid(b_lo), a_lo.div_euclid(b_hi), a_hi.div_euclid(b_lo), a_hi.div_euclid(b_hi)];
                    Ok((*qs.iter().min().unwrap(), *qs.iter().max().unwrap()))
                }
                _ => unreachable!(),
            }
        }
        other => Err(format!("unknown interval_eval op {other:?}")),
    }
}

fn verify_interval_eval(w: &BTreeMap<String, JsonValue>) -> Result<(), String> {
    let env = obj_f(w, "env", "interval_eval missing env or goal")?;
    let goal = obj_f(w, "goal", "interval_eval missing env or goal")?;
    let expr = w.get("expr").ok_or_else(|| "interval_eval error: missing expr".to_string())?;
    let (lo, hi) = eval_iv_tree(expr, env).map_err(|e| format!("interval_eval error: {e}"))?;
    if let Some(le_var_val) = goal.get("le_var") {
        let var_name = le_var_val.to_display_string();
        let fvar = goal.get("numerator_factor_var").ok_or_else(|| "interval_eval missing numerator_factor_var".to_string())?.to_display_string();
        let d = json_to_int(goal.get("divisor").ok_or_else(|| "interval_eval missing divisor".to_string())?)?;
        let expr_arr = expr.as_array().ok_or_else(|| "interval_eval scaled-ratio shape mismatch".to_string())?;
        let exp_const = JsonValue::Array(vec![JsonValue::Str("const".to_string()), JsonValue::Int(d)]);
        if expr_arr.len() != 3 || expr_arr[0].as_str() != Some("/") || expr_arr[2] != exp_const {
            return Err("interval_eval scaled-ratio shape mismatch".to_string());
        }
        let mul_arr = expr_arr[1].as_array().ok_or_else(|| "interval_eval scaled-ratio mul shape mismatch".to_string())?;
        if mul_arr.len() != 3 || mul_arr[0].as_str() != Some("*") {
            return Err("interval_eval scaled-ratio mul shape mismatch".to_string());
        }
        let var_n = |s: String| JsonValue::Array(vec![JsonValue::Str("var".to_string()), JsonValue::Str(s)]);
        let (v_lo, _) = eval_iv_tree(&var_n(var_name), env).map_err(|e| format!("interval_eval error: {e}"))?;
        let (f_lo, f_hi) = eval_iv_tree(&var_n(fvar), env).map_err(|e| format!("interval_eval error: {e}"))?;
        if v_lo < 0 || f_lo < 0 || f_hi > d || d <= 0 {
            return Err("interval_eval scaled-ratio bounds fail".to_string());
        }
        return Ok(());
    }
    if goal.get("div_positive").and_then(JsonValue::as_bool) == Some(true) && lo < 1 {
        return Err("interval_eval divisor not strictly positive".to_string());
    }
    if let Some(g_lo) = opt_int(goal.get("lo"))? {
        if lo < g_lo { return Err(format!("interval_eval lower bound {lo} < {g_lo}")); }
    }
    if let Some(g_hi) = opt_int(goal.get("hi"))? {
        if hi > g_hi { return Err(format!("interval_eval upper bound {hi} > {g_hi}")); }
    }
    Ok(())
}

fn verify_finite_state(w: &BTreeMap<String, JsonValue>) -> Result<(), String> {
    let allowed = w.get("allowed_edges").and_then(JsonValue::as_array).ok_or_else(|| "finite_state missing allowed_edges or checked_edges".to_string())?;
    let checked = w.get("checked_edges").and_then(JsonValue::as_array).ok_or_else(|| "finite_state missing allowed_edges or checked_edges".to_string())?;
    if checked.is_empty() { return Err("finite_state missing allowed_edges or checked_edges".to_string()); }
    let allowed_set: BTreeSet<(String, String)> = allowed.iter().filter_map(JsonValue::as_array).filter(|p| p.len() == 2)
        .map(|p| (p[0].to_display_string(), p[1].to_display_string())).collect();
    for edge in checked {
        let pair = edge.as_array().filter(|p| p.len() == 2).ok_or_else(|| "finite_state malformed checked edge".to_string())?;
        let (src, dst) = (pair[0].to_display_string(), pair[1].to_display_string());
        if src != dst && !allowed_set.contains(&(src.clone(), dst.clone())) {
            return Err(format!("finite_state disallowed transition {src:?} -> {dst:?}"));
        }
    }
    Ok(())
}

pub fn verify_witness(witness: &JsonValue) -> Result<(), String> {
    let w = witness.as_object().ok_or_else(|| "witness must be a dict".to_string())?;
    let kind = w.get("kind").and_then(JsonValue::as_str).ok_or_else(|| "unknown witness kind None".to_string())?;
    match kind {
        "interval_bound" => verify_interval_bound(w),
        "difference_bound" => verify_difference_bound(w),
        "interval_eval" => verify_interval_eval(w),
        "finite_state" => verify_finite_state(w),
        "inductive_loop" => {
            for part in ["base", "step", "decreases"] {
                let sub = w.get(part).ok_or_else(|| format!("inductive_loop {part}: witness must be a dict"))?;
                verify_witness(sub).map_err(|r| format!("inductive_loop {part}: {r}"))?;
            }
            Ok(())
        }
        "congruence_case" => {
            let cases = w.get("cases").and_then(JsonValue::as_array).filter(|c| !c.is_empty()).ok_or_else(|| "congruence_case missing cases".to_string())?;
            for (idx, case) in cases.iter().enumerate() {
                let cobj = case.as_object().ok_or_else(|| format!("congruence_case {idx} missing guard"))?;
                if cobj.get("guard").filter(|v| !matches!(v, JsonValue::Null)).map(JsonValue::to_display_string).unwrap_or_default().is_empty() {
                    return Err(format!("congruence_case {idx} missing guard"));
                }
                let sub = cobj.get("witness").ok_or_else(|| format!("congruence_case {idx}: witness must be a dict"))?;
                verify_witness(sub).map_err(|r| format!("congruence_case {idx}: {r}"))?;
            }
            Ok(())
        }
        "case_split" => {
            let branches = w.get("branches").and_then(JsonValue::as_array).filter(|b| !b.is_empty()).ok_or_else(|| "case_split missing branches".to_string())?;
            for (idx, br) in branches.iter().enumerate() {
                verify_witness(br).map_err(|r| format!("case_split branch {idx}: {r}"))?;
            }
            Ok(())
        }
        "z3_oracle" => Ok(()),
        "ir_farkas" | "ir_transitions" | "ir_policy" | "ir_non_vacuity" => {
            Err(format!("{kind} is checked only as a whole obligation's witness"))
        }
        other => Err(format!("unknown witness kind {other:?}")),
    }
}

pub type Key = (String, String, String);

fn has_other(v: &JsonValue) -> bool {
    match v {
        JsonValue::Array(items) => {
            (items.len() == 1 && items[0].as_str() == Some("other")) || items.iter().any(has_other)
        }
        _ => false,
    }
}

fn s_at(v: &JsonValue, i: usize) -> Result<&str, String> {
    v.as_array().and_then(|a| a.get(i)).and_then(JsonValue::as_str).ok_or_else(|| "malformed contract_ir".to_string())
}

fn arr_at(v: &JsonValue, i: usize) -> Result<&[JsonValue], String> {
    v.as_array().and_then(|a| a.get(i)).and_then(JsonValue::as_array).ok_or_else(|| "malformed contract_ir".to_string())
}

struct Walk<'a> {
    invs: &'a BTreeMap<String, Vec<(String, Option<String>)>>,
    ents: BTreeMap<String, BTreeSet<String>>,
    lu_b: BTreeSet<String>,
    bound: BTreeSet<String>,
    looked_up: BTreeSet<String>,
    written: BTreeSet<String>,
    constructed: BTreeSet<String>,
    updated: BTreeSet<String>,
    mutated: BTreeSet<(String, String)>,
    updated_fields: BTreeSet<(String, String)>,
    closed: bool,
}

impl Walk<'_> {
    fn walk(&mut self, body: &[JsonValue]) -> Result<(), String> {
        for st in body {
            match s_at(st, 0)? {
                tag @ ("lookup" | "construct") => {
                    let (binding, ent) = (s_at(st, 1)?, s_at(st, 2)?);
                    self.closed |= !self.invs.contains_key(ent);
                    self.ents.entry(binding.to_string()).or_default().insert(ent.to_string());
                    self.bound.insert(ent.to_string());
                    if tag == "lookup" {
                        self.lu_b.insert(binding.to_string());
                        self.looked_up.insert(ent.to_string());
                    } else {
                        self.written.insert(ent.to_string());
                        self.constructed.insert(ent.to_string());
                    }
                }
                "assign" => {
                    let path = s_at(st, 1)?;
                    if let Some((root, fld)) = path.split_once('.') {
                        match self.ents.get(root) {
                            Some(ents) => {
                                for e in ents {
                                    self.written.insert(e.clone());
                                    if self.lu_b.contains(root) {
                                        self.updated.insert(e.clone());
                                        self.updated_fields.insert((e.clone(), fld.to_string()));
                                    }
                                    self.mutated.insert((e.clone(), fld.to_string()));
                                }
                            }
                            None => self.closed = true,
                        }
                    }
                }
                "if" => {
                    self.walk(arr_at(st, 2)?)?;
                    self.walk(arr_at(st, 3)?)?;
                }
                _ => {}
            }
        }
        Ok(())
    }
}

fn derive_obligations_full(ir: &JsonValue) -> Result<(BTreeSet<Key>, BTreeSet<Key>, Vec<(Key, Key)>), String> {
    let mut invs: BTreeMap<String, Vec<(String, Option<String>)>> = BTreeMap::new();
    let mut trans_f: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for e in ir.get("entities").and_then(JsonValue::as_array).ok_or_else(bad)? {
        let name = e.get("name").and_then(JsonValue::as_str).ok_or_else(bad)?;
        let list = e.get("invariants").and_then(JsonValue::as_array).ok_or_else(bad)?;
        invs.insert(name.to_string(), list.iter().map(|i| Ok((s_at(i, 0)?.to_string(), i.as_array().and_then(|a| a.get(2)).and_then(JsonValue::as_str).map(str::to_string)))).collect::<Result<Vec<_>, String>>()?);
        let ts = e.get("transitions").and_then(JsonValue::as_array).map(|xs| {
            xs.iter().filter_map(|t| s_at(t, 0).ok().map(str::to_string)).collect()
        }).unwrap_or_default();
        trans_f.insert(name.to_string(), ts);
    }
    let pols = ir.get("policies").and_then(JsonValue::as_array).map(<[_]>::to_vec).unwrap_or_default();
    let refs: Vec<String> = ir.get("refinements").and_then(JsonValue::as_array).map(|xs| {
        xs.iter().filter_map(|r| s_at(r, 0).ok().map(str::to_string)).collect()
    }).unwrap_or_default();
    let (mut required, mut bindable, mut alt_req) = (BTreeSet::new(), BTreeSet::new(), Vec::new());
    for c in ir.get("contracts").and_then(JsonValue::as_array).ok_or_else(bad)? {
        let cn = c.get("name").and_then(JsonValue::as_str).ok_or_else(bad)?.to_string();
        let body = c.get("body").and_then(JsonValue::as_array).ok_or_else(bad)?;
        let mut w = Walk {
            invs: &invs, ents: BTreeMap::new(), lu_b: BTreeSet::new(), bound: BTreeSet::new(), looked_up: BTreeSet::new(),
            written: BTreeSet::new(), constructed: BTreeSet::new(), updated: BTreeSet::new(), mutated: BTreeSet::new(), updated_fields: BTreeSet::new(), closed: body.iter().any(has_other),
        };
        w.walk(body)?;
        let key = |ent: &str, inv: &str| (cn.clone(), ent.to_string(), inv.to_string());
        for ent in &w.written {
            required.extend(invs.get(ent).into_iter().flatten().filter(|(_, sc)| sc.is_none() || (sc.as_deref() == Some("create") && w.constructed.contains(ent)) || (sc.as_deref() == Some("update") && w.updated.contains(ent))).map(|(i, _)| key(ent, i)));
        }
        for idx in 0..c.get("ensures").and_then(JsonValue::as_array).map_or(0, |a| a.len()) {
            required.insert(key(&cn, &format!("ensures.{idx}")));
        }
        for (ent, fld) in &w.updated_fields {
            if trans_f.get(ent).is_some_and(|fs| fs.contains(fld)) {
                required.insert(key(ent, &format!("transitions.{fld}")));
            }
        }
        for p in &pols {
            let (pn, pe) = (s_at(p, 0)?, s_at(p, 1)?);
            let pf = p.as_array().and_then(|a| a.get(2)).and_then(JsonValue::as_str);
            let act = p.as_array().and_then(|a| a.get(4)).and_then(JsonValue::as_str);
            let trig = match act {
                Some("create") => w.constructed.contains(pe),
                Some("read") => w.looked_up.contains(pe),
                Some("update") => pf.map_or_else(|| w.updated.contains(pe), |f| w.updated_fields.contains(&(pe.to_string(), f.to_string()))),
                _ => w.constructed.contains(pe) || (pf.is_none() && w.bound.contains(pe)) || pf.is_some_and(|f| w.mutated.contains(&(pe.to_string(), f.to_string()))),
            };
            if trig {
                alt_req.push((key(pe, &format!("policy.{pn}")), key("arithmetic", &format!("policy.{pn}"))));
            }
        }
        if !w.closed {
            for ent in &w.bound {
                bindable.extend(invs[ent].iter().filter(|(_, sc)| sc.is_none()).map(|(i, _)| key(ent, i)));
                bindable.extend(trans_f.get(ent).into_iter().flatten().map(|f| key(ent, &format!("transitions.{f}"))));
                bindable.extend(refs.iter().map(|r| key(ent, &format!("refine.{r}"))));
            }
            for p in &pols {
                let (pn, pe) = (s_at(p, 0)?, s_at(p, 1)?);
                if w.bound.contains(pe) {
                    bindable.insert(key(pe, &format!("policy.{pn}")));
                    bindable.insert(key("arithmetic", &format!("policy.{pn}")));
                }
            }
            bindable.extend(refs.iter().map(|r| key(&cn, &format!("refine.{r}"))));
            bindable.insert(key("arithmetic", "overflow"));
        }
    }
    let sys_name = ir.get("system").and_then(JsonValue::as_str).ok_or_else(bad)?;
    for e in ir.get("entities").and_then(JsonValue::as_array).ok_or_else(bad)? {
        let en = e.get("name").and_then(JsonValue::as_str).ok_or_else(bad)?;
        bindable.insert((sys_name.to_string(), en.to_string(), "non_vacuity.entity".to_string()));
    }
    for r in ir.get("relations").and_then(JsonValue::as_array).into_iter().flatten().filter(|r| r.as_array().is_none_or(|a| a.len() <= 4)) {
        bindable.insert((sys_name.to_string(), s_at(r, 1)?.to_string(), format!("non_vacuity.relation.{}", s_at(r, 0)?)));
    }
    Ok((required, bindable, alt_req))
}

/// Obligations implied by a contract IR: `(required, bindable)`. Mirrors
/// `kernel_e3/certificate.py::derive_obligations` (docs/E3_CONTRACT_IR_V1.md).
pub fn derive_obligations(ir: &JsonValue) -> Result<(BTreeSet<Key>, BTreeSet<Key>), String> {
    let (r, b, _) = derive_obligations_full(ir)?;
    Ok((r, b))
}

// Farkas content binding: mirrors `kernel_e3/certificate.py::derive_cases` line for line
// (docs/E3_CONTRACT_IR_V1.md, "Farkas binding"). Values are integer affine maps (`""` is the
// constant); `None` is outside the fragment, and an atom over `None` is dropped. Arithmetic
// is checked i128: an overflow fails closed.
type Lin = BTreeMap<String, i128>;
type Row = (Lin, i128, Option<String>);
type Scope = BTreeMap<String, Option<Lin>>;
type TScope = BTreeMap<String, Option<String>>;
type EntTypes = BTreeMap<String, BTreeMap<String, String>>;
type Fns<'a> = BTreeMap<String, &'a JsonValue>;
pub const MAX_CASES: usize = 64;

const FLIP: [(&str, &str); 6] = [("<", ">="), ("<=", ">"), (">", "<="), (">=", "<"), ("==", "!="), ("!=", "==")];

fn bad() -> String {
    "malformed contract_ir".to_string()
}

fn ovf() -> String {
    "integer overflow in Farkas derivation".to_string()
}

fn bounds(ty: &str) -> Option<(i128, i128)> {
    match ty.split('(').next().unwrap_or("") {
        "Int" => Some((-(1i128 << 31), (1i128 << 31) - 1)),
        "Quantity" => Some((1 - (1i128 << 53), (1i128 << 53) - 1)),
        "Currency" => Some((1 - 10i128.pow(12), 10i128.pow(12) - 1)),
        "Timestamp" => Some((0, 253_402_300_799_999)),
        _ => None,
    }
}

fn is_non_numeric(ty: Option<&str>) -> bool {
    let Some(t) = ty.filter(|s| !s.is_empty()) else { return false };
    t == "Optional<None>"
        || matches!(
            t.split('(').next().unwrap_or("").split('<').next().unwrap_or(""),
            "UUID" | "String" | "Bool" | "Enum" | "Ref" | "List" | "Map"
        )
}

fn konst(n: i128) -> Lin {
    (n != 0).then(|| (String::new(), n)).into_iter().collect()
}

fn lin(a: Option<Lin>, b: Option<Lin>, k: i128) -> Result<Option<Lin>, String> {
    let (Some(mut out), Some(b)) = (a, b) else { return Ok(None) };
    for (v, c) in b {
        let cur = out.get(&v).copied().unwrap_or(0);
        out.insert(v, c.checked_mul(k).and_then(|x| cur.checked_add(x)).ok_or_else(ovf)?);
    }
    out.retain(|_, c| *c != 0);
    Ok(Some(out))
}

/// `["dec", text]` in minor units (x100), matching `-?[0-9]+(\.[0-9]+)?` only.
fn dec_minor(text: &str) -> Option<i128> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (w, f) = digits.split_once('.').unwrap_or((digits, "0"));
    let ok = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    if !ok(w) || !ok(f) {
        return None;
    }
    let r = (Rat::parse(text).ok()? * Rat { num: 100, den: 1 }).ok()?;
    (r.den == 1).then_some(r.num)
}

#[derive(Clone, Default)]
struct FPath {
    env: Scope,
    types: TScope,
    ents: BTreeMap<String, String>,
    fields: BTreeMap<String, Scope>,
    rows: Vec<Row>,
    written: BTreeSet<String>,
    lookups: BTreeMap<String, String>,
    masks: BTreeMap<String, (Vec<String>, u64)>,
    canon: BTreeMap<String, usize>,
    neqs: BTreeSet<(String, String)>,
    n: usize,
    nxt: usize,
    dead: bool,
}

impl FPath {
    fn fresh(&mut self, ty: &str, tag: Option<&str>) -> Option<Lin> {
        let (lo, hi) = bounds(ty)?;
        self.n += 1;
        let v = format!("v{}", self.n);
        let t = tag.map(str::to_string);
        self.rows.push(([(v.clone(), -1)].into_iter().collect(), -lo, t.clone()));
        self.rows.push(([(v.clone(), 1)].into_iter().collect(), hi, t));
        Some([(v, 1)].into_iter().collect())
    }

    fn assume(
        &mut self,
        e: &JsonValue,
        sc: &Scope,
        tsc: &TScope,
        et: &EntTypes,
        fns: &Fns,
        tag: Option<&str>,
        ovf_cases: &mut Option<Vec<Vec<Row>>>,
    ) -> Result<(), String> {
        let alts = atoms(e, true, self, sc, tsc, et, fns, ovf_cases)?;
        self.dead |= alts.is_empty();
        if alts.len() == 1 {
            let t = tag.map(str::to_string);
            self.rows.extend(alts.into_iter().next().unwrap_or_default().into_iter().map(|(c, r)| (c, r, t.clone())));
        }
        Ok(())
    }
}

fn parts(e: &JsonValue) -> Result<(&str, &[JsonValue]), String> {
    let a = e.as_array().ok_or_else(bad)?;
    Ok((a.first().and_then(JsonValue::as_str).ok_or_else(bad)?, a))
}

fn is_zero(e: &JsonValue) -> bool {
    e.as_array().is_some_and(|a| a.len() == 2 && a[0].as_str() == Some("int") && matches!(a[1], JsonValue::Int(0)))
}

fn type_of(e: &JsonValue, p: &FPath, tsc: &TScope, et: &EntTypes, fns: &Fns) -> Result<Option<String>, String> {
    let (t, a) = parts(e)?;
    let at = |i: usize| a.get(i).ok_or_else(bad);
    let op = a.get(1).and_then(JsonValue::as_str).unwrap_or("");
    Ok(match t {
        "int" if matches!(at(1)?, JsonValue::Int(_)) => Some("Int".to_string()),
        "dec" if at(1)?.as_str().and_then(dec_minor).is_some() => Some("Currency".to_string()),
        "str" => Some("String".to_string()),
        "bool" if matches!(at(1)?, JsonValue::Bool(_)) => Some("Bool".to_string()),
        "none" => Some("Optional<None>".to_string()),
        "name" => at(1)?.as_str().and_then(|n| tsc.get(n).cloned().flatten()),
        "field" => {
            let (tt, ta) = parts(at(1)?)?;
            let ent = ta.get(1).and_then(JsonValue::as_str).filter(|_| tt == "name").and_then(|b| p.ents.get(b));
            let fname = s_at(e, 2)?;
            ent.and_then(|en| et.get(en)).and_then(|fs| fs.get(fname)).cloned()
        }
        "un" if op == "!" => Some("Bool".to_string()),
        "un" if op == "-" => type_of(at(2)?, p, tsc, et, fns)?,
        "bin" if matches!(op, "&&" | "||" | "==" | "!=" | "<" | "<=" | ">" | ">=") => Some("Bool".to_string()),
        "bin" if matches!(op, "+" | "-" | "*" | "/") => {
            let l = type_of(at(2)?, p, tsc, et, fns)?;
            let r = type_of(at(3)?, p, tsc, et, fns)?;
            let mut lt = l.as_deref().map(|s| s.split('(').next().unwrap_or(""));
            let mut rt = r.as_deref().map(|s| s.split('(').next().unwrap_or(""));
            if lt == Some("Int") && is_zero(at(2)?) && matches!(rt, Some("Currency" | "Quantity" | "Timestamp")) {
                lt = rt;
            }
            if rt == Some("Int") && is_zero(at(3)?) && matches!(lt, Some("Currency" | "Quantity" | "Timestamp")) {
                rt = lt;
            }
            let (Some(lt), Some(rt)) = (lt, rt) else { return Ok(None) };
            let is_num = |s| matches!(s, "Int" | "Quantity" | "Currency");
            let is_cnt = |s| matches!(s, "Int" | "Quantity");
            if !is_num(lt) || !is_num(rt) {
                return Ok(None);
            }
            match op {
                "+" | "-" if lt == rt => Some(lt.to_string()),
                "+" | "-" if is_cnt(lt) && is_cnt(rt) => Some("Quantity".to_string()),
                "*" | "/" if is_cnt(lt) && is_cnt(rt) => {
                    Some(if lt == "Quantity" || rt == "Quantity" { "Quantity" } else { "Int" }.to_string())
                }
                "*" if matches!((lt, rt), ("Currency", "Int" | "Quantity") | ("Int" | "Quantity", "Currency")) => {
                    Some("Currency".to_string())
                }
                _ => None,
            }
        }
        "call" => {
            let name = s_at(e, 1)?;
            let args = arr_at(e, 2)?;
            if let Some(sig) = fns.get(name) {
                if arr_at(sig, 1)?.len() == args.len() {
                    return Ok(Some(s_at(sig, 2)?.to_string()));
                }
            }
            match (name, args.len()) {
                ("UUID.generate", 0) => Some("UUID".to_string()),
                ("Clock.now", 0) => Some("Timestamp".to_string()),
                ("str.len", 1) | ("Duration.seconds" | "Duration.minutes" | "Duration.hours" | "Duration.days", 1) => {
                    Some("Int".to_string())
                }
                ("str.contains", 2) => Some("Bool".to_string()),
                _ => None,
            }
        }
        _ => None,
    })
}

fn check_range(ovf_cases: &mut Option<Vec<Vec<Row>>>, p: &FPath, val: &Option<Lin>, ty: Option<&str>) -> Result<(), String> {
    let Some(cases) = ovf_cases.as_mut() else { return Ok(()) };
    if is_non_numeric(ty) {
        return Ok(());
    }
    let Some((lo, hi)) = ty.and_then(bounds) else {
        return Err(format!("overflow check requires known numeric type, got {ty:?}"));
    };
    let Some(val) = val.as_ref() else {
        return Err("overflow check requires linear value".to_string());
    };
    let k = val.get("").copied().unwrap_or(0);
    let d: Lin = val.iter().filter(|(v, _)| !v.is_empty()).map(|(v, c)| (v.clone(), *c)).collect();
    let neg: Lin = d.iter().map(|(v, c)| (v.clone(), -c)).collect();
    let lo_rhs = lo.checked_sub(1).and_then(|x| x.checked_sub(k)).ok_or_else(ovf)?;
    let hi_rhs = k.checked_sub(hi).and_then(|x| x.checked_sub(1)).ok_or_else(ovf)?;
    let mut c1 = p.rows.clone();
    c1.push((d, lo_rhs, None));
    let mut c2 = p.rows.clone();
    c2.push((neg, hi_rhs, None));
    cases.push(c1);
    cases.push(c2);
    if cases.len() > MAX_CASES {
        return Err("too many cases".to_string());
    }
    Ok(())
}

fn ev(
    e: &JsonValue,
    p: &mut FPath,
    sc: &Scope,
    tsc: &TScope,
    et: &EntTypes,
    fns: &Fns,
    ovf_cases: &mut Option<Vec<Vec<Row>>>,
) -> Result<Option<Lin>, String> {
    let (t, a) = parts(e)?;
    let at = |i: usize| a.get(i).ok_or_else(bad);
    let op = a.get(1).and_then(JsonValue::as_str).unwrap_or("");
    match t {
        "int" => Ok(match at(1)? {
            JsonValue::Int(n) => Some(konst(*n)),
            _ => None,
        }),
        "dec" => Ok(at(1)?.as_str().and_then(dec_minor).map(konst)),
        "name" => Ok(at(1)?.as_str().and_then(|n| sc.get(n).cloned().flatten())),
        "field" => {
            let (tt, ta) = parts(at(1)?)?;
            if tt == "name" {
                let fname = s_at(e, 2)?;
                if let Some(f) = ta.get(1).and_then(JsonValue::as_str).and_then(|b| p.fields.get(b)) {
                    return Ok(f.get(fname).cloned().flatten());
                }
            }
            if ovf_cases.is_some() {
                ev(at(1)?, p, sc, tsc, et, fns, ovf_cases)?;
            }
            Ok(None)
        }
        "un" if op == "-" => {
            let inner = ev(at(2)?, p, sc, tsc, et, fns, ovf_cases)?;
            let res = lin(Some(Lin::new()), inner, -1)?;
            let ty = type_of(e, p, tsc, et, fns)?;
            check_range(ovf_cases, p, &res, ty.as_deref())?;
            Ok(res)
        }
        "bin" if matches!(op, "+" | "-" | "*" | "/") => {
            let x = ev(at(2)?, p, sc, tsc, et, fns, ovf_cases)?;
            let y = ev(at(3)?, p, sc, tsc, et, fns, ovf_cases)?;
            let mut res = None;
            if matches!(op, "+" | "-") {
                res = lin(x, y, if op == "+" { 1 } else { -1 })?;
            } else if op == "*" {
                for (c, other) in [(&x, &y), (&y, &x)] {
                    if other.is_some() && c.as_ref().is_some_and(|c| c.keys().all(String::is_empty)) {
                        res = lin(Some(Lin::new()), other.clone(), c.as_ref().and_then(|c| c.get("")).copied().unwrap_or(0))?;
                        break;
                    }
                }
            }
            let ty = type_of(e, p, tsc, et, fns)?;
            check_range(ovf_cases, p, &res, ty.as_deref())?;
            Ok(res)
        }
        "call" => {
            let args = arr_at(e, 2)?.iter().map(|x| ev(x, p, sc, tsc, et, fns, ovf_cases)).collect::<Result<Vec<_>, _>>()?;
            let name = s_at(e, 1)?;
            let Some(sig) = fns.get(name) else { return Ok(None) };
            let params = arr_at(sig, 1)?;
            if params.len() != args.len() {
                return Ok(None);
            }
            let ret_ty = s_at(sig, 2)?;
            let res = p.fresh(ret_ty, Some(name));
            let mut callee = Scope::new();
            let mut callee_t = TScope::new();
            for (prm, x) in params.iter().zip(args) {
                let pname = s_at(prm, 0)?.to_string();
                callee.insert(pname.clone(), x);
                callee_t.insert(pname, Some(s_at(prm, 1)?.to_string()));
            }
            callee.insert("result".to_string(), res.clone());
            callee_t.insert("result".to_string(), Some(ret_ty.to_string()));
            for ens in arr_at(sig, 4)? {
                p.assume(ens, &callee, &callee_t, et, &Fns::new(), Some(name), &mut None)?;
            }
            Ok(res)
        }
        _ => Ok(None),
    }
}

type Alts = Vec<Vec<(Lin, i128)>>;

/// `e == truth` as alternatives (a disjunction) of row conjunctions; empty is false.
fn atoms(
    e: &JsonValue,
    truth: bool,
    p: &mut FPath,
    sc: &Scope,
    tsc: &TScope,
    et: &EntTypes,
    fns: &Fns,
    ovf_cases: &mut Option<Vec<Vec<Row>>>,
) -> Result<Alts, String> {
    let (t, a) = parts(e)?;
    let at = |i: usize| a.get(i).ok_or_else(bad);
    let op = a.get(1).and_then(JsonValue::as_str).unwrap_or("");
    match (t, op) {
        ("bool", _) if matches!(at(1)?, JsonValue::Bool(_)) => {
            Ok(if *at(1)? == JsonValue::Bool(truth) { vec![vec![]] } else { vec![] })
        }
        ("un", "!") => atoms(at(2)?, !truth, p, sc, tsc, et, fns, ovf_cases),
        ("bin", "&&" | "||") => {
            let x = atoms(at(2)?, truth, p, sc, tsc, et, fns, ovf_cases)?;
            let y = atoms(at(3)?, truth, p, sc, tsc, et, fns, ovf_cases)?;
            let out: Alts = if (op == "&&") == truth {
                x.iter().flat_map(|l| y.iter().map(move |r| [l.clone(), r.clone()].concat())).collect()
            } else {
                [x, y].concat()
            };
            if out.len() > MAX_CASES {
                return Err("too many cases".to_string());
            }
            Ok(out)
        }
        ("bin", _) if FLIP.iter().any(|f| f.0 == op) => {
            let l = ev(at(2)?, p, sc, tsc, et, fns, ovf_cases)?;
            let r = ev(at(3)?, p, sc, tsc, et, fns, ovf_cases)?;
            let Some(mut d) = lin(l, r, -1)? else { return Ok(vec![vec![]]) };
            let k = d.remove("").unwrap_or(0);
            let neg: Lin = d.iter().map(|(v, c)| (v.clone(), -c)).collect();
            let (le, ge) = ((d.clone(), -k), (neg.clone(), k));
            let (lt, gt) = ((d, (-k).checked_sub(1).ok_or_else(ovf)?), (neg, k.checked_sub(1).ok_or_else(ovf)?));
            let flipped = FLIP.iter().find(|f| f.0 == op).map_or(op, |f| f.1);
            Ok(match if truth { op } else { flipped } {
                "<=" => vec![vec![le]],
                ">=" => vec![vec![ge]],
                "<" => vec![vec![lt]],
                ">" => vec![vec![gt]],
                "==" => vec![vec![le, ge]],
                _ => vec![vec![lt], vec![gt]],
            })
        }
        _ => {
            if ovf_cases.is_some() {
                ev(e, p, sc, tsc, et, fns, ovf_cases)?;
            }
            Ok(vec![vec![]])
        }
    }
}

fn step(
    s: &JsonValue,
    mut q: FPath,
    ents: &BTreeMap<String, &JsonValue>,
    et: &EntTypes,
    fns: &Fns,
    ovf_cases: &mut Option<Vec<Vec<Row>>>,
    sec: Option<&SecMode<'_>>,
) -> Result<Vec<FPath>, String> {
    let (t, _) = parts(s)?;
    match t {
        "lookup" | "construct" => {
            let (b, ent) = (s_at(s, 1)?.to_string(), s_at(s, 2)?);
            if sec.is_none() && q.ents.contains_key(&b) {
                return Err(format!("binding {b:?} rebound on one path"));
            }
            if sec.is_none() && t == "lookup" {
                let (env, types) = (q.env.clone(), q.types.clone());
                let key = s.as_array().and_then(|x| x.get(3)).ok_or_else(bad)?;
                ev(key, &mut q, &env, &types, et, fns, ovf_cases)?;
            }
            q.ents.insert(b.clone(), ent.to_string());
            let decl = *ents.get(ent).ok_or_else(bad)?;
            let fields = decl.get("fields").and_then(JsonValue::as_array).ok_or_else(bad)?;
            if sec.is_some() {
                if t == "lookup" { q.lookups.insert(b.clone(), ent.to_string()); } else { q.lookups.remove(&b); }
                let mut vals = BTreeMap::new();
                if t == "construct" {
                    for f in arr_at(s, 3)? { vals.insert(s_at(f, 0)?, f.as_array().and_then(|x| x.get(1)).ok_or_else(bad)?); }
                }
                for f in fields {
                    let (fn_, ft) = (s_at(f, 0)?, s_at(f, 1)?);
                    let k = format!("{b}.{fn_}");
                    if t == "construct" { q.drop_key(&k); }
                    if let Some(vs) = parse_enum(ft) { let m = all_mask(vs.len()); q.masks.insert(k.clone(), (vs, m)); }
                    if let Some(v) = vals.get(fn_) { q.bind_val(&k, v); }
                }
            } else if t == "lookup" {
                let mut vals = Scope::new();
                for f in fields {
                    let v = q.fresh(s_at(f, 1)?, None);
                    vals.insert(s_at(f, 0)?.to_string(), v);
                }
                q.fields.insert(b.clone(), vals.clone());
                let inv_types: TScope = et.get(ent).map(|fs| fs.iter().map(|(k, v)| (k.clone(), Some(v.clone()))).collect()).unwrap_or_default();
                for inv in decl.get("invariants").and_then(JsonValue::as_array).ok_or_else(bad)? {
                    if inv.as_array().is_some_and(|x| x.len() <= 2) {
                        let expr = inv.as_array().and_then(|x| x.get(1)).ok_or_else(bad)?;
                        q.assume(expr, &vals, &inv_types, et, &Fns::new(), None, ovf_cases)?;
                    }
                }
            } else {
                let mut given = Scope::new();
                for f in arr_at(s, 3)? {
                    let (env, types) = (q.env.clone(), q.types.clone());
                    let fname = s_at(f, 0)?;
                    let v = ev(f.as_array().and_then(|x| x.get(1)).ok_or_else(bad)?, &mut q, &env, &types, et, fns, ovf_cases)?;
                    let fty = et.get(ent).and_then(|fs| fs.get(fname)).map(String::as_str);
                    check_range(ovf_cases, &q, &v, fty)?;
                    given.insert(fname.to_string(), v);
                }
                let mut vals = Scope::new();
                for f in fields {
                    let name = s_at(f, 0)?;
                    vals.insert(name.to_string(), given.get(name).cloned().flatten());
                }
                q.fields.insert(b.clone(), vals);
                q.written.insert(b);
            }
        }
        "ensure" => {
            let cond = s.as_array().and_then(|x| x.get(1)).ok_or_else(bad)?;
            if sec.is_some() { return sec_branch(cond, true, &q); }
            let (env, types) = (q.env.clone(), q.types.clone());
            q.assume(cond, &env, &types, et, fns, None, ovf_cases)?;
        }
        "let" => {
            let rhs = s.as_array().and_then(|x| x.get(3)).ok_or_else(bad)?;
            let name = s_at(s, 1)?.to_string();
            if sec.is_some() {
                q.drop_key(&name);
                q.bind_val(&name, rhs);
                return Ok(vec![q]);
            }
            let (env, types) = (q.env.clone(), q.types.clone());
            let v = ev(rhs, &mut q, &env, &types, et, fns, ovf_cases)?;
            let ann = s.as_array().and_then(|x| x.get(2)).and_then(JsonValue::as_str).map(str::to_string);
            let bound_ty = match ann { Some(ty) => Some(ty), None => type_of(rhs, &q, &types, et, fns)? };
            check_range(ovf_cases, &q, &v, bound_ty.as_deref())?;
            q.env.insert(name.clone(), v);
            q.types.insert(name, bound_ty);
        }
        "assign" => {
            let (path_s, op) = (s_at(s, 1)?, s_at(s, 2)?);
            let rhs = s.as_array().and_then(|x| x.get(3)).ok_or_else(bad)?;
            if let Some(sm) = sec {
                if op == "=" {
                    if let (SecMode::Trans { en, fld, allowed }, Some((b, f))) = (sm, path_s.split_once('.')) {
                        if q.lookups.get(b).map(String::as_str) == Some(*en) && f == *fld {
                            let (vs, pre) = q.masks.get(path_s).cloned().ok_or_else(|| format!("{en}.{fld} is not a bounded Enum"))?;
                            let tgt = q.resolve_mask(rhs, &vs).ok_or_else(|| format!("cannot resolve transition target for {path_s}"))?;
                            for si in 0..vs.len() {
                                if (pre & (1u64 << si)) != 0 {
                                    for di in 0..vs.len() {
                                        if (tgt & (1u64 << di)) != 0 && si != di && !allowed.contains(&(vs[si].clone(), vs[di].clone())) {
                                            return Err(format!("disallowed transition {} -> {}", vs[si], vs[di]));
                                        }
                                    }
                                }
                            }
                        }
                    }
                    q.drop_key(path_s);
                    q.bind_val(path_s, rhs);
                } else { q.drop_key(path_s); }
                if let Some((b, _)) = path_s.split_once('.') { q.written.insert(b.to_string()); }
                if let (SecMode::Pol { ent, fld: Some(pf), act, .. }, Some((b, f))) = (sm, path_s.split_once('.')) {
                    if q.ents.get(b).map(String::as_str) == Some(*ent) && f == *pf && (act.is_none() || (*act == Some("update") && q.lookups.contains_key(b))) { sec_chk(sm, &q, b)?; }
                }
                return Ok(vec![q]);
            }
            let path: Vec<&str> = path_s.split('.').collect();
            let on_field = path.len() > 1;
            if on_field && !q.fields.contains_key(path[0]) { return Err(format!("write through non-entity {path_s:?}")); }
            if on_field { q.written.insert(path[0].to_string()); }
            let (env, types) = (q.env.clone(), q.types.clone());
            let mut val = ev(rhs, &mut q, &env, &types, et, fns, ovf_cases)?;
            let target_ty = if !on_field { types.get(path[0]).cloned().flatten() } else if path.len() == 2 {
                q.ents.get(path[0]).and_then(|en| et.get(en)).and_then(|fs| fs.get(path[1])).cloned()
            } else { None };
            let key = if on_field { path[1] } else { path[0] };
            {
                let target = if on_field { q.fields.get_mut(path[0]).ok_or_else(bad)? } else { &mut q.env };
                match op {
                    "=" => {}
                    o @ ("+=" | "-=") => val = lin(target.get(key).cloned().flatten(), val, if o == "+=" { 1 } else { -1 })?,
                    o => return Err(format!("unknown assignment {o:?}")),
                }
            }
            check_range(ovf_cases, &q, &val, target_ty.as_deref())?;
            let target = if on_field { q.fields.get_mut(path[0]).ok_or_else(bad)? } else { &mut q.env };
            target.insert(key.to_string(), if path.len() <= 2 { val } else { None });
        }
        "if" => {
            let cond = s.as_array().and_then(|x| x.get(1)).ok_or_else(bad)?;
            let mut out = Vec::new();
            for (truth, body) in [(true, arr_at(s, 2)?), (false, arr_at(s, 3)?)] {
                if sec.is_some() {
                    for r in sec_branch(cond, truth, &q)? { out.extend(exec(body, r, ents, et, fns, &mut None, sec)?); }
                } else {
                    let (env, types) = (q.env.clone(), q.types.clone());
                    let alts = if truth { atoms(cond, true, &mut q, &env, &types, et, fns, ovf_cases)? }
                               else { atoms(cond, false, &mut q, &env, &types, et, fns, &mut None)? };
                    for alt in alts {
                        let mut r = q.clone();
                        r.rows.extend(alt.into_iter().map(|(c, k)| (c, k, None)));
                        out.extend(exec(body, r, ents, et, fns, ovf_cases, None)?);
                    }
                }
            }
            return Ok(out);
        }
        "return" => {
            if sec.is_none() {
                let (env, types) = (q.env.clone(), q.types.clone());
                ev(s.as_array().and_then(|x| x.get(1)).ok_or_else(bad)?, &mut q, &env, &types, et, fns, ovf_cases)?;
            }
        }
        "outcome" => {}
        other => return Err(format!("statement {other:?} is outside the Farkas fragment")),
    }
    Ok(vec![q])
}

fn exec(
    body: &[JsonValue],
    p: FPath,
    ents: &BTreeMap<String, &JsonValue>,
    et: &EntTypes,
    fns: &Fns,
    ovf_cases: &mut Option<Vec<Vec<Row>>>,
    sec: Option<&SecMode<'_>>,
) -> Result<Vec<FPath>, String> {
    let mut paths = vec![p];
    for s in body {
        let mut next = Vec::new();
        for q in paths {
            next.extend(step(s, q, ents, et, fns, ovf_cases, sec)?.into_iter().filter(|r| !r.dead));
        }
        if next.len() > MAX_CASES {
            return Err("too many paths".to_string());
        }
        paths = next;
    }
    Ok(paths)
}

enum SecMode<'a> {
    Trans { en: &'a str, fld: &'a str, allowed: BTreeSet<(String, String)> },
    Pol { name: &'a str, ent: &'a str, fld: Option<&'a str>, expr: &'a JsonValue, actor: Option<&'a str>, act: Option<&'a str> },
}

fn parse_enum(ty: &str) -> Option<Vec<String>> {
    let s: String = ty.chars().filter(|c| !c.is_whitespace()).collect();
    let vs: Vec<String> = s.strip_prefix("Enum(")?.strip_suffix(')')?.split(',').filter(|x| !x.is_empty()).map(str::to_string).collect();
    (1..=64).contains(&vs.len()).then_some(vs)
}

fn all_mask(n: usize) -> u64 {
    1u64.checked_shl(n as u32).unwrap_or(0).wrapping_sub(1)
}

fn ir_path(e: &JsonValue, actor: Option<&str>, row: Option<&str>) -> Option<String> {
    let rep = |s: &str| match s {
        "actor" => actor.unwrap_or("actor").to_string(),
        "row" => row.unwrap_or("row").to_string(),
        _ => s.to_string(),
    };
    let (t, a) = parts(e).ok()?;
    if t == "name" { return a.get(1)?.as_str().map(rep); }
    if t == "field" {
        let (bt, ba) = parts(a.get(1)?).ok()?;
        if bt == "name" { return Some(format!("{}.{}", rep(ba.get(1)?.as_str()?), a.get(2)?.as_str()?)); }
    }
    None
}

impl FPath {
    fn gid(&mut self, k: &str) -> usize {
        if let Some(&g) = self.canon.get(k) { return g; }
        self.nxt += 1;
        self.canon.insert(k.to_string(), self.nxt);
        self.nxt
    }
    fn union_p(&mut self, a: &str, b: &str) {
        let (ga, gb) = (self.gid(a), self.gid(b));
        if ga != gb {
            self.dead |= self.neqs.iter().any(|(x, y)| {
                let pair = (self.canon.get(x).copied(), self.canon.get(y).copied());
                pair == (Some(ga), Some(gb)) || pair == (Some(gb), Some(ga))
            });
            for v in self.canon.values_mut() { if *v == gb { *v = ga; } }
        }
    }
    fn drop_key(&mut self, k: &str) {
        self.canon.remove(k);
        self.neqs.retain(|(a, b)| a != k && b != k);
    }
    fn resolve_mask(&self, e: &JsonValue, vs: &[String]) -> Option<u64> {
        let (t, a) = parts(e).ok()?;
        if matches!(t, "name" | "str") {
            if let Some(pos) = a.get(1).and_then(JsonValue::as_str).and_then(|s| vs.iter().position(|v| v == s)) {
                return Some(1u64 << pos);
            }
        }
        let k = ir_path(e, None, None)?;
        self.masks.get(&k).filter(|(mvs, _)| mvs == vs).map(|(_, m)| *m)
    }
    fn bind_val(&mut self, key: &str, e: &JsonValue) {
        if let Some((vs, _)) = self.masks.get(key).cloned() {
            let m = self.resolve_mask(e, &vs).unwrap_or_else(|| all_mask(vs.len()));
            self.masks.insert(key.to_string(), (vs, m));
        }
        if let Some(rk) = ir_path(e, None, None) {
            if !self.masks.contains_key(key) { if let Some(m) = self.masks.get(&rk).cloned() { self.masks.insert(key.to_string(), m); } }
            self.union_p(key, &rk);
        }
    }
    fn refine_atom(&mut self, mut atom: &JsonValue) {
        let mut truth = true;
        while let Ok(("un", a)) = parts(atom) {
            if a.get(1).and_then(JsonValue::as_str) != Some("!") { break; }
            truth = !truth;
            let Some(inner) = a.get(2) else { return };
            atom = inner;
        }
        let Ok((t, a)) = parts(atom) else { return };
        if t == "bool" {
            if let Some(JsonValue::Bool(b)) = a.get(1) { self.dead |= *b != truth; }
            return;
        }
        let Some(raw) = a.get(1).and_then(JsonValue::as_str).filter(|_| t == "bin") else { return };
        let Some(op) = FLIP.iter().find(|f| f.0 == raw).map(|f| if truth { raw } else { f.1 }) else { return };
        if !matches!(op, "==" | "!=") { return; }
        let (Some(l), Some(r)) = (a.get(2), a.get(3)) else { return };
        let (lk, rk) = (ir_path(l, None, None), ir_path(r, None, None));
        for (ko, ve) in [(&lk, r), (&rk, l)] {
            if let Some(k) = ko {
                if let Some((vs, cur)) = self.masks.get(k).cloned() {
                    if let Some(m) = self.resolve_mask(ve, &vs) {
                        let nxt = if op == "==" { cur & m } else if m.count_ones() == 1 { cur & (all_mask(vs.len()) ^ m) } else { cur };
                        self.dead |= nxt == 0;
                        self.masks.insert(k.clone(), (vs, nxt));
                    }
                }
            }
        }
        if let (Some(la), Some(rb)) = (lk, rk) {
            if op == "==" { self.union_p(&la, &rb); } else {
                self.dead |= self.gid(&la) == self.gid(&rb);
                self.neqs.insert(if la <= rb { (la, rb) } else { (rb, la) });
            }
        }
    }
    fn eval_pol(&self, e: &JsonValue, actor: &str, row: &str) -> Option<bool> {
        let (t, a) = parts(e).ok()?;
        let op = a.get(1).and_then(JsonValue::as_str).unwrap_or("");
        match (t, op) {
            ("bool", _) => a.get(1)?.as_bool(),
            ("un", "!") => self.eval_pol(a.get(2)?, actor, row).map(|v| !v),
            ("bin", "&&") => match (self.eval_pol(a.get(2)?, actor, row), self.eval_pol(a.get(3)?, actor, row)) {
                (Some(false), _) | (_, Some(false)) => Some(false),
                (Some(true), Some(true)) => Some(true),
                _ => None,
            },
            ("bin", "||") => match (self.eval_pol(a.get(2)?, actor, row), self.eval_pol(a.get(3)?, actor, row)) {
                (Some(true), _) | (_, Some(true)) => Some(true),
                (Some(false), Some(false)) => Some(false),
                _ => None,
            },
            ("bin", "==" | "!=") => {
                let eq = op == "==";
                let (l, r) = (a.get(2)?, a.get(3)?);
                let (lk, rk) = (ir_path(l, Some(actor), Some(row)), ir_path(r, Some(actor), Some(row)));
                for (ko, ve) in [(&lk, r), (&rk, l)] {
                    if let (Some(k), Some(v)) = (ko, ve.as_array().filter(|x| matches!(x.first().and_then(JsonValue::as_str), Some("name" | "str"))).and_then(|x| x.get(1)?.as_str())) {
                        if let Some((vs, m)) = self.masks.get(k) {
                            if let Some(pos) = vs.iter().position(|x| x == v) {
                                let bit = 1u64 << pos;
                                let res = if *m == bit { Some(true) } else if (*m & bit) == 0 { Some(false) } else { None };
                                return res.map(|b| if eq { b } else { !b });
                            }
                        }
                    }
                }
                if let (Some(lk), Some(rk)) = (lk, rk) {
                    if lk == rk || self.canon.get(&lk).is_some_and(|g| self.canon.get(&rk) == Some(g)) { return Some(eq); }
                    let pair = if lk <= rk { (lk.clone(), rk.clone()) } else { (rk.clone(), lk.clone()) };
                    let (gl, gr) = (self.canon.get(&lk).copied(), self.canon.get(&rk).copied());
                    if self.neqs.contains(&pair) || (gl.is_some() && gr.is_some() && self.neqs.iter().any(|(x, y)| {
                        let p = (self.canon.get(x).copied(), self.canon.get(y).copied());
                        p == (gl, gr) || p == (gr, gl)
                    })) { return Some(!eq); }
                    if let (Some((lv, lm)), Some((rv, rm))) = (self.masks.get(&lk), self.masks.get(&rk)) {
                        if lv == rv && (lm & rm) == 0 { return Some(!eq); }
                    }
                }
                None
            }
            _ => None,
        }
    }
}

fn sec_clauses<'a>(x: &'a JsonValue, tr: bool) -> Result<Vec<Vec<(bool, &'a JsonValue)>>, String> {
    let (t, a) = parts(x)?;
    if t == "un" && a.get(1).and_then(JsonValue::as_str) == Some("!") {
        return sec_clauses(a.get(2).ok_or_else(bad)?, !tr);
    }
    let op = a.get(1).and_then(JsonValue::as_str).unwrap_or("");
    if t == "bin" && matches!(op, "&&" | "||") {
        let l = sec_clauses(a.get(2).ok_or_else(bad)?, tr)?;
        let r = sec_clauses(a.get(3).ok_or_else(bad)?, tr)?;
        let out: Vec<_> = if (op == "&&") == tr {
            l.iter().flat_map(|u| r.iter().map(move |v| [u.as_slice(), v.as_slice()].concat())).collect()
        } else { [l, r].concat() };
        if out.len() > MAX_CASES { return Err("too many cases".to_string()); }
        return Ok(out);
    }
    Ok(vec![vec![(tr, x)]])
}

fn sec_branch(e: &JsonValue, truth: bool, q: &FPath) -> Result<Vec<FPath>, String> {
    let mut out = Vec::new();
    for cl in sec_clauses(e, truth)? {
        let mut r = q.clone();
        for (t, a) in cl {
            if t { r.refine_atom(a); } else {
                let wrap = JsonValue::Array(vec![JsonValue::Str("un".to_string()), JsonValue::Str("!".to_string()), a.clone()]);
                r.refine_atom(&wrap);
            }
        }
        if !r.dead { out.push(r); }
    }
    Ok(out)
}

fn sec_chk(sm: &SecMode<'_>, q: &FPath, b: &str) -> Result<(), String> {
    if let SecMode::Pol { name, expr, actor, .. } = sm {
        let act = actor.ok_or_else(|| format!("{name}: policy requires a principal parameter"))?;
        if q.eval_pol(expr, act, b) != Some(true) {
            return Err(format!("policy {name} not proved for {b}"));
        }
    }
    Ok(())
}

fn check_ir_sec(ir: &JsonValue, entry: &BTreeMap<String, JsonValue>, is_policy: bool) -> Result<(), String> {
    let f = |k: &str| entry.get(k).and_then(JsonValue::as_str).ok_or_else(bad);
    let (cname, ename, inv) = (f("contract")?, f("entity")?, f("invariant")?);
    let list = |k: &str| ir.get(k).and_then(JsonValue::as_array).ok_or_else(bad);
    let ents: BTreeMap<String, &JsonValue> = list("entities")?.iter().map(|e| Ok((e.get("name").and_then(JsonValue::as_str).ok_or_else(bad)?.to_string(), e))).collect::<Result<_, String>>()?;
    let c = list("contracts")?.iter().find(|c| c.get("name").and_then(JsonValue::as_str) == Some(cname)).ok_or_else(bad)?;
    let body = c.get("body").and_then(JsonValue::as_array).ok_or_else(bad)?;
    if body.iter().any(has_other) { return Err("contract contains unmodelled statements".to_string()); }
    let mut p0 = FPath::default();
    let params = c.get("params").and_then(JsonValue::as_array).ok_or_else(bad)?;
    for pr in params {
        if let (Ok(pn), Ok(pt)) = (s_at(pr, 0), s_at(pr, 1)) {
            if let Some(vs) = parse_enum(pt) { p0.masks.insert(pn.to_string(), (vs.clone(), all_mask(vs.len()))); }
        }
    }
    if !is_policy {
        let fld = inv.strip_prefix("transitions.").ok_or_else(bad)?;
        let ts = ents.get(ename).and_then(|e| e.get("transitions")).and_then(JsonValue::as_array).ok_or_else(bad)?;
        let td = ts.iter().find(|t| s_at(t, 0).ok() == Some(fld)).ok_or_else(bad)?;
        let allowed = arr_at(td, 1)?.iter().map(|e| Ok((s_at(e, 0)?.to_string(), s_at(e, 1)?.to_string()))).collect::<Result<_, String>>()?;
        let sm = SecMode::Trans { en: ename, fld, allowed };
        exec(body, p0, &ents, &EntTypes::new(), &Fns::new(), &mut None, Some(&sm))?;
    } else {
        let pname = inv.strip_prefix("policy.").ok_or_else(bad)?;
        let pol = list("policies")?.iter().find(|p| s_at(p, 0).ok() == Some(pname) && s_at(p, 1).ok() == Some(ename)).ok_or_else(bad)?;
        let prins: BTreeMap<&str, &JsonValue> = ir.get("principals").and_then(JsonValue::as_array).into_iter().flatten().map(|p| Ok((s_at(p, 0)?, p))).collect::<Result<_, String>>()?;
        let actor_pair = params.iter().find_map(|pr| {
            let (pn, pt) = (s_at(pr, 0).ok()?, s_at(pr, 1).ok()?);
            prins.contains_key(pt).then_some((pn, pt))
        });
        if let Some((an, at)) = actor_pair {
            for fld in arr_at(prins[at], 1)? {
                if let Some(vs) = parse_enum(s_at(fld, 1)?) { p0.masks.insert(format!("{an}.{}", s_at(fld, 0)?), (vs.clone(), all_mask(vs.len()))); }
            }
        }
        let sm = SecMode::Pol {
            name: pname, ent: ename, fld: pol.as_array().and_then(|a| a.get(2)).and_then(JsonValue::as_str),
            expr: pol.as_array().and_then(|a| a.get(3)).ok_or_else(bad)?, actor: actor_pair.map(|x| x.0),
            act: pol.as_array().and_then(|a| a.get(4)).and_then(JsonValue::as_str),
        };
        let end = exec(body, p0, &ents, &EntTypes::new(), &Fns::new(), &mut None, Some(&sm))?;
        if let SecMode::Pol { fld, act, .. } = sm {
            for q in &end {
                for (b, en) in &q.ents {
                    let applies = if q.lookups.contains_key(b) {
                        fld.is_none() && (matches!(act, None | Some("read")) || (act == Some("update") && q.written.contains(b)))
                    } else {
                        matches!(act, None | Some("create"))
                    };
                    if en == ename && applies { sec_chk(&sm, q, b)?; }
                }
            }
        }
    }
    Ok(())
}

/// The Farkas cases for one obligation: entity invariant or `(contract, "arithmetic", "overflow")`.
pub fn derive_cases(ir: &JsonValue, contract: &str, entity: &str, invariant: &str) -> Result<Vec<Vec<Row>>, String> {
    let list = |k: &str| ir.get(k).and_then(JsonValue::as_array).ok_or_else(bad);
    let mut ents = BTreeMap::new();
    let mut et = EntTypes::new();
    for e in list("entities")? {
        let name = e.get("name").and_then(JsonValue::as_str).ok_or_else(bad)?.to_string();
        let mut fs = BTreeMap::new();
        for f in e.get("fields").and_then(JsonValue::as_array).ok_or_else(bad)? {
            fs.insert(s_at(f, 0)?.to_string(), s_at(f, 1)?.to_string());
        }
        et.insert(name.clone(), fs);
        ents.insert(name, e);
    }
    let mut fns = Fns::new();
    for f in list("functions")? {
        fns.insert(s_at(f, 0)?.to_string(), f);
    }
    let c = list("contracts")?.iter().find(|c| c.get("name").and_then(JsonValue::as_str) == Some(contract));
    let c = c.ok_or_else(|| format!("no contract {contract:?}"))?;
    let is_ovf = entity == "arithmetic" && invariant == "overflow";
    let inv = if is_ovf {
        None
    } else {
        let invs = ents.get(entity).and_then(|e| e.get("invariants")).and_then(JsonValue::as_array).ok_or_else(bad)?;
        let inv = invs.iter().rev().find(|i| i.as_array().is_some_and(|a| a.len() <= 2) && s_at(i, 0).ok() == Some(invariant));
        Some(inv.and_then(|i| i.as_array()?.get(1)).ok_or_else(|| format!("no invariant {invariant:?}"))?)
    };
    let mut p = FPath::default();
    for prm in c.get("params").and_then(JsonValue::as_array).ok_or_else(bad)? {
        let pname = s_at(prm, 0)?.to_string();
        let pty = s_at(prm, 1)?;
        let v = p.fresh(pty, None);
        p.env.insert(pname.clone(), v);
        p.types.insert(pname, Some(pty.to_string()));
    }
    let mut ovf_cases = is_ovf.then(Vec::new);
    let paths = exec(c.get("body").and_then(JsonValue::as_array).ok_or_else(bad)?, p, &ents, &et, &fns, &mut ovf_cases, None)?;
    if let Some(cases) = ovf_cases {
        return Ok(cases);
    }
    let inv = inv.unwrap();
    let inv_types: TScope = et.get(entity).map(|fs| fs.iter().map(|(k, v)| (k.clone(), Some(v.clone()))).collect()).unwrap_or_default();
    let mut cases = Vec::new();
    for mut q in paths {
        let bs: Vec<String> = q.written.iter().filter(|b| q.ents.get(*b).map(String::as_str) == Some(entity)).cloned().collect();
        for b in bs {
            let sc = q.fields.get(&b).cloned().unwrap_or_default();
            for alt in atoms(inv, false, &mut q, &sc, &inv_types, &et, &Fns::new(), &mut None)? {
                cases.push(q.rows.iter().cloned().chain(alt.into_iter().map(|(c, k)| (c, k, None))).collect());
            }
        }
    }
    if cases.len() > MAX_CASES {
        return Err("too many cases".to_string());
    }
    Ok(cases)
}

/// Check an `ir_farkas` witness against the derived cases; returns the callees it uses.
pub fn check_ir_farkas(ir: &JsonValue, entry: &BTreeMap<String, JsonValue>) -> Result<Vec<String>, String> {
    let f = |k: &str| entry.get(k).and_then(JsonValue::as_str).ok_or_else(bad);
    let cases = derive_cases(ir, f("contract")?, f("entity")?, f("invariant")?)
        .map_err(|e| format!("no Farkas cases derivable from the contract IR: {e}"))?;
    let lams = entry.get("witness").and_then(|w| w.get("cases")).and_then(JsonValue::as_array);
    let lams = lams.filter(|l| l.len() == cases.len()).ok_or_else(|| format!("ir_farkas needs {} cases", cases.len()))?;
    let mut used = BTreeSet::new();
    for (i, (rows, lam)) in cases.iter().zip(lams).enumerate() {
        let need = || format!("ir_farkas case {i} needs {} non-negative integer multipliers", rows.len());
        let lam = lam.as_array().filter(|l| l.len() == rows.len()).ok_or_else(need)?;
        let (mut total, mut rhs) = (Lin::new(), 0i128);
        for ((coeffs, r, callee), m) in rows.iter().zip(lam) {
            let m = match m {
                JsonValue::Int(m) if *m >= 0 => *m,
                _ => return Err(need()),
            };
            if m == 0 {
                continue;
            }
            rhs = m.checked_mul(*r).and_then(|x| rhs.checked_add(x)).ok_or_else(ovf)?;
            total = lin(Some(total), Some(coeffs.clone()), m)?.unwrap_or_default();
            used.extend(callee.clone());
        }
        if !total.is_empty() || rhs >= 0 {
            return Err(format!("ir_farkas case {i} is not a refutation"));
        }
    }
    Ok(used.into_iter().collect())
}

fn check_binding(cert: &BTreeMap<String, JsonValue>, obligations: &[JsonValue]) -> Result<(), String> {
    let ir = cert.get("contract_ir").filter(|v| v.get("schema").and_then(JsonValue::as_str) == Some(IR_SCHEMA));
    let ir = ir.ok_or_else(|| "missing or invalid contract_ir".to_string())?;
    if ir.get("system") != cert.get("system") {
        return Err("contract_ir system does not match certificate system".to_string());
    }
    let (required, bindable, alt_req) = derive_obligations_full(ir)?;
    let mut covered = BTreeSet::new();
    for (idx, e) in obligations.iter().enumerate() {
        let f = |k: &str| e.get(k).and_then(JsonValue::as_str).unwrap_or("").to_string();
        let key = (f("contract"), f("entity"), f("invariant"));
        if f("proof_tier") != TIER_Z3_ORACLE && !bindable.contains(&key) {
            return Err(format!("obligation {idx} {}/{}/{} is not derivable from the contract IR", key.0, key.1, key.2));
        }
        covered.insert(key);
    }
    if let Some(k) = required.difference(&covered).next() {
        return Err(format!("certificate omits obligation {}/{}/{} required by the contract IR", k.0, k.1, k.2));
    }
    for (k1, k2) in &alt_req {
        if !covered.contains(k1) && !covered.contains(k2) {
            return Err(format!("certificate omits obligation {}/{}/{} required by the contract IR", k1.0, k1.1, k1.2));
        }
    }
    Ok(())
}

fn div_floor(a: i128, b: i128) -> Option<i128> {
    let q = a.checked_div(b)?;
    let r = a.checked_rem(b)?;
    if r != 0 && ((r < 0) != (b < 0)) { q.checked_sub(1) } else { Some(q) }
}

fn ground_eval(e: &JsonValue, fields: &BTreeMap<String, JsonValue>, objs: &BTreeMap<String, &JsonValue>, enums: &BTreeSet<String>) -> Result<JsonValue, String> {
    let (t, a) = parts(e)?;
    let at = |i: usize| a.get(i).ok_or_else(bad);
    match t {
        "none" => return Ok(JsonValue::Null),
        "str" if matches!(a.get(1), Some(JsonValue::Str(_))) => return Ok(a[1].clone()),
        "int" if matches!(a.get(1), Some(JsonValue::Int(_))) => return Ok(a[1].clone()),
        "bool" if matches!(a.get(1), Some(JsonValue::Bool(_))) => return Ok(a[1].clone()),
        "dec" => {
            let s = at(1)?.as_str().ok_or_else(bad)?;
            return dec_minor(s).map(JsonValue::Int).ok_or_else(|| format!("non-minor decimal {s:?}"));
        }
        "name" => {
            if let Some(n) = a.get(1).and_then(JsonValue::as_str) {
                if let Some(v) = fields.get(n) { return Ok(v.clone()); }
                if let Some(o) = objs.get(n) { return Ok((*o).clone()); }
                if enums.contains(n) { return Ok(JsonValue::Str(n.to_string())); }
            }
        }
        "field" => {
            let b = at(1)?;
            let obj_hit = b.as_array().filter(|x| x.first().and_then(JsonValue::as_str) == Some("name"))
                .and_then(|x| x.get(1)?.as_str()).and_then(|n| objs.get(n)).map(|o| (*o).clone());
            let (v, fld) = (match obj_hit { Some(o) => o, None => ground_eval(b, fields, objs, enums)? }, s_at(e, 2)?);
            if fld == "isSome" { return Ok(JsonValue::Bool(!matches!(v, JsonValue::Null))); }
            if fld == "isNone" { return Ok(JsonValue::Bool(matches!(v, JsonValue::Null))); }
            if fld == "length" {
                if let JsonValue::Array(xs) = &v { return Ok(JsonValue::Int(xs.len() as i128)); }
            }
            if let JsonValue::Object(m) = &v {
                if let Some(fv) = m.get(fld) { return Ok(fv.clone()); }
            }
        }
        "un" => {
            let (op, v) = (s_at(e, 1)?, ground_eval(at(2)?, fields, objs, enums)?);
            if op == "!" { if let JsonValue::Bool(b) = v { return Ok(JsonValue::Bool(!b)); } }
            if op == "-" { if let JsonValue::Int(n) = v { return n.checked_neg().map(JsonValue::Int).ok_or_else(ovf); } }
        }
        "bin" => {
            let op = s_at(e, 1)?;
            let lv = ground_eval(at(2)?, fields, objs, enums)?;
            if matches!(op, "&&" | "||") {
                let JsonValue::Bool(lb) = lv else { return Err(format!("expected bool in {op}")); };
                if (op == "&&" && !lb) || (op == "||" && lb) { return Ok(JsonValue::Bool(lb)); }
                if let JsonValue::Bool(rb) = ground_eval(at(3)?, fields, objs, enums)? { return Ok(JsonValue::Bool(rb)); }
            } else {
                let rv = ground_eval(at(3)?, fields, objs, enums)?;
                if let (JsonValue::Int(l), JsonValue::Int(r)) = (&lv, &rv) {
                    let res = match op {
                        "+" => l.checked_add(*r).ok_or_else(ovf).map(JsonValue::Int),
                        "-" => l.checked_sub(*r).ok_or_else(ovf).map(JsonValue::Int),
                        "*" => l.checked_mul(*r).ok_or_else(ovf).map(JsonValue::Int),
                        "/" if *r != 0 => div_floor(*l, *r).ok_or_else(ovf).map(JsonValue::Int),
                        "<" => Ok(JsonValue::Bool(l < r)),
                        "<=" => Ok(JsonValue::Bool(l <= r)),
                        ">" => Ok(JsonValue::Bool(l > r)),
                        ">=" => Ok(JsonValue::Bool(l >= r)),
                        "==" => Ok(JsonValue::Bool(l == r)),
                        "!=" => Ok(JsonValue::Bool(l != r)),
                        _ => Err(format!("bad expression {e:?}")),
                    };
                    if !matches!(op, "<" | "<=" | ">" | ">=" | "+" | "-" | "*" | "/" | "==" | "!=") {
                        return Err(format!("bad expression {e:?}"));
                    }
                    return res;
                }
                if matches!(op, "==" | "!=") {
                    let eq = if matches!(lv, JsonValue::Null) || matches!(rv, JsonValue::Null) {
                        Some(matches!(lv, JsonValue::Null) && matches!(rv, JsonValue::Null))
                    } else {
                        match (&lv, &rv) {
                            (JsonValue::Str(l), JsonValue::Str(r)) => Some(l == r),
                            (JsonValue::Bool(l), JsonValue::Bool(r)) => Some(l == r),
                            _ => None,
                        }
                    };
                    if let Some(b) = eq { return Ok(JsonValue::Bool(if op == "==" { b } else { !b })); }
                }
            }
        }
        _ => {}
    }
    Err(format!("bad expression {e:?}"))
}

fn check_val(val: &JsonValue, ty: &str, refs: &BTreeMap<&str, (&str, &JsonValue)>, enums: &BTreeSet<String>, depth: usize) -> Result<(), String> {
    if depth > 8 { return Err(format!("cyclic refinement {ty:?}")); }
    if let Some(&(base_ty, pred)) = refs.get(ty) {
        check_val(val, base_ty, refs, enums, depth + 1)?;
        let mut self_map = BTreeMap::new();
        self_map.insert("self".to_string(), val.clone());
        if ground_eval(pred, &self_map, &BTreeMap::new(), enums)? != JsonValue::Bool(true) {
            return Err(format!("refinement {ty} failed"));
        }
        return Ok(());
    }
    let t = ty.trim();
    if let Some(inner) = t.strip_prefix("Optional<").and_then(|s| s.strip_suffix('>')) {
        if !matches!(val, JsonValue::Null) { check_val(val, inner.trim(), refs, enums, depth + 1)?; }
        return Ok(());
    }
    let base = t.split('(').next().unwrap_or("").split('<').next().unwrap_or("").trim();
    if let Some((lo, hi)) = bounds(base) {
        if !matches!(val, JsonValue::Int(v) if (lo..=hi).contains(v)) {
            return Err(format!("{ty} expects int in [{lo}, {hi}]"));
        }
    } else if base == "Enum" {
        let vs = parse_enum(ty);
        if !vs.as_ref().is_some_and(|xs| matches!(val, JsonValue::Str(s) if xs.contains(s))) {
            return Err(format!("{ty} invalid enum value"));
        }
    } else if base == "List" {
        if !matches!(val, JsonValue::Array(xs) if xs.is_empty()) {
            return Err(format!("{ty} expects empty list"));
        }
    } else if !matches!((base, val), ("Bool" | "Boolean", JsonValue::Bool(_)) | ("String" | "UUID" | "Ref" | "ref" | "Email", JsonValue::Str(_))) {
        return Err(format!("invalid value for field type {ty:?}"));
    }
    Ok(())
}

/// Check an `ir_non_vacuity` concrete row witness against entity/relation predicates in `ir`.
pub fn check_ir_non_vacuity(ir: &JsonValue, entry: &BTreeMap<String, JsonValue>) -> Result<(), String> {
    if entry.get("contract") != ir.get("system") {
        return Err("ir_non_vacuity contract must match system".to_string());
    }
    let rows = entry.get("witness").and_then(|w| w.get("rows")).and_then(JsonValue::as_object)
        .ok_or_else(|| "ir_non_vacuity missing rows map".to_string())?;
    let ents: BTreeMap<&str, &JsonValue> = ir.get("entities").and_then(JsonValue::as_array).ok_or_else(bad)?
        .iter().map(|e| Ok((e.get("name").and_then(JsonValue::as_str).ok_or_else(bad)?, e))).collect::<Result<_, String>>()?;
    let mut refs: BTreeMap<&str, (&str, &JsonValue)> = BTreeMap::new();
    for r in ir.get("refinements").and_then(JsonValue::as_array).into_iter().flatten() {
        let arr = r.as_array().ok_or_else(bad)?;
        refs.insert(s_at(r, 0)?, (s_at(r, 1)?, arr.get(2).ok_or_else(bad)?));
    }
    let mut enums = BTreeSet::new();
    for e in ents.values() {
        for f in e.get("fields").and_then(JsonValue::as_array).ok_or_else(bad)? {
            if let Some(vs) = parse_enum(s_at(f, 1)?) { enums.extend(vs); }
        }
    }
    for (_, (rty, _)) in &refs {
        if let Some(vs) = parse_enum(rty) { enums.extend(vs); }
    }
    let check_row = |ename: &str, rval: Option<&JsonValue>| -> Result<(), String> {
        let e = ents.get(ename).ok_or_else(|| format!("invalid row for entity {ename:?}"))?;
        let rdata = rval.and_then(JsonValue::as_object).ok_or_else(|| format!("invalid row for entity {ename:?}"))?;
        for f in e.get("fields").and_then(JsonValue::as_array).ok_or_else(bad)? {
            let (fname, fty) = (s_at(f, 0)?, s_at(f, 1)?);
            let val = rdata.get(fname).ok_or_else(|| format!("{ename} missing field {fname:?}"))?;
            check_val(val, fty, &refs, &enums, 0)?;
        }
        for i in e.get("invariants").and_then(JsonValue::as_array).ok_or_else(bad)? {
            if i.as_array().is_some_and(|a| a.len() > 2) { continue; }
            let (iname, iexpr) = (s_at(i, 0)?, i.as_array().and_then(|a| a.get(1)).ok_or_else(bad)?);
            if ground_eval(iexpr, rdata, &BTreeMap::new(), &enums)? != JsonValue::Bool(true) {
                return Err(format!("entity {ename} invariant {iname} failed"));
            }
        }
        Ok(())
    };
    let inv = entry.get("invariant").and_then(JsonValue::as_str).unwrap_or("");
    let target_ent = entry.get("entity").and_then(JsonValue::as_str).unwrap_or("");
    if inv == "non_vacuity.entity" {
        return check_row(target_ent, rows.get("row"));
    }
    let Some(rname) = inv.strip_prefix("non_vacuity.relation.") else {
        return Err(format!("unknown non_vacuity obligation {inv:?}"));
    };
    let rel = ir.get("relations").and_then(JsonValue::as_array).into_iter().flatten()
        .find(|r| s_at(r, 0).ok() == Some(rname) && s_at(r, 1).ok() == Some(target_ent) && r.as_array().is_none_or(|a| a.len() <= 4))
        .ok_or_else(|| format!("unknown relation {target_ent}.{rname}"))?;
    let src_val = rows.get("row").ok_or_else(|| format!("invalid row for entity {target_ent:?}"))?;
    check_row(target_ent, Some(src_val))?;
    let src = src_val.as_object().ok_or_else(bad)?;
    let mut objs = BTreeMap::from([("row".to_string(), src_val)]);
    for pair in arr_at(rel, 2)? {
        let (fk, tent) = (s_at(pair, 0)?, s_at(pair, 1)?);
        let tval = rows.get(fk).ok_or_else(|| format!("invalid row for entity {tent:?}"))?;
        check_row(tent, Some(tval))?;
        let tgt = tval.as_object().ok_or_else(bad)?;
        let fk_val = src.get(fk).filter(|v| !matches!(v, JsonValue::Null));
        if fk_val.is_none() || fk_val != tgt.get("id") {
            return Err(format!("foreign key link {fk} mismatch"));
        }
        objs.insert(fk.to_string(), tval);
    }
    let pred = rel.as_array().and_then(|a| a.get(3)).ok_or_else(bad)?;
    if ground_eval(pred, src, &objs, &enums)? != JsonValue::Bool(true) {
        return Err(format!("relation {rname} predicate failed"));
    }
    Ok(())
}

pub fn build_proof_certificate(system_name: &str, entries: Vec<JsonValue>, contract_ir: JsonValue) -> JsonValue {
    let mut cert_entries = Vec::with_capacity(entries.len());
    let (mut c_construction, mut c_certificate, mut c_oracle) = (0i128, 0i128, 0i128);
    let def_w = JsonValue::Object(BTreeMap::from([("kind".to_string(), JsonValue::Str("z3_oracle".to_string()))]));
    for entry in entries {
        let obj = entry.as_object().cloned().unwrap_or_default();
        let tier = obj.get("proof_tier").and_then(JsonValue::as_str).unwrap_or(TIER_Z3_ORACLE).to_string();
        match tier.as_str() {
            TIER_CONSTRUCTION => c_construction += 1,
            TIER_CERTIFICATE => c_certificate += 1,
            TIER_Z3_ORACLE => c_oracle += 1,
            _ => {}
        }
        let s_or = |k: &str, d: &str| obj.get(k).cloned().unwrap_or_else(|| JsonValue::Str(d.to_string()));
        let mut assumes = obj.get("assumes").and_then(JsonValue::as_array).map(<[_]>::to_vec).unwrap_or_default();
        assumes.sort_by(|a, b| a.as_str().cmp(&b.as_str()));
        let mut body = BTreeMap::from([
            ("contract".to_string(), s_or("contract", "")), ("entity".to_string(), s_or("entity", "")),
            ("invariant".to_string(), s_or("invariant", "")), ("formula".to_string(), s_or("formula", "")),
            ("status".to_string(), s_or("status", "unsat")), ("proof_tier".to_string(), JsonValue::Str(tier)),
            ("witness".to_string(), obj.get("witness").filter(|v| !matches!(v, JsonValue::Null)).cloned().unwrap_or_else(|| def_w.clone())),
            ("assumes".to_string(), JsonValue::Array(assumes)),
        ]);
        let h = canonical_hash(&JsonValue::Object(body.clone()));
        body.insert("sha256".to_string(), JsonValue::Str(h));
        cert_entries.push(JsonValue::Object(body));
    }
    let summary = JsonValue::Object(BTreeMap::from([
        ("total".to_string(), JsonValue::Int(cert_entries.len() as i128)),
        (TIER_CONSTRUCTION.to_string(), JsonValue::Int(c_construction)),
        (TIER_CERTIFICATE.to_string(), JsonValue::Int(c_certificate)),
        (TIER_Z3_ORACLE.to_string(), JsonValue::Int(c_oracle)),
    ]));
    let mut root_core = BTreeMap::from([
        ("schema".to_string(), JsonValue::Str(CERT_SCHEMA.to_string())),
        ("system".to_string(), JsonValue::Str(system_name.to_string())),
        ("contract_ir".to_string(), contract_ir),
        ("summary".to_string(), summary),
        ("obligations".to_string(), JsonValue::Array(cert_entries)),
    ]);
    let root_hash = canonical_hash(&JsonValue::Object(root_core.clone()));
    root_core.insert("certificate_sha256".to_string(), JsonValue::Str(root_hash));
    JsonValue::Object(root_core)
}

/// Check a certificate. `expected_ir`, when given, is the contract IR of the source it claims.
pub fn verify_proof_certificate(cert: &JsonValue, require_no_oracle: bool, expected_ir: Option<&JsonValue>) -> CertificateCheckResult {
    let Some(obj) = cert.as_object().filter(|m| m.get("schema").and_then(JsonValue::as_str) == Some(CERT_SCHEMA)) else {
        return CertificateCheckResult::err_result("invalid certificate schema");
    };
    let root_core: BTreeMap<String, JsonValue> = ROOT_KEYS.iter().map(|k| (k.to_string(), obj.get(*k).cloned().unwrap_or(JsonValue::Null))).collect();
    if obj.get("certificate_sha256").and_then(JsonValue::as_str) != Some(canonical_hash(&JsonValue::Object(root_core)).as_str()) {
        return CertificateCheckResult::err_result("certificate_sha256 digest mismatch");
    }
    let Some(obligations) = obj.get("obligations").and_then(JsonValue::as_array) else {
        return CertificateCheckResult::err_result("missing obligations list");
    };
    if obligations.iter().any(|e| e.as_object().is_none()) {
        return CertificateCheckResult::err_result("missing or malformed obligations list");
    }
    if expected_ir.is_some_and(|ir| obj.get("contract_ir") != Some(ir)) {
        return CertificateCheckResult::err_result("contract_ir does not match the source");
    }
    if let Err(reason) = check_binding(obj, obligations) {
        return CertificateCheckResult::err_result(reason);
    }
    let (mut c_construction, mut c_certificate, mut c_oracle, mut checked, mut oracle_count) = (0i128, 0i128, 0i128, 0usize, 0usize);
    for (idx, entry_val) in obligations.iter().enumerate() {
        let Some(entry) = entry_val.as_object() else {
            return CertificateCheckResult::err_result(format!("obligation {idx} malformed"));
        };
        let claimed_hash = entry.get("sha256").and_then(JsonValue::as_str).unwrap_or("");
        let core: BTreeMap<String, JsonValue> = ["contract", "entity", "invariant", "formula", "status", "proof_tier", "witness", "assumes"]
            .iter().map(|k| (k.to_string(), entry.get(*k).cloned().unwrap_or(JsonValue::Null))).collect();
        if canonical_hash(&JsonValue::Object(core)) != claimed_hash {
            return CertificateCheckResult::err_result(format!("obligation {idx} sha256 mismatch"));
        }
        let tier = entry.get("proof_tier").and_then(JsonValue::as_str).unwrap_or("");
        match tier {
            TIER_CONSTRUCTION => c_construction += 1,
            TIER_CERTIFICATE => c_certificate += 1,
            TIER_Z3_ORACLE => c_oracle += 1,
            _ => return CertificateCheckResult::err_result(format!("obligation {idx} invalid proof_tier {tier:?}")),
        }
        let witness = entry.get("witness").unwrap_or(&JsonValue::Null);
        let wkind = witness.get("kind").and_then(JsonValue::as_str);
        let inv_s = entry.get("invariant").and_then(JsonValue::as_str).unwrap_or("");
        let req_kind = if entry.get("entity").and_then(JsonValue::as_str) == Some("arithmetic") && inv_s == "overflow" {
            Some(("overflow", "ir_farkas"))
        } else {
            [("transitions.", "transitions", "ir_transitions"), ("policy.", "policy", "ir_policy"), ("non_vacuity.", "non_vacuity", "ir_non_vacuity")]
                .into_iter().find(|(p, _, _)| inv_s.starts_with(p)).map(|(_, l, w)| (l, w))
        };
        if let Some((lbl, need_w)) = req_kind.filter(|_| tier != TIER_Z3_ORACLE && wkind != req_kind.map(|x| x.1)) {
            return CertificateCheckResult::err_result(format!("obligation {idx} invalid witness: {lbl} obligation requires {need_w} witness"));
        }
        let checked_witness = if wkind == Some("ir_farkas") && tier != TIER_Z3_ORACLE {
            check_ir_farkas(&obj["contract_ir"], entry)
        } else if wkind == Some("ir_non_vacuity") && tier != TIER_Z3_ORACLE {
            check_ir_non_vacuity(&obj["contract_ir"], entry).map(|_| Vec::new())
        } else if matches!(wkind, Some("ir_transitions" | "ir_policy")) && tier != TIER_Z3_ORACLE {
            check_ir_sec(&obj["contract_ir"], entry, wkind == Some("ir_policy")).map(|_| Vec::new()).map_err(|r| format!("{}: {r}", wkind.unwrap()))
        } else {
            verify_witness(witness).map(|_| Vec::new())
        };
        let used = match checked_witness {
            Ok(used) => used,
            Err(reason) => return CertificateCheckResult::err_result(format!("obligation {idx} invalid witness: {reason}")),
        };
        let used_json = JsonValue::Array(used.iter().cloned().map(JsonValue::Str).collect());
        if entry.get("assumes") != Some(&used_json) {
            return CertificateCheckResult::err_result(format!(
                "obligation {idx} assumes {}, but its witness uses {used:?}",
                entry.get("assumes").map(JsonValue::to_display_string).unwrap_or_default()
            ));
        }
        for callee in used.iter().filter(|_| require_no_oracle) {
            let certified = obligations.iter().any(|e| {
                let f = |k: &str| e.get(k).and_then(JsonValue::as_str);
                f("contract") == Some(callee) && f("invariant") == Some("forge.ensures") && f("proof_tier") != Some(TIER_Z3_ORACLE)
            });
            if !certified {
                return CertificateCheckResult::err_result(format!("obligation {idx} assumes {callee}, whose ensures is not certified"));
            }
        }
        if tier == TIER_Z3_ORACLE {
            oracle_count += 1;
            if require_no_oracle { return CertificateCheckResult::err_result(format!("obligation {idx} relies on z3_oracle")); }
        } else if wkind == Some("z3_oracle") {
            return CertificateCheckResult::err_result(format!("obligation {idx} claims {tier} with z3_oracle witness"));
        }
        checked += 1;
    }
    let summary = obj.get("summary").and_then(JsonValue::as_object);
    let counts_ok = [("total", obligations.len() as i128), (TIER_CONSTRUCTION, c_construction), (TIER_CERTIFICATE, c_certificate), (TIER_Z3_ORACLE, c_oracle)]
        .into_iter().all(|(k, v)| summary.and_then(|s| s.get(k)).and_then(JsonValue::as_i128) == Some(v));
    if !counts_ok { return CertificateCheckResult::err_result("summary counts mismatch"); }
    CertificateCheckResult::ok_result(checked, oracle_count)
}
