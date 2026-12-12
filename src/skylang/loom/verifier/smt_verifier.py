from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import z3

from skylang.loom.ast.nodes import (
    ADTDecl,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ClayProgram,
    ConstructorPattern,
    ConstructStatement,
    Contract,
    EmitStatement,
    EnsureStatement,
    Entity,
    ExprStatement,
    Expression,
    Field,
    FieldExpr,
    ImportPatchDecl,
    Invariant,
    InvokeStatement,
    LetStatement,
    LiteralExpr,
    LiteralPattern,
    LookupStatement,
    MatchArm,
    MatchExpr,
    MigrateAssign,
    MigrateForEach,
    MigratePatch,
    NameExpr,
    PatchExpr,
    PatchStatement,
    Pattern,
    Program,
    SaveStatement,
    SeamAssignStatement,
    SeamDecl,
    SeamEnsureStatement,
    SeamStatement,
    SeamWhileStatement,
    SourceSpan,
    Statement,
    StitchDecl,
    Store,
    Stream,
    SurfaceDecl,
    System,
    TransitionDecl,
    VariantDef,
    VarPattern,
    View,
    WildcardPattern,
)


class VerificationErrorCode(str, Enum):
    VERIFY_NON_EXHAUSTIVE_MATCH = "VERIFY_NON_EXHAUSTIVE_MATCH"
    VERIFY_ARRAY_OUT_OF_BOUNDS = "VERIFY_ARRAY_OUT_OF_BOUNDS"
    VERIFY_LINEAR_DOUBLE_CONSUMPTION = "VERIFY_LINEAR_DOUBLE_CONSUMPTION"
    VERIFY_LINEAR_UNCONSUMED = "VERIFY_LINEAR_UNCONSUMED"

    def __str__(self) -> str:
        return self.value


@dataclass
class VerificationError:
    code: VerificationErrorCode
    message: str
    span: Optional[SourceSpan] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        res = {
            "code": self.code.value if isinstance(self.code, Enum) else str(self.code),
            "message": self.message,
            "details": self.details,
        }
        if self.span is not None:
            res["span"] = self.span.as_dict()
        return res


@dataclass
class VerificationResult:
    passed: bool
    errors: List[VerificationError] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "errors": [err.as_dict() for err in self.errors],
        }


@dataclass
class LinearVarInfo:
    binding: str
    span: Optional[SourceSpan]
    count: int = 0


class SymbolEnv:
    def __init__(self, parent: Optional[SymbolEnv] = None):
        self.parent = parent
        self.z3_vars: Dict[str, z3.ExprRef] = {}
        self.array_lengths: Dict[str, z3.ExprRef] = {}
        self.linear_tracker: Dict[str, LinearVarInfo] = {}
        self.path_premises: List[z3.BoolRef] = []

    def clone(self) -> SymbolEnv:
        env = SymbolEnv(self.parent)
        env.z3_vars = dict(self.z3_vars)
        env.array_lengths = dict(self.array_lengths)
        env.linear_tracker = {
            k: LinearVarInfo(v.binding, v.span, v.count)
            for k, v in self.linear_tracker.items()
        }
        env.path_premises = list(self.path_premises)
        return env


