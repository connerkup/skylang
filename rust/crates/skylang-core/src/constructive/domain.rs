//! Abstract domain types (`Interval`, `AbstractEnv`) and numeric/interval helpers.

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;

use crate::ast::{Expr, Refinement};

pub(super) fn parse_enum(ty: &str) -> Option<Vec<String>> {
    let s: String = ty.chars().filter(|c| !c.is_whitespace()).collect();
    let vs: Vec<String> = s
        .strip_prefix("Enum(")?
        .strip_suffix(')')?
        .split(',')
        .filter(|x| !x.is_empty())
        .map(str::to_string)
        .collect();
    (1..=64).contains(&vs.len()).then_some(vs)
}

pub(super) fn all_mask(n: usize) -> u64 {
    1u64.checked_shl(n as u32).unwrap_or(0).wrapping_sub(1)
}

pub(super) fn base_head(ty: &str) -> &str {
    ty.split(['<', '(']).next().unwrap_or(ty).trim()
}

pub(super) fn resolve_base(ty: &str, refs: &BTreeMap<String, Refinement>) -> String {
    let mut seen = BTreeSet::new();
    let mut cur = ty.to_string();
    while let Some(r) = refs.get(&cur) {
        if !seen.insert(cur.clone()) {
            break;
        }
        cur = r.base_type.clone();
    }
    cur
}

pub(super) fn is_currency(ty: &str, refs: &BTreeMap<String, Refinement>) -> bool {
    matches!(base_head(&resolve_base(ty, refs)), "Currency" | "Money")
}

pub(super) fn parse_minor_units(s: &str) -> Option<i128> {
    let s = s.trim();
    let (neg, rest) = match s.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, s),
    };
    if rest.is_empty() {
        return None;
    }
    let (whole_s, raw_frac) = rest.split_once('.').unwrap_or((rest, ""));
    if whole_s.is_empty()
        || !whole_s.bytes().all(|b| b.is_ascii_digit())
        || !raw_frac.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    let frac_s = raw_frac.trim_end_matches('0');
    if frac_s.len() > 2 {
        return None;
    }
    let whole: i128 = whole_s.parse().ok()?;
    let frac: i128 = match frac_s.len() {
        0 => 0,
        1 => frac_s.parse::<i128>().ok()? * 10,
        2 => frac_s.parse().ok()?,
        _ => return None,
    };
    let mag = whole.checked_mul(100)?.checked_add(frac)?;
    if neg { mag.checked_neg() } else { Some(mag) }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Interval {
    pub lo: Option<i128>,
    pub hi: Option<i128>,
}

impl Interval {
    pub fn unbounded() -> Self {
        Self { lo: None, hi: None }
    }

    pub fn exact(v: i128) -> Self {
        Self {
            lo: Some(v),
            hi: Some(v),
        }
    }

    pub fn is_empty(self) -> bool {
        matches!((self.lo, self.hi), (Some(l), Some(h)) if l > h)
    }

    pub fn intersect(self, o: Interval) -> Interval {
        let lo = match (self.lo, o.lo) {
            (None, x) | (x, None) => x,
            (Some(a), Some(b)) => Some(a.max(b)),
        };
        let hi = match (self.hi, o.hi) {
            (None, x) | (x, None) => x,
            (Some(a), Some(b)) => Some(a.min(b)),
        };
        Interval { lo, hi }
    }

    pub fn join(self, o: Interval) -> Interval {
        let lo = match (self.lo, o.lo) {
            (Some(a), Some(b)) => Some(a.min(b)),
            _ => None,
        };
        let hi = match (self.hi, o.hi) {
            (Some(a), Some(b)) => Some(a.max(b)),
            _ => None,
        };
        Interval { lo, hi }
    }

    pub fn add(self, o: Interval) -> Interval {
        Interval {
            lo: self.lo.zip(o.lo).map(|(a, b)| a + b),
            hi: self.hi.zip(o.hi).map(|(a, b)| a + b),
        }
    }

