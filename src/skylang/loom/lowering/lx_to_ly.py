"""Lowering engine: Language X AST -> Language Y (Clay) source code.

Translates high-level Language X entities, contracts, seams, ADTs, match expressions,
and store mutations into deterministic Language Y Clay functions, assertions, and heap structures.
"""

from __future__ import annotations

from typing import List, Dict, Optional, Set
from skylang.loom.ast.nodes import (
    Program,
    System,
    Entity,
    Contract,
    SeamDecl,
    SeamWhileStatement,
    SeamEnsureStatement,
    InvokeStatement,
    AssignmentStatement,
    EnsureStatement,
    SaveStatement,
    EmitStatement,
    LookupStatement,
    ConstructStatement,
    LetStatement,
    MatchExpr,
    MatchArm,
    ADTDecl,
    VariantDef,
    VarPattern,
    ConstructorPattern,
    LiteralPattern,
    WildcardPattern,
    BinaryExpr,
    NameExpr,
    LiteralExpr,
    CallExpr,
    FieldExpr,
    Expression,
    Statement,
)


class LXToLYLowerer:
    """Lowers a Language X Program AST into executable Language Y (Clay) source code."""

    def __init__(self) -> None:
        self.reject_codes: Dict[str, int] = {}
        self.next_code = 100

    def get_reject_code(self, reason: str) -> int:
        if reason not in self.reject_codes:
            self.reject_codes[reason] = self.next_code
            self.next_code += 1
        return self.reject_codes[reason]

    def lower_program(self, program: Program) -> str:
        lines: List[str] = [
            "// Emitted Language Y (Clay) kernel from Language X Specification",
            "// Self-host compatible with y0_parse_expr / y0_codegen",
            "",
        ]

        for system in program.systems:
            lines.extend(self.lower_system(system))

        return "\n".join(lines) + "\n"

    def lower_system(self, system: System) -> List[str]:
        lines: List[str] = [f"// System: {system.name}", ""]

        # Lower ADTs
        for adt in system.adts:
            lines.extend(self.lower_adt(adt))

        # Lower entities into constructor functions & store resolvers
        for entity in system.entities:
            lines.extend(self.lower_entity(entity))

        # Lower stores into heap storage functions
        for store in system.stores:
            lines.extend(self.lower_store(store.name))

        # Lower contracts into Language Y functions
        for contract in system.contracts:
            lines.extend(self.lower_contract(contract))

        # Lower seams into Language Y functions
        for seam in system.seams:
            lines.extend(self.lower_seam(seam))

        return lines

    def lower_adt(self, adt: ADTDecl) -> List[str]:
        variants_str = " | ".join(v.name for v in adt.variants)
        return [f"type {adt.name} = {variants_str}", ""]

    def lower_entity(self, entity: Entity) -> List[str]:
        lines: List[str] = [
            f"// Entity {entity.name}",
        ]
        param_list = ", ".join(f"{f.name}: Int" for f in entity.fields)
        field_count = len(entity.fields)

        lines.append(f"fn construct_{entity.name}({param_list}) {{")
        lines.append(f"  let ptr = heap_alloc({max(1, field_count)})")
        for idx, f in enumerate(entity.fields):
            lines.append(f"  let _p{idx} = poke(ptr, {idx}, {f.name})")
        lines.append("  return ptr")
        lines.append("}")
        lines.append("")
        return lines

    def lower_store(self, store_name: str) -> List[str]:
        lines: List[str] = [
            f"fn {store_name}_get(id: Int) {{",
            "  return peek(100000 + id)",
            "}",
            "",
            f"fn {store_name}_save(item: Int) {{",
            "  let _s = poke(100000, 0, item)",
            "  return 0",
            "}",
            "",
        ]
        return lines

    def lower_contract(self, contract: Contract) -> List[str]:
        fn_name = f"contract_{contract.name}"
        params_str = ", ".join(f"{p.name}: Int" for p in contract.params)
        lines: List[str] = [
            f"fn {fn_name}({params_str}) {{",
        ]

        for stmt in contract.body:
            lines.extend(self.lower_statement(stmt, indent="  "))

        lines.append("  return 0")
        lines.append("}")
        lines.append("")
        return lines

    def lower_seam(self, seam: SeamDecl) -> List[str]:
        fn_name = f"seam_{seam.name}"
        params_str = ", ".join(f"{p.name}: Int" for p in seam.params)
        lines: List[str] = [
            f"fn {fn_name}({params_str}) {{",
        ]

        if hasattr(seam, "on_run") and seam.on_run and hasattr(seam.on_run, "body"):
            stmts = seam.on_run.body
        elif hasattr(seam, "on_run") and seam.on_run and hasattr(seam.on_run, "statements"):
            stmts = seam.on_run.statements
        elif isinstance(seam.body, list):
            stmts = seam.body
        else:
            stmts = []

        for stmt in stmts:
            lines.extend(self.lower_statement(stmt, indent="  "))

        lines.append("  return 0")
        lines.append("}")
        lines.append("")
        return lines

    def lower_statement(self, stmt: Statement, indent: str = "  ") -> List[str]:
        if isinstance(stmt, (EnsureStatement, SeamEnsureStatement)):
            cond_str = self.lower_expression(stmt.condition)
            code = self.get_reject_code(stmt.reject_code)
            return [f"{indent}let _check_{code} = assert({cond_str}, {code})"]
        elif isinstance(stmt, LetStatement):
            val_str = self.lower_expression(stmt.value)
            return [f"{indent}let {stmt.binding} = {val_str}"]
        elif isinstance(stmt, AssignmentStatement):
            target_str = self.lower_expression(stmt.target)
            val_str = self.lower_expression(stmt.value)
            return [f"{indent}let {target_str} = {val_str}"]
        elif isinstance(stmt, SaveStatement):
            item_str = ", ".join(self.lower_expression(arg) for arg in stmt.values)
            return [f"{indent}let _save = {stmt.store}_save({item_str})"]
        elif isinstance(stmt, EmitStatement):
            event_str = self.lower_expression(stmt.value)
            return [f"{indent}// Emit to {stmt.stream}: {event_str}"]
        elif isinstance(stmt, LookupStatement):
            code = self.get_reject_code(stmt.reject_code)
            key_str = self.lower_expression(stmt.key)
            return [f"{indent}let {stmt.binding} = assert({stmt.store}_get({key_str}), {code})"]
        elif isinstance(stmt, ConstructStatement):
            if isinstance(stmt.fields, dict):
                args_str = ", ".join(self.lower_expression(v) for k, v in stmt.fields.items())
            else:
                args_str = ", ".join(self.lower_expression(v) for v in stmt.fields)
            return [f"{indent}let {stmt.binding} = construct_{stmt.entity}({args_str})"]
        elif isinstance(stmt, InvokeStatement):
            args_str = ", ".join(self.lower_expression(v) for k, v in stmt.args.items()) if isinstance(stmt.args, dict) else ""
            return [f"{indent}let _inv_{stmt.seam_name} = seam_{stmt.seam_name}({args_str})"]
        elif isinstance(stmt, SeamWhileStatement):
            cond_str = self.lower_expression(stmt.condition)
            lines = [f"{indent}while ({cond_str}) {{"]
            for s in stmt.body:
                lines.extend(self.lower_statement(s, indent=indent + "  "))
            lines.append(f"{indent}}}")
            return lines
        return [f"{indent}// Unhandled LX statement"]

    def lower_expression(self, expr: Expression) -> str:
        if isinstance(expr, NameExpr):
            return expr.name
        elif isinstance(expr, FieldExpr):
            target = self.lower_expression(expr.target)
            return f"{target}_{expr.field}"
        elif isinstance(expr, LiteralExpr):
            if isinstance(expr.value, bool):
                return "1" if expr.value else "0"
            elif isinstance(expr.value, (int, float)):
                return str(int(expr.value))
            return "0"
        elif isinstance(expr.op if isinstance(expr, BinaryExpr) else None, str):
            assert isinstance(expr, BinaryExpr)
            left = self.lower_expression(expr.left)
            right = self.lower_expression(expr.right)
            op = expr.op
            if op == "==":
                return f"({left} == {right})"
            elif op == "!=":
                return f"({left} != {right})"
            elif op == "<":
                return f"({left} < {right})"
            elif op == "<=":
                return f"({left} <= {right})"
            elif op == ">":
                return f"({left} > {right})"
            elif op == ">=":
                return f"({left} >= {right})"
            return f"({left} {op} {right})"
        elif isinstance(expr, CallExpr):
            fn_str = self.lower_expression(expr.function) if isinstance(expr.function, Expression) else str(expr.function)
            args_str = ", ".join(self.lower_expression(a) for a in expr.args)
            return f"{fn_str}({args_str})"
        elif isinstance(expr, MatchExpr):
            matched = self.lower_expression(expr.expr)
            arms_str = ", ".join(f"{self.lower_pattern(a.pattern)} => {self.lower_expression(a.result)}" for a in expr.arms)
            return f"match {matched} {{ {arms_str} }}"
        return "0"

    def lower_pattern(self, pattern) -> str:
        if isinstance(pattern, VarPattern):
            return pattern.name
        elif isinstance(pattern, WildcardPattern):
            return "_"
        elif isinstance(pattern, LiteralPattern):
            return str(pattern.value)
        elif isinstance(pattern, ConstructorPattern):
            args = ", ".join(self.lower_pattern(p) for p in pattern.args)
            return f"{pattern.name}({args})"
        return "_"


def lower_lx_to_ly(program: Program) -> str:
    """Convenience function: convert LX Program AST to Language Y source text."""
    lowerer = LXToLYLowerer()
    return lowerer.lower_program(program)
