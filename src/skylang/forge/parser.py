"""Grammar-driven Language Z parser (Lark LALR)."""

from __future__ import annotations
from decimal import Decimal
from pathlib import Path
from typing import Any, List, Optional

from lark import Lark, Token, Tree, Transformer, v_args
from skylang.forge.ast.z_nodes import (
    ZModule,
    ZRegisterDecl,
    ZStructDecl,
    ZStructField,
    ZFnDecl,
    ZConstDecl,
    ZParam,
    ZLetStmt,
    ZAssignStmt,
    ZWhileStmt,
    ZIfStmt,
    ZForStmt,
    ZRegionStmt,
    ZUnsafeStmt,
    ZReturnStmt,
    ZAsmStmt,
    ZBreakStmt,
    ZCastExpr,
    ZContinueStmt,
    ZDerefExpr,
    ZIndexExpr,
    ZUnaryExpr,
    ZType,
)
from skylang.loom.ast.nodes import (
    BinaryExpr,
    CallExpr,
    FieldExpr,
    LiteralExpr,
    NameExpr,
)

_PACKAGED_GRAMMAR = Path(__file__).resolve().parent / "grammar" / "forge.lark"
_REPO_GRAMMAR = Path(__file__).resolve().parents[3] / "grammar" / "language_z.lark"
GRAMMAR_PATH = _PACKAGED_GRAMMAR if _PACKAGED_GRAMMAR.exists() else _REPO_GRAMMAR


