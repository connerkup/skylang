"""Lower a Y0 clay subset to Y0 IR constructor source (for y0_codegen)."""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from skylang.loom.ast.nodes import (
    BinaryExpr,
    CallExpr,
    ClayProgram,
    ConstructorPattern,
    ExprStatement,
    Expression,
    LetStatement,
    LiteralExpr,
    LiteralPattern,
    MatchExpr,
    NameExpr,
    SeamEnsureStatement,
    VarPattern,
    WildcardPattern,
)
from skylang.loom.parser import parse_clay

# ADT heap layout matches bytecode_compiler / y0_heap: tag @0, field i @ 8*(i+1).
_FIELD_STRIDE = 8


class ClayToIRError(ValueError):
    pass


# ctor name → (tag_index, field_count)
AdtRegistry = Dict[str, Tuple[int, int]]


def clay_to_ir_ctor(source: str, *, entry: int | None = None) -> str:
    clay = parse_clay(source)
    return clay_program_to_ir_ctor(clay, entry=entry)


def clay_program_to_ir_ctor(clay: ClayProgram, *, entry: int | None = None) -> str:
    if not clay.functions:
        raise ClayToIRError("clay program has no functions")

    adt_registry = _adt_registry(clay)
    adt_constructors = set(adt_registry.keys())
    fn_names = [fn.name for fn in clay.functions]
    name_to_id = {name: i for i, name in enumerate(fn_names)}
    user_fns = set(fn_names)

    main = None
    for fn in clay.functions:
        if fn.name == "main":
            main = fn
            break
    if main is None:
        if len(clay.functions) == 1:
            main = clay.functions[0]
        elif entry is not None:
            if entry < 0 or entry >= len(clay.functions):
                raise ClayToIRError(
                    f"entry fid {entry} out of range for {len(clay.functions)} functions"
                )
            main = clay.functions[entry]
        else:
            main = clay.functions[0]
    has_main = any(fn.name == "main" for fn in clay.functions)
    if main.params and has_main:
        raise ClayToIRError("Y0 clay_to_ir main must take no parameters")

    needs_module = len(clay.functions) > 1 or _body_calls_user_fn(main.body, user_fns)
    if not needs_module:
        env: Dict[str, int] = {}
        return f"P({_stmts_to_expr(main.body, env, name_to_id, adt_constructors, adt_registry)})"

    fns_ctor = "Fnil()"
    for fn in reversed(clay.functions):
        params = {p.name: i for i, p in enumerate(fn.params[:3])}
        if len(fn.params) > 3:
            raise ClayToIRError(
                f"Y0 clay_to_ir supports at most 3 parameters per function "
                f"(got {len(fn.params)} on {fn.name!r}; M6g-B thin: helper-split / Ctx-elim)"
            )
        env = {}
        body = _stmts_to_expr(
            fn.body, env, name_to_id, adt_constructors, adt_registry, params=params
        )
        fid = name_to_id[fn.name]
        arity = len(fn.params)
        fns_ctor = f"Fcons(F({fid}, {arity}, {body}), {fns_ctor})"
    entry_fid = entry if entry is not None else name_to_id[main.name]
    return f"M({entry_fid}, {fns_ctor})"


def _adt_registry(clay: ClayProgram) -> AdtRegistry:
    """Map constructor name → (tag, field_count); tags are 0-based per ADT decl order."""
    reg: AdtRegistry = {}
    for adt in clay.adts:
        for tag_idx, variant in enumerate(adt.variants):
            if variant.name in reg:
                raise ClayToIRError(f"duplicate ADT constructor {variant.name!r}")
            reg[variant.name] = (tag_idx, len(variant.fields))
    return reg


def _body_calls_user_fn(stmts: List, user_fns: Set[str]) -> bool:
    for stmt in stmts:
        if isinstance(stmt, LetStatement) and _expr_calls_user_fn(stmt.value, user_fns):
            return True
        if isinstance(stmt, ExprStatement) and _expr_calls_user_fn(stmt.expression, user_fns):
            return True
    return False


def _expr_calls_user_fn(expr: Expression, user_fns: Set[str]) -> bool:
    if isinstance(expr, CallExpr):
        if expr.function in user_fns:
            return True
        return any(_expr_calls_user_fn(a, user_fns) for a in expr.args)
    if isinstance(expr, BinaryExpr):
        return _expr_calls_user_fn(expr.left, user_fns) or _expr_calls_user_fn(
            expr.right, user_fns
        )
    if isinstance(expr, MatchExpr):
        if _expr_calls_user_fn(expr.expr, user_fns):
            return True
        return any(_expr_calls_user_fn(arm.body, user_fns) for arm in expr.arms)
    return False


def _stmts_to_expr(
    stmts: List,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Optional[Dict[str, int]] = None,
) -> str:
    if not stmts:
        raise ClayToIRError("empty function body")
    return _stmts_from(
        stmts, 0, env, name_to_id, adt_constructors, adt_registry, params or {}
    )