class SMTStaticVerifier:
    def __init__(self):
        self.errors: List[VerificationError] = []
        self.adts: Dict[str, ADTDecl] = {}
        self.variant_to_adt: Dict[str, ADTDecl] = {}
        self.z3_adts: Dict[str, z3.DatatypeSortRef] = {}

    def verify(self, ast: Any) -> VerificationResult:
        self.errors.clear()
        self.adts.clear()
        self.variant_to_adt.clear()
        self.z3_adts.clear()

        if isinstance(ast, ClayProgram):
            for adt in ast.adts:
                self.adts[adt.name] = adt
                for variant in adt.variants:
                    self.variant_to_adt[variant.name] = adt
            for adt_name, adt in self.adts.items():
                self._build_z3_adt(adt)
            for fn in ast.functions:
                env = SymbolEnv()
                for p in fn.params:
                    pass  # params are non-linear ints by default
                self._verify_statements(fn.body, env)
                self._check_scope_exit_linear(env)
            passed = len(self.errors) == 0
            return VerificationResult(passed=passed, errors=list(self.errors))

        # Step 1: Collect all ADTs across systems
        for system in ast.systems:
            for adt in system.adts:
                self.adts[adt.name] = adt
                for variant in adt.variants:
                    self.variant_to_adt[variant.name] = adt

        # Step 2: Build Z3 Datatypes
        for adt_name, adt in self.adts.items():
            self._build_z3_adt(adt)

        # Step 3: Traverse AST to verify statements and expressions
        for system in ast.systems:
            self._verify_system(system)

        passed = len(self.errors) == 0
        return VerificationResult(passed=passed, errors=list(self.errors))

    def _build_z3_adt(self, adt: ADTDecl):
        if adt.name in self.z3_adts:
            return

        # First ensure field ADTs are built if they exist in self.adts
        for variant in adt.variants:
            for f in variant.fields:
                if f.type_name in self.adts and f.type_name != adt.name:
                    self._build_z3_adt(self.adts[f.type_name])

        z3_dt = z3.Datatype(adt.name)
        for variant in adt.variants:
            field_specs = []
            for f in variant.fields:
                if f.type_name in self.z3_adts:
                    sort_ref = self.z3_adts[f.type_name]
                elif f.type_name == "Bool":
                    sort_ref = z3.BoolSort()
                else:
                    sort_ref = z3.IntSort()
                field_specs.append((f"{variant.name}_{f.name}", sort_ref))
            z3_dt.declare(variant.name, *field_specs)
        self.z3_adts[adt.name] = z3_dt.create()

    def _verify_system(self, system: System):
        for contract in system.contracts:
            self._verify_contract(contract)
        for seam in system.seams:
            self._verify_seam(seam)

    def _verify_contract(self, contract: Contract):
        env = SymbolEnv()
        self._verify_statements(contract.body, env)
        self._check_scope_exit_linear(env)

    def _verify_seam(self, seam: SeamDecl):
        env = SymbolEnv()
        self._verify_statements(seam.body, env)
        self._check_scope_exit_linear(env)

    def _check_scope_exit_linear(self, env: SymbolEnv):
        for name, info in env.linear_tracker.items():
            if info.count == 0:
                self.errors.append(
                    VerificationError(
                        code=VerificationErrorCode.VERIFY_LINEAR_UNCONSUMED,
                        message=f"Linear variable '{name}' was declared linear but never consumed",
                        span=info.span,
                        details={"variable": name, "consumption_count": 0},
                    )
                )

    def _verify_statements(self, stmts: List[Any], env: SymbolEnv):
        for stmt in stmts:
            self._verify_statement(stmt, env)

    def _verify_statement(self, stmt: Any, env: SymbolEnv):
        if isinstance(stmt, LetStatement):
            # Check value expression first (it may consume linear variables)
            self._verify_expr(stmt.value, env)

            # Record array length if value is array creation
            self._check_array_creation(stmt.binding, stmt.value, env)

            # Track linear variable declaration
            if stmt.is_linear:
                env.linear_tracker[stmt.binding] = LinearVarInfo(
                    binding=stmt.binding, span=stmt.span, count=0
                )
            else:
                # If non-linear variable is bound to an expression, record z3 var if needed
                z3_val = self._expr_to_z3(stmt.value, env)
                if z3_val is not None:
                    env.z3_vars[stmt.binding] = z3_val

        elif isinstance(stmt, (EnsureStatement, SeamEnsureStatement)):
            self._verify_expr(stmt.condition, env)
            cond_z3 = self._expr_to_z3(stmt.condition, env)
            if isinstance(cond_z3, z3.BoolRef):
                env.path_premises.append(cond_z3)

        elif isinstance(stmt, (AssignmentStatement, SeamAssignStatement)):
            self._verify_expr(stmt.value, env)

        elif isinstance(stmt, ConstructStatement):
            for val in stmt.fields.values():
                self._verify_expr(val, env)

        elif isinstance(stmt, SaveStatement):
            for val in stmt.values:
                self._verify_expr(val, env)

        elif isinstance(stmt, EmitStatement):
            self._verify_expr(stmt.value, env)

        elif isinstance(stmt, LookupStatement):
            self._verify_expr(stmt.key, env)

        elif isinstance(stmt, InvokeStatement):
            for val in stmt.args.values():
                self._verify_expr(val, env)

        elif isinstance(stmt, SeamWhileStatement):
            self._verify_expr(stmt.condition, env)
            cond_z3 = self._expr_to_z3(stmt.condition, env)
            body_env = env.clone()
            if isinstance(cond_z3, z3.BoolRef):
                body_env.path_premises.append(cond_z3)
            self._verify_statements(stmt.body, body_env)

            # Propagate inherited linear variable counts back to parent env
            for name, info in env.linear_tracker.items():
                if name in body_env.linear_tracker:
                    info.count = body_env.linear_tracker[name].count

            # Scope exit check for local linear variables declared inside body_env
            local_env = SymbolEnv()
            local_env.linear_tracker = {
                k: v for k, v in body_env.linear_tracker.items() if k not in env.linear_tracker
            }
            self._check_scope_exit_linear(local_env)

        elif isinstance(stmt, ExprStatement):
            self._verify_expr(stmt.expression, env)

    def _check_array_creation(self, binding: str, expr: Expression, env: SymbolEnv):
        if isinstance(expr, CallExpr) and expr.function in ("array_new", "Array", "make_array", "array_create"):
            if expr.args:
                len_z3 = self._expr_to_z3(expr.args[0], env)
                if len_z3 is not None:
                    env.array_lengths[binding] = len_z3
                    return

    def _verify_expr(self, expr: Optional[Expression], env: SymbolEnv):
        if expr is None:
            return

        if isinstance(expr, Statement):
            self._verify_statement(expr, env)
            return

        if isinstance(expr, NameExpr):
            # Check linear consumption
            if expr.name in env.linear_tracker:
                info = env.linear_tracker[expr.name]
                info.count += 1
                if info.count > 1:
                    self.errors.append(
                        VerificationError(
                            code=VerificationErrorCode.VERIFY_LINEAR_DOUBLE_CONSUMPTION,
                            message=f"Linear variable '{expr.name}' consumed multiple times (count: {info.count})",
                            span=expr.span,
                            details={"variable": expr.name, "consumption_count": info.count},
                        )
                    )

        elif isinstance(expr, BinaryExpr):
            self._verify_expr(expr.left, env)
            self._verify_expr(expr.right, env)

        elif isinstance(expr, FieldExpr):
            self._verify_expr(expr.target, env)

        elif isinstance(expr, CallExpr):
            # Check if this call is an array access function, e.g. array_get(arr, idx)
            if expr.function in ("array_get", "get") and len(expr.args) == 2:
                self._verify_array_access(expr.args[0], expr.args[1], expr.span, env)
            else:
                for arg in expr.args:
                    self._verify_expr(arg, env)

        elif isinstance(expr, ArrayAccess):
            self._verify_array_access(expr.array, expr.index, expr.span, env)

        elif isinstance(expr, MatchExpr):
            self._verify_match_expr(expr, env)

    def _verify_array_access(
        self, array_expr: Expression, index_expr: Expression, span: Optional[SourceSpan], env: SymbolEnv
    ):
        self._verify_expr(array_expr, env)
        self._verify_expr(index_expr, env)

        arr_name = array_expr.name if isinstance(array_expr, NameExpr) else f"arr_{id(array_expr)}"
        if arr_name in env.array_lengths:
            L = env.array_lengths[arr_name]
        else:
            L = z3.Int(f"len_{arr_name}")

        I = self._expr_to_z3(index_expr, env)
        if I is None or not isinstance(I, z3.ArithRef):
            I = z3.Int(f"idx_{id(index_expr)}")

        solver = z3.Solver()
        solver.set("timeout", 10000)
        for premise in env.path_premises:
            solver.add(premise)
        solver.add(L >= 0)
        solver.add(z3.Not(z3.And(I >= 0, I < L)))

        if solver.check() == z3.sat:
            model = solver.model()
            idx_val = model.eval(I, model_completion=True)
            len_val = model.eval(L, model_completion=True)
            self.errors.append(
                VerificationError(
                    code=VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS,
                    message=f"Array access out of bounds: index {idx_val} for array length {len_val}",
                    span=span,
                    details={"index": str(idx_val), "length": str(len_val)},
                )
            )

    def _verify_match_expr(self, match_expr: MatchExpr, env: SymbolEnv):
        self._verify_expr(match_expr.expr, env)

        adt_decl = self._infer_adt_for_match(match_expr)
        matched_z3_var = self._expr_to_z3(match_expr.expr, env)

        # 1. Match Exhaustiveness Check
        if adt_decl:
            z3_adt = self.z3_adts[adt_decl.name]
            if matched_z3_var is None or not isinstance(matched_z3_var, z3.DatatypeRef):
                matched_z3_var = z3.Const(f"match_val_{id(match_expr)}", z3_adt)
            x = z3.Const(f"match_val_{id(match_expr)}", z3_adt)
            arm_preds = []
            for arm in match_expr.arms:
                arm_p = self._encode_pattern_predicate(arm.pattern, x, adt_decl, z3_adt)
                if arm.guard is not None:
                    guard_env = env.clone()
                    self._bind_pattern_vars(arm.pattern, x, adt_decl, z3_adt, guard_env)
                    guard_p = self._encode_guard(arm.guard, arm.pattern, x, adt_decl, guard_env)
                    if guard_p is not None:
                        arm_p = z3.And(arm_p, guard_p)
                arm_preds.append(arm_p)

            solver = z3.Solver()
            solver.set("timeout", 10000)
            solver.add(z3.Not(z3.Or(*arm_preds)))

            if solver.check() == z3.sat:
                model = solver.model()
                unhandled_val = model[x]
                unhandled_str = str(unhandled_val)
                self.errors.append(
                    VerificationError(
                        code=VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH,
                        message=f"Match expression is non-exhaustive; unhandled variant: {unhandled_str}",
                        span=match_expr.span,
                        details={"unhandled_variant": unhandled_str},
                    )
                )
        else:
            # Non-ADT match expression (e.g. primitive int match)
            if match_expr.arms:
                x = z3.Int(f"match_val_{id(match_expr)}")
                if matched_z3_var is None:
                    matched_z3_var = x
                arm_preds = []
                for arm in match_expr.arms:
                    arm_p = self._encode_pattern_predicate(arm.pattern, x, None, None)
                    if arm.guard is not None:
                        guard_env = env.clone()
                        self._bind_pattern_vars(arm.pattern, x, None, None, guard_env)
                        guard_p = self._encode_guard(arm.guard, arm.pattern, x, None, guard_env)
                        if guard_p is not None:
                            arm_p = z3.And(arm_p, guard_p)
                    arm_preds.append(arm_p)

                solver = z3.Solver()
                solver.set("timeout", 10000)
                solver.add(z3.Not(z3.Or(*arm_preds)))

                if solver.check() == z3.sat:
                    model = solver.model()
                    unhandled_val = model[x]
                    unhandled_str = str(unhandled_val)
                    self.errors.append(
                        VerificationError(
                            code=VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH,
                            message=f"Match expression is non-exhaustive; unhandled variant: {unhandled_str}",
                            span=match_expr.span,
                            details={"unhandled_variant": unhandled_str},
                        )
                    )

        # 2. Arm evaluation & Linear consumption tracking
        arm_trackers = []
        z3_adt_arg = self.z3_adts[adt_decl.name] if adt_decl else None
        for arm in match_expr.arms:
            arm_env = env.clone()
            if matched_z3_var is not None:
                self._bind_pattern_vars(arm.pattern, matched_z3_var, adt_decl, z3_adt_arg, arm_env)
            if arm.guard is not None:
                self._verify_expr(arm.guard, arm_env)
            self._verify_expr(arm.body, arm_env)

            # Scope exit for local linear variables declared inside arm_env
            local_env = SymbolEnv()
            local_env.linear_tracker = {
                k: v for k, v in arm_env.linear_tracker.items() if k not in env.linear_tracker
            }
            self._check_scope_exit_linear(local_env)

            arm_trackers.append(arm_env.linear_tracker)

        # 3. Merge and reconcile linear consumption counts across arms for inherited linear variables
        if arm_trackers:
            for name, info in env.linear_tracker.items():
                arm_counts = [t[name].count for t in arm_trackers if name in t]
                if arm_counts:
                    if len(set(arm_counts)) > 1:
                        self.errors.append(
                            VerificationError(
                                code=VerificationErrorCode.VERIFY_LINEAR_UNCONSUMED,
                                message=f"Linear variable '{name}' has inconsistent consumption counts across match arms: {arm_counts}",
                                span=match_expr.span,
                                details={"variable": name, "arm_counts": arm_counts},
                            )
                        )
                        info.count = max(arm_counts)
                    else:
                        info.count = arm_counts[0]

    def _infer_adt_for_match(self, match_expr: MatchExpr) -> Optional[ADTDecl]:
        for arm in match_expr.arms:
            p = arm.pattern
            if isinstance(p, ConstructorPattern):
                if p.name in self.variant_to_adt:
                    return self.variant_to_adt[p.name]
        return None

    def _bind_pattern_vars(
        self,
        pattern: Pattern,
        z3_var: z3.ExprRef,
        adt_decl: Optional[ADTDecl],
        z3_adt: Optional[z3.DatatypeSortRef],
        env: SymbolEnv,
    ):
        if isinstance(pattern, VarPattern):
            env.z3_vars[pattern.name] = z3_var
        elif isinstance(pattern, ConstructorPattern) and adt_decl is not None and z3_adt is not None:
            v_idx = -1
            variant_def = None
            for idx, v in enumerate(adt_decl.variants):
                if v.name == pattern.name:
                    v_idx = idx
                    variant_def = v
                    break
            if v_idx != -1 and pattern.args and variant_def:
                for arg_idx, arg_pattern in enumerate(pattern.args):
                    if arg_idx < len(variant_def.fields):
                        acc = z3_adt.accessor(v_idx, arg_idx)
                        sub_var = acc(z3_var)
                        sub_adt_decl = adt_decl
                        sub_z3_adt = z3_adt
                        if isinstance(arg_pattern, ConstructorPattern):
                            if arg_pattern.name in self.variant_to_adt:
                                sub_adt_decl = self.variant_to_adt[arg_pattern.name]
                                sub_z3_adt = self.z3_adts[sub_adt_decl.name]
                        elif variant_def.fields and arg_idx < len(variant_def.fields):
                            ftype = variant_def.fields[arg_idx].type_name
                            if ftype in self.adts:
                                sub_adt_decl = self.adts[ftype]
                                sub_z3_adt = self.z3_adts[sub_adt_decl.name]
                        self._bind_pattern_vars(arg_pattern, sub_var, sub_adt_decl, sub_z3_adt, env)

    def _encode_pattern_predicate(
        self,
        pattern: Pattern,
        z3_var: z3.ExprRef,
        adt_decl: Optional[ADTDecl],
        z3_adt: Optional[z3.DatatypeSortRef],
    ) -> z3.BoolRef:
        if isinstance(pattern, (WildcardPattern, VarPattern)):
            return z3.BoolVal(True)
        elif isinstance(pattern, ConstructorPattern):
            if adt_decl is None or z3_adt is None:
                return z3.BoolVal(False)
            # Find variant index
            v_idx = -1
            variant_def = None
            for idx, v in enumerate(adt_decl.variants):
                if v.name == pattern.name:
                    v_idx = idx
                    variant_def = v
                    break
            if v_idx == -1:
                return z3.BoolVal(False)

            rec = z3_adt.recognizer(v_idx)
            pred = rec(z3_var)
            if pattern.args and variant_def:
                for arg_idx, arg_pattern in enumerate(pattern.args):
                    if arg_idx < len(variant_def.fields):
                        acc = z3_adt.accessor(v_idx, arg_idx)
                        sub_var = acc(z3_var)
                        sub_adt_decl = adt_decl
                        sub_z3_adt = z3_adt
                        if isinstance(arg_pattern, ConstructorPattern):
                            if arg_pattern.name in self.variant_to_adt:
                                sub_adt_decl = self.variant_to_adt[arg_pattern.name]
                                sub_z3_adt = self.z3_adts[sub_adt_decl.name]
                        elif variant_def.fields and arg_idx < len(variant_def.fields):
                            ftype = variant_def.fields[arg_idx].type_name
                            if ftype in self.adts:
                                sub_adt_decl = self.adts[ftype]
                                sub_z3_adt = self.z3_adts[sub_adt_decl.name]
                        sub_pred = self._encode_pattern_predicate(arg_pattern, sub_var, sub_adt_decl, sub_z3_adt)
                        pred = z3.And(pred, sub_pred)
            return pred
        elif isinstance(pattern, LiteralPattern):
            val = pattern.value
            if isinstance(val, bool):
                val_z3 = z3.BoolVal(val)
            elif isinstance(val, (int, float)):
                val_z3 = z3.IntVal(int(val))
            else:
                try:
                    val_z3 = z3.IntVal(int(val))
                except (ValueError, TypeError):
                    val_z3 = z3.IntVal(hash(str(val)) % 1000000)
            if hasattr(z3_var, "sort") and z3_var.sort() != val_z3.sort():
                return z3.BoolVal(False)
            return z3_var == val_z3
        return z3.BoolVal(True)

    def _encode_guard(
        self, guard: Expression, pattern: Pattern, z3_var: z3.ExprRef, adt_decl: Optional[ADTDecl], env: SymbolEnv
    ) -> Optional[z3.BoolRef]:
        z3_res = self._expr_to_z3(guard, env)
        if isinstance(z3_res, z3.BoolRef):
            return z3_res
        return None

    def _expr_to_z3(self, expr: Expression, env: SymbolEnv) -> Optional[z3.ExprRef]:
        if expr is None:
            return None
        if isinstance(expr, NameExpr):
            if expr.name in env.z3_vars:
                return env.z3_vars[expr.name]
            return z3.Int(expr.name)
        elif isinstance(expr, LiteralExpr):
            if isinstance(expr.value, bool):
                return z3.BoolVal(expr.value)
            elif isinstance(expr.value, (int, float)):
                return z3.IntVal(int(expr.value))
            return z3.IntVal(0)
        elif isinstance(expr, BinaryExpr):
            left_z3 = self._expr_to_z3(expr.left, env)
            right_z3 = self._expr_to_z3(expr.right, env)
            if left_z3 is None or right_z3 is None:
                return None
            op = expr.op
            if op == "+":
                return left_z3 + right_z3
            elif op == "-":
                return left_z3 - right_z3
            elif op == "*":
                return left_z3 * right_z3
            elif op == "==":
                return left_z3 == right_z3
            elif op == "!=":
                return left_z3 != right_z3
            elif op == "<":
                return left_z3 < right_z3
            elif op == "<=":
                return left_z3 <= right_z3
            elif op == ">":
                return left_z3 > right_z3
            elif op == ">=":
                return left_z3 >= right_z3
            elif op in ("&&", "and"):
                return z3.And(left_z3, right_z3)
            elif op in ("||", "or"):
                return z3.Or(left_z3, right_z3)
        return None


def verify_module(ast: Program) -> VerificationResult:
    """Run Z3 SMT static verification over AST (Requirement R4)."""
    verifier = SMTStaticVerifier()
    return verifier.verify(ast)