class LanguageZTransformer(Transformer):
    def start(self, items):
        return items[0]

    def z_module(self, items):
        name = items[0] if items and isinstance(items[0], str) else "main"
        raw_items = items[1:] if items and isinstance(items[0], str) else items
        flattened = []
        for item in raw_items:
            if isinstance(item, list):
                flattened.extend(item)
            elif item is not None:
                flattened.append(item)
        return ZModule(name=name, items=flattened)

    def module_decl(self, items):
        return items[0]

    def z_item(self, items):
        return items[0]

    def z_stmt(self, items):
        return items[0]

    def register_decl(self, items):
        name = str(items[0])
        type_ref = items[1]
        mmio = None
        reg = None
        raw_tokens = [i.value if isinstance(i, Token) else str(i) for i in items]
        for idx, tok in enumerate(raw_tokens):
            if "@mmio" in tok:
                for sub in items[idx:]:
                    if isinstance(sub, LiteralExpr) and isinstance(sub.value, int):
                        mmio = sub.value
                        break
                    elif isinstance(sub, Token) and (sub.type == "NUMBER" or sub.value.startswith("0x") or sub.value.isdigit()):
                        text = sub.value
                        mmio = int(text, 16) if text.startswith("0x") else int(text)
                        break
            elif "@register" in tok:
                for sub in items[idx:]:
                    if isinstance(sub, LiteralExpr) and isinstance(sub.value, str):
                        reg = sub.value
                        break
                    elif isinstance(sub, Token) and sub.type == "STRING":
                        reg = sub.value.strip('"')
                        break
        return ZRegisterDecl(name=name, type_ref=type_ref, mmio_addr=mmio, reg_name=reg)

    def struct_decl(self, items):
        items = [i for i in items if i is not None]
        idx = 0
        align = None
        packed = False
        if idx < len(items) and isinstance(items[idx], tuple):
            attr = items[idx]
            if attr[0] == "align":
                align = attr[1]
            elif attr[0] == "packed":
                packed = True
            idx += 1
        name = str(items[idx])
        fields = [f for f in items[idx + 1:] if isinstance(f, ZStructField)]
        return ZStructDecl(name=name, fields=fields, align=align, is_packed=packed)

    def struct_attribute(self, items):
        for item in items:
            s = str(item)
            if "@align" in s:
                for sub in items:
                    if isinstance(sub, LiteralExpr) and isinstance(sub.value, int):
                        return ("align", sub.value)
                    elif isinstance(sub, Token) and sub.type == "NUMBER":
                        return ("align", int(sub.value))
                    elif isinstance(sub, int):
                        return ("align", sub)
            elif "@packed" in s:
                return ("packed", True)
        return ("packed", True)

    def struct_field(self, items):
        items = [i for i in items if i is not None]
        idx = 0
        is_pub = True
        if idx < len(items) and str(items[idx]) in ("pub", "priv"):
            is_pub = (str(items[idx]) == "pub")
            idx += 1
        name = str(items[idx])
        type_ref = items[idx + 1]
        return ZStructField(name=name, type_ref=type_ref, is_public=is_pub)

    def const_decl(self, items):
        name = str(items[0])
        type_ref = items[1]
        val = items[2]
        is_forge = isinstance(val, tuple) and val[0] == "forge"
        actual_val = val[1] if is_forge else val
        return ZConstDecl(name=name, type_ref=type_ref, value=actual_val, is_forge=is_forge)

    def forge_call(self, items):
        return ("forge", items[0])

    def z_fn_decl(self, items):
        items = [i for i in items if i is not None]
        idx = 0
        is_pub = True
        is_unbounded = False
        if idx < len(items) and str(items[idx]) in ("pub", "priv"):
            is_pub = (str(items[idx]) == "pub")
            idx += 1
        if idx < len(items) and str(items[idx]) == "unbounded":
            is_unbounded = True
            idx += 1
        name = str(items[idx])
        idx += 1
        params = []
        while idx < len(items) and isinstance(items[idx], ZParam):
            params.append(items[idx])
            idx += 1
        ret_type = None
        if idx < len(items) and isinstance(items[idx], ZType):
            ret_type = items[idx]
            idx += 1
        requires: List[Any] = []
        ensures: List[Any] = []
        fuel = 100_000
        while idx < len(items) and isinstance(items[idx], tuple) and items[idx][0] in ("requires", "ensures", "fuel"):
            kind, clause_val = items[idx]
            if kind == "requires":
                requires.append(clause_val)
            elif kind == "ensures":
                ensures.append(clause_val)
            else:
                fuel = int(clause_val)
            idx += 1
        body = [s for s in items[idx:] if s is not None]
        return ZFnDecl(
            name=name,
            params=params,
            return_type=ret_type,
            body=body,
            is_public=is_pub,
            is_forge=False,
            is_unbounded=is_unbounded,
            fuel=fuel,
            requires=requires,
            ensures=ensures,
        )

    def z_requires(self, items):
        return ("requires", items[0])

    def z_ensures(self, items):
        return ("ensures", items[0])

    def z_fuel(self, items):
        return ("fuel", int(str(items[0]), 0))

    def forge_fn_decl(self, items):
        fn = self.z_fn_decl(items)
        fn.is_forge = True
        return fn

    def z_param(self, items):
        return ZParam(name=str(items[0]), type_ref=items[1])

    def z_let_stmt(self, items):
        raw_tokens = [i.value if isinstance(i, Token) else str(i) for i in items]
        is_linear = "linear" in raw_tokens
        is_mut = "mut" in raw_tokens
        # Find binding identifier (first Token of type IDENT)
        binding = ""
        type_ref = None
        value = items[-1]
        for item in items:
            if isinstance(item, Token) and item.type == "IDENT" and item.value not in ("linear", "mut", "let"):
                if not binding:
                    binding = item.value
            elif isinstance(item, ZType):
                type_ref = item
        return ZLetStmt(binding=binding, value=value, type_ref=type_ref, is_mutable=is_mut, is_linear=is_linear)

    def assign_op(self, items):
        return str(items[0])

    def z_assign_stmt(self, items):
        target_tuple = items[0]
        is_deref = (isinstance(target_tuple, tuple) and target_tuple[0] == "deref")
        target = target_tuple[1] if isinstance(target_tuple, tuple) else target_tuple
        op = str(items[1])
        value = items[2]
        return ZAssignStmt(target=target, op=op, value=value, is_deref=is_deref)

    def deref_target(self, items):
        return ("deref", items[0])

    def direct_target(self, items):
        return ("direct", items[0])

    def z_invariant(self, items):
        return ("invariant", items[0])

    def z_decreases(self, items):
        return ("decreases", items[0])

    def z_while_stmt(self, items):
        cond = items[0]
        invariants: List[Any] = []
        decreases: Any = None
        idx = 1
        while idx < len(items) and isinstance(items[idx], tuple) and items[idx][0] in ("invariant", "decreases"):
            kind, expr = items[idx]
            if kind == "invariant":
                invariants.append(expr)
            else:
                decreases = expr
            idx += 1
        body = items[idx] if idx < len(items) and isinstance(items[idx], list) else [s for s in items[idx:] if s is not None]
        return ZWhileStmt(condition=cond, body=body, invariants=invariants, decreases=decreases)

    def z_block(self, items):
        return [s for s in items if s is not None]

    def z_if_stmt(self, items):
        cond = items[0]
        then_body = items[1] if len(items) > 1 and items[1] is not None else []
        else_body = items[2] if len(items) > 2 and items[2] is not None else []
        return ZIfStmt(condition=cond, then_body=then_body, else_body=else_body)

    def z_for_stmt(self, items):
        var_name = str(items[0])
        start_e = items[1]
        end_e = items[2]
        invariants: List[Any] = []
        decreases: Any = None
        idx = 3
        while idx < len(items) and isinstance(items[idx], tuple) and items[idx][0] in ("invariant", "decreases"):
            kind, expr = items[idx]
            if kind == "invariant":
                invariants.append(expr)
            else:
                decreases = expr
            idx += 1
        body = items[idx] if idx < len(items) and isinstance(items[idx], list) else [s for s in items[idx:] if s is not None]
        return ZForStmt(var_name=var_name, start_expr=start_e, end_expr=end_e, body=body, invariants=invariants, decreases=decreases)

    def z_break_stmt(self, _items):
        return ZBreakStmt()

    def z_continue_stmt(self, _items):
        return ZContinueStmt()

    def z_region_stmt(self, items):
        name = str(items[0])
        body = [s for s in items[1:] if s is not None]
        return ZRegionStmt(name=name, body=body)

    def z_unsafe_stmt(self, items):
        body = [s for s in items if s is not None]
        return ZUnsafeStmt(body=body)

    def z_return_stmt(self, items):
        val = items[0] if items else None
        return ZReturnStmt(value=val)

    def z_asm_stmt(self, items):
        for item in items:
            if isinstance(item, Token) and item.type == "STRING":
                return ZAsmStmt(instruction=item.value.strip('"'))
            elif isinstance(item, LiteralExpr) and isinstance(item.value, str):
                return ZAsmStmt(instruction=item.value.strip('"'))
        return ZAsmStmt(instruction=str(items[-1]).strip('"'))

    def z_expr_stmt(self, items):
        return items[0]

    def type_pointer(self, items):
        is_mut = (len(items) > 1 and str(items[0]) == "mut")
        base = items[-1]
        return ZType(name=base.name if isinstance(base, ZType) else str(base), is_pointer=True, is_mut_pointer=is_mut, element_type=base if isinstance(base, ZType) else None)

    def type_array(self, items):
        base = items[0]
        size = int(items[1].value if isinstance(items[1], LiteralExpr) else items[1])
        return ZType(name="array", is_array=True, array_size=size, element_type=base if isinstance(base, ZType) else ZType(name=str(base)))

    def type_ident(self, items):
        return ZType(name=str(items[0]))

    def binop(self, items):
        if len(items) >= 3:
            return BinaryExpr(items[0], str(items[1]), items[2])
        elif len(items) == 2:
            op = str(items[1]) if isinstance(items[1], Token) else "^"
            return BinaryExpr(items[0], op, items[1])
        return items[0]

    def not_op(self, items):
        return ZUnaryExpr(op="!", operand=items[-1])

    def neg_op(self, items):
        return ZUnaryExpr(op="-", operand=items[-1])

    def cast(self, items):
        return ZCastExpr(target_type=items[0], expr=items[1])

    def deref(self, items):
        return ZDerefExpr(expr=items[0])

    def field_access(self, items):
        return FieldExpr(items[0], str(items[1]))

    def index_access(self, items):
        return ZIndexExpr(target=items[0], index=items[1])

    def call(self, items):
        fn_name = items[0].name if isinstance(items[0], NameExpr) else str(items[0])
        return CallExpr(fn_name, list(items[1:]))

    def number(self, items):
        text = str(items[0])
        val = int(text, 16) if text.startswith("0x") else (Decimal(text) if "." in text else int(text))
        return LiteralExpr(val)

    def string(self, items):
        return LiteralExpr(str(items[0]).strip('"'))

    def name(self, items):
        text = str(items[0])
        if text == "true":
            return LiteralExpr(True)
        if text == "false":
            return LiteralExpr(False)
        return NameExpr(text)

    def dotted_name(self, items):
        return ".".join(str(i) for i in items)


def parse_z_source(source: str) -> ZModule:
    """Parse Language Z source code into a ZModule AST."""
    grammar = GRAMMAR_PATH.read_text(encoding="utf-8")
    parser = Lark(grammar, parser="lalr", lexer="contextual", propagate_positions=True)
    tree = parser.parse(source)
    return LanguageZTransformer().transform(tree)
