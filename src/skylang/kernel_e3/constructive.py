"""Tier 1 zero-Z3 constructive interval, difference-bound, and refinement checker."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from skylang.kernel_e3.certificate import MAX_CASES, TIER_CONSTRUCTION, TIER_REQUIRES_Z3, build_proof_certificate, check_ir_non_vacuity
from skylang.loom.ast import nodes as ast
from skylang.loom.ir.contract_ir import contract_ir
from skylang.loom.ir.transition import Transition, TransitionProgram, expression_to_source
from skylang.loom.semantics.numeric import bounds as type_bounds, to_minor_units
from skylang.loom.verify.report import Obligation, VerifyReport


def _full_ty(name: str, args: Optional[List[str]] = None) -> str:
    return f"{name}({','.join(args)})" if args and "<" not in name else name


def _parse_enum(ty: str) -> Optional[List[str]]:
    s = "".join(ty.split())
    vs = [x for x in s[5:-1].split(",") if x] if s.startswith("Enum(") and s.endswith(")") else []
    return vs if 1 <= len(vs) <= 64 else None


def _resolve_base(ty: str, refs: Dict[str, Any]) -> str:
    seen: set[str] = set()
    cur = ty
    while cur in refs and cur not in seen:
        seen.add(cur)
        r = refs[cur]
        cur = _full_ty(r.base_type, getattr(r, "base_args", None))
    return cur


def _is_currency(ty: str, refs: Dict[str, Any]) -> bool:
    base = _resolve_base(ty, refs).split("(", 1)[0].split("<", 1)[0].strip()
    return base in {"Currency", "Money"}


@dataclass(frozen=True)
class Interval:
    lo: Optional[int] = None
    hi: Optional[int] = None

    def is_empty(self) -> bool:
        return self.lo is not None and self.hi is not None and self.lo > self.hi

    def intersect(self, o: Interval) -> Interval:
        return Interval(
            self.lo if o.lo is None else (o.lo if self.lo is None else max(self.lo, o.lo)),
            self.hi if o.hi is None else (o.hi if self.hi is None else min(self.hi, o.hi)),
        )

    def join(self, o: Interval) -> Interval:
        return Interval(None if self.lo is None or o.lo is None else min(self.lo, o.lo), None if self.hi is None or o.hi is None else max(self.hi, o.hi))

    def add(self, o: Interval) -> Interval:
        return Interval(None if self.lo is None or o.lo is None else self.lo + o.lo, None if self.hi is None or o.hi is None else self.hi + o.hi)

    def sub(self, o: Interval) -> Interval:
        return Interval(None if self.lo is None or o.hi is None else self.lo - o.hi, None if self.hi is None or o.lo is None else self.hi - o.lo)

    def neg(self) -> Interval:
        return Interval(None if self.hi is None else -self.hi, None if self.lo is None else -self.lo)

    def mul(self, o: Interval) -> Interval:
        if None in (self.lo, self.hi, o.lo, o.hi):
            return Interval()
        ps = [self.lo * o.lo, self.lo * o.hi, self.hi * o.lo, self.hi * o.hi]  # type: ignore[operator]
        return Interval(min(ps), max(ps))

    def within(self, blo: Optional[int], bhi: Optional[int]) -> bool:
        return not self.is_empty() and (blo is None or (self.lo is not None and self.lo >= blo)) and (bhi is None or (self.hi is not None and self.hi <= bhi))

    def as_dict(self) -> Dict[str, Optional[int]]:
        return {"lo": self.lo, "hi": self.hi}


@dataclass
class AbstractEnv:
    intervals: Dict[str, Interval] = field(default_factory=dict)
    diffs: Dict[Tuple[str, str], Interval] = field(default_factory=dict)
    known_some: set[str] = field(default_factory=set)
    known_none: set[str] = field(default_factory=set)
    known_eq_str: Dict[str, str] = field(default_factory=dict)
    known_neq_str: Dict[str, set[str]] = field(default_factory=dict)
    var_types: Dict[str, str] = field(default_factory=dict)
    enum_masks: Dict[str, Tuple[List[str], int]] = field(default_factory=dict)
    canon: Dict[str, int] = field(default_factory=dict)
    neqs: set[Tuple[str, str]] = field(default_factory=set)
    lookups: Dict[str, str] = field(default_factory=dict)
    bindings: Dict[str, str] = field(default_factory=dict)
    written: set[str] = field(default_factory=set)
    nxt: int = 0
    unreachable: bool = False

    def clone(self) -> AbstractEnv:
        return AbstractEnv(
            dict(self.intervals), dict(self.diffs), set(self.known_some), set(self.known_none),
            dict(self.known_eq_str), {k: set(v) for k, v in self.known_neq_str.items()},
            dict(self.var_types), dict(self.enum_masks), dict(self.canon), set(self.neqs),
            dict(self.lookups), dict(self.bindings), set(self.written), self.nxt, self.unreachable,
        )

    def tighten(self, key: str, iv: Interval) -> None:
        merged = self.intervals.get(key, Interval()).intersect(iv)
        self.intervals[key] = merged
        if merged.is_empty():
            self.unreachable = True

    def tighten_diff(self, a: str, b: str, iv: Interval) -> None:
        merged = self.diffs.get((a, b), Interval()).intersect(iv)
        self.diffs[(a, b)] = merged
        if merged.is_empty():
            self.unreachable = True

    def _gid(self, k: str) -> int:
        if k not in self.canon:
            self.nxt += 1
            self.canon[k] = self.nxt
        return self.canon[k]

    def union_path(self, a: str, b: str) -> None:
        ga, gb = self._gid(a), self._gid(b)
        if ga != gb:
            if any({self.canon.get(x), self.canon.get(y)} == {ga, gb} for x, y in self.neqs):
                self.unreachable = True
            self.canon.update({k: ga for k, v in self.canon.items() if v == gb})

    def disequal_path(self, a: str, b: str) -> None:
        if self._gid(a) == self._gid(b):
            self.unreachable = True
        self.neqs.add((min(a, b), max(a, b)))

    def drop_key(self, k: str) -> None:
        self.canon.pop(k, None)
        self.neqs = {(a, b) for a, b in self.neqs if k not in (a, b)}

    def invalidate_diffs(self, key: str) -> None:
        for pair in [p for p in self.diffs if key in p]:
            del self.diffs[pair]

    def join(self, other: AbstractEnv) -> AbstractEnv:
        if self.unreachable:
            return other.clone()
        if other.unreachable:
            return self.clone()
        return AbstractEnv(
            intervals={k: self.intervals[k].join(other.intervals[k]) for k in set(self.intervals) & set(other.intervals)},
            diffs={p: self.diffs[p].join(other.diffs[p]) for p in set(self.diffs) & set(other.diffs)},
            known_some=self.known_some & other.known_some,
            known_none=self.known_none & other.known_none,
            known_eq_str={k: v for k, v in self.known_eq_str.items() if other.known_eq_str.get(k) == v},
            known_neq_str={k: self.known_neq_str[k] & other.known_neq_str.get(k, set()) for k in self.known_neq_str},
            var_types=dict(self.var_types),
            enum_masks={
                k: (self.enum_masks[k][0], self.enum_masks[k][1] | other.enum_masks[k][1])
                for k in set(self.enum_masks) & set(other.enum_masks)
                if self.enum_masks[k][0] == other.enum_masks[k][0]
            },
        )


def _var_key(expr: ast.Expression, default_binding: str = "", self_key: str = "") -> Optional[str]:
    if isinstance(expr, ast.NameExpr):
        if self_key and expr.name == "self":
            return self_key
        return f"{default_binding}.{expr.name}" if default_binding and "." not in expr.name else expr.name
    if isinstance(expr, ast.FieldExpr) and isinstance(expr.target, ast.NameExpr):
        return f"{expr.target.name}.{expr.field}"
    return None


def _has_currency_ctx(expr: ast.Expression, env: AbstractEnv, refs: Dict[str, Any], binding: str = "", self_key: str = "", tname: str = "") -> bool:
    if tname and _is_currency(tname, refs):
        return True
    if (k := _var_key(expr, binding, self_key)) is not None:
        return _is_currency(env.var_types.get(k, ""), refs)
    if isinstance(expr, ast.UnaryExpr):
        return _has_currency_ctx(expr.operand, env, refs, binding, self_key)
    if isinstance(expr, ast.BinaryExpr):
        return _has_currency_ctx(expr.left, env, refs, binding, self_key) or _has_currency_ctx(expr.right, env, refs, binding, self_key)
    return False


def _eval_interval(expr: ast.Expression, env: AbstractEnv, *, binding: str = "", tname: str = "", refs: Optional[Dict[str, Any]] = None, self_key: str = "", in_currency: Optional[bool] = None) -> Optional[Interval]:
    rmap = refs or {}
    curr = _has_currency_ctx(expr, env, rmap, binding, self_key, tname) if in_currency is None else in_currency
    if isinstance(expr, ast.LiteralExpr):
        if isinstance(expr.value, bool):
            return None
        if isinstance(expr.value, Decimal) or (expr.value is not None and not isinstance(expr.value, (int, str))):
            if not curr:
                return None
            try:
                mu = to_minor_units(expr.value if isinstance(expr.value, Decimal) else Decimal(str(expr.value)))
                return Interval(mu, mu)
            except Exception:
                return None
        if isinstance(expr.value, int):
            if curr and expr.value != 0:
                return None
            return Interval(expr.value, expr.value)
        return None
    if (key := _var_key(expr, binding, self_key)) is not None:
        return env.intervals.get(key)
    if isinstance(expr, ast.UnaryExpr) and expr.op == "-":
        inner = _eval_interval(expr.operand, env, binding=binding, tname=tname, refs=rmap, self_key=self_key, in_currency=curr)
        return inner.neg() if inner is not None else None
    if isinstance(expr, ast.BinaryExpr):
        lk, rk = _var_key(expr.left, binding, self_key), _var_key(expr.right, binding, self_key)
        if expr.op == "-" and lk and rk and (lk, rk) in env.diffs:
            lhs_iv = _eval_interval(expr.left, env, binding=binding, refs=rmap, self_key=self_key, in_currency=curr)
            rhs_iv = _eval_interval(expr.right, env, binding=binding, refs=rmap, self_key=self_key, in_currency=curr)
            std_iv = lhs_iv.sub(rhs_iv) if (lhs_iv is not None and rhs_iv is not None) else Interval()
            return env.diffs[(lk, rk)].intersect(std_iv)
        if expr.op == "*":
            l_cur = _has_currency_ctx(expr.left, env, rmap, binding, self_key)
            r_cur = _has_currency_ctx(expr.right, env, rmap, binding, self_key)
            if l_cur and r_cur:
                return None
            l_iv = _eval_interval(expr.left, env, binding=binding, refs=rmap, self_key=self_key, in_currency=l_cur)
            r_iv = _eval_interval(expr.right, env, binding=binding, refs=rmap, self_key=self_key, in_currency=r_cur)
            return None if (l_iv is None or r_iv is None) else l_iv.mul(r_iv)
        l_iv = _eval_interval(expr.left, env, binding=binding, refs=rmap, self_key=self_key, in_currency=curr)
        r_iv = _eval_interval(expr.right, env, binding=binding, refs=rmap, self_key=self_key, in_currency=curr)
        if l_iv is None or r_iv is None:
            return None
        return {"+": l_iv.add, "-": l_iv.sub}.get(expr.op, lambda _: None)(r_iv)
    return None


_FLIP_OP = {">=": "<=", "<=": ">=", ">": "<", "<": ">", "==": "==", "!=": "!="}
_NEG_OP = {">=": "<", "<=": ">", ">": "<=", "<": ">=", "==": "!=", "!=": "=="}
_GOAL_RANGE = {">=": (0, None), ">": (1, None), "<=": (None, 0), "<": (None, -1), "==": (0, 0)}


def _const_bound(op: str, c: int) -> Optional[Interval]:
    return {
        ">=": Interval(c, None),
        ">": Interval(c + 1, None),
        "<=": Interval(None, c),
        "<": Interval(None, c - 1),
        "==": Interval(c, c),
    }.get(op)


def _const_minor(expr: ast.Expression, is_curr: bool) -> Optional[int]:
    sign = 1
    while isinstance(expr, ast.UnaryExpr) and expr.op == "-":
        sign, expr = -sign, expr.operand
    if not isinstance(expr, ast.LiteralExpr) or isinstance(expr.value, bool):
        return None
    if isinstance(expr.value, int):
        if is_curr and expr.value != 0:
            return None
        return sign * expr.value
    if isinstance(expr.value, Decimal) or (expr.value is not None and not isinstance(expr.value, str)):
        if not is_curr:
            return None
        try:
            return sign * to_minor_units(expr.value if isinstance(expr.value, Decimal) else Decimal(str(expr.value)))
        except Exception:
            return None
    return None


def _resolve_enum_mask(expr: ast.Expression, vs: List[str], env: AbstractEnv) -> Optional[int]:
    if isinstance(expr, ast.NameExpr) and expr.name in vs:
        return 1 << vs.index(expr.name)
    if isinstance(expr, ast.LiteralExpr) and isinstance(expr.value, str) and expr.value in vs:
        return 1 << vs.index(expr.value)
    if (k := _var_key(expr)) is not None and k in env.enum_masks and env.enum_masks[k][0] == vs:
        return env.enum_masks[k][1]
    return None


def _bind_sec_val(key: str, val: ast.Expression, env: AbstractEnv) -> None:
    if key in env.enum_masks:
        vs = env.enum_masks[key][0]
        m = _resolve_enum_mask(val, vs, env)
        env.enum_masks[key] = (vs, m if m is not None else (1 << len(vs)) - 1)
    if (rk := _var_key(val)) is not None:
        if key not in env.enum_masks and rk in env.enum_masks:
            env.enum_masks[key] = env.enum_masks[rk]
        env.union_path(key, rk)


def _split_bool_clauses(expr: ast.Expression, truth: bool) -> List[List[Tuple[ast.Expression, bool]]]:
    if isinstance(expr, ast.UnaryExpr) and expr.op in {"not", "!"}:
        return _split_bool_clauses(expr.operand, not truth)
    if isinstance(expr, ast.BinaryExpr):
        if (expr.op in {"and", "&&"} and truth) or (expr.op in {"or", "||"} and not truth):
            ls = _split_bool_clauses(expr.left, truth)
            rs = _split_bool_clauses(expr.right, truth)
            out = [a + b for a in ls for b in rs]
            if len(out) > MAX_CASES:
                raise ValueError("too many cases")
            return out
        if (expr.op in {"or", "||"} and truth) or (expr.op in {"and", "&&"} and not truth):
            out = _split_bool_clauses(expr.left, truth) + _split_bool_clauses(expr.right, truth)
            if len(out) > MAX_CASES:
                raise ValueError("too many cases")
            return out
    return [[(expr, truth)]]


def _refine_env(expr: ast.Expression, truth: bool, env: AbstractEnv, *, binding: str = "", refs: Optional[Dict[str, Any]] = None, self_key: str = "") -> bool:
    rmap = refs or {}
    if isinstance(expr, ast.UnaryExpr) and expr.op in {"not", "!"}:
        return _refine_env(expr.operand, not truth, env, binding=binding, refs=rmap, self_key=self_key)
    if isinstance(expr, ast.LiteralExpr) and isinstance(expr.value, bool):
        if expr.value != truth:
            env.unreachable = True
        return True
    if not isinstance(expr, ast.BinaryExpr):
        return False
    if expr.op in {"and", "&&"} and truth:
        return _refine_env(expr.left, True, env, binding=binding, refs=rmap, self_key=self_key) and _refine_env(expr.right, True, env, binding=binding, refs=rmap, self_key=self_key)
    if expr.op in {"or", "||"} and not truth:
        return _refine_env(expr.left, False, env, binding=binding, refs=rmap, self_key=self_key) and _refine_env(expr.right, False, env, binding=binding, refs=rmap, self_key=self_key)
    op = expr.op if truth else _NEG_OP.get(expr.op)
    if op not in _FLIP_OP:
        return False
    lk, rk = _var_key(expr.left, binding, self_key), _var_key(expr.right, binding, self_key)
    if isinstance(expr.right, ast.LiteralExpr) and expr.right.value is None and lk:
        (env.known_none if op == "==" else env.known_some).add(lk)
        return True
    if op in {"==", "!="}:
        handled_enum = False
        for k, val_e in ((lk, expr.right), (rk, expr.left)):
            if k and k in env.enum_masks:
                vs, cur = env.enum_masks[k]
                m = _resolve_enum_mask(val_e, vs, env)
                if m is not None:
                    nxt = (cur & m) if op == "==" else (cur & ((1 << len(vs)) - 1 - m) if m.bit_count() == 1 else cur)
                    env.enum_masks[k] = (vs, nxt)
                    if nxt == 0:
                        env.unreachable = True
                    handled_enum = True
        if lk and rk:
            (env.union_path if op == "==" else env.disequal_path)(lk, rk)
            return True
        if handled_enum:
            return True
    if isinstance(expr.right, ast.LiteralExpr) and isinstance(expr.right.value, str) and lk:
        if op == "==":
            env.unreachable = env.unreachable or (expr.right.value in env.known_neq_str.get(lk, set()))
            env.known_eq_str[lk] = expr.right.value
        elif op == "!=":
            env.unreachable = env.unreachable or (env.known_eq_str.get(lk) == expr.right.value)
            env.known_neq_str.setdefault(lk, set()).add(expr.right.value)
        return True
    if lk and (c := _const_minor(expr.right, _is_currency(env.var_types.get(lk, ""), rmap))) is not None:
        if (iv := _const_bound(op, c)) is not None:
            env.tighten(lk, iv)
        return True
    if rk and (c := _const_minor(expr.left, _is_currency(env.var_types.get(rk, ""), rmap))) is not None:
        if (iv := _const_bound(_FLIP_OP[op], c)) is not None:
            env.tighten(rk, iv)
        return True
    if isinstance(expr.left, ast.BinaryExpr) and expr.left.op == "-" and op in {">=", ">"}:
        sub_l, sub_r = _var_key(expr.left.left, binding, self_key), _var_key(expr.left.right, binding, self_key)
        if sub_l and sub_r and (riv := _eval_interval(expr.right, env, binding=binding, refs=rmap, self_key=self_key)) is not None:
            bump = 1 if op == ">" else 0
            env.tighten_diff(sub_l, sub_r, Interval(None if riv.lo is None else riv.lo + bump, None))
            return True
    if lk and rk and op in {">=", ">", "<=", "<"}:
        a, b = (lk, rk) if op in {">=", ">"} else (rk, lk)
        env.tighten_diff(a, b, Interval(1 if op in {">", "<"} else 0, None))
        r_iv, l_iv = _eval_interval(expr.right, env, binding=binding, refs=rmap, self_key=self_key), _eval_interval(expr.left, env, binding=binding, refs=rmap, self_key=self_key)
        if r_iv and r_iv.lo is not None and op in {">=", ">"}:
            env.tighten(lk, Interval(r_iv.lo + (1 if op == ">" else 0), None))
        if l_iv and l_iv.hi is not None and op in {">=", ">"}:
            env.tighten(rk, Interval(None, l_iv.hi - (1 if op == ">" else 0)))
        return True
    return False


def _eval_pol(expr: ast.Expression, env: AbstractEnv, actor: str, row: str) -> Optional[bool]:
    def pk(e: ast.Expression) -> Optional[str]:
        if isinstance(e, ast.NameExpr):
            return {"actor": actor, "row": row}.get(e.name, e.name)
        if isinstance(e, ast.FieldExpr) and isinstance(e.target, ast.NameExpr):
            base = {"actor": actor, "row": row}.get(e.target.name, e.target.name)
            return f"{base}.{e.field}"
        return None

    if isinstance(expr, ast.LiteralExpr) and isinstance(expr.value, bool):
        return expr.value
    if isinstance(expr, ast.UnaryExpr) and expr.op in {"not", "!"}:
        v = _eval_pol(expr.operand, env, actor, row)
        return None if v is None else (not v)
    if isinstance(expr, ast.BinaryExpr):
        if expr.op in {"and", "&&"}:
            lv, rv = _eval_pol(expr.left, env, actor, row), _eval_pol(expr.right, env, actor, row)
            return False if (lv is False or rv is False) else (True if (lv and rv) else None)
        if expr.op in {"or", "||"}:
            lv, rv = _eval_pol(expr.left, env, actor, row), _eval_pol(expr.right, env, actor, row)
            return True if (lv or rv) else (False if (lv is False and rv is False) else None)
        if expr.op in {"==", "!="}:
            eq = expr.op == "=="
            lk, rk = pk(expr.left), pk(expr.right)
            for k, val_e in ((lk, expr.right), (rk, expr.left)):
                if k and k in env.enum_masks:
                    vs, m = env.enum_masks[k]
                    vname = val_e.name if isinstance(val_e, ast.NameExpr) else (val_e.value if isinstance(val_e, ast.LiteralExpr) and isinstance(val_e.value, str) else None)
                    if vname in vs:
                        bit = 1 << vs.index(vname)
                        res = True if m == bit else (False if (m & bit) == 0 else None)
                        return res if eq else (None if res is None else not res)
            if lk and rk:
                if lk == rk or (lk in env.canon and env.canon.get(lk) == env.canon.get(rk)):
                    return eq
                gl, gr = env.canon.get(lk), env.canon.get(rk)
                if (min(lk, rk), max(lk, rk)) in env.neqs or (gl is not None and gr is not None and any({env.canon.get(a), env.canon.get(b)} == {gl, gr} for a, b in env.neqs)):
                    return not eq
                if lk in env.enum_masks and rk in env.enum_masks and env.enum_masks[lk][0] == env.enum_masks[rk][0]:
                    if (env.enum_masks[lk][1] & env.enum_masks[rk][1]) == 0:
                        return not eq
    return None


def _check_predicate(expr: ast.Expression, env: AbstractEnv, *, binding: str = "", refs: Optional[Dict[str, Any]] = None, self_key: str = "") -> Tuple[Optional[bool], Optional[Dict[str, Any]]]:
    rmap = refs or {}
    if env.unreachable:
        return None, None
    if isinstance(expr, ast.LiteralExpr) and isinstance(expr.value, bool):
        return (True, {"kind": "interval_bound", "derived": {"lo": 1, "hi": 1}, "goal": {"lo": 1, "hi": 1}}) if expr.value else (False, None)
    if not isinstance(expr, ast.BinaryExpr):
        return None, None
    if expr.op in {"and", "&&"}:
        l_res, l_w = _check_predicate(expr.left, env, binding=binding, refs=rmap, self_key=self_key)
        r_res, r_w = _check_predicate(expr.right, env, binding=binding, refs=rmap, self_key=self_key)
        if l_res is False or r_res is False:
            return False, None
        return (True, {"kind": "case_split", "branches": [l_w, r_w]}) if (l_res is True and r_res is True) else (None, None)
    lk = _var_key(expr.left, binding, self_key)
    if isinstance(expr.right, ast.LiteralExpr) and expr.right.value is None and lk:
        if (expr.op == "!=" and lk in env.known_some) or (expr.op == "==" and lk in env.known_none):
            return True, {"kind": "interval_bound", "derived": {"lo": 1, "hi": 1}, "goal": {"lo": 1, "hi": 1}}
        return None, None
    if expr.op in _GOAL_RANGE:
        curr = _has_currency_ctx(expr.left, env, rmap, binding, self_key) or _has_currency_ctx(expr.right, env, rmap, binding, self_key)
        diff_iv = _eval_interval(ast.BinaryExpr(expr.left, "-", expr.right, expr.span), env, binding=binding, refs=rmap, self_key=self_key, in_currency=curr)
        if diff_iv is not None and not diff_iv.is_empty():
            g_lo, g_hi = _GOAL_RANGE[expr.op]
            if diff_iv.within(g_lo, g_hi):
                return True, {"kind": "interval_bound", "derived": diff_iv.as_dict(), "goal": {"lo": g_lo, "hi": g_hi}}
            if expr.op == "==":
                if diff_iv.within(1, None) or diff_iv.within(None, -1):
                    return False, None
            elif diff_iv.within(*_GOAL_RANGE[_NEG_OP[expr.op]]):
                return False, None
    return None, None


def _entity_seed_env(entity, binding: str, *, apply_invs: bool = True, refs: Optional[Dict[str, Any]] = None) -> Tuple[AbstractEnv, bool]:
    rmap = refs or {}
    env = AbstractEnv()
    for f in entity.fields:
        key = f"{binding}.{f.name}"
        fty = _full_ty(f.type_name, getattr(f, "type_args", None))
        env.var_types[key] = fty
        base = _resolve_base(fty, rmap).split("(", 1)[0]
        if (b := type_bounds(base)) is not None:
            env.tighten(key, Interval(b[0], b[1]))
        if (vs := _parse_enum(fty)) is not None:
            env.enum_masks[key] = (vs, (1 << len(vs)) - 1)
    if apply_invs:
        for f in entity.fields:
            key = f"{binding}.{f.name}"
            fty = _full_ty(f.type_name, getattr(f, "type_args", None))
            if fty in rmap and rmap[fty].predicate is not None:
                _refine_env(rmap[fty].predicate, True, env, refs=rmap, self_key=key)
        for inv in entity.invariants:
            if getattr(inv, "scope", None) is None:
                _refine_env(inv.expression, True, env, binding=binding, refs=rmap)
    return env, env.unreachable


def _check_ref(ref: Any, rhs: ast.Expression, iv: Optional[Interval], env: AbstractEnv, refs: Dict[str, Any], target_ent: str, ref_state: Dict[Tuple[str, str], Dict[str, Any]]) -> None:
    st = ref_state.setdefault((target_ent, ref.name), {"sat": False, "unk": False, "w": None, "formula": expression_to_source(ref.predicate) if ref.predicate is not None else "true"})
    if ref.predicate is None:
        return
    tmp = env.clone()
    tmp.var_types["__self"] = _full_ty(ref.base_type, getattr(ref, "base_args", None))
    if iv is not None and not iv.is_empty():
        tmp.intervals["__self"] = iv
    elif (b := type_bounds(_resolve_base(ref.name, refs).split("(", 1)[0])) is not None:
        tmp.intervals["__self"] = Interval(b[0], b[1])
    if (rk := _var_key(rhs)) is not None:
        tmp.union_path("__self", rk)
        if rk in env.enum_masks:
            tmp.enum_masks["__self"] = env.enum_masks[rk]
    ok, w = _check_predicate(ref.predicate, tmp, refs=refs, self_key="__self")
    if ok is False:
        st["sat"] = True
    elif ok is True and st["w"] is None:
        st["w"] = w
    elif ok is None:
        st["unk"] = True


def _eval_policies_on(pols: List[Any], env: AbstractEnv, actor: Optional[str], binding: str, pol_state: Dict[Tuple[str, str], Dict[str, Any]]) -> None:
    for pol in pols:
        st = pol_state.setdefault((pol.entity, pol.name), {"sat": False, "unk": False, "formula": expression_to_source(pol.expression)})
        if not actor:
            st["sat"] = True
            continue
        res = _eval_pol(pol.expression, env, actor, binding)
        if res is False:
            st["sat"] = True
        elif res is None:
            st["unk"] = True


def _exec_paths(
    stmts: List[ast.Statement],
    paths: List[AbstractEnv],
    entities: Dict[str, Any],
    refs: Dict[str, Any],
    pols_by_ent: Dict[str, List[Any]],
    actor: Optional[str],
    contract_name: str,
    bindings: Dict[str, str],
    needs_z3: List[str],
    overflows: List[str],
    trans_state: Dict[Tuple[str, str], Dict[str, Any]],
    pol_state: Dict[Tuple[str, str], Dict[str, Any]],
    ref_state: Dict[Tuple[str, str], Dict[str, Any]],
) -> List[AbstractEnv]:
    for stmt in stmts:
        nxt: List[AbstractEnv] = []
        for env in paths:
            if env.unreachable:
                continue
            if isinstance(stmt, ast.LookupStatement):
                if (ent := entities.get(stmt.entity)) is not None:
                    bindings[stmt.binding] = stmt.entity
                    env.bindings[stmt.binding] = stmt.entity
                    seeded, _ = _entity_seed_env(ent, stmt.binding, refs=refs)
                    env.intervals.update(seeded.intervals)
                    env.var_types.update(seeded.var_types)
                    env.diffs.update(seeded.diffs)
                    env.enum_masks.update(seeded.enum_masks)
                    env.lookups[stmt.binding] = stmt.entity
                    env.unreachable = env.unreachable or seeded.unreachable
                nxt.append(env)
            elif isinstance(stmt, ast.EnsureStatement):
                try:
                    clauses = _split_bool_clauses(stmt.condition, True)
                except ValueError:
                    needs_z3.append(expression_to_source(stmt.condition))
                    nxt.append(env)
                    continue
                for cl in clauses:
                    r = env.clone()
                    for atom, tr_val in cl:
                        if not _refine_env(atom, tr_val, r, refs=refs):
                            needs_z3.append(expression_to_source(atom))
                    if not r.unreachable:
                        nxt.append(r)
            elif isinstance(stmt, ast.LetStatement):
                env.drop_key(stmt.binding)
                ann = getattr(stmt, "type_ref", None) or ""
                if ann:
                    env.var_types[stmt.binding] = ann
                iv = _eval_interval(stmt.value, env, tname=ann, refs=refs)
                if iv is not None:
                    env.intervals[stmt.binding] = iv
                elif isinstance(stmt.value, ast.LiteralExpr) and stmt.value.value is None:
                    env.known_none.add(stmt.binding)
                elif isinstance(stmt.value, ast.CallExpr):
                    needs_z3.append(expression_to_source(stmt.value))
                else:
                    env.intervals.pop(stmt.binding, None)
                _bind_sec_val(stmt.binding, stmt.value, env)
                if ann in refs:
                    _check_ref(refs[ann], stmt.value, iv, env, refs, contract_name, ref_state)
                    if refs[ann].predicate is not None:
                        _refine_env(refs[ann].predicate, True, env, refs=refs, self_key=stmt.binding)
                nxt.append(env)
            elif isinstance(stmt, (ast.AssignmentStatement, ast.SetStatement)):
                key = _var_key(stmt.target) if isinstance(stmt, ast.AssignmentStatement) else stmt.target
                assert key is not None
                tname = env.var_types.get(key, "Int")
                rhs_expr = stmt.value
                if stmt.op in {"+=", "-="}:
                    lhs_node = stmt.target if isinstance(stmt, ast.AssignmentStatement) else ast.NameExpr(stmt.target, stmt.span)
                    rhs_expr = ast.BinaryExpr(lhs_node, stmt.op[0], stmt.value, stmt.span)
                b_ent: Optional[Tuple[str, str, str]] = None
                if "." in key:
                    bname, fld = key.split(".", 1)
                    if bname in env.bindings and (ent := entities.get(env.bindings[bname])) is not None:
                        b_ent = (bname, ent.name, fld)
                        if bname in env.lookups and stmt.op == "=" and any(t.field_name == fld for t in getattr(ent, "transitions", [])):
                            td = next(t for t in ent.transitions if t.field_name == fld)
                            allowed = {(r.from_state, to) for r in td.rules for to in r.to_states}
                            ts = trans_state.setdefault((ent.name, fld), {"sat": False, "unk": False, "rules": td.rules})
                            if key not in env.enum_masks:
                                ts["unk"] = True
                            else:
                                vs, pre = env.enum_masks[key]
                                tgt = _resolve_enum_mask(stmt.value, vs, env)
                                if tgt is None:
                                    ts["unk"] = True
                                else:
                                    for s_i in range(len(vs)):
                                        if pre & (1 << s_i):
                                            for d_i in range(len(vs)):
                                                if (tgt & (1 << d_i)) and s_i != d_i and (vs[s_i], vs[d_i]) not in allowed:
                                                    ts["sat"] = True
                iv = _eval_interval(rhs_expr, env, tname=tname, refs=refs)
                env.invalidate_diffs(key)
                if key in env.enum_masks:
                    env.drop_key(key)
                    if stmt.op == "=":
                        _bind_sec_val(key, rhs_expr, env)
                    else:
                        vs = env.enum_masks[key][0]
                        env.enum_masks[key] = (vs, (1 << len(vs)) - 1)
                    if b_ent is not None and tname in refs:
                        _check_ref(refs[tname], rhs_expr, iv, env, refs, b_ent[1], ref_state)
                elif isinstance(rhs_expr, ast.LiteralExpr) and isinstance(rhs_expr.value, str):
                    env.drop_key(key)
                    env.known_eq_str[key] = rhs_expr.value
                elif iv is None:
                    env.drop_key(key)
                    if stmt.op == "=":
                        _bind_sec_val(key, rhs_expr, env)
                    if _resolve_base(tname, refs).split("(", 1)[0] in {"Int", "Quantity", "Currency", "Timestamp"}:
                        needs_z3.append(f"{key} = {expression_to_source(rhs_expr)}")
                    elif isinstance(rhs_expr, ast.CallExpr):
                        needs_z3.append(f"{key} = {expression_to_source(rhs_expr)}")
                    env.intervals.pop(key, None)
                    if b_ent is not None and tname in refs:
                        _check_ref(refs[tname], rhs_expr, None, env, refs, b_ent[1], ref_state)
                else:
                    env.drop_key(key)
                    base_t = _resolve_base(tname, refs).split("(", 1)[0]
                    b = type_bounds(base_t)
                    if b is not None and not iv.within(b[0], b[1]):
                        overflows.append(f"{key} interval {iv.as_dict()} exceeds {tname} bounds")
                    env.intervals[key] = iv
                    if b_ent is not None and tname in refs:
                        _check_ref(refs[tname], rhs_expr, iv, env, refs, b_ent[1], ref_state)
                        if refs[tname].predicate is not None:
                            _refine_env(refs[tname].predicate, True, env, refs=refs, self_key=key)
                if b_ent is not None:
                    env.written.add(b_ent[0])
                    fpols = [
                        p for p in pols_by_ent.get(b_ent[1], [])
                        if p.field_name == b_ent[2]
                        and getattr(p, "action", None) in (None, "update")
                        and (getattr(p, "action", None) != "update" or b_ent[0] in env.lookups)
                    ]
                    _eval_policies_on(fpols, env, actor, b_ent[0], pol_state)
                nxt.append(env)
            elif isinstance(stmt, ast.ConstructStatement):
                if (ent := entities.get(stmt.entity)) is not None:
                    bindings[stmt.binding] = stmt.entity
                    env.bindings[stmt.binding] = stmt.entity
                    seeded, _ = _entity_seed_env(ent, stmt.binding, apply_invs=False, refs=refs)
                    env.intervals.update(seeded.intervals)
                    env.var_types.update(seeded.var_types)
                    env.enum_masks.update(seeded.enum_masks)
                    env.lookups.pop(stmt.binding, None)
                    f_types = {f.name: _full_ty(f.type_name, getattr(f, "type_args", None)) for f in ent.fields}
                    for fname, fval in stmt.fields.items():
                        key = f"{stmt.binding}.{fname}"
                        fty = f_types.get(fname, "")
                        env.drop_key(key)
                        _bind_sec_val(key, fval, env)
                        iv = _eval_interval(fval, env, tname=fty, refs=refs)
                        if iv is not None:
                            base_t = _resolve_base(fty, refs).split("(", 1)[0]
                            b = type_bounds(base_t)
                            if b is not None and not iv.within(b[0], b[1]):
                                overflows.append(f"{key} interval {iv.as_dict()} exceeds {fty} bounds")
                            env.intervals[key] = iv
                        else:
                            env.intervals.pop(key, None)
                            if isinstance(fval, ast.LiteralExpr) and fval.value is None:
                                env.known_none.add(key)
                            elif isinstance(fval, ast.LiteralExpr) and isinstance(fval.value, str):
                                env.known_eq_str[key] = fval.value
                            elif (fname in f_types and _resolve_base(fty, refs).split("(", 1)[0] in {"Int", "Quantity", "Currency", "Timestamp"}) or isinstance(fval, ast.CallExpr):
                                needs_z3.append(f"{key} := {expression_to_source(fval)}")
                        if fty in refs:
                            _check_ref(refs[fty], fval, iv, env, refs, ent.name, ref_state)
                nxt.append(env)
            elif isinstance(stmt, ast.IfStatement):
                for truth, body in ((True, stmt.then_body), (False, stmt.else_body)):
                    try:
                        clauses = _split_bool_clauses(stmt.condition, truth)
                    except ValueError:
                        needs_z3.append(f"if {expression_to_source(stmt.condition)}")
                        clauses = [[]]
                    brs: List[AbstractEnv] = []
                    for cl in clauses:
                        r = env.clone()
                        for atom, tr_val in cl:
                            if not _refine_env(atom, tr_val, r, refs=refs):
                                needs_z3.append(f"if {expression_to_source(atom)}")
                        if not r.unreachable:
                            brs.append(r)
                    if brs:
                        nxt.extend(_exec_paths(body, brs, entities, refs, pols_by_ent, actor, contract_name, bindings, needs_z3, overflows, trans_state, pol_state, ref_state))
            elif isinstance(stmt, (ast.SaveStatement, ast.ReturnStatement, ast.OutcomeStatement)):
                nxt.append(env)
            else:
                needs_z3.append(type(stmt).__name__)
                nxt.append(env)
        if len(nxt) > MAX_CASES:
            needs_z3.append("path_limit")
            return paths
        paths = nxt
    return paths


def _analyze_transition(
    tr: Transition,
    entities: Dict[str, Any],
    refs: Dict[str, Any],
    principals: Dict[str, Any],
    pols_by_ent: Dict[str, List[Any]],
    ast_params: Optional[Dict[str, str]] = None,
) -> Tuple[List[Obligation], Dict[str, str], List[Dict[str, Any]], bool]:
    env = AbstractEnv()
    pmap = ast_params or tr.params
    actor: Optional[str] = None
    for pname, pt in pmap.items():
        env.var_types[pname] = pt
        base = _resolve_base(pt, refs).split("(", 1)[0]
        if (b := type_bounds(base)) is not None:
            env.tighten(pname, Interval(b[0], b[1]))
        if (vs := _parse_enum(pt)) is not None:
            env.enum_masks[pname] = (vs, (1 << len(vs)) - 1)
        if pt in refs and refs[pt].predicate is not None:
            _refine_env(refs[pt].predicate, True, env, refs=refs, self_key=pname)
        if pt in principals and actor is None:
            actor = pname
            for f in principals[pt].fields:
                fk = f"{pname}.{f.name}"
                fty = _full_ty(f.type_name, getattr(f, "type_args", None))
                env.var_types[fk] = fty
                if (vs := _parse_enum(fty)) is not None:
                    env.enum_masks[fk] = (vs, (1 << len(vs)) - 1)
    bindings: Dict[str, str] = {}
    needs_z3: List[str] = []
    overflows: List[str] = []
    trans_state: Dict[Tuple[str, str], Dict[str, Any]] = {}
    pol_state: Dict[Tuple[str, str], Dict[str, Any]] = {}
    ref_state: Dict[Tuple[str, str], Dict[str, Any]] = {}
    end_paths = _exec_paths(tr.operations, [env], entities, refs, pols_by_ent, actor, tr.contract, bindings, needs_z3, overflows, trans_state, pol_state, ref_state)
    for p in end_paths:
        for b, en in sorted(p.bindings.items()):
            epols = []
            for pol in pols_by_ent.get(en, []):
                act = getattr(pol, "action", None)
                if b in p.lookups:
                    applies = pol.field_name is None and (
                        act in (None, "read") or (act == "update" and b in p.written)
                    )
                else:
                    applies = act in (None, "create")
                if applies:
                    epols.append(pol)
            _eval_policies_on(epols, p, actor, b, pol_state)

    obs, tiers, entries, ok_all = [], {}, [], True
    if overflows:
        ok_all = False
        obs.append(Obligation(tr.contract, tr.contract, "side.overflow", "; ".join(overflows), "sat", proof_tier=TIER_CONSTRUCTION))
    if needs_z3 and not bindings:
        ok_all = False
        obs.append(Obligation(tr.contract, tr.contract, "e3.tier1_fragment", "; ".join(needs_z3), "needs_z3", proof_tier=TIER_REQUIRES_Z3))
    for bname, ename in bindings.items():
        if (ent := entities.get(ename)) is None:
            continue
        rel_paths = [p for p in end_paths if p.bindings.get(bname) == ename]
        for inv in ent.invariants:
            sc = getattr(inv, "scope", None)
            if sc is not None:
                trig = any(
                    (sc == "create" and bname not in p.lookups)
                    or (sc == "update" and bname in p.lookups and bname in p.written)
                    or (sc == "pairwise" and (bname not in p.lookups or bname in p.written))
                    for p in rel_paths
                ) if rel_paths else False
                if trig:
                    ok_all = False
                    key = f"{tr.contract}/{ename}/{inv.name}"
                    obs.append(Obligation(tr.contract, ename, inv.name, expression_to_source(inv.expression), "needs_z3", proof_tier=TIER_REQUIRES_Z3))
                    tiers[key] = TIER_REQUIRES_Z3
                continue
            key, formula = f"{tr.contract}/{ename}/{inv.name}", expression_to_source(inv.expression)
            if not rel_paths:
                ok, witness = None, None
            else:
                res = [_check_predicate(inv.expression, p, binding=bname, refs=refs) for p in rel_paths]
                if any(ok_p is False for ok_p, _ in res):
                    ok, witness = False, None
                elif all(ok_p is True and w_p is not None for ok_p, w_p in res):
                    ws = [w_p for _, w_p in res]
                    ok, witness = True, ws[0] if len(ws) == 1 else {"kind": "case_split", "branches": ws}
                else:
                    ok, witness = None, None
            if ok is True and not needs_z3 and not overflows:
                obs.append(Obligation(tr.contract, ename, inv.name, formula, "unsat", proof_tier=TIER_CONSTRUCTION))
                tiers[key] = TIER_CONSTRUCTION
                entries.append({"contract": tr.contract, "entity": ename, "invariant": inv.name, "formula": formula, "status": "unsat", "proof_tier": TIER_CONSTRUCTION, "witness": witness})
            elif ok is False:
                ok_all = False
                obs.append(Obligation(tr.contract, ename, inv.name, formula, "sat", proof_tier=TIER_CONSTRUCTION))
                tiers[key] = TIER_CONSTRUCTION
            else:
                ok_all = False
                obs.append(Obligation(tr.contract, ename, inv.name, formula, "needs_z3", proof_tier=TIER_REQUIRES_Z3))
                tiers[key] = TIER_REQUIRES_Z3
        partial_uqs = [uq for uq in getattr(ent, "uniques", []) if getattr(uq, "where", None) is not None]
        if partial_uqs and rel_paths and any(bname not in p.lookups or bname in p.written for p in rel_paths):
            for uq in partial_uqs:
                uq_name = f"unique_{'_'.join(uq.fields)}_where"
                key = f"{tr.contract}/{ename}/{uq_name}"
                ok_all = False
                obs.append(Obligation(tr.contract, ename, uq_name, expression_to_source(uq.where), "needs_z3", proof_tier=TIER_REQUIRES_Z3))
                tiers[key] = TIER_REQUIRES_Z3
    for (ename, fld), st in sorted(trans_state.items()):
        inv_name = f"transitions.{fld}"
        key = f"{tr.contract}/{ename}/{inv_name}"
        formula = ", ".join(f"{r.from_state} -> {' | '.join(r.to_states)}" for r in st["rules"])
        if st["sat"]:
            ok_all = False
            obs.append(Obligation(tr.contract, ename, inv_name, formula, "sat", proof_tier=TIER_CONSTRUCTION))
            tiers[key] = TIER_CONSTRUCTION
        elif not st["unk"] and not needs_z3 and not overflows:
            obs.append(Obligation(tr.contract, ename, inv_name, formula, "unsat", proof_tier=TIER_CONSTRUCTION))
            tiers[key] = TIER_CONSTRUCTION
            entries.append({"contract": tr.contract, "entity": ename, "invariant": inv_name, "formula": formula, "status": "unsat", "proof_tier": TIER_CONSTRUCTION, "witness": {"kind": "ir_transitions"}})
        else:
            ok_all = False
            obs.append(Obligation(tr.contract, ename, inv_name, formula, "needs_z3", proof_tier=TIER_REQUIRES_Z3))
            tiers[key] = TIER_REQUIRES_Z3
    for (ename, pname), st in sorted(pol_state.items()):
        inv_name = f"policy.{pname}"
        key = f"{tr.contract}/{ename}/{inv_name}"
        if st["sat"]:
            ok_all = False
            obs.append(Obligation(tr.contract, ename, inv_name, st["formula"], "sat", proof_tier=TIER_CONSTRUCTION))
            tiers[key] = TIER_CONSTRUCTION
        elif not st["unk"] and not needs_z3 and not overflows:
            obs.append(Obligation(tr.contract, ename, inv_name, st["formula"], "unsat", proof_tier=TIER_CONSTRUCTION))
            tiers[key] = TIER_CONSTRUCTION
            entries.append({"contract": tr.contract, "entity": ename, "invariant": inv_name, "formula": st["formula"], "status": "unsat", "proof_tier": TIER_CONSTRUCTION, "witness": {"kind": "ir_policy"}})
        else:
            ok_all = False
            obs.append(Obligation(tr.contract, ename, inv_name, st["formula"], "needs_z3", proof_tier=TIER_REQUIRES_Z3))
            tiers[key] = TIER_REQUIRES_Z3
    for (tent, rname), st in sorted(ref_state.items()):
        inv_name = f"refine.{rname}"
        key = f"{tr.contract}/{tent}/{inv_name}"
        if st["sat"]:
            ok_all = False
            obs.append(Obligation(tr.contract, tent, inv_name, st["formula"], "sat", proof_tier=TIER_CONSTRUCTION))
            tiers[key] = TIER_CONSTRUCTION
        elif not st["unk"] and not needs_z3 and not overflows and st["w"] is not None:
            obs.append(Obligation(tr.contract, tent, inv_name, st["formula"], "unsat", proof_tier=TIER_CONSTRUCTION))
            tiers[key] = TIER_CONSTRUCTION
            entries.append({"contract": tr.contract, "entity": tent, "invariant": inv_name, "formula": st["formula"], "status": "unsat", "proof_tier": TIER_CONSTRUCTION, "witness": st["w"]})
        else:
            ok_all = False
            obs.append(Obligation(tr.contract, tent, inv_name, st["formula"], "needs_z3", proof_tier=TIER_REQUIRES_Z3))
            tiers[key] = TIER_REQUIRES_Z3
    for idx, ens in enumerate(getattr(tr, "ensures_exprs", [])):
        ok_all = False
        inv_name = f"ensures.{idx}"
        obs.append(Obligation(tr.contract, tr.contract, inv_name, expression_to_source(ens), "needs_z3", proof_tier=TIER_REQUIRES_Z3))
        tiers[f"{tr.contract}/{tr.contract}/{inv_name}"] = TIER_REQUIRES_Z3
    return obs, tiers, entries, ok_all


def _bound_entities(stmts: List[Any]) -> List[str]:
    out: List[str] = []
    for st in stmts:
        if isinstance(st, (ast.LookupStatement, ast.ConstructStatement)) and st.entity not in out:
            out.append(st.entity)
        for attr in ("then_body", "else_body", "body"):
            out += [e for e in _bound_entities(getattr(st, attr, None) or []) if e not in out]
    return out


def _unmodelled_obligations(sys0: Any) -> Dict[str, List[str]]:
    """Per entity: obligations the Z3 path checks that this kernel does not model (fail closed)."""
    out: Dict[str, List[str]] = {}
    for rel in getattr(sys0, "relations", []) if sys0 else []:
        out.setdefault(rel.entity, []).append(f"relation.{rel.name}")
    return out


def _sys_tables(sys0: Any) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, List[Any]], Dict[str, Dict[str, str]]]:
    entities = {e.name: e for e in (sys0.entities if sys0 else [])}
    refs = {r.name: r for r in (getattr(sys0, "refinements", []) if sys0 else [])}
    principals = {p.name: p for p in (getattr(sys0, "principals", []) if sys0 else [])}
    pols_by_ent: Dict[str, List[Any]] = {}
    for pol in getattr(sys0, "policies", []) if sys0 else []:
        pols_by_ent.setdefault(pol.entity, []).append(pol)
    c_params = {
        c.name: {p.name: _full_ty(p.type_name, getattr(p, "type_args", None)) for p in c.params}
        for c in (getattr(sys0, "contracts", []) if sys0 else [])
    }
    return entities, refs, principals, pols_by_ent, c_params


def _synth_val(key: str, ty: str, env: AbstractEnv, ivs: Dict[str, Interval], refs: Dict[str, Any]) -> Any:
    rty = _resolve_base(ty, refs)
    if rty.startswith("Optional<") and rty.endswith(">"):
        return _synth_val(key, rty[9:-1].strip(), env, ivs, refs) if key in env.known_some else None
    base = rty.split("(", 1)[0].split("<", 1)[0].strip()
    if (b := type_bounds(base)) is not None:
        iv = ivs.get(key, Interval(b[0], b[1]))
        v = 0
        if iv.lo is not None and v < iv.lo:
            v = iv.lo
        if iv.hi is not None and v > iv.hi:
            v = iv.hi
        return v
    if base == "Enum":
        vs, mask = env.enum_masks.get(key) or ((evs := _parse_enum(rty) or []), (1 << len(evs)) - 1)
        return next((name for i, name in enumerate(vs) if mask & (1 << i)), vs[0] if vs else "")
    if base == "List":
        return []
    if base in ("Bool", "Boolean"):
        return False
    if base in ("UUID", "Ref", "ref"):
        return env.known_eq_str.get(key, "u0")
    if base == "Email":
        return env.known_eq_str.get(key, "a@b.c")
    if key in env.known_eq_str:
        return env.known_eq_str[key]
    neq = env.known_neq_str.get(key, set())
    return next((c for c in ("s", "s1", "s2", "s3") if c not in neq), "s")


def _synth_entity_row(ent: Any, env: AbstractEnv, refs: Dict[str, Any]) -> Dict[str, Any]:
    ivs = dict(env.intervals)
    for _ in range(max(1, len(ent.fields))):
        for (a, b), d in sorted(env.diffs.items()):
            if a in ivs and b in ivs:
                if d.lo is not None and ivs[b].lo is not None:
                    ivs[a] = ivs[a].intersect(Interval(ivs[b].lo + d.lo, None))
                if d.hi is not None and ivs[b].hi is not None:
                    ivs[a] = ivs[a].intersect(Interval(None, ivs[b].hi + d.hi))
                if d.lo is not None and ivs[a].hi is not None:
                    ivs[b] = ivs[b].intersect(Interval(None, ivs[a].hi - d.lo))
                if d.hi is not None and ivs[a].lo is not None:
                    ivs[b] = ivs[b].intersect(Interval(ivs[a].lo - d.hi, None))
    return {f.name: _synth_val(f"{ent.name}.{f.name}", _full_ty(f.type_name, getattr(f, "type_args", None)), env, ivs, refs) for f in ent.fields}


def verify_program_constructive(program: ast.Program, transitions: TransitionProgram, source_ir: Optional[Dict[str, Any]] = None) -> VerifyReport:
    sys0 = program.first_system() if program.systems else None
    sys_name = sys0.name if sys0 else "System"
    entities, refs, principals, pols_by_ent, c_params = _sys_tables(sys0)
    obs, tiers, entries, passed = [], {}, [], True
    ir = source_ir if source_ir is not None else contract_ir(program)
    if sys0 and (getattr(sys0, "forge_joints", []) or getattr(sys0, "workflows", [])):
        obs.append(Obligation(sys_name, sys_name, "e3.external_boundary", "forge/workflow requires Z3", "needs_z3", proof_tier=TIER_REQUIRES_Z3))
        passed = False
    seed_ok: Dict[str, Tuple[Any, AbstractEnv, Dict[str, Any]]] = {}
    for ename, ent in sorted(entities.items()):
        env, dead = _entity_seed_env(ent, ename, refs=refs)
        if dead:
            obs.append(Obligation(sys_name, ename, "dof.overspecified", "entity invariants contradict", "sat", proof_tier=TIER_CONSTRUCTION))
            tiers[f"{sys_name}/{ename}/dof.overspecified"] = TIER_CONSTRUCTION
            passed = False
        else:
            row = _synth_entity_row(ent, env, refs)
            seed_ok[ename] = (ent, env, row)
            has_ax = any(getattr(inv, "scope", None) is None for inv in ent.invariants) or any(_full_ty(f.type_name, getattr(f, "type_args", None)) in refs for f in ent.fields)
            if ir is not None and has_ax:
                e = {"contract": sys_name, "entity": ename, "invariant": "non_vacuity.entity", "formula": "exists row",
                     "status": "unsat", "proof_tier": TIER_CONSTRUCTION, "witness": {"kind": "ir_non_vacuity", "rows": {"row": row}}, "assumes": []}
                if check_ir_non_vacuity(ir, e)[0]:
                    obs.append(Obligation(sys_name, ename, "non_vacuity.entity", "exists row", "unsat", proof_tier=TIER_CONSTRUCTION))
                    tiers[f"{sys_name}/{ename}/non_vacuity.entity"] = TIER_CONSTRUCTION
                    entries.append(e)
    for rel in (getattr(sys0, "relations", []) if sys0 and ir is not None else []):
        if getattr(rel, "scope", None) is not None:
            continue
        if rel.entity not in seed_ok or any(b.target_entity not in seed_ok for b in rel.bindings):
            continue
        src = dict(seed_ok[rel.entity][2])
        rows_map = {"row": src}
        ok_fk = True
        for b in rel.bindings:
            tgt = dict(seed_ok[b.target_entity][2])
            if src.get(b.fk_field) is None:
                ok_fk = False
                break
            tgt["id"] = src[b.fk_field]
            rows_map[b.fk_field] = tgt
        if ok_fk:
            inv = f"non_vacuity.relation.{rel.name}"
            e = {"contract": sys_name, "entity": rel.entity, "invariant": inv, "formula": "exists row",
                 "status": "unsat", "proof_tier": TIER_CONSTRUCTION, "witness": {"kind": "ir_non_vacuity", "rows": rows_map}, "assumes": []}
            if check_ir_non_vacuity(ir, e)[0]:
                obs.append(Obligation(sys_name, rel.entity, inv, "exists row", "unsat", proof_tier=TIER_CONSTRUCTION))
                tiers[f"{sys_name}/{rel.entity}/{inv}"] = TIER_CONSTRUCTION
                entries.append(e)
    for tr in transitions.transitions:
        t_obs, t_tiers, t_entries, tr_ok = _analyze_transition(tr, entities, refs, principals, pols_by_ent, c_params.get(tr.contract))
        obs.extend(t_obs)
        tiers.update(t_tiers)
        entries.extend(t_entries)
        passed = passed and tr_ok
    unmodelled = _unmodelled_obligations(sys0)
    for tr in list(transitions.transitions) + list(getattr(transitions, "queries", [])):
        if tr.query_includes:
            obs.append(Obligation(tr.contract, tr.contract, "query.include", "query includes require Z3",
                                  "needs_z3", proof_tier=TIER_REQUIRES_Z3))
            tiers[f"{tr.contract}/{tr.contract}/query.include"] = TIER_REQUIRES_Z3
            passed = False
        if any(isinstance(op, ast.WhereStatement) and op.order_by for op in tr.operations):
            obs.append(Obligation(tr.contract, tr.contract, "query.order_by", "ordered queries require Z3",
                                  "needs_z3", proof_tier=TIER_REQUIRES_Z3))
            tiers[f"{tr.contract}/{tr.contract}/query.order_by"] = TIER_REQUIRES_Z3
            passed = False
        if any(isinstance(op, ast.AggregateStatement) for op in tr.operations):
            obs.append(Obligation(tr.contract, tr.contract, "query.aggregate", "aggregate queries require Z3",
                                  "needs_z3", proof_tier=TIER_REQUIRES_Z3))
            tiers[f"{tr.contract}/{tr.contract}/query.aggregate"] = TIER_REQUIRES_Z3
            passed = False
        for ename in _bound_entities(tr.operations):
            for name in unmodelled.get(ename, []):
                obs.append(Obligation(tr.contract, ename, name, f"{name} is not modelled by the E3 kernel", "needs_z3", proof_tier=TIER_REQUIRES_Z3))
                tiers[f"{tr.contract}/{ename}/{name}"] = TIER_REQUIRES_Z3
                passed = False
    cert = build_proof_certificate(sys_name, entries, ir) if passed and entries else None
    return VerifyReport(obligations=obs, passed=passed, notes="E3 constructive kernel (zero Z3)", proof_tiers=tiers, proof_certificate=cert)


def classify_constructive_obligations(program: ast.Program, transitions: TransitionProgram) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    sys0 = program.first_system() if program.systems else None
    entities, refs, principals, pols_by_ent, c_params = _sys_tables(sys0)
    out: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for tr in transitions.transitions:
        _, _, entries, _ = _analyze_transition(tr, entities, refs, principals, pols_by_ent, c_params.get(tr.contract))
        for e in entries:
            if e.get("witness") is not None:
                out[(e["contract"], e["entity"], e["invariant"])] = e["witness"]
    return out
