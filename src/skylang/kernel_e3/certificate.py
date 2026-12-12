"""Tier 2 zero-Z3 proof certificate builder and independent checker."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

CERT_SCHEMA = "skylang.proof_cert.v2"
IR_SCHEMA = "skylang.contract_ir.v1.3"
_ROOT_KEYS = ("schema", "system", "contract_ir", "summary", "obligations")
TIER_CONSTRUCTION = "proved_by_construction"
TIER_CERTIFICATE = "proved_by_certificate"
TIER_Z3_ORACLE = "proved_by_z3_oracle"
TIER_REQUIRES_Z3 = "requires_z3"


@dataclass
class CertificateCheckResult:
    ok: bool
    reason: str
    checked_count: int = 0
    oracle_count: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _canonical_hash(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _verify_interval_bound(w: Dict[str, Any]) -> Tuple[bool, str]:
    derived = w.get("derived")
    goal = w.get("goal")
    if not isinstance(derived, dict) or not isinstance(goal, dict):
        return False, "interval_bound missing derived or goal"
    d_lo, d_hi = derived.get("lo"), derived.get("hi")
    g_lo, g_hi = goal.get("lo"), goal.get("hi")
    if d_lo is not None and d_hi is not None and int(d_lo) > int(d_hi):
        return False, "interval_bound empty derived interval"
    if g_lo is not None and (d_lo is None or int(d_lo) < int(g_lo)):
        return False, "interval_bound lower bound fails goal"
    if g_hi is not None and (d_hi is None or int(d_hi) > int(g_hi)):
        return False, "interval_bound upper bound fails goal"
    return True, "ok"


def _verify_difference_bound(w: Dict[str, Any]) -> Tuple[bool, str]:
    diff_lo = w.get("diff_lo")
    goal_min = w.get("goal_min", 0)
    if diff_lo is None or int(diff_lo) < int(goal_min):
        return False, "difference_bound lower bound insufficient"
    return True, "ok"


def _eval_iv_tree(node: Any, env: Dict[str, Any]) -> Tuple[int, int]:
    if not isinstance(node, list) or not node:
        raise ValueError("malformed interval_eval node")
    tag = node[0]
    if tag == "const":
        v = int(node[1])
        return v, v
    if tag == "var":
        b = env[str(node[1])]
        lo, hi = int(b[0]), int(b[1])
        if lo > hi:
            raise ValueError("empty env interval")
        return lo, hi
    a_lo, a_hi = _eval_iv_tree(node[1], env)
    b_lo, b_hi = _eval_iv_tree(node[2], env)
    if tag == "+":
        return a_lo + b_lo, a_hi + b_hi
    if tag == "-":
        return a_lo - b_hi, a_hi - b_lo
    if tag == "*":
        ps = (a_lo * b_lo, a_lo * b_hi, a_hi * b_lo, a_hi * b_hi)
        return min(ps), max(ps)
    if tag == "/":
        if b_lo <= 0:
            raise ValueError("interval_eval divisor must be strictly positive")
        qs = (a_lo // b_lo, a_lo // b_hi, a_hi // b_lo, a_hi // b_hi)
        return min(qs), max(qs)
    raise ValueError(f"unknown interval_eval op {tag!r}")


def _verify_interval_eval(w: Dict[str, Any]) -> Tuple[bool, str]:
    env, expr, goal = w.get("env"), w.get("expr"), w.get("goal")
    if not isinstance(env, dict) or not isinstance(goal, dict):
        return False, "interval_eval missing env or goal"
    try:
        lo, hi = _eval_iv_tree(expr, env)
    except Exception as exc:
        return False, f"interval_eval error: {exc}"
    if "le_var" in goal:
        var_name = str(goal["le_var"])
        fvar = str(goal["numerator_factor_var"])
        d = int(goal["divisor"])
        if not (isinstance(expr, list) and len(expr) == 3 and expr[0] == "/" and expr[2] == ["const", d]):
            return False, "interval_eval scaled-ratio shape mismatch"
        mul_node = expr[1]
        if not (isinstance(mul_node, list) and len(mul_node) == 3 and mul_node[0] == "*"):
            return False, "interval_eval scaled-ratio mul shape mismatch"
        v_lo, _ = _eval_iv_tree(["var", var_name], env)
        f_lo, f_hi = _eval_iv_tree(["var", fvar], env)
        if v_lo < 0 or f_lo < 0 or f_hi > d or d <= 0:
            return False, "interval_eval scaled-ratio bounds fail"
        return True, "ok"
    if goal.get("div_positive") and lo < 1:
        return False, "interval_eval divisor not strictly positive"
    if goal.get("lo") is not None and lo < int(goal["lo"]):
        return False, f"interval_eval lower bound {lo} < {goal['lo']}"
    if goal.get("hi") is not None and hi > int(goal["hi"]):
        return False, f"interval_eval upper bound {hi} > {goal['hi']}"
    return True, "ok"


def _verify_finite_state(w: Dict[str, Any]) -> Tuple[bool, str]:
    allowed = w.get("allowed_edges")
    checked = w.get("checked_edges")
    if not isinstance(allowed, list) or not isinstance(checked, list) or not checked:
        return False, "finite_state missing allowed_edges or checked_edges"
    allowed_set = {(str(e[0]), str(e[1])) for e in allowed if isinstance(e, (list, tuple)) and len(e) == 2}
    for edge in checked:
        if not isinstance(edge, (list, tuple)) or len(edge) != 2:
            return False, "finite_state malformed checked edge"
        src, dst = str(edge[0]), str(edge[1])
        if src != dst and (src, dst) not in allowed_set:
            return False, f"finite_state disallowed transition {src!r} -> {dst!r}"
    return True, "ok"


def verify_witness(witness: Dict[str, Any]) -> Tuple[bool, str]:
    if not isinstance(witness, dict):
        return False, "witness must be a dict"
    kind = witness.get("kind")
    if kind == "interval_bound":
        return _verify_interval_bound(witness)
    if kind == "difference_bound":
        return _verify_difference_bound(witness)
    if kind == "interval_eval":
        return _verify_interval_eval(witness)
    if kind == "finite_state":
        return _verify_finite_state(witness)
    if kind == "inductive_loop":
        for part in ("base", "step", "decreases"):
            ok, reason = verify_witness(witness.get(part))  # type: ignore[arg-type]
            if not ok:
                return False, f"inductive_loop {part}: {reason}"
        return True, "ok"
    if kind == "congruence_case":
        cases = witness.get("cases")
        if not isinstance(cases, list) or not cases:
            return False, "congruence_case missing cases"
        for idx, case in enumerate(cases):
            if not isinstance(case, dict) or not str(case.get("guard", "")):
                return False, f"congruence_case {idx} missing guard"
            ok, reason = verify_witness(case.get("witness"))  # type: ignore[arg-type]
            if not ok:
                return False, f"congruence_case {idx}: {reason}"
        return True, "ok"
    if kind == "case_split":
        branches = witness.get("branches")
        if not isinstance(branches, list) or not branches:
            return False, "case_split missing branches"
        for idx, br in enumerate(branches):
            ok, reason = verify_witness(br)
            if not ok:
                return False, f"case_split branch {idx}: {reason}"
        return True, "ok"
    if kind == "z3_oracle":
        return True, "z3_oracle"
    if kind in ("ir_farkas", "ir_transitions", "ir_policy"):
        return False, f"{kind} is checked only as a whole obligation's witness"
    return False, f"unknown witness kind {kind!r}"


Key = Tuple[str, str, str]


def _has_other(node: Any) -> bool:
    return node == ["other"] or (isinstance(node, list) and any(_has_other(x) for x in node))


def _derive_obligations_full(ir: Dict[str, Any]) -> Tuple[set, set, List[Tuple[Key, Key]]]:
    """Obligations implied by a contract IR (docs/E3_CONTRACT_IR_V1.md): `(required, bindable, alt_req)`."""
    invs = {e["name"]: [i[0] for i in e["invariants"]] for e in ir["entities"]}
    trans_f = {e["name"]: {t[0] for t in e.get("transitions", [])} for e in ir["entities"]}
    pols = ir.get("policies", [])
    refs = [r[0] for r in ir.get("refinements", [])]
    required: set = set()
    bindable: set = set()
    alt_req: List[Tuple[Key, Key]] = []
    for c in ir["contracts"]:
        ents: Dict[str, set] = {}
        bound: set = set()
        written: set = set()
        constructed: set = set()
        mutated: set = set()
        closed = _has_other(c["body"])

        def walk(body: List[Any]) -> None:
            nonlocal closed
            for s in body:
                if s[0] in ("lookup", "construct"):
                    closed = closed or s[2] not in invs
                    ents.setdefault(s[1], set()).add(s[2])
                    bound.add(s[2])
                    if s[0] == "construct":
                        written.add(s[2])
                        constructed.add(s[2])
                elif s[0] == "assign" and "." in s[1]:
                    root, fld = s[1].split(".", 1)
                    if root in ents:
                        written.update(ents[root])
                        for e in ents[root]:
                            mutated.add((e, fld))
                    else:
                        closed = True
                elif s[0] == "if":
                    walk(s[2])
                    walk(s[3])

        walk(c["body"])
        cn = c["name"]
        for ent in written:
            required.update((cn, ent, inv) for inv in invs.get(ent, []))
        for ent, fld in mutated:
            if fld in trans_f.get(ent, ()):
                required.add((cn, ent, f"transitions.{fld}"))
        for pn, pe, pf, _ in pols:
            if pe in constructed or (pf is None and pe in bound) or (pf is not None and (pe, pf) in mutated):
                alt_req.append(((cn, pe, f"policy.{pn}"), (cn, "arithmetic", f"policy.{pn}")))
        if not closed:
            for ent in bound:
                bindable.update((cn, ent, inv) for inv in invs[ent])
                bindable.update((cn, ent, f"transitions.{f}") for f in trans_f.get(ent, ()))
                bindable.update((cn, ent, f"refine.{r}") for r in refs)
            for pn, pe, _pf, _ in pols:
                if pe in bound:
                    bindable.update(((cn, pe, f"policy.{pn}"), (cn, "arithmetic", f"policy.{pn}")))
            bindable.update((cn, cn, f"refine.{r}") for r in refs)
            bindable.add((cn, "arithmetic", "overflow"))
    return required, bindable, alt_req


def derive_obligations(ir: Dict[str, Any]) -> Tuple[set, set]:
    required, bindable, _alt = _derive_obligations_full(ir)
    return required, bindable


# Farkas content binding (docs/E3_CONTRACT_IR_V1.md, "Farkas binding"). The checker executes
# the contract IR along every path and builds the linear rows itself; an `ir_farkas` witness
# supplies only integer multipliers. Values are integer affine maps (`""` is the constant);
# anything outside the fragment is None, and an atom over None is dropped, which only weakens
# the hypotheses or the negated goal, so it can lose proofs but never admit a wrong one.
_BOUNDS = {"Int": (-(2**31), 2**31 - 1), "Quantity": (-(2**53 - 1), 2**53 - 1),
           "Currency": (-(10**12 - 1), 10**12 - 1), "Timestamp": (0, 253_402_300_799_999)}
_NON_NUMERIC_BASES = frozenset({"UUID", "String", "Bool", "Enum", "Ref", "List", "Map"})
_COUNT_TYPES = frozenset({"Int", "Quantity"})
_NUMERIC_TYPES = frozenset({"Int", "Quantity", "Currency"})
_FLIP = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}
MAX_CASES = 64


def _is_non_numeric(ty: Optional[str]) -> bool:
    if not isinstance(ty, str) or not ty:
        return False
    if ty == "Optional<None>":
        return True
    return ty.split("(")[0].split("<")[0] in _NON_NUMERIC_BASES


def _lin(a: Any, b: Any, k: int = 1) -> Any:
    if a is None or b is None:
        return None
    out = dict(a)
    for v, c in b.items():
        out[v] = out.get(v, 0) + k * c
    return {v: c for v, c in out.items() if c}


class _Path:
    def __init__(self) -> None:
        self.env: Dict[str, Any] = {}
        self.types: Dict[str, Optional[str]] = {}
        self.ents: Dict[str, str] = {}
        self.fields: Dict[str, Dict[str, Any]] = {}
        self.rows: List[Tuple[Dict[str, int], int, Optional[str]]] = []
        self.written: set = set()
        self.lookups: Dict[str, str] = {}
        self.masks: Dict[str, Tuple[List[str], int]] = {}
        self.canon: Dict[str, int] = {}
        self.neqs: set = set()
        self.n = 0
        self.nxt = 0
        self.dead = False

    def fork(self) -> "_Path":
        q = _Path()
        q.env, q.types, q.ents, q.rows, q.written, q.n, q.dead = (
            dict(self.env), dict(self.types), dict(self.ents), list(self.rows), set(self.written), self.n, self.dead
        )
        q.fields = {b: dict(f) for b, f in self.fields.items()}
        q.lookups, q.masks, q.canon, q.neqs, q.nxt = dict(self.lookups), dict(self.masks), dict(self.canon), set(self.neqs), self.nxt
        return q

    def fresh(self, ty: str, tag: Optional[str] = None) -> Any:
        bounds = _BOUNDS.get(ty.split("(")[0])
        if bounds is None:
            return None
        self.n += 1
        v = f"v{self.n}"
        self.rows += [({v: -1}, -bounds[0], tag), ({v: 1}, bounds[1], tag)]
        return {v: 1}

    def assume(
        self,
        e: Any,
        scope: Dict[str, Any],
        tscope: Dict[str, Optional[str]],
        ent_types: Dict[str, Dict[str, str]],
        fns: Dict[str, Any],
        tag: Optional[str] = None,
        ovf: Any = None,
    ) -> None:
        alts = _atoms(e, True, self, scope, tscope, ent_types, fns, ovf)
        self.dead = self.dead or not alts
        if len(alts) == 1:
            self.rows += [(c, r, tag) for c, r in alts[0]]


def _type_of(e: Any, p: _Path, tscope: Dict[str, Optional[str]], ent_types: Dict[str, Dict[str, str]], fns: Dict[str, Any]) -> Optional[str]:
    t = e[0]
    if t == "int" and type(e[1]) is int:
        return "Int"
    if t == "dec" and isinstance(e[1], str) and re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", e[1]):
        return "Currency"
    if t == "str":
        return "String"
    if t == "bool" and type(e[1]) is bool:
        return "Bool"
    if t == "none":
        return "Optional<None>"
    if t == "name":
        return tscope.get(e[1])
    if t == "field" and e[1][0] == "name" and e[1][1] in p.ents:
        return ent_types[p.ents[e[1][1]]].get(e[2])
    if t == "un":
        if e[1] == "!":
            return "Bool"
        if e[1] == "-":
            return _type_of(e[2], p, tscope, ent_types, fns)
        return None
    if t == "bin":
        op = e[1]
        if op in ("&&", "||", "==", "!=", "<", "<=", ">", ">="):
            return "Bool"
        if op in ("+", "-", "*", "/"):
            lt = _type_of(e[2], p, tscope, ent_types, fns)
            rt = _type_of(e[3], p, tscope, ent_types, fns)
            lt = lt.split("(")[0] if isinstance(lt, str) else None
            rt = rt.split("(")[0] if isinstance(rt, str) else None
            if lt == "Int" and e[2] == ["int", 0] and rt in ("Currency", "Quantity", "Timestamp"):
                lt = rt
            if rt == "Int" and e[3] == ["int", 0] and lt in ("Currency", "Quantity", "Timestamp"):
                rt = lt
            if lt not in _NUMERIC_TYPES or rt not in _NUMERIC_TYPES:
                return None
            if op in ("+", "-"):
                return lt if lt == rt else ("Quantity" if {lt, rt} <= _COUNT_TYPES else None)
            if op == "*":
                if {lt, rt} <= _COUNT_TYPES:
                    return "Quantity" if "Quantity" in (lt, rt) else "Int"
                return "Currency" if {lt, rt} in ({"Currency", "Int"}, {"Currency", "Quantity"}) else None
            if {lt, rt} <= _COUNT_TYPES:
                return "Quantity" if "Quantity" in (lt, rt) else "Int"
            return None
        return None
    if t == "call":
        name, args = e[1], e[2]
        if name in fns and len(args) == len(fns[name][1]):
            return fns[name][2]
        if name == "UUID.generate" and not args:
            return "UUID"
        if name == "Clock.now" and not args:
            return "Timestamp"
        if name == "str.len" and len(args) == 1:
            return "Int"
        if name == "str.contains" and len(args) == 2:
            return "Bool"
        if name in ("Duration.seconds", "Duration.minutes", "Duration.hours", "Duration.days") and len(args) == 1:
            return "Int"
        return None
    return None


def _check_range(ovf: Any, p: _Path, val: Any, ty: Optional[str]) -> None:
    if ovf is None or _is_non_numeric(ty):
        return
    bounds = _BOUNDS.get(ty.split("(")[0]) if isinstance(ty, str) else None
    if bounds is None:
        raise ValueError(f"overflow check requires known numeric type, got {ty!r}")
    if val is None:
        raise ValueError("overflow check requires linear value")
    lo, hi = bounds
    k = val.get("", 0)
    d = {v: c for v, c in val.items() if v != ""}
    neg = {v: -c for v, c in d.items()}
    ovf.append(p.rows + [(d, lo - 1 - k, None)])
    ovf.append(p.rows + [(neg, k - hi - 1, None)])
    if len(ovf) > MAX_CASES:
        raise ValueError("too many cases")


def _eval(
    e: Any,
    p: _Path,
    scope: Dict[str, Any],
    tscope: Dict[str, Optional[str]],
    ent_types: Dict[str, Dict[str, str]],
    fns: Dict[str, Any],
    ovf: Any = None,
) -> Any:
    t = e[0]
    if t == "int" and type(e[1]) is int:
        return {"": e[1]} if e[1] else {}
    if t == "dec" and re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", e[1]):
        minor = Fraction(e[1]) * 100
        return ({"": int(minor)} if minor else {}) if minor.denominator == 1 else None
    if t == "name":
        return scope.get(e[1])
    if t == "field":
        if e[1][0] == "name" and e[1][1] in p.fields:
            return p.fields[e[1][1]].get(e[2])
        if ovf is not None:
            _eval(e[1], p, scope, tscope, ent_types, fns, ovf)
        return None
    if t == "un" and e[1] == "-":
        res = _lin({}, _eval(e[2], p, scope, tscope, ent_types, fns, ovf), -1)
        _check_range(ovf, p, res, _type_of(e, p, tscope, ent_types, fns))
        return res
    if t == "bin" and e[1] in ("+", "-", "*", "/"):
        a = _eval(e[2], p, scope, tscope, ent_types, fns, ovf)
        b = _eval(e[3], p, scope, tscope, ent_types, fns, ovf)
        res = None
        if e[1] in ("+", "-"):
            res = _lin(a, b, 1 if e[1] == "+" else -1)
        elif e[1] == "*":
            for x, y in ((a, b), (b, a)):
                if x is not None and y is not None and set(x) <= {""}:
                    res = _lin({}, y, x.get("", 0))
                    break
        _check_range(ovf, p, res, _type_of(e, p, tscope, ent_types, fns))
        return res
    if t == "call":
        args = [_eval(a, p, scope, tscope, ent_types, fns, ovf) for a in e[2]]
        sig = fns.get(e[1])
        if sig is None or len(sig[1]) != len(args):
            return None
        res = p.fresh(sig[2], e[1])
        sc = {name: a for (name, _), a in zip(sig[1], args)}
        sc["result"] = res
        tsc: Dict[str, Optional[str]] = {name: ty for name, ty in sig[1]}
        tsc["result"] = sig[2]
        for ens in sig[4]:
            p.assume(ens, sc, tsc, ent_types, {}, e[1], None)
        return res
    return None


def _atoms(
    e: Any,
    truth: bool,
    p: _Path,
    scope: Dict[str, Any],
    tscope: Dict[str, Optional[str]],
    ent_types: Dict[str, Dict[str, str]],
    fns: Dict[str, Any],
    ovf: Any = None,
) -> List[List[Tuple[Dict[str, int], int]]]:
    """`e == truth` as alternatives (a disjunction) of row conjunctions; `[]` is false."""
    t = e[0]
    if t == "bool" and type(e[1]) is bool:
        return [[]] if e[1] == truth else []
    if t == "un" and e[1] == "!":
        return _atoms(e[2], not truth, p, scope, tscope, ent_types, fns, ovf)
    if t == "bin" and e[1] in ("&&", "||"):
        a = _atoms(e[2], truth, p, scope, tscope, ent_types, fns, ovf)
        b = _atoms(e[3], truth, p, scope, tscope, ent_types, fns, ovf)
        out = [x + y for x in a for y in b] if (e[1] == "&&") == truth else a + b
        if len(out) > MAX_CASES:
            raise ValueError("too many cases")
        return out
    if t == "bin" and e[1] in _FLIP:
        l = _eval(e[2], p, scope, tscope, ent_types, fns, ovf)
        r = _eval(e[3], p, scope, tscope, ent_types, fns, ovf)
        d = _lin(l, r, -1)
        if d is None:
            return [[]]
        k = d.pop("", 0)
        neg = {v: -c for v, c in d.items()}
        le, ge, lt, gt = (d, -k), (neg, k), (d, -k - 1), (neg, k - 1)
        op = e[1] if truth else _FLIP[e[1]]
        return {"<=": [[le]], ">=": [[ge]], "<": [[lt]], ">": [[gt]], "==": [[le, ge]], "!=": [[lt], [gt]]}[op]
    if ovf is not None:
        _eval(e, p, scope, tscope, ent_types, fns, ovf)
    return [[]]


def _parse_enum(ty: Optional[str]) -> Optional[List[str]]:
    s = "".join(ty.split()) if isinstance(ty, str) else ""
    vs = [x for x in s[5:-1].split(",") if x] if s.startswith("Enum(") and s.endswith(")") else []
    return vs if 1 <= len(vs) <= 64 else None


def _ir_path(e: Any, rep: Dict[str, str]) -> Optional[str]:
    if e[0] == "name":
        return rep.get(e[1], e[1])
    if e[0] == "field" and e[1][0] == "name":
        return f"{rep.get(e[1][1], e[1][1])}.{e[2]}"
    return None


def _sec_branch(e: Any, truth: bool, q: _Path) -> List[_Path]:
    def clauses(x: Any, tr: bool) -> List[List[Any]]:
        if x[0] == "un" and x[1] == "!":
            return clauses(x[2], not tr)
        if x[0] == "bin" and x[1] in ("&&", "||"):
            a, b = clauses(x[2], tr), clauses(x[3], tr)
            out = [u + v for u in a for v in b] if (x[1] == "&&") == tr else a + b
            if len(out) > MAX_CASES:
                raise ValueError("too many cases")
            return out
        return [[x if tr else ["un", "!", x]]]

    out = []
    for cl in clauses(e, truth):
        r = q.fork()
        for a in cl:
            _refine_atom(r, a)
        if not r.dead:
            out.append(r)
    return out


def _step(
    s: Any,
    q: _Path,
    ents: Dict[str, Any],
    ent_types: Dict[str, Dict[str, str]],
    fns: Dict[str, Any],
    ovf: Any = None,
    sec: Any = None,
) -> List[_Path]:
    t = s[0]
    if t in ("lookup", "construct"):
        if sec is None and s[1] in q.ents:
            raise ValueError(f"binding {s[1]!r} rebound on one path")
        if sec is None and t == "lookup":
            _eval(s[3], q, q.env, q.types, ent_types, fns, ovf)
        q.ents[s[1]] = s[2]
        if sec is not None:
            b, en = s[1], s[2]
            if t == "lookup":
                q.lookups[b] = en
            else:
                q.lookups.pop(b, None)
            vals = {fn: ve for fn, ve in s[3]} if t == "construct" else {}
            for fn, ft in ents[en]["fields"]:
                k = f"{b}.{fn}"
                if t == "construct":
                    _drop_key(q, k)
                if (vs := _parse_enum(ft)) is not None:
                    q.masks[k] = (vs, (1 << len(vs)) - 1)
                if fn in vals:
                    _bind_val(q, k, vals[fn])
            if t == "construct":
                sec("construct", q, b, en)
            return [q]
        if t == "lookup":
            q.fields[s[1]] = {f: q.fresh(ty) for f, ty in ents[s[2]]["fields"]}
            for _name, inv in ents[s[2]]["invariants"]:
                q.assume(inv, q.fields[s[1]], ent_types[s[2]], ent_types, {}, None, ovf)
        else:
            given: Dict[str, Any] = {}
            for f, x in s[3]:
                v = _eval(x, q, q.env, q.types, ent_types, fns, ovf)
                _check_range(ovf, q, v, ent_types[s[2]].get(f))
                given[f] = v
            q.fields[s[1]] = {f: given.get(f) for f, _ty in ents[s[2]]["fields"]}
            q.written.add(s[1])
    elif t == "ensure":
        if sec is not None:
            return _sec_branch(s[1], True, q)
        q.assume(s[1], q.env, q.types, ent_types, fns, None, ovf)
    elif t == "let":
        if sec is not None:
            _drop_key(q, s[1])
            _bind_val(q, s[1], s[3])
            return [q]
        v = _eval(s[3], q, q.env, q.types, ent_types, fns, ovf)
        bound_ty = s[2] if s[2] is not None else _type_of(s[3], q, q.types, ent_types, fns)
        _check_range(ovf, q, v, bound_ty)
        q.env[s[1]] = v
        q.types[s[1]] = bound_ty
    elif t == "assign":
        if sec is not None:
            if s[2] == "=":
                sec("pre", q, s[1], s[3])
                _drop_key(q, s[1])
                _bind_val(q, s[1], s[3])
            else:
                _drop_key(q, s[1])
            sec("post", q, s[1], s[3])
            return [q]
        parts = s[1].split(".")
        if len(parts) == 1:
            target, key, target_ty = q.env, parts[0], q.types.get(parts[0])
        elif parts[0] in q.fields:
            target, key = q.fields[parts[0]], parts[1]
            target_ty = ent_types[q.ents[parts[0]]].get(parts[1]) if len(parts) == 2 else None
            q.written.add(parts[0])
        else:
            raise ValueError(f"write through non-entity {s[1]!r}")
        val = _eval(s[3], q, q.env, q.types, ent_types, fns, ovf)
        if s[2] in ("+=", "-="):
            val = _lin(target.get(key), val, 1 if s[2] == "+=" else -1)
        elif s[2] != "=":
            raise ValueError(f"unknown assignment {s[2]!r}")
        _check_range(ovf, q, val, target_ty)
        target[key] = val if len(parts) <= 2 else None
    elif t == "if":
        if sec is not None:
            return [r for truth, body in ((True, s[2]), (False, s[3])) for br in _sec_branch(s[1], truth, q) for r in _exec(body, br, ents, {}, {}, None, sec)]
        out: List[_Path] = []
        for truth, body in ((True, s[2]), (False, s[3])):
            for alt in _atoms(s[1], truth, q, q.env, q.types, ent_types, fns, ovf if truth else None):
                r = q.fork()
                r.rows += [(c, k, None) for c, k in alt]
                out += _exec(body, r, ents, ent_types, fns, ovf)
        return out
    elif t == "return":
        if sec is None:
            _eval(s[1], q, q.env, q.types, ent_types, fns, ovf)
    elif t != "outcome":
        raise ValueError(f"statement {t!r} is outside the Farkas fragment")
    return [q]


def _exec(
    body: List[Any],
    p: _Path,
    ents: Dict[str, Any],
    ent_types: Dict[str, Dict[str, str]],
    fns: Dict[str, Any],
    ovf: Any = None,
    sec: Any = None,
) -> List[_Path]:
    paths = [p]
    for s in body:
        paths = [r for q in paths for r in _step(s, q, ents, ent_types, fns, ovf, sec) if not r.dead]
        if len(paths) > MAX_CASES:
            raise ValueError("too many paths")
    return paths


def derive_cases(ir: Dict[str, Any], contract: str, entity: str, invariant: str) -> List[List[Tuple[Dict[str, int], int, Optional[str]]]]:
    """The Farkas cases for one obligation: entity invariant or `(contract, 'arithmetic', 'overflow')`.

    Rows are `(coeffs, rhs, callee)` for `sum(coeffs * vars) <= rhs`; `callee` names the function
    whose contract produced the row."""
    ents = {e["name"]: e for e in ir["entities"]}
    ent_types = {e["name"]: {f[0]: f[1] for f in e["fields"]} for e in ir["entities"]}
    fns = {f[0]: f for f in ir["functions"]}
    body = next(c for c in ir["contracts"] if c["name"] == contract)
    is_ovf = entity == "arithmetic" and invariant == "overflow"
    inv = None if is_ovf else dict(ents[entity]["invariants"])[invariant]
    p = _Path()
    for name, ty in body["params"]:
        p.env[name] = p.fresh(ty)
        p.types[name] = ty
    ovf: Optional[List[List[Tuple[Dict[str, int], int, Optional[str]]]]] = [] if is_ovf else None
    paths = _exec(body["body"], p, ents, ent_types, fns, ovf)
    if is_ovf:
        return ovf  # type: ignore[return-value]
    cases = []
    for q in paths:
        for b in sorted(x for x in q.written if q.ents[x] == entity):
            cases += [q.rows + [(c, k, None) for c, k in alt] for alt in _atoms(inv, False, q, q.fields[b], ent_types[entity], ent_types, {}, None)]
    if len(cases) > MAX_CASES:
        raise ValueError("too many cases")
    return cases


def check_ir_farkas(ir: Dict[str, Any], entry: Dict[str, Any]) -> Tuple[bool, str, List[str]]:
    """Check an `ir_farkas` witness against the cases derived from the IR; returns the callees used."""
    try:
        cases = derive_cases(ir, entry.get("contract"), entry.get("entity"), entry.get("invariant"))
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, StopIteration) as exc:
        return False, f"no Farkas cases derivable from the contract IR: {exc!r}", []
    lams = entry["witness"].get("cases")
    if not isinstance(lams, list) or len(lams) != len(cases):
        return False, f"ir_farkas needs {len(cases)} cases", []
    used = set()
    for i, (rows, lam) in enumerate(zip(cases, lams)):
        if not isinstance(lam, list) or len(lam) != len(rows) or any(type(x) is not int or x < 0 for x in lam):
            return False, f"ir_farkas case {i} needs {len(rows)} non-negative integer multipliers", []
        total: Dict[str, int] = {}
        rhs = 0
        for (coeffs, r, callee), m in zip(rows, lam):
            if m:
                rhs += m * r
                for v, c in coeffs.items():
                    total[v] = total.get(v, 0) + m * c
                if callee:
                    used.add(callee)
        if any(total.values()) or rhs >= 0:
            return False, f"ir_farkas case {i} is not a refutation", []
    return True, "ok", sorted(used)


def _gid(q: _Path, k: str) -> int:
    if k not in q.canon:
        q.nxt += 1
        q.canon[k] = q.nxt
    return q.canon[k]


def _union(q: _Path, a: str, b: str) -> None:
    ga, gb = _gid(q, a), _gid(q, b)
    if ga != gb:
        q.dead = q.dead or any({q.canon.get(x), q.canon.get(y)} == {ga, gb} for x, y in q.neqs)
        q.canon.update({k: ga for k, v in q.canon.items() if v == gb})


def _drop_key(q: _Path, k: str) -> None:
    q.canon.pop(k, None)
    q.neqs = {(a, b) for a, b in q.neqs if k not in (a, b)}


def _resolve_mask(q: _Path, e: Any, vs: List[str]) -> Optional[int]:
    if e[0] in ("name", "str") and e[1] in vs:
        return 1 << vs.index(e[1])
    k = _ir_path(e, {})
    return q.masks[k][1] if (k and k in q.masks and q.masks[k][0] == vs) else None


def _bind_val(q: _Path, key: str, e: Any) -> None:
    if key in q.masks:
        vs = q.masks[key][0]
        m = _resolve_mask(q, e, vs)
        q.masks[key] = (vs, m if m is not None else (1 << len(vs)) - 1)
    if (rk := _ir_path(e, {})) is not None:
        if key not in q.masks and rk in q.masks:
            q.masks[key] = q.masks[rk]
        _union(q, key, rk)


def _refine_atom(q: _Path, atom: Any) -> None:
    truth = True
    while atom[0] == "un" and atom[1] == "!":
        truth, atom = not truth, atom[2]
    if atom[0] == "bool" and type(atom[1]) is bool:
        q.dead = q.dead or (atom[1] != truth)
    elif atom[0] == "bin" and atom[1] in _FLIP and (op := (atom[1] if truth else _FLIP[atom[1]])) in ("==", "!="):
        lk, rk = _ir_path(atom[2], {}), _ir_path(atom[3], {})
        for k, val_e in ((lk, atom[3]), (rk, atom[2])):
            if k and k in q.masks and (m := _resolve_mask(q, val_e, q.masks[k][0])) is not None:
                vs, cur = q.masks[k]
                nxt = (cur & m) if op == "==" else (cur & ((1 << len(vs)) - 1 - m) if m.bit_count() == 1 else cur)
                q.masks[k], q.dead = (vs, nxt), q.dead or (nxt == 0)
        if lk and rk:
            if op == "==":
                _union(q, lk, rk)
            else:
                q.dead = q.dead or (_gid(q, lk) == _gid(q, rk))
                q.neqs.add((min(lk, rk), max(lk, rk)))


def _eval_pol(q: _Path, e: Any, rep: Dict[str, str]) -> Optional[bool]:
    t = e[0]
    if t == "bool" and type(e[1]) is bool:
        return e[1]
    if t == "un" and e[1] == "!":
        return None if (v := _eval_pol(q, e[2], rep)) is None else not v
    if t == "bin" and e[1] in ("&&", "||"):
        lv, rv = _eval_pol(q, e[2], rep), _eval_pol(q, e[3], rep)
        return (False if (lv is False or rv is False) else (True if (lv and rv) else None)) if e[1] == "&&" else (True if (lv or rv) else (False if (lv is False and rv is False) else None))
    if t == "bin" and e[1] in ("==", "!="):
        eq = e[1] == "=="
        lk, rk = _ir_path(e[2], rep), _ir_path(e[3], rep)
        for k, val_e in ((lk, e[3]), (rk, e[2])):
            if k and k in q.masks and val_e[0] in ("name", "str") and val_e[1] in q.masks[k][0]:
                vs, m = q.masks[k]
                bit = 1 << vs.index(val_e[1])
                res = True if m == bit else (False if (m & bit) == 0 else None)
                return res if eq else (None if res is None else not res)
        if lk and rk:
            if lk == rk or (lk in q.canon and q.canon.get(lk) == q.canon.get(rk)):
                return eq
            gl, gr = q.canon.get(lk), q.canon.get(rk)
            if (min(lk, rk), max(lk, rk)) in q.neqs or (gl is not None and gr is not None and any({q.canon.get(a), q.canon.get(b)} == {gl, gr} for a, b in q.neqs)):
                return not eq
            if lk in q.masks and rk in q.masks and q.masks[lk][0] == q.masks[rk][0] and (q.masks[lk][1] & q.masks[rk][1]) == 0:
                return not eq
    return None


def check_ir_sec(ir: Dict[str, Any], entry: Dict[str, Any], is_policy: bool) -> Tuple[bool, str]:
    ents = {e["name"]: e for e in ir["entities"]}
    con = next(c for c in ir["contracts"] if c["name"] == entry["contract"])
    if _has_other(con["body"]):
        return False, "contract contains unmodelled statements"
    p0 = _Path()
    for pn, pt in con["params"]:
        if (vs := _parse_enum(pt)) is not None:
            p0.masks[pn] = (vs, (1 << len(vs)) - 1)
    if not is_policy:
        en, fld = entry["entity"], entry["invariant"][len("transitions."):]
        allowed = {(a, b) for a, b in next(t for t in ents[en].get("transitions", []) if t[0] == fld)[1]}

        def hook(ev: str, q: _Path, path: str, rhs: Any) -> None:
            if ev == "pre" and "." in path and path.split(".", 1)[1] == fld and q.ents.get(path.split(".", 1)[0]) == en:
                if path not in q.masks:
                    raise ValueError(f"{en}.{fld} is not a bounded Enum")
                vs, pre = q.masks[path]
                if (tgt := _resolve_mask(q, rhs, vs)) is None:
                    raise ValueError(f"cannot resolve transition target for {path}")
                bad_edge = next(((vs[s], vs[d]) for s in range(len(vs)) if pre & (1 << s) for d in range(len(vs)) if (tgt & (1 << d)) and s != d and (vs[s], vs[d]) not in allowed), None)
                if bad_edge:
                    raise ValueError(f"disallowed transition {bad_edge[0]} -> {bad_edge[1]}")

        _exec(con["body"], p0, ents, {}, {}, None, hook)
    else:
        prins = {p[0]: p[1] for p in ir.get("principals", [])}
        pname = entry["invariant"][len("policy."):]
        pol = next(p for p in ir.get("policies", []) if p[0] == pname and p[1] == entry["entity"])
        actor = next((pn for pn, pt in con["params"] if pt in prins), None)
        if actor:
            for fn, ft in prins[dict(con["params"])[actor]]:
                if (vs := _parse_enum(ft)) is not None:
                    p0.masks[f"{actor}.{fn}"] = (vs, (1 << len(vs)) - 1)

        def chk(q: _Path, b: str) -> None:
            if not actor:
                raise ValueError(f"{pname}: policy requires a principal parameter")
            if _eval_pol(q, pol[3], {"actor": actor, "row": b}) is not True:
                raise ValueError(f"policy {pname} not proved for {b}")

        def hook(ev: str, q: _Path, a: str, b: Any) -> None:
            if ev == "construct" and b == pol[1]:
                chk(q, a)
            elif ev == "post" and "." in a and a.split(".", 1)[1] == pol[2] and q.ents.get(a.split(".", 1)[0]) == pol[1]:
                chk(q, a.split(".", 1)[0])

        end_paths = _exec(con["body"], p0, ents, {}, {}, None, hook)
        for q in (end_paths if pol[2] is None else []):
            for b, en in sorted(q.lookups.items()):
                if en == pol[1]:
                    chk(q, b)
    return True, "ok"


def _check_binding(ir: Any, system: Any, obligations: List[Any]) -> str:
    """Empty string when the obligations are bound to `ir`, else the reason they are not."""
    if not isinstance(ir, dict) or ir.get("schema") != IR_SCHEMA:
        return "missing or invalid contract_ir"
    if ir.get("system") != system:
        return "contract_ir system does not match certificate system"
    try:
        required, bindable, alt_req = _derive_obligations_full(ir)
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        return f"malformed contract_ir: {exc!r}"
    covered = set()
    for idx, e in enumerate(obligations):
        key = (e.get("contract"), e.get("entity"), e.get("invariant"))
        covered.add(key)
        if e.get("proof_tier") != TIER_Z3_ORACLE and key not in bindable:
            return f"obligation {idx} {'/'.join(map(str, key))} is not derivable from the contract IR"
    missing = sorted(required - covered)
    if missing:
        return f"certificate omits obligation {'/'.join(missing[0])} required by the contract IR"
    for k1, k2 in alt_req:
        if k1 not in covered and k2 not in covered:
            return f"certificate omits obligation {'/'.join(k1)} required by the contract IR"
    return ""


def build_proof_certificate(system_name: str, entries: List[Dict[str, Any]], contract_ir: Dict[str, Any]) -> Dict[str, Any]:
    cert_entries: List[Dict[str, Any]] = []
    counts = {TIER_CONSTRUCTION: 0, TIER_CERTIFICATE: 0, TIER_Z3_ORACLE: 0}
    for entry in entries:
        tier = str(entry.get("proof_tier", TIER_Z3_ORACLE))
        if tier in counts:
            counts[tier] += 1
        body = {
            "contract": entry["contract"],
            "entity": entry["entity"],
            "invariant": entry["invariant"],
            "formula": entry.get("formula", ""),
            "status": entry.get("status", "unsat"),
            "proof_tier": tier,
            "witness": entry.get("witness") or {"kind": "z3_oracle"},
            "assumes": sorted(entry.get("assumes") or []),
        }
        body["sha256"] = _canonical_hash(body)
        cert_entries.append(body)
    payload = {
        "schema": CERT_SCHEMA,
        "system": system_name,
        "contract_ir": contract_ir,
        "summary": {"total": len(cert_entries), **counts},
        "obligations": cert_entries,
    }
    payload["certificate_sha256"] = _canonical_hash({k: payload[k] for k in _ROOT_KEYS})
    return payload


def verify_proof_certificate(
    cert: Dict[str, Any], *, require_no_oracle: bool = False, expected_ir: Optional[Dict[str, Any]] = None
) -> CertificateCheckResult:
    """Check a certificate. `expected_ir`, when given, is the contract IR of the source it claims."""
    if not isinstance(cert, dict) or cert.get("schema") != CERT_SCHEMA:
        return CertificateCheckResult(False, "invalid certificate schema")
    expected_root = _canonical_hash({k: cert.get(k) for k in _ROOT_KEYS})
    if cert.get("certificate_sha256") != expected_root:
        return CertificateCheckResult(False, "certificate_sha256 digest mismatch")
    obligations = cert.get("obligations")
    if not isinstance(obligations, list) or not all(isinstance(e, dict) for e in obligations):
        return CertificateCheckResult(False, "missing or malformed obligations list")
    if expected_ir is not None and cert.get("contract_ir") != expected_ir:
        return CertificateCheckResult(False, "contract_ir does not match the source")
    unbound = _check_binding(cert.get("contract_ir"), cert.get("system"), obligations)
    if unbound:
        return CertificateCheckResult(False, unbound)
    counts = {TIER_CONSTRUCTION: 0, TIER_CERTIFICATE: 0, TIER_Z3_ORACLE: 0}
    checked = 0
    oracle_count = 0
    for idx, entry in enumerate(obligations):
        claimed_hash = entry.get("sha256")
        core = {k: entry.get(k) for k in ("contract", "entity", "invariant", "formula", "status", "proof_tier", "witness", "assumes")}
        if _canonical_hash(core) != claimed_hash:
            return CertificateCheckResult(False, f"obligation {idx} sha256 mismatch")
        tier = entry.get("proof_tier")
        if tier not in counts:
            return CertificateCheckResult(False, f"obligation {idx} invalid proof_tier {tier!r}")
        counts[tier] += 1
        witness = entry.get("witness")
        used: List[str] = []
        wkind = witness.get("kind") if isinstance(witness, dict) else None
        inv_name = str(entry.get("invariant", ""))
        if tier != TIER_Z3_ORACLE and entry.get("entity") == "arithmetic" and inv_name == "overflow" and wkind != "ir_farkas":
            return CertificateCheckResult(False, f"obligation {idx} invalid witness: overflow obligation requires ir_farkas witness")
        if tier != TIER_Z3_ORACLE and inv_name.startswith("transitions.") and wkind != "ir_transitions":
            return CertificateCheckResult(False, f"obligation {idx} invalid witness: transitions obligation requires ir_transitions witness")
        if tier != TIER_Z3_ORACLE and inv_name.startswith("policy.") and wkind != "ir_policy":
            return CertificateCheckResult(False, f"obligation {idx} invalid witness: policy obligation requires ir_policy witness")
        if wkind == "ir_farkas" and tier != TIER_Z3_ORACLE:
            ok, reason, used = check_ir_farkas(cert["contract_ir"], entry)
        elif wkind in ("ir_transitions", "ir_policy") and tier != TIER_Z3_ORACLE:
            try:
                ok, reason = check_ir_sec(cert["contract_ir"], entry, wkind == "ir_policy")
            except (KeyError, IndexError, TypeError, ValueError, StopIteration) as exc:
                ok, reason = False, f"{wkind}: {exc}"
        else:
            ok, reason = verify_witness(witness)
        if not ok:
            return CertificateCheckResult(False, f"obligation {idx} invalid witness: {reason}")
        if entry.get("assumes") != used:
            return CertificateCheckResult(False, f"obligation {idx} assumes {entry.get('assumes')!r}, but its witness uses {used!r}")
        for callee in used if require_no_oracle else []:
            if not any(e.get("contract") == callee and e.get("invariant") == "forge.ensures" and e.get("proof_tier") != TIER_Z3_ORACLE for e in obligations):
                return CertificateCheckResult(False, f"obligation {idx} assumes {callee}, whose ensures is not certified")
        if tier == TIER_Z3_ORACLE:
            oracle_count += 1
            if require_no_oracle:
                return CertificateCheckResult(False, f"obligation {idx} relies on z3_oracle")
        elif witness.get("kind") == "z3_oracle":
            return CertificateCheckResult(False, f"obligation {idx} claims {tier} with z3_oracle witness")
        checked += 1
    summary = cert.get("summary") or {}
    if summary.get("total") != len(obligations) or any(summary.get(k) != v for k, v in counts.items()):
        return CertificateCheckResult(False, "summary counts mismatch")
    return CertificateCheckResult(True, "ok", checked_count=checked, oracle_count=oracle_count)
