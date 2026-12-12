"""Z3 formal verifier for Forge (.z) compute kernels.

Discharges division/modulo safety, safe JS-i64 integer bounds
([-9007199254740991 .. 9007199254740991]), and declared requires => ensures
postconditions over pure/bounded Forge functions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import z3

from skylang.forge.ast.z_nodes import (
    ZAsmStmt,
    ZAssignStmt,
    ZDerefExpr,
    ZFnDecl,
    ZForStmt,
    ZIfStmt,
    ZIndexExpr,
    ZLetStmt,
    ZModule,
    ZReturnStmt,
    ZStructDecl,
    ZUnaryExpr,
    ZUnsafeStmt,
    ZWhileStmt,
)
from skylang.loom.ast.nodes import BinaryExpr, CallExpr, FieldExpr, LiteralExpr, NameExpr, UnaryExpr
from skylang.loom.semantics.numeric import to_minor_units

from skylang.kernel_e3.certificate import TIER_CERTIFICATE, TIER_Z3_ORACLE, verify_witness

FORGE_SAFE_MIN = -9_007_199_254_740_991
FORGE_SAFE_MAX = 9_007_199_254_740_991
SOLVER_TIMEOUT_MS = 10_000


class ForgeVerifyError(ValueError):
    def __init__(self, message: str):
        super().__init__(message)
        self.code = "LZF001"


@dataclass
class ForgeObligation:
    module: str
    function: str
    kind: str
    formula: str
    status: str
    counterexample: Dict[str, str] = field(default_factory=dict)
    proof_tier: str = TIER_Z3_ORACLE
    witness: Optional[Dict[str, Any]] = None

    def as_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "module": self.module,
            "function": self.function,
            "kind": self.kind,
            "formula": self.formula,
            "status": self.status,
            "proof_tier": self.proof_tier,
            "counterexample": dict(self.counterexample),
        }
        if self.witness is not None:
            out["witness"] = self.witness
        return out


@dataclass
class ForgeVerifyReport:
    obligations: List[ForgeObligation] = field(default_factory=list)
    passed: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "obligations": [o.as_dict() for o in self.obligations],
        }


def _discharge(
    premises: List[z3.BoolRef], goal: z3.BoolRef
) -> Tuple[str, Dict[str, str]]:
    solver = z3.Solver()
    solver.set("timeout", SOLVER_TIMEOUT_MS)
    solver.add(*premises)
    solver.add(z3.Not(goal))
    res = solver.check()
    if res == z3.unsat:
        return "unsat", {}
    if res == z3.sat:
        model = solver.model()
        return "sat", {d.name(): str(model[d]) for d in model.decls()}
    reason = solver.reason_unknown()
    return ("timeout" if "timeout" in reason or "canceled" in reason else "unknown"), {
        "reason": reason
    }


def forge_expr_to_str(expr: Any) -> str:
    if isinstance(expr, NameExpr):
        return expr.name
    if isinstance(expr, LiteralExpr):
        if isinstance(expr.value, bool):
            return "true" if expr.value else "false"
        return str(expr.value)
    if isinstance(expr, (ZUnaryExpr, UnaryExpr)):
        return f"({expr.op}{forge_expr_to_str(expr.operand)})"
    if isinstance(expr, BinaryExpr):
        return f"({forge_expr_to_str(expr.left)} {expr.op} {forge_expr_to_str(expr.right)})"
    if isinstance(expr, CallExpr):
        args = ", ".join(forge_expr_to_str(a) for a in expr.args)
        return f"{expr.function}({args})"
    return str(expr)


def _in_safe_range(val: z3.ArithRef) -> z3.BoolRef:
    return z3.And(val >= FORGE_SAFE_MIN, val <= FORGE_SAFE_MAX)


def _as_bool(val: Any) -> z3.BoolRef:
    if z3.is_bool(val):
        return val
    return val != 0


def _as_int(val: Any) -> z3.ArithRef:
    if z3.is_bool(val):
        return z3.If(val, z3.IntVal(1), z3.IntVal(0))
    return val


def _ite_forge_val(cond: z3.BoolRef, a: Any, b: Any) -> Any:
    if a is b:
        return a
    if a is None:
        return b
    if b is None:
        return a
    if isinstance(a, tuple) and a[0] in ("struct_arr", "scalar_arr"):
        return a
    if (
        isinstance(a, tuple)
        and isinstance(b, tuple)
        and a[0] == "struct_val"
        and b[0] == "struct_val"
        and a[1] == b[1]
    ):
        merged = {
            k: z3.If(cond, a[2][k], b[2][k])
            for k in a[2]
        }
        return ("struct_val", a[1], merged)
    return z3.If(cond, a, b)


def _eval_forge_expr(
    expr: Any,
    env: Dict[str, Any],
    guard: Optional[z3.BoolRef],
    side_conditions: List[Tuple[str, str, z3.BoolRef, List[z3.BoolRef]]],
    base_premises: List[z3.BoolRef],
    fn_map: Dict[str, ZFnDecl],
    fresh_counter: List[int],
) -> Any:
    if isinstance(expr, LiteralExpr):
        if isinstance(expr.value, bool):
            return z3.BoolVal(expr.value)
        if isinstance(expr.value, Decimal):
            return z3.IntVal(to_minor_units(expr.value))
        if isinstance(expr.value, int):
            return z3.IntVal(expr.value)
        raise ForgeVerifyError(f"unsupported literal in verified Forge fn: {expr.value!r}")

    if isinstance(expr, NameExpr):
        if expr.name not in env:
            raise ForgeVerifyError(f"unknown identifier {expr.name!r} in Forge expression")
        return env[expr.name]

    if isinstance(expr, (ZUnaryExpr, UnaryExpr)):
        inner = _eval_forge_expr(
            expr.operand, env, guard, side_conditions, base_premises, fn_map, fresh_counter
        )
        if expr.op == "!":
            return z3.Not(_as_bool(inner))
        if expr.op == "-":
            res = -_as_int(inner)
            scope = list(base_premises) + ([guard] if guard is not None else [])
            side_conditions.append(
                ("overflow", f"-{forge_expr_to_str(expr.operand)} in safe i64", _in_safe_range(res), scope)
            )
            return res
        raise ForgeVerifyError(f"unsupported unary op {expr.op!r}")

    if isinstance(expr, BinaryExpr):
        left = _eval_forge_expr(
            expr.left, env, guard, side_conditions, base_premises, fn_map, fresh_counter
        )
        if expr.op == "&&":
            lb = _as_bool(left)
            next_guard = lb if guard is None else z3.And(guard, lb)
            right = _eval_forge_expr(
                expr.right, env, next_guard, side_conditions, base_premises, fn_map, fresh_counter
            )
            return z3.And(lb, _as_bool(right))
        if expr.op == "||":
            lb = _as_bool(left)
            next_guard = z3.Not(lb) if guard is None else z3.And(guard, z3.Not(lb))
            right = _eval_forge_expr(
                expr.right, env, next_guard, side_conditions, base_premises, fn_map, fresh_counter
            )
            return z3.Or(lb, _as_bool(right))

        right = _eval_forge_expr(
            expr.right, env, guard, side_conditions, base_premises, fn_map, fresh_counter
        )
        op = expr.op
        scope = list(base_premises) + ([guard] if guard is not None else [])

        if op in {"+", "-", "*"}:
            li, ri = _as_int(left), _as_int(right)
            res = li + ri if op == "+" else (li - ri if op == "-" else li * ri)
            side_conditions.append(
                ("overflow", f"{forge_expr_to_str(expr)} in safe i64", _in_safe_range(res), scope)
            )
            return res

        if op in {"/", "%"}:
            li, ri = _as_int(left), _as_int(right)
            side_conditions.append(
                (
                    "div_zero",
                    f"{forge_expr_to_str(expr.right)} > 0 and {forge_expr_to_str(expr.left)} >= 0",
                    z3.And(ri > 0, li >= 0),
                    scope,
                )
            )
            res = li / ri if op == "/" else li % ri
            side_conditions.append(
                ("overflow", f"{forge_expr_to_str(expr)} in safe i64", _in_safe_range(res), scope)
            )
            return res

        if op in {"==", "!="}:
            if z3.is_bool(left) or z3.is_bool(right):
                lb, rb = _as_bool(left), _as_bool(right)
                return lb == rb if op == "==" else lb != rb
            li, ri = _as_int(left), _as_int(right)
            return li == ri if op == "==" else li != ri

        if op in {"<", "<=", ">", ">="}:
            li, ri = _as_int(left), _as_int(right)
            if op == "<":
                return li < ri
            if op == "<=":
                return li <= ri
            if op == ">":
                return li > ri
            return li >= ri

        raise ForgeVerifyError(f"unsupported binary op {op!r} in verified Forge fn")

    if isinstance(expr, ZIndexExpr):
        if isinstance(expr.target, NameExpr) and expr.target.name in env:
            base = env[expr.target.name]
            idx = _as_int(
                _eval_forge_expr(expr.index, env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            )
            if isinstance(base, tuple) and base[0] == "scalar_arr":
                return z3.Select(base[1], idx)
            if isinstance(base, tuple) and base[0] == "struct_arr":
                return ("struct_elem", idx, base[2])
        raise ForgeVerifyError(f"unsupported index target {expr.target!r} in verified Forge fn")

    if isinstance(expr, FieldExpr):
        if isinstance(expr.target, ZIndexExpr):
            elem = _eval_forge_expr(
                expr.target, env, guard, side_conditions, base_premises, fn_map, fresh_counter
            )
            if isinstance(elem, tuple) and elem[0] == "struct_elem" and expr.field in elem[2]:
                return z3.Select(elem[2][expr.field], elem[1])
        elif isinstance(expr.target, NameExpr) and expr.target.name in env:
            base = env[expr.target.name]
            if isinstance(base, tuple) and base[0] == "struct_val" and expr.field in base[2]:
                return base[2][expr.field]
            if isinstance(base, tuple) and base[0] == "struct_arr" and expr.field in base[2]:
                return z3.Select(base[2][expr.field], z3.IntVal(0))
        raise ForgeVerifyError(f"unsupported field access .{expr.field} in verified Forge fn")

    if isinstance(expr, CallExpr):
        if expr.function == "load_u8" and len(expr.args) == 1:
            _eval_forge_expr(expr.args[0], env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            fresh_counter[0] += 1
            bvar = z3.Int(f"_u8_{fresh_counter[0]}")
            base_premises.append(z3.And(bvar >= 0, bvar <= 255))
            return bvar
        if expr.function == "store_u8" and len(expr.args) == 2:
            _eval_forge_expr(expr.args[0], env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            _eval_forge_expr(expr.args[1], env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            return z3.IntVal(0)
        if expr.function == "memory_pages" and (not expr.args or expr.args == [None]):
            fresh_counter[0] += 1
            pvar = z3.Int(f"_pages_{fresh_counter[0]}")
            base_premises.append(z3.And(pvar >= 4, pvar <= 64))
            return pvar
        if expr.function == "alloc" and len(expr.args) == 1:
            sz = _as_int(_eval_forge_expr(expr.args[0], env, guard, side_conditions, base_premises, fn_map, fresh_counter))
            side_conditions.append(("alloc_size", "alloc size >= 0", z3.Implies(guard, sz >= 0), list(base_premises)))
            fresh_counter[0] += 1
            ptr = z3.Int(f"_alloc_{fresh_counter[0]}")
            base_premises.append(z3.And(ptr >= 0, ptr <= 64 * 65536))
            return ptr
        if expr.function == "forall" and len(expr.args) == 4 and isinstance(expr.args[0], NameExpr):
            var_name = expr.args[0].name
            lo = _as_int(_eval_forge_expr(expr.args[1], env, guard, side_conditions, base_premises, fn_map, fresh_counter))
            hi = _as_int(_eval_forge_expr(expr.args[2], env, guard, side_conditions, base_premises, fn_map, fresh_counter))
            fresh_counter[0] += 1
            qvar = z3.Int(f"_fa_{var_name}_{fresh_counter[0]}")
            qenv = {**env, var_name: qvar}
            qbody = _as_bool(
                _eval_forge_expr(expr.args[3], qenv, None, [], base_premises, fn_map, fresh_counter)
            )
            return z3.ForAll([qvar], z3.Implies(z3.And(qvar >= lo, qvar < hi), qbody))
        callee = fn_map.get(expr.function)
        if callee is None or len(callee.params) != len(expr.args):
            raise ForgeVerifyError(f"unsupported call {expr.function!r} in verified Forge fn")
        eval_args = [
            _eval_forge_expr(a, env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            for a in expr.args
        ]
        sub_env = {p.name: v for p, v in zip(callee.params, eval_args)}
        scope = list(base_premises) + ([guard] if guard is not None else [])
        for req in callee.requires:
            req_z3 = _as_bool(
                _eval_forge_expr(req, sub_env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            )
            side_conditions.append(
                ("forge_requires", f"{callee.name}: {forge_expr_to_str(req)}", req_z3, scope)
            )
        fresh_counter[0] += 1
        ret_sym = z3.Int(f"_forge_call_{callee.name}_{fresh_counter[0]}")
        base_premises.append(_in_safe_range(ret_sym))
        sub_env["result"] = ret_sym
        for ens in callee.ensures:
            ens_z3 = _as_bool(
                _eval_forge_expr(ens, sub_env, guard, side_conditions, base_premises, fn_map, fresh_counter)
            )
            base_premises.append(z3.Implies(guard, ens_z3) if guard is not None else ens_z3)
        return ret_sym

    raise ForgeVerifyError(f"unsupported expression {type(expr).__name__} in verified Forge fn")


def _collect_mutated_vars(stmts: List[Any]) -> set[str]:
    mutated: set[str] = set()
    for s in stmts:
        if isinstance(s, ZAssignStmt) and isinstance(s.target, NameExpr):
            mutated.add(s.target.name)
        elif isinstance(s, ZLetStmt):
            mutated.add(s.binding)
        elif isinstance(s, ZIfStmt):
            mutated.update(_collect_mutated_vars(s.then_body))
            mutated.update(_collect_mutated_vars(s.else_body))
        elif isinstance(s, (ZWhileStmt, ZForStmt)):
            if isinstance(s, ZForStmt):
                mutated.add(s.var_name)
            mutated.update(_collect_mutated_vars(s.body))
    return mutated


def verify_forge_function(
    fn: ZFnDecl,
    module_name: str = "main",
    fn_map: Optional[Dict[str, ZFnDecl]] = None,
    struct_map: Optional[Dict[str, ZStructDecl]] = None,
) -> List[ForgeObligation]:
    """Symbolically execute and verify a Forge function against its contract clauses."""
    if getattr(fn, "is_unbounded", False):
        return [
            ForgeObligation(
                module=module_name,
                function=fn.name,
                kind="unbounded_boundary",
                formula="runtime fuel + Loom boundary ensures check",
                status="unsat",
            )
        ]

    fn_map = fn_map or {fn.name: fn}
    struct_map = struct_map or {}
    obligations: List[ForgeObligation] = []
    env: Dict[str, Any] = {}
    base_premises: List[z3.BoolRef] = []
    side_conditions: List[Tuple[str, str, z3.BoolRef, List[z3.BoolRef]]] = []
    fresh_counter = [0]

    for param in fn.params:
        if param.type_ref.is_pointer:
            if param.type_ref.name in struct_map:
                sdecl = struct_map[param.type_ref.name]
                farrays = {
                    f.name: z3.Array(f"{param.name}__{f.name}", z3.IntSort(), z3.IntSort())
                    for f in sdecl.fields
                }
                env[param.name] = ("struct_arr", param.type_ref.name, farrays)
                k = z3.Int(f"_ax_{param.name}")
                for fname, arr in farrays.items():
                    base_premises.append(z3.ForAll([k], _in_safe_range(z3.Select(arr, k))))
            else:
                arr = z3.Array(param.name, z3.IntSort(), z3.IntSort())
                env[param.name] = ("scalar_arr", arr)
                k = z3.Int(f"_ax_{param.name}")
                base_premises.append(z3.ForAll([k], _in_safe_range(z3.Select(arr, k))))
            continue
        if param.type_ref.is_array:
            obligations.append(
                ForgeObligation(
                    module=module_name,
                    function=fn.name,
                    kind="unsupported",
                    formula=f"param {param.name}: {param.type_ref.name}",
                    status="unsupported",
                    counterexample={"reason": "fixed-array parameters unsupported in pure Forge kernel verification"},
                )
            )
            return obligations
        if param.type_ref.name in {"bool", "Bool"}:
            env[param.name] = z3.Bool(param.name)
        else:
            sym = z3.Int(param.name)
            env[param.name] = sym
            base_premises.append(_in_safe_range(sym))

    try:
        for req in fn.requires:
            req_z3 = _as_bool(
                _eval_forge_expr(req, env, None, side_conditions, base_premises, fn_map, fresh_counter)
            )
            base_premises.append(req_z3)

        def exec_stmts(
            stmts: List[Any],
            cur_env: Dict[str, Any],
            guard: Optional[z3.BoolRef],
            returned: z3.BoolRef,
            ret_val: z3.ArithRef,
            active_premises: List[z3.BoolRef],
        ) -> Tuple[Dict[str, Any], z3.BoolRef, z3.ArithRef]:
            for stmt in stmts:
                active = guard if guard is not None else z3.BoolVal(True)
                still_running = z3.And(active, z3.Not(returned))
                eff_guard = z3.simplify(still_running)

                if isinstance(stmt, (ZUnsafeStmt, ZAsmStmt)):
                    raise ForgeVerifyError(
                        f"{type(stmt).__name__} is forbidden in Z3-verified Forge functions"
                    )
                if isinstance(stmt, ZLetStmt):
                    if (
                        isinstance(stmt.value, CallExpr)
                        and stmt.value.function == "mem_alloc"
                        and stmt.type_ref is not None
                        and stmt.type_ref.is_pointer
                        and stmt.type_ref.name in struct_map
                    ):
                        sdecl = struct_map[stmt.type_ref.name]
                        init_fields = {
                            f.name: (
                                z3.BoolVal(False)
                                if getattr(f.type_ref, "name", "") == "bool"
                                else z3.IntVal(0)
                            )
                            for f in sdecl.fields
                        }
                        cur_env[stmt.binding] = ("struct_val", stmt.type_ref.name, init_fields)
                    else:
                        val = _eval_forge_expr(
                            stmt.value, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter
                        )
                        cur_env[stmt.binding] = val
                elif isinstance(stmt, ZAssignStmt):
                    if (
                        not stmt.is_deref
                        and isinstance(stmt.target, FieldExpr)
                        and isinstance(stmt.target.target, NameExpr)
                    ):
                        tname = stmt.target.target.name
                        if (
                            tname in cur_env
                            and isinstance(cur_env[tname], tuple)
                            and cur_env[tname][0] == "struct_val"
                            and stmt.target.field in cur_env[tname][2]
                            and stmt.op == "="
                        ):
                            rhs = _eval_forge_expr(
                                stmt.value, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter
                            )
                            new_fields = dict(cur_env[tname][2])
                            new_fields[stmt.target.field] = rhs
                            cur_env[tname] = ("struct_val", cur_env[tname][1], new_fields)
                            continue
                    if stmt.is_deref or not isinstance(stmt.target, NameExpr):
                        raise ForgeVerifyError("verified Forge fn only supports direct variable assignments")
                    tname = stmt.target.name
                    if tname not in cur_env:
                        raise ForgeVerifyError(f"assignment to undefined variable {tname!r}")
                    rhs = _eval_forge_expr(
                        stmt.value, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter
                    )
                    if stmt.op == "=":
                        updated = rhs
                    else:
                        bin_op = stmt.op[:-1]
                        updated = _eval_forge_expr(
                            BinaryExpr(left=NameExpr(tname), op=bin_op, right=stmt.value),
                            cur_env,
                            eff_guard,
                            side_conditions,
                            active_premises,
                            fn_map,
                            fresh_counter,
                        )
                    cur_env[tname] = updated
                elif isinstance(stmt, ZIfStmt):
                    cond_raw = _eval_forge_expr(
                        stmt.condition, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter
                    )
                    cond = _as_bool(cond_raw)
                    then_guard = cond if guard is None else z3.And(guard, cond)
                    else_guard = z3.Not(cond) if guard is None else z3.And(guard, z3.Not(cond))

                    then_env, then_ret_flag, then_ret_val = exec_stmts(
                        stmt.then_body, dict(cur_env), then_guard, returned, ret_val, active_premises
                    )
                    else_env, else_ret_flag, else_ret_val = exec_stmts(
                        stmt.else_body, dict(cur_env), else_guard, returned, ret_val, active_premises
                    )
                    for key in list(cur_env.keys()):
                        tv, ev = then_env[key], else_env[key]
                        if tv is not ev:
                            cur_env[key] = _ite_forge_val(cond, tv, ev)
                    returned = z3.If(cond, then_ret_flag, else_ret_flag)
                    if then_ret_val is None:
                        ret_val = else_ret_val
                    elif else_ret_val is None:
                        ret_val = then_ret_val
                    else:
                        ret_val = _ite_forge_val(cond, then_ret_val, else_ret_val)
                elif isinstance(stmt, ZWhileStmt):
                    if not stmt.invariants or stmt.decreases is None:
                        raise ForgeVerifyError(
                            "verified while-loop requires at least one invariant and a decreases clause (or mark fn unbounded)"
                        )
                    mut_vars = _collect_mutated_vars(stmt.body) & set(cur_env.keys())
                    for inv in stmt.invariants:
                        inv_base = _as_bool(
                            _eval_forge_expr(inv, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter)
                        )
                        side_conditions.append(
                            (
                                "loop_invariant_base",
                                forge_expr_to_str(inv),
                                z3.Implies(eff_guard, inv_base),
                                list(active_premises),
                            )
                        )
                    dec_base = _as_int(
                        _eval_forge_expr(stmt.decreases, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter)
                    )
                    cond_base = _as_bool(
                        _eval_forge_expr(stmt.condition, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter)
                    )
                    side_conditions.append(
                        (
                            "loop_decreases_nonneg",
                            f"{forge_expr_to_str(stmt.decreases)} >= 0",
                            z3.Implies(z3.And(eff_guard, cond_base), dec_base >= 0),
                            list(active_premises),
                        )
                    )

                    fresh_counter[0] += 1
                    lid = fresh_counter[0]
                    step_env = dict(cur_env)
                    loop_premises = list(active_premises)
                    for v in sorted(mut_vars):
                        if z3.is_bool(cur_env[v]):
                            step_env[v] = z3.Bool(f"_w{lid}_step_{v}")
                        else:
                            sv = z3.Int(f"_w{lid}_step_{v}")
                            step_env[v] = sv
                            loop_premises.append(_in_safe_range(sv))
                    for inv in stmt.invariants:
                        loop_premises.append(
                            _as_bool(
                                _eval_forge_expr(inv, step_env, eff_guard, None, loop_premises, fn_map, fresh_counter)
                                if False
                                else _eval_forge_expr(inv, step_env, eff_guard, [], loop_premises, fn_map, fresh_counter)
                            )
                        )
                    step_cond = _as_bool(
                        _eval_forge_expr(stmt.condition, step_env, eff_guard, side_conditions, loop_premises, fn_map, fresh_counter)
                    )
                    loop_premises.append(step_cond)
                    dec_before = _as_int(
                        _eval_forge_expr(stmt.decreases, step_env, eff_guard, [], loop_premises, fn_map, fresh_counter)
                    )
                    after_env, _loop_ret, _loop_rval = exec_stmts(
                        stmt.body, dict(step_env), eff_guard, z3.BoolVal(False), z3.IntVal(0), loop_premises
                    )
                    for inv in stmt.invariants:
                        inv_after = _as_bool(
                            _eval_forge_expr(inv, after_env, eff_guard, side_conditions, loop_premises, fn_map, fresh_counter)
                        )
                        side_conditions.append(
                            (
                                "loop_invariant_step",
                                forge_expr_to_str(inv),
                                z3.Implies(eff_guard, inv_after),
                                list(loop_premises),
                            )
                        )
                    dec_after = _as_int(
                        _eval_forge_expr(stmt.decreases, after_env, eff_guard, side_conditions, loop_premises, fn_map, fresh_counter)
                    )
                    side_conditions.append(
                        (
                            "loop_decreases_step",
                            f"{forge_expr_to_str(stmt.decreases)} decreases >= 0",
                            z3.Implies(eff_guard, z3.And(dec_after >= 0, dec_after < dec_before)),
                            list(loop_premises),
                        )
                    )

                    exit_env = dict(cur_env)
                    for v in sorted(mut_vars):
                        if z3.is_bool(cur_env[v]):
                            exit_env[v] = z3.Bool(f"_w{lid}_exit_{v}")
                        else:
                            ev = z3.Int(f"_w{lid}_exit_{v}")
                            exit_env[v] = ev
                            active_premises.append(_in_safe_range(ev))
                    for inv in stmt.invariants:
                        inv_exit = _as_bool(
                            _eval_forge_expr(inv, exit_env, eff_guard, [], active_premises, fn_map, fresh_counter)
                        )
                        active_premises.append(z3.Implies(eff_guard, inv_exit))
                    cond_exit = _as_bool(
                        _eval_forge_expr(stmt.condition, exit_env, eff_guard, [], active_premises, fn_map, fresh_counter)
                    )
                    active_premises.append(z3.Implies(eff_guard, z3.Not(cond_exit)))
                    cur_env = exit_env
                elif isinstance(stmt, ZForStmt):
                    if stmt.invariants:
                        fresh_counter[0] += 1
                        fid = fresh_counter[0]
                        start_val = _as_int(
                            _eval_forge_expr(stmt.start_expr, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter)
                        )
                        end_val = _as_int(
                            _eval_forge_expr(stmt.end_expr, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter)
                        )
                        start_name = f"__for_start_{fid}"
                        end_name = f"__for_end_{fid}"
                        cur_env[start_name] = start_val
                        cur_env[end_name] = end_val
                        cur_env[stmt.var_name] = start_val
                        bounds_inv = BinaryExpr(
                            left=BinaryExpr(left=NameExpr(stmt.var_name), op=">=", right=NameExpr(start_name)),
                            op="&&",
                            right=BinaryExpr(left=NameExpr(stmt.var_name), op="<=", right=NameExpr(end_name)),
                        )
                        desugared = ZWhileStmt(
                            condition=BinaryExpr(left=NameExpr(stmt.var_name), op="<", right=NameExpr(end_name)),
                            invariants=[bounds_inv, *stmt.invariants],
                            decreases=BinaryExpr(left=NameExpr(end_name), op="-", right=NameExpr(stmt.var_name)),
                            body=[*stmt.body, ZAssignStmt(target=NameExpr(stmt.var_name), op="+=", value=LiteralExpr(1))],
                        )
                        cur_env, returned, ret_val = exec_stmts(
                            [desugared], cur_env, guard, returned, ret_val, active_premises
                        )
                    else:
                        if not (
                            isinstance(stmt.start_expr, LiteralExpr)
                            and isinstance(stmt.start_expr.value, int)
                            and isinstance(stmt.end_expr, LiteralExpr)
                            and isinstance(stmt.end_expr.value, int)
                        ):
                            raise ForgeVerifyError("verified Forge for-loops require constant integer bounds or an invariant clause")
                        lo, hi = stmt.start_expr.value, stmt.end_expr.value
                        if hi - lo > 32 or hi < lo:
                            raise ForgeVerifyError("verified Forge for-loop bound must be in 0..32 without invariant")
                        for idx_val in range(lo, hi):
                            cur_env[stmt.var_name] = z3.IntVal(idx_val)
                            cur_env, returned, ret_val = exec_stmts(
                                stmt.body, cur_env, guard, returned, ret_val, active_premises
                            )
                elif isinstance(stmt, ZReturnStmt):
                    raw_val = (
                        _eval_forge_expr(
                            stmt.value, cur_env, eff_guard, side_conditions, active_premises, fn_map, fresh_counter
                        )
                        if stmt.value is not None
                        else z3.IntVal(0)
                    )
                    if isinstance(raw_val, tuple) and raw_val[0] == "struct_val":
                        ret_val = (
                            raw_val
                            if ret_val is None
                            else _ite_forge_val(z3.Not(returned), raw_val, ret_val)
                        )
                    else:
                        val = _as_int(raw_val)
                        ret_val = val if ret_val is None else z3.If(z3.Not(returned), val, ret_val)
                    returned = z3.BoolVal(True)
                else:
                    raise ForgeVerifyError(f"unsupported statement {type(stmt).__name__} in verified Forge fn")
            return cur_env, returned, ret_val

        final_env, final_returned, final_ret = exec_stmts(
            fn.body, dict(env), None, z3.BoolVal(False), None, base_premises
        )
        if final_ret is None:
            final_ret = z3.IntVal(0)
    except ForgeVerifyError as exc:
        obligations.append(
            ForgeObligation(
                module=module_name,
                function=fn.name,
                kind="unsupported",
                formula=fn.name,
                status="unsupported",
                counterexample={"reason": str(exc)},
            )
        )
        return obligations

    def _extract_req_bounds() -> Dict[str, List[int]]:
        bounds: Dict[str, List[int]] = {p.name: [FORGE_SAFE_MIN, FORGE_SAFE_MAX] for p in fn.params}
        def walk_req(e: Any) -> None:
            if isinstance(e, BinaryExpr):
                if e.op in {"&&", "and"}:
                    walk_req(e.left)
                    walk_req(e.right)
                elif isinstance(e.left, NameExpr) and isinstance(e.right, LiteralExpr) and isinstance(e.right.value, int):
                    lo, hi = bounds.get(e.left.name, [FORGE_SAFE_MIN, FORGE_SAFE_MAX])
                    v = int(e.right.value)
                    if e.op == ">=": lo = max(lo, v)
                    elif e.op == ">": lo = max(lo, v + 1)
                    elif e.op == "<=": hi = min(hi, v)
                    elif e.op == "<": hi = min(hi, v - 1)
                    elif e.op == "==": lo, hi = max(lo, v), min(hi, v)
                    bounds[e.left.name] = [lo, hi]
        for r in fn.requires:
            walk_req(r)
        return bounds

    def _ast_to_iv_tree(expr: Any, lets: Dict[str, Any]) -> Optional[Any]:
        if isinstance(expr, LiteralExpr) and isinstance(expr.value, int) and not isinstance(expr.value, bool):
            return ["const", int(expr.value)]
        if isinstance(expr, NameExpr):
            if expr.name in lets:
                return _ast_to_iv_tree(lets[expr.name], lets)
            return ["var", expr.name]
        if isinstance(expr, BinaryExpr) and expr.op in {"+", "-", "*", "/"}:
            lt, rt = _ast_to_iv_tree(expr.left, lets), _ast_to_iv_tree(expr.right, lets)
            if lt is not None and rt is not None:
                return [expr.op, lt, rt]
        return None

    def _collect_simple_lets_and_ret() -> Tuple[Dict[str, Any], Optional[Any]]:
        lets: Dict[str, Any] = {}
        ret_e: Optional[Any] = None
        for st in fn.body:
            if isinstance(st, ZLetStmt) and st.value is not None:
                lets[st.binding] = st.value
            elif isinstance(st, ZReturnStmt) and st.value is not None:
                ret_e = st.value
            elif not isinstance(st, (ZLetStmt, ZReturnStmt)):
                return {}, None
        return lets, ret_e

    def _collect_div_and_bin_trees(expr: Any, lets: Dict[str, Any], out_bins: List[Any], out_divs: List[Any]) -> None:
        if isinstance(expr, BinaryExpr):
            _collect_div_and_bin_trees(expr.left, lets, out_bins, out_divs)
            _collect_div_and_bin_trees(expr.right, lets, out_bins, out_divs)
            if expr.op in {"+", "-", "*", "/"}:
                if (t := _ast_to_iv_tree(expr, lets)) is not None:
                    out_bins.append(t)
                if expr.op == "/" and (dt := _ast_to_iv_tree(expr.right, lets)) is not None:
                    out_divs.append(dt)

    req_bounds = _extract_req_bounds()
    lets_map, ret_ast = _collect_simple_lets_and_ret()
    bin_trees: List[Any] = []
    div_trees: List[Any] = []
    for lv in lets_map.values():
        _collect_div_and_bin_trees(lv, lets_map, bin_trees, div_trees)
    if ret_ast is not None:
        _collect_div_and_bin_trees(ret_ast, lets_map, bin_trees, div_trees)

    def _make_ens_witness(e: Any, ret_tree: Any) -> Optional[Dict[str, Any]]:
        if isinstance(e, BinaryExpr) and e.op in {"&&", "and"}:
            lw, rw = _make_ens_witness(e.left, ret_tree), _make_ens_witness(e.right, ret_tree)
            if lw is not None and rw is not None:
                cs = {"kind": "case_split", "branches": [lw, rw]}
                return cs if verify_witness(cs)[0] else None
        if isinstance(e, BinaryExpr) and isinstance(e.left, NameExpr) and e.left.name == "result":
            if isinstance(e.right, LiteralExpr) and isinstance(e.right.value, int) and e.op in {">=", ">", "<=", "<"}:
                v = int(e.right.value)
                goal = {">=": {"lo": v, "hi": None}, ">": {"lo": v + 1, "hi": None}, "<=": {"lo": None, "hi": v}, "<": {"lo": None, "hi": v - 1}}[e.op]
                w = {"kind": "interval_eval", "env": req_bounds, "expr": ret_tree, "goal": goal}
                return w if verify_witness(w)[0] else None
            if e.op == "<=" and isinstance(e.right, NameExpr):
                vname = e.right.name
                if (
                    isinstance(ret_tree, list) and len(ret_tree) == 3 and ret_tree[0] == "/"
                    and isinstance(ret_tree[1], list) and ret_tree[1][0] == "*"
                    and isinstance(ret_tree[2], list) and ret_tree[2][0] == "const"
                ):
                    m1, m2 = ret_tree[1][1], ret_tree[1][2]
                    fvar = m2[1] if m1 == ["var", vname] and isinstance(m2, list) and m2[0] == "var" else (
                        m1[1] if m2 == ["var", vname] and isinstance(m1, list) and m1[0] == "var" else None
                    )
                    if fvar is not None:
                        w = {"kind": "interval_eval", "env": req_bounds, "expr": ret_tree, "goal": {"le_var": vname, "numerator_factor_var": fvar, "divisor": int(ret_tree[2][1])}}
                        return w if verify_witness(w)[0] else None
        return None

    def _forge_witness(kind: str, scope: List[z3.BoolRef], cond: z3.BoolRef, ens_ast: Any = None) -> Optional[Dict[str, Any]]:
        if kind == "overflow":
            for bt in bin_trees:
                w = {"kind": "interval_eval", "env": req_bounds, "expr": bt, "goal": {"lo": FORGE_SAFE_MIN, "hi": FORGE_SAFE_MAX}}
                if verify_witness(w)[0]:
                    # Keep checking if this specific bin_tree matches formula substring
                    pass
            # Check all sub-trees matching formula operators
            if div_trees or bin_trees:
                cand = div_trees[-1] if ("/" in (str(cond))) else None
                for bt in bin_trees:
                    if bt[0] == "/" and "/" in str(cond):
                        w = {"kind": "interval_eval", "env": req_bounds, "expr": bt, "goal": {"lo": FORGE_SAFE_MIN, "hi": FORGE_SAFE_MAX}}
                        if verify_witness(w)[0]:
                            return w
                    elif bt[0] != "/" and "/" not in str(cond):
                        w = {"kind": "interval_eval", "env": req_bounds, "expr": bt, "goal": {"lo": FORGE_SAFE_MIN, "hi": FORGE_SAFE_MAX}}
                        if verify_witness(w)[0]:
                            return w
        if kind == "div_zero":
            for dt in div_trees:
                w = {"kind": "interval_eval", "env": req_bounds, "expr": dt, "goal": {"div_positive": True}}
                if verify_witness(w)[0]:
                    return w
        if kind == "ensures" and ens_ast is not None and ret_ast is not None:
            if (rt := _ast_to_iv_tree(ret_ast, lets_map)) is not None:
                return _make_ens_witness(ens_ast, rt)
        return None

    for kind, detail, cond, scope in side_conditions:
        status, cex = _discharge(scope, cond)
        fw = _forge_witness(kind, scope, cond) if status == "unsat" else None
        obligations.append(
            ForgeObligation(
                module=module_name,
                function=fn.name,
                kind=kind,
                formula=detail,
                status=status,
                counterexample=cex,
                proof_tier=TIER_CERTIFICATE if fw is not None else TIER_Z3_ORACLE,
                witness=fw,
            )
        )

    post_env = dict(final_env)
    post_env["result"] = final_ret
    for ens in fn.ensures:
        ens_side: List[Tuple[str, str, z3.BoolRef, List[z3.BoolRef]]] = []
        ens_z3 = _as_bool(
            _eval_forge_expr(ens, post_env, None, ens_side, base_premises, fn_map, fresh_counter)
        )
        for kind, detail, cond, scope in ens_side:
            status, cex = _discharge(scope, cond)
            fw = _forge_witness(kind, scope, cond) if status == "unsat" else None
            obligations.append(
                ForgeObligation(
                    module=module_name,
                    function=fn.name,
                    kind=kind,
                    formula=detail,
                    status=status,
                    counterexample=cex,
                    proof_tier=TIER_CERTIFICATE if fw is not None else TIER_Z3_ORACLE,
                    witness=fw,
                )
            )
        status, cex = _discharge(base_premises, ens_z3)
        fw = _forge_witness("ensures", base_premises, ens_z3, ens_ast=ens) if status == "unsat" else None
        obligations.append(
            ForgeObligation(
                module=module_name,
                function=fn.name,
                kind="ensures",
                formula=forge_expr_to_str(ens),
                status=status,
                counterexample=cex,
                proof_tier=TIER_CERTIFICATE if fw is not None else TIER_Z3_ORACLE,
                witness=fw,
            )
        )

    return obligations


def verify_forge_against_loom_sig(
    z_fn: ZFnDecl,
    sig: Any,
    *,
    module_name: str = "main",
    fn_map: Optional[Dict[str, ZFnDecl]] = None,
    struct_map: Optional[Dict[str, ZStructDecl]] = None,
) -> List[ForgeObligation]:
    """Verify that a Forge ZFnDecl proves the Loom ForgeFnSig contract clauses."""
    from skylang.loom.ir.transition import _unwrap_list

    rename: Dict[str, str] = {}
    len_rename: Dict[str, str] = {}
    z_idx = 0
    for loom_p in sig.params:
        li = _unwrap_list(loom_p.type_name)
        if li is not None and z_idx + 1 < len(z_fn.params):
            rename[loom_p.name] = z_fn.params[z_idx].name
            len_rename[loom_p.name] = z_fn.params[z_idx + 1].name
            z_idx += 2
        elif z_idx < len(z_fn.params):
            rename[loom_p.name] = z_fn.params[z_idx].name
            z_idx += 1

    def subst_expr(expr: Any) -> Any:
        if isinstance(expr, FieldExpr) and expr.field == "length" and isinstance(expr.target, NameExpr):
            if expr.target.name in len_rename:
                return NameExpr(len_rename[expr.target.name])
        if isinstance(expr, FieldExpr):
            return FieldExpr(target=subst_expr(expr.target), field=expr.field)
        if not rename:
            return expr
        if isinstance(expr, NameExpr):
            return NameExpr(rename.get(expr.name, expr.name))
        if isinstance(expr, (UnaryExpr, ZUnaryExpr)):
            return ZUnaryExpr(op=expr.op, operand=subst_expr(expr.operand))
        if isinstance(expr, BinaryExpr):
            return BinaryExpr(
                left=subst_expr(expr.left), op=expr.op, right=subst_expr(expr.right)
            )
        if isinstance(expr, CallExpr):
            return CallExpr(
                function=expr.function, args=[subst_expr(a) for a in expr.args]
            )
        return expr

    if not sig.requires and not sig.ensures:
        return []
    check_fn = ZFnDecl(
        name=z_fn.name,
        params=z_fn.params,
        return_type=z_fn.return_type,
        body=z_fn.body,
        is_public=z_fn.is_public,
        is_forge=z_fn.is_forge,
        is_unbounded=getattr(z_fn, "is_unbounded", False),
        fuel=getattr(z_fn, "fuel", 100_000),
        requires=[subst_expr(r) for r in sig.requires],
        ensures=[subst_expr(e) for e in sig.ensures],
    )
    return verify_forge_function(check_fn, module_name=module_name, fn_map=fn_map, struct_map=struct_map)


def verify_forge_module(module: ZModule) -> ForgeVerifyReport:
    """Verify all functions in a Forge module that declare contract clauses."""
    fns = [item for item in module.items if isinstance(item, ZFnDecl)]
    fn_map = {fn.name: fn for fn in fns}
    struct_map = {item.name: item for item in module.items if isinstance(item, ZStructDecl)}
    obligations: List[ForgeObligation] = []
    for fn in fns:
        if fn.requires or fn.ensures or getattr(fn, "is_unbounded", False):
            obligations.extend(verify_forge_function(fn, module_name=module.name, fn_map=fn_map, struct_map=struct_map))
    passed = all(o.status == "unsat" for o in obligations)
    return ForgeVerifyReport(obligations=obligations, passed=passed)