    pub fn sub(self, o: Interval) -> Interval {
        Interval {
            lo: self.lo.zip(o.hi).map(|(a, b)| a - b),
            hi: self.hi.zip(o.lo).map(|(a, b)| a - b),
        }
    }

    pub fn neg(self) -> Interval {
        Interval {
            lo: self.hi.map(|h| -h),
            hi: self.lo.map(|l| -l),
        }
    }

    pub fn mul(self, o: Interval) -> Interval {
        match (self.lo, self.hi, o.lo, o.hi) {
            (Some(al), Some(ah), Some(bl), Some(bh)) => {
                let ps = [al * bl, al * bh, ah * bl, ah * bh];
                Interval {
                    lo: ps.iter().copied().min(),
                    hi: ps.iter().copied().max(),
                }
            }
            _ => Interval::unbounded(),
        }
    }

    pub fn within(self, blo: Option<i128>, bhi: Option<i128>) -> bool {
        if self.is_empty() {
            return false;
        }
        let ok_lo = match blo {
            None => true,
            Some(bl) => self.lo.is_some_and(|l| l >= bl),
        };
        let ok_hi = match bhi {
            None => true,
            Some(bh) => self.hi.is_some_and(|h| h <= bh),
        };
        ok_lo && ok_hi
    }

    pub fn to_json(self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert(
            "lo".to_string(),
            self.lo.map(JsonValue::Int).unwrap_or(JsonValue::Null),
        );
        m.insert(
            "hi".to_string(),
            self.hi.map(JsonValue::Int).unwrap_or(JsonValue::Null),
        );
        JsonValue::Object(m)
    }
}

pub fn type_bounds(type_name: &str) -> Option<(Option<i128>, Option<i128>)> {
    let base = type_name.split(['<', '(']).next().unwrap_or(type_name).trim();
    // Must equal the Python numeric tower (`src/skylang/loom/semantics/numeric.py`), which is
    // chosen to match the emitted PostgreSQL / TypeScript representations. Wider bounds here
    // would let the native prover certify values the target columns cannot hold; tighter
    // bounds (e.g. assuming Quantity >= 0) would assume facts the inputs do not guarantee.
    const INT_MAX: i128 = (1 << 31) - 1; // Postgres INT
    const QUANTITY_MAX: i128 = (1 << 53) - 1; // JS safe integer, NUMERIC(16,0)
    const CURRENCY_MAX_MINOR: i128 = 1_000_000_000_000 - 1; // NUMERIC(12,2) in minor units
    const TIMESTAMP_MAX: i128 = 253_402_300_799_999; // epoch ms, 9999-12-31T23:59:59.999Z
    match base {
        "Quantity" => Some((Some(-QUANTITY_MAX), Some(QUANTITY_MAX))),
        "Int" | "Integer" => Some((Some(-INT_MAX - 1), Some(INT_MAX))),
        "Currency" | "Money" => Some((Some(-CURRENCY_MAX_MINOR), Some(CURRENCY_MAX_MINOR))),
        "Timestamp" => Some((Some(0), Some(TIMESTAMP_MAX))),
        _ => None,
    }
}

#[derive(Debug, Clone, Default)]
pub struct AbstractEnv {
    pub intervals: BTreeMap<String, Interval>,
    pub diffs: BTreeMap<(String, String), Interval>,
    pub sym_diff_ge: BTreeMap<(String, String), String>,
    pub known_some: BTreeSet<String>,
    pub known_none: BTreeSet<String>,
    pub known_eq_str: BTreeMap<String, String>,
    pub known_neq_str: BTreeMap<String, BTreeSet<String>>,
    pub var_types: BTreeMap<String, String>,
    pub enum_masks: BTreeMap<String, (Vec<String>, u64)>,
    pub canon: BTreeMap<String, usize>,
    pub neqs: BTreeSet<(String, String)>,
    pub lookups: BTreeMap<String, String>,
    pub bindings: BTreeMap<String, String>,
    pub written: BTreeSet<String>,
    pub saved_creates: BTreeSet<String>,
    pub write_after_create_save: Option<String>,
    pub nxt: usize,
    pub unreachable: bool,
}

