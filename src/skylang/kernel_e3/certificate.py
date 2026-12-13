"""Tier 2 zero-Z3 proof certificate builder and independent checker."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

CERT_SCHEMA = "skylang.proof_cert.v2"
IR_SCHEMA = "skylang.contract_ir.v1.5"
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
    d, g = w.get("derived"), w.get("goal")
    if not isinstance(d, dict) or not isinstance(g, dict):
        return False, "interval_bound missing derived or goal"
    dl, dh, gl, gh = d.get("lo"), d.get("hi"), g.get("lo"), g.get("hi")
    if dl is not None and dh is not None and int(dl) > int(dh):
        return False, "interval_bound empty derived interval"
    if gl is not None and (dl is None or int(dl) < int(gl)):
        return False, "interval_bound lower bound fails goal"
    return (False, "interval_bound upper bound fails goal") if (gh is not None and (dh is None or int(dh) > int(gh))) else (True, "ok")


def _eval_iv_tree(node: Any, env: Dict[str, Any]) -> Tuple[int, int]:
    if not isinstance(node, list) or not node:
        raise ValueError("malformed interval_eval node")
    tag = node[0]
    if tag == "const":
        return int(node[1]), int(node[1])
    if tag == "var":
        lo, hi = int(env[str(node[1])][0]), int(env[str(node[1])][1])
        if lo > hi:
            raise ValueError("empty env interval")
        return lo, hi
    (al, ah), (bl, bh) = _eval_iv_tree(node[1], env), _eval_iv_tree(node[2], env)
    if tag in ("+", "-"):
        return (al + bl, ah + bh) if tag == "+" else (al - bh, ah - bl)
    if tag in ("*", "/"):
        if tag == "/" and bl <= 0:
            raise ValueError("interval_eval divisor must be strictly positive")
        vals = (al * bl, al * bh, ah * bl, ah * bh) if tag == "*" else (al // bl, al // bh, ah // bl, ah // bh)
        return min(vals), max(vals)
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
        vn, fv, d = str(goal["le_var"]), str(goal["numerator_factor_var"]), int(goal["divisor"])
        if not (isinstance(expr, list) and len(expr) == 3 and expr[0] == "/" and expr[2] == ["const", d] and isinstance(expr[1], list) and len(expr[1]) == 3 and expr[1][0] == "*"):
            return False, "interval_eval scaled-ratio shape mismatch"
        vl, (fl, fh) = _eval_iv_tree(["var", vn], env)[0], _eval_iv_tree(["var", fv], env)
        return (False, "interval_eval scaled-ratio bounds fail") if (vl < 0 or fl < 0 or fh > d or d <= 0) else (True, "ok")
    if goal.get("div_positive") and lo < 1:
        return False, "interval_eval divisor not strictly positive"
    if goal.get("lo") is not None and lo < int(goal["lo"]):
        return False, f"interval_eval lower bound {lo} < {goal['lo']}"
    return (False, f"interval_eval upper bound {hi} > {goal['hi']}") if (goal.get("hi") is not None and hi > int(goal["hi"])) else (True, "ok")


def _verify_finite_state(w: Dict[str, Any]) -> Tuple[bool, str]:
    allowed, checked = w.get("allowed_edges"), w.get("checked_edges")
    if not isinstance(allowed, list) or not isinstance(checked, list) or not checked:
        return False, "finite_state missing allowed_edges or checked_edges"
    aset = {(str(e[0]), str(e[1])) for e in allowed if isinstance(e, (list, tuple)) and len(e) == 2}
    for edge in checked:
        if not isinstance(edge, (list, tuple)) or len(edge) != 2:
            return False, "finite_state malformed checked edge"
        if str(edge[0]) != str(edge[1]) and (str(edge[0]), str(edge[1])) not in aset:
            return False, f"finite_state disallowed transition {str(edge[0])!r} -> {str(edge[1])!r}"
    return True, "ok"


_IR_WHOLE_ONLY = frozenset({"ir_farkas", "ir_transitions", "ir_policy", "ir_non_vacuity"})


def verify_witness(witness: Dict[str, Any]) -> Tuple[bool, str]:
    if not isinstance(witness, dict):
        return False, "witness must be a dict"
    kind = witness.get("kind")
    if kind == "interval_bound":
        return _verify_interval_bound(witness)
    if kind == "difference_bound":
        d, m = witness.get("diff_lo"), witness.get("goal_min", 0)
        return (True, "ok") if d is not None and int(d) >= int(m) else (False, "difference_bound lower bound insufficient")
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
    if kind in ("congruence_case", "case_split"):
        field = "cases" if kind == "congruence_case" else "branches"
        items = witness.get(field)
        if not isinstance(items, list) or not items:
            return False, f"{kind} missing {field}"
        for idx, item in enumerate(items):
            if kind == "congruence_case" and (not isinstance(item, dict) or not str(item.get("guard", ""))):
                return False, f"congruence_case {idx} missing guard"
            ok, reason = verify_witness(item["witness"] if kind == "congruence_case" else item)
            if not ok:
                return False, f"{kind} {'branch ' if kind == 'case_split' else ''}{idx}: {reason}"
        return True, "ok"
    if kind == "z3_oracle":
        return True, "z3_oracle"
    if kind in _IR_WHOLE_ONLY:
        return False, f"{kind} is checked only as a whole obligation's witness"
    return False, f"unknown witness kind {kind!r}"


Key = Tuple[str, str, str]


def _has_other(node: Any) -> bool:
    return node == ["other"] or (isinstance(node, list) and any(_has_other(x) for x in node))


def _derive_obligations_full(ir: Dict[str, Any]) -> Tuple[set, set, List[Tuple[Key, Key]]]:
    """Obligations implied by a contract IR (docs/E3_CONTRACT_IR_V1.md): `(required, bindable, alt_req)`."""
    invs = {e["name"]: [(i[0], i[2] if len(i) > 2 else None) for i in e["invariants"]] for e in ir["entities"]}
    trans_f = {e["name"]: {t[0] for t in e.get("transitions", [])} for e in ir["entities"]}
    pols = ir.get("policies", [])
    refs = [r[0] for r in ir.get("refinements", [])]
    required: set = set()
    bindable: set = set()
    alt_req: List[Tuple[Key, Key]] = []
    for c in ir["contracts"]:
        ents, lu_b, bound, looked_up, written, constructed, updated, mutated, updated_fields = {}, set(), set(), set(), set(), set(), set(), set(), set()
        closed = _has_other(c["body"])

        def walk(body: List[Any]) -> None:
            nonlocal closed
            for s in body:
                if s[0] in ("lookup", "construct"):
                    closed = closed or s[2] not in invs
                    ents.setdefault(s[1], set()).add(s[2])
                    bound.add(s[2])
                    if s[0] == "lookup":
                        lu_b.add(s[1]); looked_up.add(s[2])
                    else:
                        written.add(s[2]); constructed.add(s[2])
                elif s[0] == "assign" and "." in s[1]:
                    root, fld = s[1].split(".", 1)
                    if root in ents:
                        written.update(ents[root])
                        if root in lu_b:
                            updated.update(ents[root])
                            updated_fields.update((e, fld) for e in ents[root])
                        mutated.update((e, fld) for e in ents[root])
                    else:
                        closed = True
                elif s[0] == "if":
                    walk(s[2]); walk(s[3])

        walk(c["body"])
        cn = c["name"]
        for ent in written:
            required.update((cn, ent, inv) for inv, sc in invs.get(ent, [])
                            if sc is None or (sc == "create" and ent in constructed) or (sc == "update" and ent in updated))
        required.update((cn, cn, f"ensures.{i}") for i in range(len(c.get("ensures", []))))
        for ent, fld in mutated:
            if fld in trans_f.get(ent, ()):
                required.add((cn, ent, f"transitions.{fld}"))
        for pn, pe, pf, _, *pa in pols:
            act = pa[0] if pa else None
            trig = (pe in constructed if act == "create" else pe in looked_up if act == "read"
                    else ((pe, pf) in updated_fields if pf else pe in updated) if act == "update"
                    else (pe in constructed or (pf is None and pe in bound) or (pf is not None and (pe, pf) in mutated)))
            if trig:
                alt_req.append(((cn, pe, f"policy.{pn}"), (cn, "arithmetic", f"policy.{pn}")))
        if not closed:
            for ent in bound:
                bindable.update((cn, ent, inv) for inv, sc in invs[ent] if sc is None)
                bindable.update((cn, ent, f"transitions.{f}") for f in trans_f.get(ent, ()))
                bindable.update((cn, ent, f"refine.{r}") for r in refs)
            for pn, pe, *_ in pols:
                if pe in bound:
                    bindable.update(((cn, pe, f"policy.{pn}"), (cn, "arithmetic", f"policy.{pn}")))
            bindable.update((cn, cn, f"refine.{r}") for r in refs)
            bindable.add((cn, "arithmetic", "overflow"))
    sys_name = ir["system"]
    bindable.update((sys_name, ent["name"], "non_vacuity.entity") for ent in ir["entities"])
    bindable.update((sys_name, rel[1], f"non_vacuity.relation.{rel[0]}") for rel in ir.get("relations", []) if len(rel) <= 4)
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
_BUILTIN_TYPES = {"UUID.generate": (0, "UUID"), "Clock.now": (0, "Timestamp"), "str.len": (1, "Int"),
                  "str.contains": (2, "Bool"), "Duration.seconds": (1, "Int"), "Duration.minutes": (1, "Int"),
                  "Duration.hours": (1, "Int"), "Duration.days": (1, "Int")}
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
        self.n = self.nxt = 0
        self.dead = False

    def fork(self) -> "_Path":
        q = _Path()
        q.env, q.types, q.ents, q.rows, q.written = dict(self.env), dict(self.types), dict(self.ents), list(self.rows), set(self.written)
        q.fields = {b: dict(f) for b, f in self.fields.items()}
        q.lookups, q.masks, q.canon, q.neqs, q.n, q.nxt, q.dead = dict(self.lookups), dict(self.masks), dict(self.canon), set(self.neqs), self.n, self.nxt, self.dead
        return q

    def fresh(self, ty: str, tag: Optional[str] = None) -> Any:
        bounds = _BOUNDS.get(ty.split("(")[0])
        if bounds is None:
            return None
        self.n += 1
        v = f"v{self.n}"
        self.rows += [({v: -1}, -bounds[0], tag), ({v: 1}, bounds[1], tag)]
        return {v: 1}

    def assume(self, e: Any, sc: Dict[str, Any], tsc: Dict[str, Optional[str]], ctx: Any, tag: Optional[str] = None, ovf: Any = None) -> None:
        alts = _atoms(e, True, self, sc, tsc, ctx, ovf)
        self.dead = self.dead or not alts
        if len(alts) == 1:
            self.rows += [(c, r, tag) for c, r in alts[0]]


def _type_of(e: Any, p: _Path, tsc: Dict[str, Optional[str]], ctx: Any) -> Optional[str]:
    _ents, ent_types, fns = ctx
    t = e[0]
    if t == "int" and type(e[1]) is int:
        return "Int"
    if t == "dec" and isinstance(e[1], str) and re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", e[1]):
        return "Currency"
    if t in ("str", "none"):
        return "String" if t == "str" else "Optional<None>"
    if t == "bool" and type(e[1]) is bool:
        return "Bool"
    if t == "name":
        return tsc.get(e[1])
    if t == "field" and e[1][0] == "name" and e[1][1] in p.ents:
        return ent_types[p.ents[e[1][1]]].get(e[2])
    if t == "un":
        return "Bool" if e[1] == "!" else (_type_of(e[2], p, tsc, ctx) if e[1] == "-" else None)
    if t == "bin":
        op = e[1]
        if op in ("&&", "||") or op in _FLIP:
            return "Bool"
        if op in ("+", "-", "*", "/"):
            lt, rt = _type_of(e[2], p, tsc, ctx), _type_of(e[3], p, tsc, ctx)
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
            if {lt, rt} <= _COUNT_TYPES:
                return "Quantity" if "Quantity" in (lt, rt) else "Int"
            return "Currency" if op == "*" and {lt, rt} in ({"Currency", "Int"}, {"Currency", "Quantity"}) else None
        return None
    if t == "call":
        name, args = e[1], e[2]
        if name in fns and len(args) == len(fns[name][1]):
            return fns[name][2]
        b = _BUILTIN_TYPES.get(name)
        return b[1] if b is not None and len(args) == b[0] else None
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
    ovf += [p.rows + [(d, lo - 1 - k, None)], p.rows + [(neg, k - hi - 1, None)]]
    if len(ovf) > MAX_CASES:
        raise ValueError("too many cases")


def _dec_minor(s: Any) -> Optional[int]:
    if not isinstance(s, str) or not re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", s):
        return None
    m = Fraction(s) * 100
    return int(m) if m.denominator == 1 else None


def _eval(e: Any, p: _Path, sc: Dict[str, Any], tsc: Dict[str, Optional[str]], ctx: Any, ovf: Any = None) -> Any:
    ents, ent_types, fns = ctx
    t = e[0]
    if t == "int" and type(e[1]) is int:
        return {"": e[1]} if e[1] else {}
    if t == "dec":
        m = _dec_minor(e[1])
        return ({"": m} if m else {}) if m is not None else None
    if t == "name":
        return sc.get(e[1])
    if t == "field":
        if e[1][0] == "name" and e[1][1] in p.fields:
            return p.fields[e[1][1]].get(e[2])
        if ovf is not None:
            _eval(e[1], p, sc, tsc, ctx, ovf)
        return None
    if t == "un" and e[1] == "-":
        res = _lin({}, _eval(e[2], p, sc, tsc, ctx, ovf), -1)
        _check_range(ovf, p, res, _type_of(e, p, tsc, ctx))
        return res
    if t == "bin" and e[1] in ("+", "-", "*", "/"):
        a, b = _eval(e[2], p, sc, tsc, ctx, ovf), _eval(e[3], p, sc, tsc, ctx, ovf)
        res = _lin(a, b, 1 if e[1] == "+" else -1) if e[1] in ("+", "-") else None
        if e[1] == "*":
            for x, y in ((a, b), (b, a)):
                if x is not None and y is not None and set(x) <= {""}:
                    res = _lin({}, y, x.get("", 0))
                    break
        _check_range(ovf, p, res, _type_of(e, p, tsc, ctx))
        return res
    if t == "call":
        args = [_eval(a, p, sc, tsc, ctx, ovf) for a in e[2]]
        sig = fns.get(e[1])
        if sig is None or len(sig[1]) != len(args):
            return None
        res = p.fresh(sig[2], e[1])
        csc = {name: a for (name, _), a in zip(sig[1], args)}
        csc["result"] = res
        ctsc: Dict[str, Optional[str]] = {name: ty for name, ty in sig[1]}
        ctsc["result"] = sig[2]
        for ens in sig[4]:
            p.assume(ens, csc, ctsc, (ents, ent_types, {}), e[1], None)
        return res
    return None


def _atoms(e: Any, truth: bool, p: _Path, sc: Dict[str, Any], tsc: Dict[str, Optional[str]], ctx: Any, ovf: Any = None) -> List[List[Tuple[Dict[str, int], int]]]:
    t = e[0]
    if t == "bool" and type(e[1]) is bool:
        return [[]] if e[1] == truth else []
    if t == "un" and e[1] == "!":
        return _atoms(e[2], not truth, p, sc, tsc, ctx, ovf)
    if t == "bin" and e[1] in ("&&", "||"):
        a, b = _atoms(e[2], truth, p, sc, tsc, ctx, ovf), _atoms(e[3], truth, p, sc, tsc, ctx, ovf)
        out = [x + y for x in a for y in b] if (e[1] == "&&") == truth else a + b
        if len(out) > MAX_CASES:
            raise ValueError("too many cases")
        return out
    if t == "bin" and e[1] in _FLIP:
        d = _lin(_eval(e[2], p, sc, tsc, ctx, ovf), _eval(e[3], p, sc, tsc, ctx, ovf), -1)
        if d is None:
            return [[]]
        k = d.pop("", 0)
        neg = {v: -c for v, c in d.items()}
        le, ge, lt, gt = (d, -k), (neg, k), (d, -k - 1), (neg, k - 1)
        return {"<=": [[le]], ">=": [[ge]], "<": [[lt]], ">": [[gt]], "==": [[le, ge]], "!=": [[lt], [gt]]}[e[1] if truth else _FLIP[e[1]]]
    if ovf is not None:
        _eval(e, p, sc, tsc, ctx, ovf)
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


def _step(s: Any, q: _Path, ctx: Any, ovf: Any = None, sec: Any = None) -> List[_Path]:
    ents, ent_types, _fns = ctx
    t = s[0]
    if t in ("lookup", "construct"):
        if sec is None and s[1] in q.ents:
            raise ValueError(f"binding {s[1]!r} rebound on one path")
        if sec is None and t == "lookup":
            _eval(s[3], q, q.env, q.types, ctx, ovf)
        q.ents[s[1]] = s[2]
        if sec is not None:
            b, en = s[1], s[2]
            q.lookups[b] = en if t == "lookup" else q.lookups.pop(b, "")
            if t == "construct":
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
            for inv in ents[s[2]]["invariants"]:
                if len(inv) <= 2:
                    q.assume(inv[1], q.fields[s[1]], ent_types[s[2]], (ents, ent_types, {}), None, ovf)
        else:
            given = {}
            for f, x in s[3]:
                v = _eval(x, q, q.env, q.types, ctx, ovf)
                _check_range(ovf, q, v, ent_types[s[2]].get(f))
                given[f] = v
            q.fields[s[1]] = {f: given.get(f) for f, _ty in ents[s[2]]["fields"]}
            q.written.add(s[1])
    elif t == "ensure":
        if sec is not None:
            return _sec_branch(s[1], True, q)
        q.assume(s[1], q.env, q.types, ctx, None, ovf)
    elif t == "let":
        if sec is not None:
            _drop_key(q, s[1])
            _bind_val(q, s[1], s[3])
            return [q]
        v = _eval(s[3], q, q.env, q.types, ctx, ovf)
        bound_ty = s[2] if s[2] is not None else _type_of(s[3], q, q.types, ctx)
        _check_range(ovf, q, v, bound_ty)
        q.env[s[1]], q.types[s[1]] = v, bound_ty
    elif t == "assign":
        if sec is not None:
            if s[2] == "=":
                sec("pre", q, s[1], s[3])
                _drop_key(q, s[1])
                _bind_val(q, s[1], s[3])
            else:
                _drop_key(q, s[1])
            if "." in s[1]:
                q.written.add(s[1].split(".", 1)[0])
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
        val = _eval(s[3], q, q.env, q.types, ctx, ovf)
        if s[2] in ("+=", "-="):
            val = _lin(target.get(key), val, 1 if s[2] == "+=" else -1)
        elif s[2] != "=":
            raise ValueError(f"unknown assignment {s[2]!r}")
        _check_range(ovf, q, val, target_ty)
        target[key] = val if len(parts) <= 2 else None
    elif t == "if":
        if sec is not None:
            return [r for truth, body in ((True, s[2]), (False, s[3])) for br in _sec_branch(s[1], truth, q) for r in _exec(body, br, ctx, None, sec)]
        out: List[_Path] = []
        for truth, body in ((True, s[2]), (False, s[3])):
            for alt in _atoms(s[1], truth, q, q.env, q.types, ctx, ovf if truth else None):
                r = q.fork()
                r.rows += [(c, k, None) for c, k in alt]
                out += _exec(body, r, ctx, ovf)
        return out
    elif t == "return":
        if sec is None:
            _eval(s[1], q, q.env, q.types, ctx, ovf)
    elif t != "outcome":
        raise ValueError(f"statement {t!r} is outside the Farkas fragment")
    return [q]


def _exec(body: List[Any], p: _Path, ctx: Any, ovf: Any = None, sec: Any = None) -> List[_Path]:
    paths = [p]
    for s in body:
        paths = [r for q in paths for r in _step(s, q, ctx, ovf, sec) if not r.dead]
        if len(paths) > MAX_CASES:
            raise ValueError("too many paths")
    return paths


def derive_cases(ir: Dict[str, Any], contract: str, entity: str, invariant: str) -> List[List[Tuple[Dict[str, int], int, Optional[str]]]]:
    """The Farkas cases for one obligation: entity invariant or `(contract, 'arithmetic', 'overflow')`."""
    ents = {e["name"]: e for e in ir["entities"]}
    ent_types = {e["name"]: {f[0]: f[1] for f in e["fields"]} for e in ir["entities"]}
    ctx = (ents, ent_types, {f[0]: f for f in ir["functions"]})
    body = next(c for c in ir["contracts"] if c["name"] == contract)
    is_ovf = entity == "arithmetic" and invariant == "overflow"
    inv = None if is_ovf else {i[0]: i[1] for i in ents[entity]["invariants"] if len(i) <= 2}[invariant]
    p = _Path()
    for name, ty in body["params"]:
        p.env[name], p.types[name] = p.fresh(ty), ty
    ovf: Optional[List[List[Tuple[Dict[str, int], int, Optional[str]]]]] = [] if is_ovf else None
    paths = _exec(body["body"], p, ctx, ovf)
    if is_ovf:
        return ovf  # type: ignore[return-value]
    cases = []
    for q in paths:
        for b in sorted(x for x in q.written if q.ents[x] == entity):
            cases += [q.rows + [(c, k, None) for c, k in alt] for alt in _atoms(inv, False, q, q.fields[b], ent_types[entity], (ents, ent_types, {}), None)]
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
        q.masks.setdefault(key, q.masks[rk]) if rk in q.masks else None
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
        eq, lk, rk = e[1] == "==", _ir_path(e[2], rep), _ir_path(e[3], rep)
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
            if (min(lk, rk), max(lk, rk)) in q.neqs or (gl is not None and gr is not None and any({q.canon.get(a), q.canon.get(b)} == {gl, gr} for a, b in q.neqs)) or (lk in q.masks and rk in q.masks and q.masks[lk][0] == q.masks[rk][0] and (q.masks[lk][1] & q.masks[rk][1]) == 0):
                return not eq
    return None


def check_ir_sec(ir: Dict[str, Any], entry: Dict[str, Any], is_policy: bool) -> Tuple[bool, str]:
    ents, con = {e["name"]: e for e in ir["entities"]}, next(c for c in ir["contracts"] if c["name"] == entry["contract"])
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
                if (bad_e := next(((vs[s], vs[d]) for s in range(len(vs)) if pre & (1 << s) for d in range(len(vs)) if (tgt & (1 << d)) and s != d and (vs[s], vs[d]) not in allowed), None)):
                    raise ValueError(f"disallowed transition {bad_e[0]} -> {bad_e[1]}")

        _exec(con["body"], p0, (ents, {}, {}), None, hook)
    else:
        prins, pname = {p[0]: p[1] for p in ir.get("principals", [])}, entry["invariant"][len("policy."):]
        pol = next(p for p in ir.get("policies", []) if p[0] == pname and p[1] == entry["entity"])
        act = pol[4] if len(pol) > 4 else None
        actor = next((pn for pn, pt in con["params"] if pt in prins), None)
        for fn, ft in (prins[dict(con["params"])[actor]] if actor else []):
            if (vs := _parse_enum(ft)) is not None:
                p0.masks[f"{actor}.{fn}"] = (vs, (1 << len(vs)) - 1)

        def chk(q: _Path, b: str) -> None:
            if not actor:
                raise ValueError(f"{pname}: policy requires a principal parameter")
            if _eval_pol(q, pol[3], {"actor": actor, "row": b}) is not True:
                raise ValueError(f"policy {pname} not proved for {b}")

        def hook(ev: str, q: _Path, a: str, b: Any) -> None:
            if (ev == "construct" and b == pol[1] and act in (None, "create")) or (
                ev == "post" and "." in a and a.split(".", 1)[1] == pol[2] and q.ents.get(a.split(".", 1)[0]) == pol[1]
                and (act is None or (act == "update" and a.split(".", 1)[0] in q.lookups))
            ):
                chk(q, a if ev == "construct" else a.split(".", 1)[0])

        end = _exec(con["body"], p0, (ents, {}, {}), None, hook)
        for q in (end if pol[2] is None and act in (None, "read", "update") else []):
            for b, en in sorted(q.lookups.items()):
                if en == pol[1] and (act != "update" or b in q.written):
                    chk(q, b)
    return True, "ok"


_INT_OPS = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a // b,
            "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def _ground_eval(e: Any, fields: Dict[str, Any], objs: Dict[str, Any], enums: set) -> Any:
    t = e[0]
    if t in ("str", "none") or (t == "int" and type(e[1]) is int) or (t == "bool" and type(e[1]) is bool):
        return None if t == "none" else e[1]
    if t == "dec":
        if (m := _dec_minor(e[1])) is not None:
            return m
        raise ValueError(f"non-minor decimal {e[1]!r}")
    if t == "name" and isinstance(e[1], str) and (e[1] in fields or e[1] in objs or e[1] in enums):
        return fields[e[1]] if e[1] in fields else (objs[e[1]] if e[1] in objs else e[1])
    if t == "field":
        b = e[1]
        v = objs[b[1]] if isinstance(b, list) and len(b) > 1 and b[0] == "name" and isinstance(b[1], str) and b[1] in objs else _ground_eval(b, fields, objs, enums)
        fld = e[2]
        if fld in ("isSome", "isNone"):
            return (v is not None) if fld == "isSome" else (v is None)
        if (fld == "length" and isinstance(v, list)) or (isinstance(v, dict) and fld in v):
            return len(v) if fld == "length" and isinstance(v, list) else v[fld]
    elif t == "un":
        v = _ground_eval(e[2], fields, objs, enums)
        if (e[1] == "!" and type(v) is bool) or (e[1] == "-" and type(v) is int):
            return (not v) if e[1] == "!" else -v
    elif t == "bin":
        op, lv = e[1], _ground_eval(e[2], fields, objs, enums)
        if op in ("&&", "||"):
            if type(lv) is not bool:
                raise ValueError(f"expected bool in {op}")
            if (op == "&&" and not lv) or (op == "||" and lv):
                return lv
            rv = _ground_eval(e[3], fields, objs, enums)
            if type(rv) is bool:
                return rv
        else:
            rv = _ground_eval(e[3], fields, objs, enums)
            if op in _INT_OPS and type(lv) is int and type(rv) is int and not (op == "/" and rv == 0):
                return _INT_OPS[op](lv, rv)
            if op in ("==", "!="):
                eq = (lv is None and rv is None) if (lv is None or rv is None) else (lv == rv if type(lv) is type(rv) and type(lv) in (int, str, bool) else None)
                if eq is not None:
                    return eq if op == "==" else not eq
    raise ValueError(f"bad expression {e!r}")


def _check_val(val: Any, ty: str, refs: Dict[str, Any], enums: set, depth: int = 0) -> None:
    if depth > 8:
        raise ValueError(f"cyclic refinement {ty!r}")
    if ty in refs:
        base_ty, pred = refs[ty]
        _check_val(val, base_ty, refs, enums, depth + 1)
        if _ground_eval(pred, {"self": val}, {}, enums) is not True:
            raise ValueError(f"refinement {ty} failed")
        return
    if ty.startswith("Optional<") and ty.endswith(">"):
        if val is not None:
            _check_val(val, ty[9:-1].strip(), refs, enums, depth + 1)
        return
    base = ty.split("(")[0].split("<")[0].strip()
    if base in _BOUNDS:
        lo, hi = _BOUNDS[base]
        if type(val) is not int or not (lo <= val <= hi):
            raise ValueError(f"{ty} expects int in [{lo}, {hi}]")
    elif base == "Enum":
        vs = _parse_enum(ty)
        if not vs or not isinstance(val, str) or val not in vs:
            raise ValueError(f"{ty} invalid enum value")
    elif base == "List":
        if not isinstance(val, list) or val:
            raise ValueError(f"{ty} expects empty list")
    elif not ((base in ("Bool", "Boolean") and type(val) is bool) or (base in ("String", "UUID", "Ref", "ref", "Email") and isinstance(val, str))):
        raise ValueError(f"invalid value for field type {ty!r}")


def check_ir_non_vacuity(ir: Dict[str, Any], entry: Dict[str, Any]) -> Tuple[bool, str]:
    """Check an `ir_non_vacuity` concrete row witness against entity/relation predicates in `ir`."""
    if entry.get("contract") != ir.get("system"):
        return False, "ir_non_vacuity contract must match system"
    rows = entry.get("witness", {}).get("rows")
    if not isinstance(rows, dict):
        return False, "ir_non_vacuity missing rows map"
    ents = {e["name"]: e for e in ir.get("entities", [])}
    refs = {r[0]: (r[1], r[2]) for r in ir.get("refinements", [])}
    enums = {v for e in ents.values() for _, fty in e["fields"] for v in (_parse_enum(fty) or [])} | {
        v for _, (rty, _) in refs.items() for v in (_parse_enum(rty) or [])
    }

    def check_row(ename: str, rdata: Any) -> None:
        if ename not in ents or not isinstance(rdata, dict):
            raise ValueError(f"invalid row for entity {ename!r}")
        for fname, fty in ents[ename]["fields"]:
            if fname not in rdata:
                raise ValueError(f"{ename} missing field {fname!r}")
            _check_val(rdata[fname], fty, refs, enums)
        for inv in ents[ename]["invariants"]:
            if len(inv) <= 2 and _ground_eval(inv[1], rdata, {}, enums) is not True:
                raise ValueError(f"entity {ename} invariant {inv[0]} failed")

    try:
        inv, target_ent = str(entry.get("invariant", "")), str(entry.get("entity", ""))
        if inv == "non_vacuity.entity":
            check_row(target_ent, rows.get("row"))
        elif inv.startswith("non_vacuity.relation."):
            rname = inv[len("non_vacuity.relation."):]
            rel = next((r for r in ir.get("relations", []) if r[0] == rname and r[1] == target_ent and len(r) <= 4), None)
            if rel is None:
                raise ValueError(f"unknown relation {target_ent}.{rname}")
            src = rows.get("row")
            check_row(target_ent, src)
            objs = {"row": src}
            for fk, tent in rel[2]:
                tgt = rows.get(fk)
                check_row(tent, tgt)
                if src.get(fk) is None or src.get(fk) != tgt.get("id"):  # type: ignore[union-attr]
                    raise ValueError(f"foreign key link {fk} mismatch")
                objs[fk] = tgt
            if _ground_eval(rel[3], src, objs, enums) is not True:  # type: ignore[arg-type]
                raise ValueError(f"relation {rname} predicate failed")
        else:
            raise ValueError(f"unknown non_vacuity obligation {inv!r}")
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as exc:
        return False, str(exc)
    return True, "ok"


def _check_binding(ir: Any, system: Any, obligations: List[Any]) -> str:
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
    if (missing := sorted(required - covered)):
        return f"certificate omits obligation {'/'.join(missing[0])} required by the contract IR"
    for k1, k2 in alt_req:
        if k1 not in covered and k2 not in covered:
            return f"certificate omits obligation {'/'.join(k1)} required by the contract IR"
    return ""


def build_proof_certificate(system_name: str, entries: List[Dict[str, Any]], contract_ir: Dict[str, Any]) -> Dict[str, Any]:
    cert_entries, counts = [], {TIER_CONSTRUCTION: 0, TIER_CERTIFICATE: 0, TIER_Z3_ORACLE: 0}
    for entry in entries:
        tier = str(entry.get("proof_tier", TIER_Z3_ORACLE))
        counts[tier] = counts.get(tier, 0) + (tier in counts)
        body = {"contract": entry["contract"], "entity": entry["entity"], "invariant": entry["invariant"],
                "formula": entry.get("formula", ""), "status": entry.get("status", "unsat"), "proof_tier": tier,
                "witness": entry.get("witness") or {"kind": "z3_oracle"}, "assumes": sorted(entry.get("assumes") or [])}
        body["sha256"] = _canonical_hash(body)
        cert_entries.append(body)
    payload = {"schema": CERT_SCHEMA, "system": system_name, "contract_ir": contract_ir,
               "summary": {"total": len(cert_entries), **counts}, "obligations": cert_entries}
    payload["certificate_sha256"] = _canonical_hash({k: payload[k] for k in _ROOT_KEYS})
    return payload


def verify_proof_certificate(cert: Dict[str, Any], *, require_no_oracle: bool = False, expected_ir: Optional[Dict[str, Any]] = None) -> CertificateCheckResult:
    """Check a certificate. `expected_ir`, when given, is the contract IR of the source it claims."""
    if not isinstance(cert, dict) or cert.get("schema") != CERT_SCHEMA:
        return CertificateCheckResult(False, "invalid certificate schema")
    if cert.get("certificate_sha256") != _canonical_hash({k: cert.get(k) for k in _ROOT_KEYS}):
        return CertificateCheckResult(False, "certificate_sha256 digest mismatch")
    obligations = cert.get("obligations")
    if not isinstance(obligations, list) or not all(isinstance(e, dict) for e in obligations):
        return CertificateCheckResult(False, "missing or malformed obligations list")
    if expected_ir is not None and cert.get("contract_ir") != expected_ir:
        return CertificateCheckResult(False, "contract_ir does not match the source")
    if (unbound := _check_binding(cert.get("contract_ir"), cert.get("system"), obligations)):
        return CertificateCheckResult(False, unbound)
    counts, checked, oracle_count = {TIER_CONSTRUCTION: 0, TIER_CERTIFICATE: 0, TIER_Z3_ORACLE: 0}, 0, 0
    for idx, entry in enumerate(obligations):
        core = {k: entry.get(k) for k in ("contract", "entity", "invariant", "formula", "status", "proof_tier", "witness", "assumes")}
        if _canonical_hash(core) != entry.get("sha256"):
            return CertificateCheckResult(False, f"obligation {idx} sha256 mismatch")
        tier = entry.get("proof_tier")
        if tier not in counts:
            return CertificateCheckResult(False, f"obligation {idx} invalid proof_tier {tier!r}")
        counts[tier] += 1
        witness, used = entry.get("witness"), []
        wkind = witness.get("kind") if isinstance(witness, dict) else None
        inv_name = str(entry.get("invariant", ""))
        req_kind = ("ir_farkas" if entry.get("entity") == "arithmetic" and inv_name == "overflow"
                    else next((w for p, w in (("transitions.", "ir_transitions"), ("policy.", "ir_policy"), ("non_vacuity.", "ir_non_vacuity")) if inv_name.startswith(p)), None))
        if tier != TIER_Z3_ORACLE and req_kind and wkind != req_kind:
            return CertificateCheckResult(False, f"obligation {idx} invalid witness: {req_kind.removeprefix('ir_')} obligation requires {req_kind} witness")
        if tier != TIER_Z3_ORACLE and wkind in _IR_WHOLE_ONLY:
            try:
                if wkind == "ir_farkas":
                    ok, reason, used = check_ir_farkas(cert["contract_ir"], entry)
                else:
                    ok, reason = check_ir_non_vacuity(cert["contract_ir"], entry) if wkind == "ir_non_vacuity" else check_ir_sec(cert["contract_ir"], entry, wkind == "ir_policy")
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
