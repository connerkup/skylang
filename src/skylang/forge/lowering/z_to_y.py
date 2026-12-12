"""Language Z to Language Y (Clay) Lowering Engine.

Desugars Language Z AST nodes (modules, structs, functions, pointers, region arenas,
MMIO registers) down to thin Language Y IR (<= 3 params, <= 3 locals per function frame).
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional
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


class LanguageZToLowerer:
    def __init__(self):
        self.output_lines: List[str] = []
        self.struct_layouts: Dict[str, Dict[str, int]] = {}
        self.mmio_registers: Dict[str, int] = {}
        self.temp_var_counter: int = 0

    def fresh_temp(self) -> str:
        self.temp_var_counter += 1
        return f"_zt_{self.temp_var_counter}"

    def lower_module(self, module: ZModule) -> str:
        # Pass 1: Collect struct field offset layouts & function ID mapping
        self.fn_map: Dict[str, str] = {}
        fn_idx = 1
        for item in module.items:
            if isinstance(item, ZStructDecl):
                self._record_struct_layout(item)
            elif isinstance(item, ZRegisterDecl):
                if item.mmio_addr is not None:
                    self.mmio_registers[item.name] = item.mmio_addr
            elif isinstance(item, ZFnDecl):
                if item.name not in ("main", "f0"):
                    self.fn_map[item.name] = f"f{fn_idx}"
                    fn_idx += 1

        # Pass 2: Lower functions and constants
        for item in module.items:
            if isinstance(item, ZFnDecl):
                self._lower_fn(item)
            elif isinstance(item, ZConstDecl):
                self._lower_const(item)

        return "\n".join(self.output_lines)

    def _record_struct_layout(self, struct_decl: ZStructDecl):
        layout: Dict[str, int] = {}
        curr_offset = 0
        for f in struct_decl.fields:
            layout[f.name] = curr_offset
            # Standard word alignment (8 bytes per field for simplicity in Y)
            curr_offset += 8
        self.struct_layouts[struct_decl.name] = layout

    def _lower_const(self, const_decl: ZConstDecl):
        val_str = self._lower_expr(const_decl.value)
        self.output_lines.append(f"let {const_decl.name} = {val_str}")

    def _lower_fn(self, fn: ZFnDecl):
        fn_name = self.fn_map.get(fn.name, fn.name)
        # Map parameters to thin Y register names (a0, a1, a2)
        param_renames: Dict[str, str] = {}
        thin_params: List[str] = []

        for idx, p in enumerate(fn.params):
            if idx < 2:
                renamed = f"a{idx}"
                param_renames[p.name] = renamed
                thin_params.append(renamed)
            elif idx == 2:
                if len(fn.params) == 3:
                    renamed = "a2"
                    param_renames[p.name] = renamed
                    thin_params.append(renamed)
                else:
                    thin_params.append("_z_extra_args")
                    renamed = f"a{idx}"
                    param_renames[p.name] = renamed

        self.current_param_renames = param_renames
        param_str = ", ".join(thin_params)
        self.output_lines.append(f"fn {fn_name}({param_str}) {{")

        # Unpack extra params if desugared (> 3 params)
        if len(fn.params) > 3:
            for idx, extra_param in enumerate(fn.params[2:]):
                offset = idx * 8
                target_name = param_renames.get(extra_param.name, extra_param.name)
                self.output_lines.append(f"  let {target_name} = peek(_z_extra_args, {offset});")

        for stmt in fn.body:
            self._lower_stmt(stmt, indent="  ")

        self.output_lines.append("}")

    def _lower_stmt(self, stmt: Any, indent: str = ""):
        if isinstance(stmt, ZLetStmt):
            val_code = self._lower_expr(stmt.value)
            self.output_lines.append(f"let {stmt.binding} = {val_code}")

        elif isinstance(stmt, ZAssignStmt):
            val_code = self._lower_expr(stmt.value)
            if stmt.is_deref:
                target_ptr = self._lower_expr(stmt.target)
                self.output_lines.append(f"poke({target_ptr}, 0, {val_code})")
            else:
                target_str = self._lower_expr(stmt.target)
                self.output_lines.append(f"{target_str} = {val_code}")

        elif isinstance(stmt, ZIfStmt):
            cond_code = self._lower_expr(stmt.condition)
            self.output_lines.append(f"if ({cond_code}) {{")
            for body_stmt in stmt.then_body:
                self._lower_stmt(body_stmt)
            if stmt.else_body:
                self.output_lines.append("} else {")
                for body_stmt in stmt.else_body:
                    self._lower_stmt(body_stmt)
            self.output_lines.append("}")

        elif isinstance(stmt, ZWhileStmt):
            cond_code = self._lower_expr(stmt.condition)
            self.output_lines.append(f"while ({cond_code}) {{")
            for body_stmt in stmt.body:
                self._lower_stmt(body_stmt)
            self.output_lines.append("}")

        elif isinstance(stmt, ZForStmt):
            start_code = self._lower_expr(stmt.start_expr)
            end_code = self._lower_expr(stmt.end_expr)
            var = stmt.var_name
            self.output_lines.append(f"let mut {var} = {start_code}")
            self.output_lines.append(f"while ({var} < {end_code}) {{")
            for body_stmt in stmt.body:
                self._lower_stmt(body_stmt)
            self.output_lines.append(f"{var} = ({var} + 1)")
            self.output_lines.append("}")

        elif isinstance(stmt, ZRegionStmt):
            self.output_lines.append(f"let _region_checkpoint_{stmt.name} = heap_ptr()")
            for body_stmt in stmt.body:
                self._lower_stmt(body_stmt)
            self.output_lines.append(f"heap_reset(_region_checkpoint_{stmt.name})")

        elif isinstance(stmt, ZUnsafeStmt):
            for body_stmt in stmt.body:
                self._lower_stmt(body_stmt)

        elif isinstance(stmt, ZReturnStmt):
            if stmt.value is not None:
                val_code = self._lower_expr(stmt.value)
                self.output_lines.append(f"return {val_code}")
            else:
                self.output_lines.append("return 0")

        elif isinstance(stmt, ZAsmStmt):
            pass

        else:
            expr_code = self._lower_expr(stmt)
            self.output_lines.append(f"{expr_code}")

    def _lower_expr(self, expr: Any) -> str:
        if isinstance(expr, LiteralExpr):
            if isinstance(expr.value, str):
                return f'"{expr.value}"'
            return str(expr.value)

        elif isinstance(expr, NameExpr):
            if expr.name in self.mmio_registers:
                addr = self.mmio_registers[expr.name]
                return f"peek({addr}, 0)"
            return getattr(self, "current_param_renames", {}).get(expr.name, expr.name)

        elif isinstance(expr, ZUnaryExpr):
            return f"({expr.op}{self._lower_expr(expr.operand)})"

        elif isinstance(expr, BinaryExpr):
            left = self._lower_expr(expr.left)
            right = self._lower_expr(expr.right)
            return f"({left} {expr.op} {right})"

        elif isinstance(expr, FieldExpr):
            target = self._lower_expr(expr.target)
            return f"peek({target}, field_offset({expr.field}))"

        elif isinstance(expr, CallExpr):
            fn_name = getattr(self, "fn_map", {}).get(expr.function, expr.function)
            args = [self._lower_expr(a) for a in expr.args if a is not None]
            if len(args) > 3:
                # Pack extra arguments into an array for thin Y call
                extra_args = args[2:]
                packed = f"pack_args([{', '.join(extra_args)}])"
                args = args[:2] + [packed]
            arg_str = ", ".join(args)
            return f"{fn_name}({arg_str})"

        elif isinstance(expr, ZDerefExpr):
            ptr = self._lower_expr(expr.expr)
            return f"peek({ptr}, 0)"

        elif isinstance(expr, ZCastExpr):
            return self._lower_expr(expr.expr)

        return str(expr)


def lower_z_to_y(module: ZModule) -> str:
    """Lower a Language Z module AST down to executable thin Language Y source code."""
    lowerer = LanguageZToLowerer()
    return lowerer.lower_module(module)


def lower_z_to_clay_source(module: ZModule) -> str:
    """Lower a Forge ZModule to readable named Clay (.ly) IR preserving function names."""
    lines: List[str] = [f"// Clay (.ly) IR lowered from Forge module {module.name}"]
    for item in module.items:
        if isinstance(item, ZStructDecl):
            fields = ", ".join(f"{f.name}: i64" for f in item.fields)
            lines.append(f"record {item.name} {{ {fields} }}")
        if not isinstance(item, ZFnDecl):
            continue
        params = ", ".join(f"{p.name}: i64" for p in item.params)
        prefix = "unbounded fn" if getattr(item, "is_unbounded", False) else "fn"
        lines.append(f"{prefix} {item.name}({params}) -> i64 {{")

        def fmt_expr(e: Any) -> str:
            if isinstance(e, LiteralExpr):
                if isinstance(e.value, bool):
                    return "1" if e.value else "0"
                return str(e.value)
            if isinstance(e, NameExpr):
                return e.name
            if isinstance(e, ZIndexExpr):
                return f"{fmt_expr(e.target)}[{fmt_expr(e.index)}]"
            if isinstance(e, FieldExpr):
                return f"{fmt_expr(e.target)}.{e.field}"
            if isinstance(e, ZUnaryExpr):
                return f"({e.op}{fmt_expr(e.operand)})"
            if isinstance(e, BinaryExpr):
                return f"({fmt_expr(e.left)} {e.op} {fmt_expr(e.right)})"
            if isinstance(e, CallExpr):
                return f"{e.function}({', '.join(fmt_expr(a) for a in e.args)})"
            return str(e)

        def emit_body(stmts: List[Any], pad: str) -> None:
            for s in stmts:
                if isinstance(s, ZLetStmt):
                    lines.append(f"{pad}let {s.binding} = {fmt_expr(s.value)}")
                elif isinstance(s, ZAssignStmt):
                    t = fmt_expr(s.target)
                    lines.append(f"{pad}{t} {s.op} {fmt_expr(s.value)}")
                elif isinstance(s, ZIfStmt):
                    lines.append(f"{pad}if {fmt_expr(s.condition)} {{")
                    emit_body(s.then_body, pad + "  ")
                    if s.else_body:
                        lines.append(f"{pad}}} else {{")
                        emit_body(s.else_body, pad + "  ")
                    lines.append(f"{pad}}}")
                elif isinstance(s, ZWhileStmt):
                    lines.append(f"{pad}while {fmt_expr(s.condition)} {{")
                    emit_body(s.body, pad + "  ")
                    lines.append(f"{pad}}}")
                elif isinstance(s, ZForStmt):
                    lines.append(
                        f"{pad}for {s.var_name} in {fmt_expr(s.start_expr)}..{fmt_expr(s.end_expr)} {{"
                    )
                    emit_body(s.body, pad + "  ")
                    lines.append(f"{pad}}}")
                elif isinstance(s, ZBreakStmt):
                    lines.append(f"{pad}break")
                elif isinstance(s, ZContinueStmt):
                    lines.append(f"{pad}continue")
                elif isinstance(s, ZReturnStmt):
                    val = fmt_expr(s.value) if s.value is not None else "0"
                    lines.append(f"{pad}return {val}")

        emit_body(item.body, "  ")
        lines.append("}")
    return "\n".join(lines) + "\n"