impl AbstractEnv {
    pub fn gid(&mut self, k: &str) -> usize {
        if let Some(&g) = self.canon.get(k) {
            return g;
        }
        self.nxt += 1;
        self.canon.insert(k.to_string(), self.nxt);
        self.nxt
    }

    pub fn union_path(&mut self, a: &str, b: &str) {
        let (ga, gb) = (self.gid(a), self.gid(b));
        if ga != gb {
            if self.neqs.iter().any(|(x, y)| {
                let pair = (self.canon.get(x).copied(), self.canon.get(y).copied());
                pair == (Some(ga), Some(gb)) || pair == (Some(gb), Some(ga))
            }) {
                self.unreachable = true;
            }
            for v in self.canon.values_mut() {
                if *v == gb {
                    *v = ga;
                }
            }
        }
    }

    pub fn disequal_path(&mut self, a: &str, b: &str) {
        if self.gid(a) == self.gid(b) {
            self.unreachable = true;
        }
        let pair = if a <= b {
            (a.to_string(), b.to_string())
        } else {
            (b.to_string(), a.to_string())
        };
        self.neqs.insert(pair);
    }

    pub fn drop_key(&mut self, k: &str) {
        self.canon.remove(k);
        self.neqs.retain(|(a, b)| a != k && b != k);
    }

    pub fn tighten(&mut self, key: &str, iv: Interval) {
        let cur = self.intervals.get(key).copied().unwrap_or_else(Interval::unbounded);
        let merged = cur.intersect(iv);
        self.intervals.insert(key.to_string(), merged);
        if merged.is_empty() {
            self.unreachable = true;
        }
    }

    pub fn tighten_diff(&mut self, a: &str, b: &str, iv: Interval) {
        let k = (a.to_string(), b.to_string());
        let cur = self.diffs.get(&k).copied().unwrap_or_else(Interval::unbounded);
        let merged = cur.intersect(iv);
        self.diffs.insert(k, merged);
        if merged.is_empty() {
            self.unreachable = true;
        }
    }

    pub fn invalidate_diffs(&mut self, key: &str) {
        self.diffs.retain(|(a, b), _| a != key && b != key);
        self.sym_diff_ge.retain(|(a, b), _| a != key && b != key);
    }

    pub fn shift_diffs(&mut self, key: &str, delta: Interval) {
        let mut updated = BTreeMap::new();
        for ((a, b), div) in &self.diffs {
            if a == key && b != key {
                updated.insert((a.clone(), b.clone()), div.add(delta));
            } else if b == key && a != key {
                updated.insert((a.clone(), b.clone()), div.sub(delta));
            } else {
                updated.insert((a.clone(), b.clone()), *div);
            }
        }
        self.diffs = updated;
        self.sym_diff_ge.retain(|(a, b), _| a != key && b != key);
    }

    pub fn join(&self, other: &AbstractEnv) -> AbstractEnv {
        if self.unreachable {
            return other.clone();
        }
        if other.unreachable {
            return self.clone();
        }
        let mut intervals = BTreeMap::new();
        for (k, v) in &self.intervals {
            if let Some(ov) = other.intervals.get(k) {
                intervals.insert(k.clone(), v.join(*ov));
            }
        }
        let mut diffs = BTreeMap::new();
        for (k, v) in &self.diffs {
            if let Some(ov) = other.diffs.get(k) {
                diffs.insert(k.clone(), v.join(*ov));
            }
        }
        AbstractEnv {
            intervals,
            diffs,
            sym_diff_ge: BTreeMap::new(),
            known_some: self.known_some.intersection(&other.known_some).cloned().collect(),
            known_none: self.known_none.intersection(&other.known_none).cloned().collect(),
            known_eq_str: self
                .known_eq_str
                .iter()
                .filter(|(k, v)| other.known_eq_str.get(*k) == Some(*v))
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect(),
            known_neq_str: self
                .known_neq_str
                .iter()
                .map(|(k, v)| {
                    let s = other
                        .known_neq_str
                        .get(k)
                        .map(|ov| v.intersection(ov).cloned().collect())
                        .unwrap_or_default();
                    (k.clone(), s)
                })
                .collect(),
            var_types: self.var_types.clone(),
            enum_masks: self
                .enum_masks
                .iter()
                .filter_map(|(k, (vs, lm))| {
                    other
                        .enum_masks
                        .get(k)
                        .filter(|(ovs, _)| ovs == vs)
                        .map(|(_, rm)| (k.clone(), (vs.clone(), lm | rm)))
                })
                .collect(),
            canon: BTreeMap::new(),
            neqs: BTreeSet::new(),
            lookups: BTreeMap::new(),
            bindings: self
                .bindings
                .iter()
                .filter(|(k, v)| other.bindings.get(*k) == Some(*v))
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect(),
            written: BTreeSet::new(),
            saved_creates: self.saved_creates.union(&other.saved_creates).cloned().collect(),
            write_after_create_save: self.write_after_create_save.clone().or_else(|| other.write_after_create_save.clone()),
            nxt: 0,
            unreachable: false,
        }
    }
}