def _stmts_from(
    stmts: List,
    i: int,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    if i >= len(stmts):
        raise ClayToIRError("control fell off body without return")
    stmt = stmts[i]
    if isinstance(stmt, LetStatement):
        if stmt.binding in env:
            slot = env[stmt.binding]
        else:
            slot = _fresh_slot(env)
            env = dict(env)
            env[stmt.binding] = slot
        val = _expr_to_ir(
            stmt.value, env, name_to_id, adt_constructors, adt_registry, params
        )
        body = _stmts_from(
            stmts, i + 1, env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Let({slot}, {val}, {body})"
    if isinstance(stmt, SeamEnsureStatement):
        # Reuse one throwaway slot for all ensures in the fn (≤3-local budget).
        if "__assert" in env:
            slot = env["__assert"]
        else:
            slot = _fresh_slot(env)
            env = dict(env)
            env["__assert"] = slot
        code = _reject_code_int(stmt.reject_code)
        cond = _expr_to_ir(
            stmt.condition, env, name_to_id, adt_constructors, adt_registry, params
        )
        body = _stmts_from(
            stmts, i + 1, env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Let({slot}, Assert({cond}, {code}), {body})"
    if isinstance(stmt, ExprStatement):
        if i != len(stmts) - 1:
            raise ClayToIRError("return/expression must be the final statement")
        return _expr_to_ir(
            stmt.expression, env, name_to_id, adt_constructors, adt_registry, params
        )
    raise ClayToIRError(f"unsupported statement {type(stmt).__name__}")


def _reject_code_int(code: str) -> int:
    if code.isdigit():
        return int(code)
    raise ClayToIRError(
        f"Y0 clay_to_ir ensure reject code must be numeric digits, got {code!r}"
    )


def _fresh_slot(env: Dict[str, int]) -> int:
    used = set(env.values())
    for i in range(3):
        if i not in used:
            return i
    raise ClayToIRError("Y0 clay_to_ir supports at most 3 locals (r8..r10)")


def _expr_to_ir(
    expr: Expression,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    if isinstance(expr, LiteralExpr):
        if isinstance(expr.value, bool):
            return f"Num({1 if expr.value else 0})"
        if isinstance(expr.value, int):
            return f"Num({int(expr.value)})"
        raise ClayToIRError(f"unsupported literal {expr.value!r}")
    if isinstance(expr, NameExpr):
        if expr.name in env:
            return f"Var({env[expr.name]})"
        if expr.name in params:
            return f"Arg({params[expr.name]})"
        raise ClayToIRError(f"unbound name {expr.name!r}")
    if isinstance(expr, BinaryExpr):
        left = _expr_to_ir(
            expr.left, env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            expr.right, env, name_to_id, adt_constructors, adt_registry, params
        )
        if expr.op == "+":
            return f"Add({left}, {right})"
        if expr.op == "-":
            return f"Sub({left}, {right})"
        if expr.op == "==":
            return f"Eq({left}, {right})"
        if expr.op == "<":
            return f"Lt({left}, {right})"
        raise ClayToIRError(f"unsupported operator {expr.op!r}")
    if isinstance(expr, MatchExpr):
        return _match_to_ir(
            expr, env, name_to_id, adt_constructors, adt_registry, params
        )
    if isinstance(expr, CallExpr):
        return _call_to_ir(
            expr, env, name_to_id, adt_constructors, adt_registry, params
        )
    raise ClayToIRError(f"unsupported expression {type(expr).__name__}")


def _int_literal(expr: Expression, what: str) -> int:
    if isinstance(expr, LiteralExpr) and isinstance(expr.value, int) and not isinstance(
        expr.value, bool
    ):
        return int(expr.value)
    raise ClayToIRError(f"{what} must be an integer literal")


def _try_int_literal(expr: Expression) -> int | None:
    if isinstance(expr, LiteralExpr) and isinstance(expr.value, int) and not isinstance(
        expr.value, bool
    ):
        return int(expr.value)
    return None


# Thin-lock register band for dynamic enc_i rd/rs ladders (sp=12 inclusive).
_ENC_REG_LO = 0
_ENC_REG_HI = 12


def _enc_i_rs_ladder(op: int, rd: int, rs_ir: str, imm_ir: str) -> str:
    """Eq/If ladder: dynamic rs → literal EncI arms (no IR type change)."""
    acc = f"EncI({op}, {rd}, {_ENC_REG_HI}, {imm_ir})"
    for r in range(_ENC_REG_HI - 1, _ENC_REG_LO - 1, -1):
        acc = (
            f"If(Eq({rs_ir}, Num({r})), EncI({op}, {rd}, {r}, {imm_ir}), {acc})"
        )
    return acc


def _enc_i_rd_ladder(op: int, rd_ir: str, rs: int, imm_ir: str) -> str:
    """Eq/If ladder: dynamic rd → literal EncI arms."""
    acc = f"EncI({op}, {_ENC_REG_HI}, {rs}, {imm_ir})"
    for r in range(_ENC_REG_HI - 1, _ENC_REG_LO - 1, -1):
        acc = (
            f"If(Eq({rd_ir}, Num({r})), EncI({op}, {r}, {rs}, {imm_ir}), {acc})"
        )
    return acc


def _enc_i_to_ir(
    args: List[Expression],
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    """Lower enc_i; allow one dynamic rd or rs via match ladder (push_reg/move)."""
    if len(args) != 4:
        raise ClayToIRError("enc_i expects 4 arguments")
    op_lit = _try_int_literal(args[0])
    rd_lit = _try_int_literal(args[1])
    rs_lit = _try_int_literal(args[2])
    imm = _expr_to_ir(
        args[3], env, name_to_id, adt_constructors, adt_registry, params
    )
    if op_lit is not None and rd_lit is not None and rs_lit is not None:
        return f"EncI({op_lit}, {rd_lit}, {rs_lit}, {imm})"
    if op_lit is None:
        raise ClayToIRError("enc_i op must be an integer literal")
    if rd_lit is not None and rs_lit is None:
        rs_ir = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return _enc_i_rs_ladder(op_lit, rd_lit, rs_ir, imm)
    if rd_lit is None and rs_lit is not None:
        rd_ir = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return _enc_i_rd_ladder(op_lit, rd_ir, rs_lit, imm)
    raise ClayToIRError(
        "enc_i supports at most one dynamic rd or rs under thin clay_to_ir"
    )


def _call_to_ir(
    expr: CallExpr,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    fn = expr.function
    if fn == "peek":
        if len(expr.args) != 2:
            raise ClayToIRError("peek expects 2 arguments")
        base = _expr_to_ir(
            expr.args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(expr.args[1], "peek offset")
        return f"Peek({base}, {off})"
    if fn == "poke":
        if len(expr.args) != 3:
            raise ClayToIRError("poke expects 3 arguments")
        base = _expr_to_ir(
            expr.args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(expr.args[1], "poke offset")
        val = _expr_to_ir(
            expr.args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Poke({base}, {off}, {val})"
    if fn == "print":
        if len(expr.args) != 1:
            raise ClayToIRError("print expects 1 argument")
        val = _expr_to_ir(
            expr.args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Print({val})"
    if fn == "assert":
        if len(expr.args) != 2:
            raise ClayToIRError("assert expects 2 arguments (cond, code)")
        cond = _expr_to_ir(
            expr.args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        code = _int_literal(expr.args[1], "assert reject code")
        return f"Assert({cond}, {code})"
    if fn == "enc_i":
        return _enc_i_to_ir(
            expr.args, env, name_to_id, adt_constructors, adt_registry, params
        )
    if fn == "enc_r":
        if len(expr.args) != 4:
            raise ClayToIRError("enc_r expects 4 arguments")
        op = _int_literal(expr.args[0], "enc_r op")
        rd = _int_literal(expr.args[1], "enc_r rd")
        rs = _int_literal(expr.args[2], "enc_r rs")
        rt = _int_literal(expr.args[3], "enc_r rt")
        return f"EncR({op}, {rd}, {rs}, {rt})"
    # C1j: explicit Num/Add ctor calls → dual codegen Num/Add (not Num@0→HNum).
    if fn == "Num":
        if len(expr.args) != 1:
            raise ClayToIRError("Num expects 1 argument")
        lit = _try_int_literal(expr.args[0])
        if lit is not None:
            return f"Num({lit})"
        val = _expr_to_ir(
            expr.args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Num({val})"
    if fn == "Add":
        if len(expr.args) != 2:
            raise ClayToIRError("Add expects 2 arguments")
        left = _expr_to_ir(
            expr.args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            expr.args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Add({left}, {right})"
    if fn in adt_constructors:
        return _adt_ctor_to_ir(
            fn, expr.args, env, name_to_id, adt_constructors, adt_registry, params
        )
    if fn not in name_to_id:
        raise ClayToIRError(f"unsupported call target {fn!r}")
    fid = name_to_id[fn]
    args = [
        _expr_to_ir(a, env, name_to_id, adt_constructors, adt_registry, params)
        for a in expr.args
    ]
    if len(args) == 0:
        return f"Call0({fid})"
    if len(args) == 1:
        return f"Call1({fid}, {args[0]})"
    if len(args) == 2:
        return f"Call2({fid}, {args[0]}, {args[1]})"
    if len(args) == 3:
        return f"Call3({fid}, {args[0]}, {args[1]}, {args[2]})"
    raise ClayToIRError("Y0 clay_to_ir supports Call0/Call1/Call2/Call3 only")


def _adt_ctor_to_ir(
    fn: str,
    args: List[Expression],
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    """Lower subject-Expr ADT constructors to H* heap nodes (M6e/M6f surface).

    Dual-surface (Num+HNum both in registry and Num tag ≠ 0, e.g. y0_codegen):
    plain Num/Add/Sub/Var/Let/Eq/Lt/If/Arg/Call0–3/Peek/P/M/F* call native_* helpers so runtime tags match the clay ADT,
    not IR heap tags. Heap keeps Num@0 → HNum rewrite.
    """
    dual = (
        "Num" in adt_registry
        and "HNum" in adt_registry
        and adt_registry["Num"][0] != 0
    )
    if dual and fn == "Num":
        if "native_num" not in name_to_id:
            raise ClayToIRError("dual-surface Num requires fn native_num")
        if len(args) != 1:
            raise ClayToIRError("Num expects 1 argument")
        if isinstance(args[0], LiteralExpr) and isinstance(args[0].value, int) and not isinstance(
            args[0].value, bool
        ):
            val = f"Num({int(args[0].value)})"
        else:
            val = _expr_to_ir(
                args[0], env, name_to_id, adt_constructors, adt_registry, params
            )
        return f"Call1({name_to_id['native_num']}, {val})"
    if dual and fn == "Add":
        if "native_add" not in name_to_id:
            raise ClayToIRError("dual-surface Add requires fn native_add")
        if len(args) != 2:
            raise ClayToIRError("Add expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_add']}, {left}, {right})"
    if dual and fn == "Sub":
        if "native_sub" not in name_to_id:
            raise ClayToIRError("dual-surface Sub requires fn native_sub")
        if len(args) != 2:
            raise ClayToIRError("Sub expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_sub']}, {left}, {right})"
    if dual and fn == "Eq":
        if "native_eq" not in name_to_id:
            raise ClayToIRError("dual-surface Eq requires fn native_eq")
        if len(args) != 2:
            raise ClayToIRError("Eq expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_eq']}, {left}, {right})"
    if dual and fn == "Lt":
        if "native_lt" not in name_to_id:
            raise ClayToIRError("dual-surface Lt requires fn native_lt")
        if len(args) != 2:
            raise ClayToIRError("Lt expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_lt']}, {left}, {right})"
    if dual and fn == "Var":
        if "native_var" not in name_to_id:
            raise ClayToIRError("dual-surface Var requires fn native_var")
        if len(args) != 1:
            raise ClayToIRError("Var expects 1 argument")
        return f"Call1({name_to_id['native_var']}, Num({_int_literal(args[0], 'Var id')}))"
    if dual and fn == "Let":
        if "native_let" not in name_to_id:
            raise ClayToIRError("dual-surface Let requires fn native_let")
        if len(args) != 3:
            raise ClayToIRError("Let expects 3 arguments")
        id_ = _int_literal(args[0], "Let id")
        val = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call3({name_to_id['native_let']}, Num({id_}), {val}, {body})"
    if dual and fn == "If":
        if "native_if" not in name_to_id:
            raise ClayToIRError("dual-surface If requires fn native_if")
        if len(args) != 3:
            raise ClayToIRError("If expects 3 arguments")
        c = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        t = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        f = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call3({name_to_id['native_if']}, {c}, {t}, {f})"
    if dual and fn == "Arg":
        if "native_arg" not in name_to_id:
            raise ClayToIRError("dual-surface Arg requires fn native_arg")
        if len(args) != 1:
            raise ClayToIRError("Arg expects 1 argument")
        return f"Call1({name_to_id['native_arg']}, Num({_int_literal(args[0], 'Arg index')}))"
    if dual and fn == "Call0":
        if "native_call0" not in name_to_id:
            raise ClayToIRError("dual-surface Call0 requires fn native_call0")
        if len(args) != 1:
            raise ClayToIRError("Call0 expects 1 argument")
        return f"Call1({name_to_id['native_call0']}, Num({_int_literal(args[0], 'Call0 fid')}))"
    if dual and fn == "Call1":
        if "native_call1" not in name_to_id:
            raise ClayToIRError("dual-surface Call1 requires fn native_call1")
        if len(args) != 2:
            raise ClayToIRError("Call1 expects 2 arguments")
        fid = _int_literal(args[0], "Call1 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_call1']}, Num({fid}), {a0})"
    if dual and fn == "Call2":
        if "native_call2" not in name_to_id:
            raise ClayToIRError("dual-surface Call2 requires fn native_call2")
        if len(args) != 3:
            raise ClayToIRError("Call2 expects 3 arguments")
        fid = _int_literal(args[0], "Call2 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        a1 = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call3({name_to_id['native_call2']}, Num({fid}), {a0}, {a1})"
    if dual and fn == "Call3":
        if "native_call3" not in name_to_id:
            raise ClayToIRError("dual-surface Call3 requires fn native_call3")
        if "set_emit_ctx" not in name_to_id:
            raise ClayToIRError("dual-surface Call3 requires fn set_emit_ctx")
        if len(args) != 4:
            raise ClayToIRError("Call3 expects 4 arguments")
        fid = _int_literal(args[0], "Call3 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        a1 = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        a2 = _expr_to_ir(
            args[3], env, name_to_id, adt_constructors, adt_registry, params
        )
        # a2 via set_emit_ctx (survives native_num tag clobber); Call3 arity max 3.
        return (
            f"Let(0, Call1({name_to_id['set_emit_ctx']}, {a2}), "
            f"Call3({name_to_id['native_call3']}, Num({fid}), {a0}, {a1}))"
        )
    if dual and fn == "Peek":
        if "native_peek" not in name_to_id:
            raise ClayToIRError("dual-surface Peek requires fn native_peek")
        if len(args) != 2:
            raise ClayToIRError("Peek expects 2 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "Peek offset")
        return f"Call2({name_to_id['native_peek']}, {base}, Num({off}))"
    if dual and fn == "P":
        if "native_p" not in name_to_id:
            raise ClayToIRError("dual-surface P requires fn native_p")
        if len(args) != 1:
            raise ClayToIRError("P expects 1 argument")
        body = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call1({name_to_id['native_p']}, {body})"
    if dual and fn == "M":
        if "native_m" not in name_to_id:
            raise ClayToIRError("dual-surface M requires fn native_m")
        if len(args) != 2:
            raise ClayToIRError("M expects 2 arguments")
        entry = _int_literal(args[0], "M entry")
        fns = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_m']}, Num({entry}), {fns})"
    if dual and fn == "F":
        if "native_f" not in name_to_id:
            raise ClayToIRError("dual-surface F requires fn native_f")
        if len(args) != 3:
            raise ClayToIRError("F expects 3 arguments")
        id_ = _int_literal(args[0], "F id")
        arity = _int_literal(args[1], "F arity")
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call3({name_to_id['native_f']}, Num({id_}), Num({arity}), {body})"
    if dual and fn == "Fnil":
        if "native_fnil" not in name_to_id:
            raise ClayToIRError("dual-surface Fnil requires fn native_fnil")
        if len(args) != 0:
            raise ClayToIRError("Fnil expects 0 arguments")
        return f"Call0({name_to_id['native_fnil']})"
    if dual and fn == "Fcons":
        if "native_fcons" not in name_to_id:
            raise ClayToIRError("dual-surface Fcons requires fn native_fcons")
        if len(args) != 2:
            raise ClayToIRError("Fcons expects 2 arguments")
        hd = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        tl = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"Call2({name_to_id['native_fcons']}, {hd}, {tl})"
    if dual and fn == "C":
        if "native_c" not in name_to_id:
            raise ClayToIRError("dual-surface C requires fn native_c")
        if len(args) != 2:
            raise ClayToIRError("C expects 2 arguments")
        fns = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        base = _int_literal(args[1], "C base")
        return f"Call2({name_to_id['native_c']}, {fns}, Num({base}))"
    if fn == "Num":
        if len(args) != 1:
            raise ClayToIRError("Num expects 1 argument")
        # Literal → HNum(imm); dynamic (parser) → HNumDyn(Expr) — M7b.
        if isinstance(args[0], LiteralExpr) and isinstance(args[0].value, int) and not isinstance(
            args[0].value, bool
        ):
            return f"HNum({int(args[0].value)})"
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HNumDyn({val})"
    if fn == "Add":
        if len(args) != 2:
            raise ClayToIRError("Add expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HAdd({left}, {right})"
    if fn == "Sub":
        if len(args) != 2:
            raise ClayToIRError("Sub expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HSub({left}, {right})"
    if fn == "Var":
        if len(args) != 1:
            raise ClayToIRError("Var expects 1 argument")
        return f"HVar({_int_literal(args[0], 'Var id')})"
    if fn == "Let":
        if len(args) != 3:
            raise ClayToIRError("Let expects 3 arguments")
        id_ = _int_literal(args[0], "Let id")
        val = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HLet({id_}, {val}, {body})"
    if fn == "Eq":
        if len(args) != 2:
            raise ClayToIRError("Eq expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HEq({left}, {right})"
    if fn == "Lt":
        if len(args) != 2:
            raise ClayToIRError("Lt expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HLt({left}, {right})"
    if fn == "If":
        if len(args) != 3:
            raise ClayToIRError("If expects 3 arguments")
        c = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        t = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        f = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HIf({c}, {t}, {f})"
    if fn == "Arg":
        if len(args) != 1:
            raise ClayToIRError("Arg expects 1 argument")
        return f"HArg({_int_literal(args[0], 'Arg index')})"
    if fn == "Call0":
        if len(args) != 1:
            raise ClayToIRError("Call0 expects 1 argument")
        return f"HCall0({_int_literal(args[0], 'Call0 fid')})"
    if fn == "Call1":
        if len(args) != 2:
            raise ClayToIRError("Call1 expects 2 arguments")
        fid = _int_literal(args[0], "Call1 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HCall1({fid}, {a0})"
    if fn == "Call2":
        if len(args) != 3:
            raise ClayToIRError("Call2 expects 3 arguments")
        fid = _int_literal(args[0], "Call2 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        a1 = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HCall2({fid}, {a0}, {a1})"
    if fn == "Call3":
        if len(args) != 4:
            raise ClayToIRError("Call3 expects 4 arguments")
        fid = _int_literal(args[0], "Call3 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        a1 = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        a2 = _expr_to_ir(
            args[3], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HCall3({fid}, {a0}, {a1}, {a2})"
    if fn == "Peek":
        if len(args) != 2:
            raise ClayToIRError("Peek ADT expects 2 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "Peek offset")
        return f"HPeek({base}, {off})"
    if fn == "Print":
        if len(args) != 1:
            raise ClayToIRError("Print ADT expects 1 argument")
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HPrint({val})"
    if fn == "Assert":
        if len(args) != 2:
            raise ClayToIRError("Assert ADT expects 2 arguments")
        cond = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        code = _int_literal(args[1], "Assert reject code")
        return f"HAssert({cond}, {code})"
    if fn == "HAssert":
        if len(args) != 2:
            raise ClayToIRError("HAssert ADT expects 2 arguments")
        cond = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        code = _int_literal(args[1], "HAssert reject code")
        return f"HHAssert({cond}, {code})"
    if fn == "HHAssert":
        if len(args) != 2:
            raise ClayToIRError("HHAssert ADT expects 2 arguments")
        cond = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        code = _int_literal(args[1], "HHAssert reject code")
        return f"HHHAssert({cond}, {code})"
    if fn == "HHHAssert":
        if len(args) != 2:
            raise ClayToIRError("HHHAssert ADT expects 2 arguments")
        cond = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        code = _int_literal(args[1], "HHHAssert reject code")
        return f"HHHHAssert({cond}, {code})"
    if fn == "HNumDyn":
        if len(args) != 1:
            raise ClayToIRError("HNumDyn expects 1 argument")
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHNumDyn({val})"
    if fn == "HHNumDyn":
        if len(args) != 1:
            raise ClayToIRError("HHNumDyn expects 1 argument")
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHNumDyn({val})"
    if fn == "HHHNumDyn":
        if len(args) != 1:
            raise ClayToIRError("HHHNumDyn expects 1 argument")
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHHNumDyn({val})"
    if fn == "HHHHNumDyn":
        if len(args) != 1:
            raise ClayToIRError("HHHHNumDyn expects 1 argument")
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHHHNumDyn({val})"
    if fn == "Poke":
        if len(args) != 3:
            raise ClayToIRError("Poke ADT expects 3 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "Poke offset")
        val = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HPoke({base}, {off}, {val})"
    if fn == "HPoke":
        if len(args) != 3:
            raise ClayToIRError("HPoke ADT expects 3 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "HPoke offset")
        val = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHPoke({base}, {off}, {val})"
    if fn == "HHPoke":
        if len(args) != 3:
            raise ClayToIRError("HHPoke ADT expects 3 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "HHPoke offset")
        val = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHPoke({base}, {off}, {val})"
    if fn == "HHHPoke":
        if len(args) != 3:
            raise ClayToIRError("HHHPoke ADT expects 3 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "HHHPoke offset")
        val = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHHPoke({base}, {off}, {val})"
    if fn == "HF":
        if len(args) != 3:
            raise ClayToIRError("HF ADT expects 3 arguments")
        id_ = _int_literal(args[0], "HF id")
        arity = _int_literal(args[1], "HF arity")
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHF({id_}, {arity}, {body})"
    if fn == "HHF":
        if len(args) != 3:
            raise ClayToIRError("HHF ADT expects 3 arguments")
        id_ = _int_literal(args[0], "HHF id")
        arity = _int_literal(args[1], "HHF arity")
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHF({id_}, {arity}, {body})"
    if fn == "HFnil":
        if len(args) != 0:
            raise ClayToIRError("HFnil expects 0 arguments")
        return "HHFnil()"
    if fn == "HHFnil":
        if len(args) != 0:
            raise ClayToIRError("HHFnil expects 0 arguments")
        return "HHHFnil()"
    if fn == "HFcons":
        if len(args) != 2:
            raise ClayToIRError("HFcons expects 2 arguments")
        hd = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        tl = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHFcons({hd}, {tl})"
    if fn == "HHFcons":
        if len(args) != 2:
            raise ClayToIRError("HHFcons expects 2 arguments")
        hd = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        tl = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHHFcons({hd}, {tl})"
    if fn == "EncI":
        if len(args) != 4:
            raise ClayToIRError("EncI ADT expects 4 arguments")
        op = _int_literal(args[0], "EncI op")
        rd = _int_literal(args[1], "EncI rd")
        rs = _int_literal(args[2], "EncI rs")
        imm = _expr_to_ir(
            args[3], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HEncI({op}, {rd}, {rs}, {imm})"
    if fn == "EncR":
        if len(args) != 4:
            raise ClayToIRError("EncR ADT expects 4 arguments")
        op = _int_literal(args[0], "EncR op")
        rd = _int_literal(args[1], "EncR rd")
        rs = _int_literal(args[2], "EncR rs")
        rt = _int_literal(args[3], "EncR rt")
        return f"HEncR({op}, {rd}, {rs}, {rt})"
    if fn == "HNum":
        if len(args) != 1:
            raise ClayToIRError("HNum expects 1 argument")
        return f"HHNum({_int_literal(args[0], 'HNum literal')})"
    if fn == "HAdd":
        if len(args) != 2:
            raise ClayToIRError("HAdd expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHAdd({left}, {right})"
    if fn == "HSub":
        if len(args) != 2:
            raise ClayToIRError("HSub expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHSub({left}, {right})"
    if fn == "HVar":
        if len(args) != 1:
            raise ClayToIRError("HVar expects 1 argument")
        return f"HHVar({_int_literal(args[0], 'HVar id')})"
    if fn == "HLet":
        if len(args) != 3:
            raise ClayToIRError("HLet expects 3 arguments")
        id_ = _int_literal(args[0], "HLet id")
        val = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHLet({id_}, {val}, {body})"
    if fn == "HEq":
        if len(args) != 2:
            raise ClayToIRError("HEq expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHEq({left}, {right})"
    if fn == "HLt":
        if len(args) != 2:
            raise ClayToIRError("HLt expects 2 arguments")
        left = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        right = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHLt({left}, {right})"
    if fn == "HIf":
        if len(args) != 3:
            raise ClayToIRError("HIf expects 3 arguments")
        c = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        t = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        f = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHIf({c}, {t}, {f})"
    if fn == "HArg":
        if len(args) != 1:
            raise ClayToIRError("HArg expects 1 argument")
        return f"HHArg({_int_literal(args[0], 'HArg index')})"
    if fn == "HCall0":
        if len(args) != 1:
            raise ClayToIRError("HCall0 expects 1 argument")
        return f"HHCall0({_int_literal(args[0], 'HCall0 fid')})"
    if fn == "HCall1":
        if len(args) != 2:
            raise ClayToIRError("HCall1 expects 2 arguments")
        fid = _int_literal(args[0], "HCall1 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHCall1({fid}, {a0})"
    if fn == "HCall2":
        if len(args) != 3:
            raise ClayToIRError("HCall2 expects 3 arguments")
        fid = _int_literal(args[0], "HCall2 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        a1 = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHCall2({fid}, {a0}, {a1})"
    if fn == "HCall3":
        if len(args) != 4:
            raise ClayToIRError("HCall3 expects 4 arguments")
        fid = _int_literal(args[0], "HCall3 fid")
        a0 = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        a1 = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        a2 = _expr_to_ir(
            args[3], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHCall3({fid}, {a0}, {a1}, {a2})"
    if fn == "HPeek":
        if len(args) != 2:
            raise ClayToIRError("HPeek expects 2 arguments")
        base = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        off = _int_literal(args[1], "HPeek offset")
        return f"HHPeek({base}, {off})"
    if fn == "HPrint":
        if len(args) != 1:
            raise ClayToIRError("HPrint expects 1 argument")
        val = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHPrint({val})"
    if fn == "HEncI":
        if len(args) != 4:
            raise ClayToIRError("HEncI expects 4 arguments")
        op = _int_literal(args[0], "HEncI op")
        rd = _int_literal(args[1], "HEncI rd")
        rs = _int_literal(args[2], "HEncI rs")
        imm = _expr_to_ir(
            args[3], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HHEncI({op}, {rd}, {rs}, {imm})"
    if fn == "HEncR":
        if len(args) != 4:
            raise ClayToIRError("HEncR expects 4 arguments")
        op = _int_literal(args[0], "HEncR op")
        rd = _int_literal(args[1], "HEncR rd")
        rs = _int_literal(args[2], "HEncR rs")
        rt = _int_literal(args[3], "HEncR rt")
        return f"HHEncR({op}, {rd}, {rs}, {rt})"
    if fn == "F":
        if len(args) != 3:
            raise ClayToIRError("F expects 3 arguments")
        id_ = _int_literal(args[0], "F id")
        arity = _int_literal(args[1], "F arity")
        body = _expr_to_ir(
            args[2], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HF({id_}, {arity}, {body})"
    if fn == "Fnil":
        if len(args) != 0:
            raise ClayToIRError("Fnil expects 0 arguments")
        return "HFnil()"
    if fn == "Fcons":
        if len(args) != 2:
            raise ClayToIRError("Fcons expects 2 arguments")
        hd = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        tl = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HFcons({hd}, {tl})"
    if fn == "P":
        if len(args) != 1:
            raise ClayToIRError("P expects 1 argument")
        body = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HP({body})"
    if fn == "M":
        if len(args) != 2:
            raise ClayToIRError("M expects 2 arguments")
        entry = _int_literal(args[0], "M entry")
        fns = _expr_to_ir(
            args[1], env, name_to_id, adt_constructors, adt_registry, params
        )
        return f"HM({entry}, {fns})"
    if fn == "C":
        if len(args) != 2:
            raise ClayToIRError("C expects 2 arguments")
        fns = _expr_to_ir(
            args[0], env, name_to_id, adt_constructors, adt_registry, params
        )
        base = _int_literal(args[1], "C base")
        return f"HC({fns}, {base})"
    raise ClayToIRError(
        f"unsupported ADT constructor {fn!r} "
        f"(M6g: subject Expr H* + full HH* + Fn/Fns HF* + Prog/Ctx HP/HM/HC)"
    )


def _match_to_ir(
    expr: MatchExpr,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    if not expr.arms:
        raise ClayToIRError("empty match")
    if any(arm.guard is not None for arm in expr.arms):
        raise ClayToIRError("Y0 clay_to_ir match arms cannot have guards")

    if all(isinstance(arm.pattern, LiteralPattern) for arm in expr.arms):
        return _literal_match_to_if(
            expr, env, name_to_id, adt_constructors, adt_registry, params
        )
    if all(
        isinstance(arm.pattern, (ConstructorPattern, WildcardPattern))
        for arm in expr.arms
    ):
        return _adt_match_to_peek(
            expr, env, name_to_id, adt_constructors, adt_registry, params
        )
    raise ClayToIRError(
        "Y0 clay_to_ir match arms must be all literal 0/1 or all ADT constructors"
    )


def _literal_match_to_if(
    expr: MatchExpr,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    """Lower ``match <0/1-expr> { 1 => t, 0 => f }`` (any arm order) to ``If``."""
    if len(expr.arms) != 2:
        raise ClayToIRError("Y0 clay_to_ir literal match supports exactly two arms (0/1)")
    then_body = None
    else_body = None
    for arm in expr.arms:
        assert isinstance(arm.pattern, LiteralPattern)
        val = arm.pattern.value
        if val == 1 or val is True:
            then_body = _expr_to_ir(
                arm.body, env, name_to_id, adt_constructors, adt_registry, params
            )
        elif val == 0 or val is False:
            else_body = _expr_to_ir(
                arm.body, env, name_to_id, adt_constructors, adt_registry, params
            )
        else:
            raise ClayToIRError(f"Y0 clay_to_ir match literal must be 0 or 1, got {val!r}")
    if then_body is None or else_body is None:
        raise ClayToIRError("Y0 clay_to_ir match needs both 0 and 1 arms")
    cond = _expr_to_ir(
        expr.expr, env, name_to_id, adt_constructors, adt_registry, params
    )
    return f"If({cond}, {then_body}, {else_body})"


def _adt_match_to_peek(
    expr: MatchExpr,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    """Desugar ADT ``match`` to Peek/tag ``If`` chains (M6g)."""
    # NameExpr scrutinee: embed Arg/Var directly (no extra local). Else bind once.
    if isinstance(expr.expr, NameExpr):
        base_ir = _expr_to_ir(
            expr.expr, env, name_to_id, adt_constructors, adt_registry, params
        )
        return _adt_match_arms(
            expr.arms,
            base_ir,
            env,
            name_to_id,
            adt_constructors,
            adt_registry,
            params,
        )

    slot = _fresh_slot(env)
    env2 = dict(env)
    # Synthetic name only to reserve the slot; IR uses Var(slot).
    env2[f"$m{slot}"] = slot
    val = _expr_to_ir(
        expr.expr, env, name_to_id, adt_constructors, adt_registry, params
    )
    inner = _adt_match_arms(
        expr.arms,
        f"Var({slot})",
        env2,
        name_to_id,
        adt_constructors,
        adt_registry,
        params,
    )
    return f"Let({slot}, {val}, {inner})"


def _adt_match_arms(
    arms: List,
    base_ir: str,
    env: Dict[str, int],
    name_to_id: Dict[str, int],
    adt_constructors: Set[str],
    adt_registry: AdtRegistry,
    params: Dict[str, int],
) -> str:
    if not arms:
        return "Num(0)"

    arm = arms[0]
    rest = arms[1:]
    else_ir = (
        _adt_match_arms(
            rest, base_ir, env, name_to_id, adt_constructors, adt_registry, params
        )
        if rest
        else "Num(0)"
    )

    if isinstance(arm.pattern, WildcardPattern):
        return _expr_to_ir(
            arm.body, env, name_to_id, adt_constructors, adt_registry, params
        )

    if not isinstance(arm.pattern, ConstructorPattern):
        raise ClayToIRError(f"unsupported ADT match pattern {type(arm.pattern).__name__}")

    name = arm.pattern.name
    if name not in adt_registry:
        raise ClayToIRError(f"unknown ADT constructor pattern {name!r}")
    tag, nfields = adt_registry[name]
    if len(arm.pattern.args) != nfields:
        raise ClayToIRError(
            f"constructor {name!r} expects {nfields} fields, got {len(arm.pattern.args)}"
        )

    # Arm-local env so sibling arms can reuse the same slots.
    arm_env = dict(env)
    binds: List[Tuple[int, int]] = []  # (slot, byte_offset)
    for i, arg_pat in enumerate(arm.pattern.args):
        off = _FIELD_STRIDE * (i + 1)
        if isinstance(arg_pat, WildcardPattern):
            continue
        if isinstance(arg_pat, VarPattern):
            if arg_pat.name in arm_env:
                slot = arm_env[arg_pat.name]
            else:
                slot = _fresh_slot(arm_env)
                arm_env[arg_pat.name] = slot
            binds.append((slot, off))
            continue
        if isinstance(arg_pat, ConstructorPattern):
            raise ClayToIRError(
                "Y0 clay_to_ir ADT match does not yet nest constructor patterns"
            )
        raise ClayToIRError(f"unsupported pattern arg {type(arg_pat).__name__}")

    body_ir = _expr_to_ir(
        arm.body, arm_env, name_to_id, adt_constructors, adt_registry, params
    )
    for slot, off in reversed(binds):
        body_ir = f"Let({slot}, Peek({base_ir}, {off}), {body_ir})"

    # Last arm: still check tag (safer); empty rest else is Num(0).
    cond = f"Eq(Peek({base_ir}, 0), Num({tag}))"
    return f"If({cond}, {body_ir}, {else_ir})"