pub(super) fn var_key(expr: &Expr, default_binding: &str, self_key: &str) -> Option<String> {
    match expr {
        Expr::Name(n) => {
            if !self_key.is_empty() && n == "self" {
                Some(self_key.to_string())
            } else if !default_binding.is_empty() && !n.contains('.') {
                Some(format!("{default_binding}.{n}"))
            } else {
                Some(n.clone())
            }
        }
        Expr::Field(obj, fld) => {
            if let Expr::Name(base) = obj.as_ref() {
                Some(format!("{base}.{fld}"))
            } else {
                None
            }
        }
        _ => None,
    }
}

pub(super) fn has_currency_ctx(
    expr: &Expr,
    env: &AbstractEnv,
    refs: &BTreeMap<String, Refinement>,
    binding: &str,
    self_key: &str,
    tname: &str,
) -> bool {
    if !tname.is_empty() && is_currency(tname, refs) {
        return true;
    }
    if let Some(k) = var_key(expr, binding, self_key) {
        return env.var_types.get(&k).is_some_and(|t| is_currency(t, refs));
    }
    match expr {
        Expr::Unary(_, inner) => has_currency_ctx(inner, env, refs, binding, self_key, ""),
        Expr::Binary(l, _, r) => {
            has_currency_ctx(l, env, refs, binding, self_key, "")
                || has_currency_ctx(r, env, refs, binding, self_key, "")
        }
        _ => false,
    }
}

pub(super) fn eval_interval(
    expr: &Expr,
    env: &AbstractEnv,
    binding: &str,
    tname: &str,
    refs: &BTreeMap<String, Refinement>,
    self_key: &str,
    in_currency: Option<bool>,
) -> Option<Interval> {
    let curr = in_currency.unwrap_or_else(|| has_currency_ctx(expr, env, refs, binding, self_key, tname));
    match expr {
        Expr::DecimalLit(d) => {
            if !curr {
                return None;
            }
            parse_minor_units(d).map(Interval::exact)
        }
        Expr::IntLit(i) => {
            if curr && *i != 0 {
                return None;
            }
            Some(Interval::exact(*i))
        }
        Expr::Unary(op, inner) if op == "-" => {
            eval_interval(inner, env, binding, tname, refs, self_key, Some(curr)).map(|iv| iv.neg())
        }
        Expr::Binary(l, op, r) => {
            if op == "-" {
                if let (Some(lk), Some(rk)) = (var_key(l, binding, self_key), var_key(r, binding, self_key)) {
                    if let Some(diff) = env.diffs.get(&(lk, rk)) {
                        let std_iv = match (
                            eval_interval(l, env, binding, "", refs, self_key, Some(curr)),
                            eval_interval(r, env, binding, "", refs, self_key, Some(curr)),
                        ) {
                            (Some(lv), Some(rv)) => lv.sub(rv),
                            _ => Interval::unbounded(),
                        };
                        return Some(diff.intersect(std_iv));
                    }
                }
            }
            if op == "*" {
                let l_cur = has_currency_ctx(l, env, refs, binding, self_key, "");
                let r_cur = has_currency_ctx(r, env, refs, binding, self_key, "");
                if l_cur && r_cur {
                    return None;
                }
                let lv = eval_interval(l, env, binding, "", refs, self_key, Some(l_cur))?;
                let rv = eval_interval(r, env, binding, "", refs, self_key, Some(r_cur))?;
                return Some(lv.mul(rv));
            }
            let lv = eval_interval(l, env, binding, "", refs, self_key, Some(curr))?;
            let rv = eval_interval(r, env, binding, "", refs, self_key, Some(curr))?;
            match op.as_str() {
                "+" => Some(lv.add(rv)),
                "-" => Some(lv.sub(rv)),
                _ => None,
            }
        }
        other => var_key(other, binding, self_key).and_then(|k| env.intervals.get(&k).copied()),
    }
}

pub(super) fn flip_op(op: &str) -> Option<&'static str> {
    match op {
        ">=" => Some("<="),
        "<=" => Some(">="),
        ">" => Some("<"),
        "<" => Some(">"),
        "==" => Some("=="),
        "!=" => Some("!="),
        _ => None,
    }
}

pub(super) fn neg_op(op: &str) -> Option<&'static str> {
    match op {
        ">=" => Some("<"),
        "<=" => Some(">"),
        ">" => Some("<="),
        "<" => Some(">="),
        "==" => Some("!="),
        "!=" => Some("=="),
        _ => None,
    }
}

pub(super) fn goal_range(op: &str) -> Option<(Option<i128>, Option<i128>)> {
    match op {
        ">=" => Some((Some(0), None)),
        ">" => Some((Some(1), None)),
        "<=" => Some((None, Some(0))),
        "<" => Some((None, Some(-1))),
        "==" => Some((Some(0), Some(0))),
        _ => None,
    }
}

pub(super) fn const_bound(op: &str, c: i128) -> Option<Interval> {
    match op {
        ">=" => Some(Interval { lo: Some(c), hi: None }),
        ">" => Some(Interval { lo: Some(c + 1), hi: None }),
        "<=" => Some(Interval { lo: None, hi: Some(c) }),
        "<" => Some(Interval { lo: None, hi: Some(c - 1) }),
        "==" => Some(Interval::exact(c)),
        _ => None,
    }
}

pub(super) fn const_minor(mut expr: &Expr, is_curr: bool) -> Option<i128> {
    let mut neg = false;
    while let Expr::Unary(op, inner) = expr {
        if op != "-" {
            break;
        }
        neg = !neg;
        expr = inner;
    }
    let val = match expr {
        Expr::IntLit(i) => {
            if is_curr && *i != 0 {
                return None;
            }
            *i
        }
        Expr::DecimalLit(d) => {
            if !is_curr {
                return None;
            }
            parse_minor_units(d)?
        }
        _ => return None,
    };
    if neg { val.checked_neg() } else { Some(val) }
}

pub(super) fn resolve_enum_mask(expr: &Expr, vs: &[String], env: &AbstractEnv) -> Option<u64> {
    match expr {
        Expr::Name(n) | Expr::StrLit(n) => vs.iter().position(|v| v == n).map(|i| 1u64 << i),
        other => var_key(other, "", "")
            .and_then(|k| env.enum_masks.get(&k))
            .filter(|(mvs, _)| mvs == vs)
            .map(|(_, m)| *m),
    }
}

pub(super) fn bind_sec_val(key: &str, val: &Expr, env: &mut AbstractEnv) {
    if let Some((vs, _)) = env.enum_masks.get(key).cloned() {
        let m = resolve_enum_mask(val, &vs, env).unwrap_or_else(|| all_mask(vs.len()));
        env.enum_masks.insert(key.to_string(), (vs, m));
    }
    if let Some(rk) = var_key(val, "", "") {
        if !env.enum_masks.contains_key(key) {
            if let Some(rm) = env.enum_masks.get(&rk).cloned() {
                env.enum_masks.insert(key.to_string(), rm);
            }
        }
        env.union_path(key, &rk);
    }
}
