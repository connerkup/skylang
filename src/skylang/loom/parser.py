"""Grammar-driven Language X parser (Lark LALR).

Public API stays compatible with the previous pragmatic parser:
``parse_source``, ``parse_file``, ``parse_expression``, plus ``parse_block``.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from lark import Lark, Token, Transformer, v_args
from lark.exceptions import (
    UnexpectedCharacters,
    UnexpectedEOF,
    UnexpectedToken,
    VisitError,
)

from skylang.loom.ast.nodes import (
    AbstractContractDecl,
    AggregateStatement,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ClayProgram,
    CollapseDecl,
    Contract,
    ConstructStatement,
    CronDecl,
    DefDecl,
    EmitStatement,
    Entity,
    EnsureStatement,
    ErrorDecl,
    Expression,
    FabricDecl,
    Field,
    FieldExpr,
    ForgeFnSig,
    ForgeJointDecl,
    ForStatement,
    GuardCall,
    GuardDecl,
    IfExpr,
    IfStatement,
    IndexConstraint,
    Invariant,
    LiteralExpr,
    LookupStatement,
    NameExpr,
    OutcomeRoute,
    OutcomeStatement,
    Param,
    PolicyDecl,
    PrincipalDecl,
    Program,
    QuantifierExpr,
    QueryDecl,
    RecordDecl,
    RefinementDecl,
    RelationBinding,
    RelationDecl,
    RetryPolicyDecl,
    ReturnStatement,
    SaveStatement,
    DeleteStatement,
    ScreenCollection,
    ScreenDecl,
    ScreenHandler,
    ScreenIf,
    ScreenRejectCase,
    ScreenRoute,
    ScreenScope,
    ScreenSend,
    ScreenValue,
    ScreenWhenBlock,
    SetStatement,
    SourceSpan,
    Store,
    Stream,
    SurfaceDecl,
    System,
    TransitionRule,
    TransitionsDecl,
    UnaryExpr,
    UniqueConstraint,
    View,
    WhereStatement,
    WhileStatement,
    WorkflowDecl,
    WorkflowIfStep,
    WorkflowStep,
    WorkflowCallStep,
    ViewAction,
    ViewError,
    ViewInput,
    ViewOutcome,
    StitchDecl,
    StitchItem,
    SeamDecl,
    InvokeStatement,
    SeamWhileStatement,
    SeamIfStatement,
    SeamMatchArm,
    SeamMatchStatement,
    SeamAssignStatement,
    SeamEnsureStatement,
    PatchFabric,
    PatchExpr,
    ImportPatchDecl,
    PatchStatement,
    MigrateForEach,
    MigrateAssign,
    MigratePatch,
    TransitionDecl,
    ADTDecl,
    VariantDef,
    MatchExpr,
    MatchArm,
    ConstructorPattern,
    VarPattern,
    WildcardPattern,
    LiteralPattern,
    Pattern,
    LetStatement,
    FnDecl,
    ClayProgram,
    ExprStatement,
)


# Packaged grammar is authoritative at runtime; repo-root grammar/ mirrors it.
_PACKAGED_GRAMMAR = Path(__file__).resolve().parent / "grammar" / "loom.lark"
_REPO_GRAMMAR = Path(__file__).resolve().parents[3] / "grammar" / "loom.lark"
GRAMMAR_PATH = _PACKAGED_GRAMMAR if _PACKAGED_GRAMMAR.exists() else _REPO_GRAMMAR

BLOCK_STARTS = (
    "program",
    "system_decl",
    "entity_decl",
    "record_decl",
    "store_decl",
    "stream_decl",
    "surface_decl",
    "contract_decl",
    "view_decl",
    "statement",
    "if_stmt",
    "for_stmt",
    "set_stmt",
    "expression",
    "stitch_decl",
    "seam_decl",
    "import_patch_decl",
    "patch_expr",
    "patch_stmt",
    "transition_decl",
    "migrate_stmt",
    "adt_decl",
    "variant_def",
    "match_expr",
    "match_arm",
    "pattern",
    "let_stmt",
    "clay_program",
    "clay_item",
    "fn_decl",
    "clay_stmt",
    "clay_while_stmt",
    "clay_assign_stmt",
    "clay_ensure_stmt",
    "clay_return_stmt",
)


class ParseError(ValueError):
    """Lexical or syntactic rejection with a stable diagnostic payload."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "LXP001",
        span: Optional[SourceSpan] = None,
        expected: Optional[List[str]] = None,
        excerpt: str = "",
    ):
        super().__init__(message)
        self.code = code
        self.span = span
        self.expected = expected or []
        self.excerpt = excerpt

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "stage": "parse",
            "code": self.code,
            "message": str(self),
            "expected": self.expected,
            "excerpt": self.excerpt,
        }
        if self.span is not None:
            payload["span"] = self.span.as_dict()
        return payload


def _meta_span(meta: Any) -> Optional[SourceSpan]:
    if meta is None or getattr(meta, "empty", False):
        return None
    try:
        return SourceSpan(
            start=meta.start_pos,
            end=meta.end_pos,
            line=meta.line,
            column=(meta.column or 1) - 1,
            end_line=meta.end_line,
            end_column=(meta.end_column or 1) - 1,
        )
    except Exception:
        return None


def _unquote(text: str) -> str:
    """Decode a Language X string literal without corrupting raw Unicode."""
    import ast

    assert text[0] == '"' and text[-1] == '"'
    # ast.literal_eval preserves UTF-8 source characters and \\ escapes.
    return ast.literal_eval(text)


def _call_function(expr: Expression) -> str:
    if isinstance(expr, NameExpr):
        return expr.name
    if isinstance(expr, FieldExpr):
        return f"{_call_function(expr.target)}.{expr.field}"
    raise ParseError(f"unsupported call target {type(expr).__name__}")


def _prop_value(expr: Expression) -> Any:
    if isinstance(expr, LiteralExpr):
        return expr.value
    if isinstance(expr, NameExpr):
        return expr.name
    if isinstance(expr, FieldExpr):
        return _call_function(expr)
    if isinstance(expr, CallExpr):
        if all(isinstance(arg, NameExpr) for arg in expr.args):
            return f"{expr.function}({', '.join(arg.name for arg in expr.args)})"
        parts = []
        for arg in expr.args:
            parts.append(str(_prop_value(arg)))
        return f"{expr.function}({', '.join(parts)})"
    raise ParseError(f"unsupported property value {type(expr).__name__}")


@v_args(meta=True)
class LanguageXTransformer(Transformer):
    def program(self, meta, items):
        fabrics = []
        imports = []
        systems = []
        transitions = []
        for item in items:
            if isinstance(item, list):
                fabrics.extend(item)
            elif isinstance(item, tuple) and item[0] == "import":
                imports.append(item[1])
            elif isinstance(item, System):
                systems.append(item)
            elif isinstance(item, TransitionDecl):
                transitions.append(item)
        return Program(
            systems=systems,
            transitions=transitions,
            fabrics=fabrics,
            imports=imports,
            span=_meta_span(meta),
        )

    def import_decl(self, meta, items):
        return ("import", _unquote(str(items[0])))

    def fabrics_decl(self, meta, items):
        return [str(item) for item in items]

    def system_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        refines = None
        if idx < len(items) and isinstance(items[idx], Token) and items[idx].type == "IDENT":
            refines = str(items[idx])
            idx += 1
        system = System(name=name, refines=refines, span=_meta_span(meta))
        for item in items[idx:]:
            if isinstance(item, tuple) and item[0] == "dof":
                if system.dof_spec is not None:
                    raise ParseError(f"duplicate dof declaration in system {name}")
                system.dof_spec = item[1]
            elif isinstance(item, Entity):
                system.entities.append(item)
            elif isinstance(item, RecordDecl):
                system.records.append(item)
            elif isinstance(item, Store):
                system.stores.append(item)
            elif isinstance(item, Stream):
                system.streams.append(item)
            elif isinstance(item, SurfaceDecl):
                system.surfaces.append(item)
            elif isinstance(item, Contract):
                system.contracts.append(item)
            elif isinstance(item, AbstractContractDecl):
                system.abstract_contracts.append(item)
            elif isinstance(item, View):
                system.views.append(item)
            elif isinstance(item, StitchDecl):
                system.stitches.append(item)
            elif isinstance(item, ScreenDecl):
                system.screens.append(item)
            elif isinstance(item, SeamDecl):
                system.seams.append(item)
            elif isinstance(item, ImportPatchDecl):
                system.import_patches.append(item)
            elif isinstance(item, ADTDecl):
                system.adts.append(item)
            elif isinstance(item, ForgeJointDecl):
                system.forge_joints.append(item)
            elif isinstance(item, FabricDecl):
                system.fabric_decls.append(item)
            elif isinstance(item, PrincipalDecl):
                system.principals.append(item)
            elif isinstance(item, PolicyDecl):
                system.policies.append(item)
            elif isinstance(item, RelationDecl):
                system.relations.append(item)
            elif isinstance(item, RefinementDecl):
                system.refinements.append(item)
            elif isinstance(item, DefDecl):
                system.defs.append(item)
            elif isinstance(item, WorkflowDecl):
                system.workflows.append(item)
            elif isinstance(item, CollapseDecl):
                system.collapses.append(item)
            elif isinstance(item, QueryDecl):
                system.queries.append(item)
            elif isinstance(item, ErrorDecl):
                system.errors.append(item)
            elif isinstance(item, GuardDecl):
                system.guards.append(item)
            elif isinstance(item, RetryPolicyDecl):
                system.retry_policies.append(item)
            elif isinstance(item, CronDecl):
                system.crons.append(item)
            elif isinstance(item, tuple) and item[0] == "default_principal":
                if system.caller_principal is not None:
                    raise ParseError(f"duplicate default principal declaration in system {name}")
                system.caller_principal = item[1]
            else:
                raise ParseError(f"unexpected system item {type(item).__name__}")
        return system

    def principal_decl(self, meta, items):
        name = str(items[0])
        fields: List[Field] = []
        seen: set[str] = set()
        for item in items[1:]:
            if isinstance(item, Field):
                if item.name in seen:
                    raise ParseError(f"duplicate field {item.name!r} in principal {name}")
                seen.add(item.name)
                fields.append(item)
        return PrincipalDecl(name=name, fields=fields, span=_meta_span(meta))

    def policy_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        action = None
        if isinstance(items[idx], Token) and items[idx].type == "ON_POLICY_ACTION":
            action = str(items[idx]).split()[-1]
            idx += 1
        entity = str(items[idx])
        idx += 1
        field_name = str(items[idx]) if idx + 1 < len(items) and items[idx] is not None else None
        expr = items[-1]
        return PolicyDecl(
            name=name,
            entity=entity,
            field_name=field_name,
            expression=expr,
            action=action,
            span=_meta_span(meta),
        )

    def relation_binding(self, meta, items):
        return RelationBinding(
            fk_field=str(items[0]),
            target_entity=str(items[1]),
            span=_meta_span(meta),
        )

    def relation_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        scope = None
        if isinstance(items[idx], Token) and items[idx].type == "ON_SCOPE":
            scope = str(items[idx]).split()[-1]
            idx += 1
        entity = str(items[idx])
        bindings = [i for i in items[idx + 1 : -1] if isinstance(i, RelationBinding)]
        expr = items[-1]
        return RelationDecl(
            name=name,
            entity=entity,
            bindings=bindings,
            expression=expr,
            scope=scope,
            span=_meta_span(meta),
        )

    def dof_number(self, meta, items):
        raw = str(items[0])
        if "." in raw:
            raise ParseError(f"dof must be a non-negative integer or 'open', got {raw!r}")
        return int(raw)

    def dof_ident(self, meta, items):
        val = str(items[0])
        if val != "open":
            raise ParseError(f"dof must be a non-negative integer or 'open', got {val!r}")
        return "open"

    def dof_decl(self, meta, items):
        return ("dof", items[0])

    def collapse_decl(self, meta, items):
        return CollapseDecl(spec_name=str(items[0]), target_name=str(items[1]), span=_meta_span(meta))

    def meta_dof(self, meta, items):
        return ("dof", items[0])

    def meta_outcomes(self, meta, items):
        return ("outcomes", [str(x) for x in items])

    def meta_ensures(self, meta, items):
        return ("ensures", items[0])

    def abstract_requires(self, meta, items):
        return ("requires", items[0])

    def abstract_ensures(self, meta, items):
        return ("ensures", items[0])

    def abstract_dof(self, meta, items):
        return ("dof", items[0])

    def abstract_outcomes(self, meta, items):
        return ("outcomes", [str(x) for x in items])

    def abstract_contract_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        params: List[Param] = []
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        requires = []
        ensures = []
        dof_spec = None
        outcomes: List[str] = []
        while idx < len(items):
            item = items[idx]
            if isinstance(item, tuple):
                if item[0] == "requires":
                    requires.append(item[1])
                elif item[0] == "ensures":
                    ensures.append(item[1])
                elif item[0] == "dof":
                    dof_spec = item[1]
                elif item[0] == "outcomes":
                    outcomes.extend(item[1])
            idx += 1
        return AbstractContractDecl(
            name=name,
            params=params,
            requires=requires,
            ensures=ensures,
            dof_spec=dof_spec,
            outcomes=outcomes,
            span=_meta_span(meta),
        )

    def fabric_opt(self, meta, items):
        key = str(items[0])
        raw = str(items[1])
        if key == "manifest":
            if not raw.startswith('"'):
                raise ParseError("fabric manifest must be a string", span=_meta_span(meta))
            return ("manifest_path", _unquote(raw))
        numeric_options = ("timeout", "pool_size", "memory_mb", "max_payload_kb", "breaker_failures", "breaker_cooldown_ms")
        if key not in numeric_options:
            raise ParseError(
                f"unknown fabric option {key!r}; hint: use manifest or one of {', '.join(numeric_options)}",
                code="LXF001",
                span=_meta_span(meta),
            )
        if "." in raw or raw.startswith('"') or int(raw) <= 0:
            raise ParseError(f"fabric {key} must be a positive integer, got {raw!r}", span=_meta_span(meta))
        return ("timeout_ms" if key == "timeout" else key, int(raw))

    def fabric_decl(self, meta, items):
        name = str(items[0])
        lang = str(items[1])
        path = _unquote(str(items[2]))
        options = {}
        sigs: List[ForgeFnSig] = []
        for item in items[3:]:
            if isinstance(item, tuple):
                options[item[0]] = item[1]
            elif isinstance(item, ForgeFnSig):
                sigs.append(item)
        return FabricDecl(
            name=name,
            lang=lang,
            path=path,
            functions=sigs,
            span=_meta_span(meta),
            **options,
        )

    def workflow_comp(self, meta, items):
        comp_contract = str(items[0])
        comp_args = {name: expr for name, expr in items[1:]}
        return ("compensate", comp_contract, comp_args)

    def outcome_arm(self, meta, items):
        return OutcomeRoute(
            outcome=str(items[0]),
            contract=str(items[1]),
            args={name: expr for name, expr in items[2:]},
            span=_meta_span(meta),
        )

    def workflow_outcomes(self, meta, items):
        return ("outcome_routes", [item for item in items if isinstance(item, OutcomeRoute)])

    def workflow_invoke_step(self, meta, items):
        step_name = str(items[0])
        contract_name = str(items[1])
        args: Dict[str, Any] = {}
        comp_contract = None
        comp_args: Dict[str, Any] = {}
        outcome_routes: List[OutcomeRoute] = []
        for item in items[2:]:
            if isinstance(item, tuple) and len(item) == 3 and item[0] == "compensate":
                comp_contract = item[1]
                comp_args = item[2]
            elif isinstance(item, tuple) and len(item) == 2 and item[0] == "outcome_routes":
                outcome_routes.extend(item[1])
            elif isinstance(item, tuple) and len(item) == 2:
                args[item[0]] = item[1]
        return WorkflowStep(
            name=step_name,
            contract=contract_name,
            args=args,
            compensate_contract=comp_contract,
            compensate_args=comp_args,
            outcome_routes=outcome_routes,
            span=_meta_span(meta),
        )

    def workflow_call_target(self, meta, items):
        return ".".join(str(item) for item in items if item is not None)

    def workflow_bind(self, meta, items):
        return {"result": str(items[0])}

    def cron_invoke(self, meta, items):
        target = str(items[0])
        args = {k: v for k, v in items[1:]}
        return ("invoke", target, args)

    def cron_workflow(self, meta, items):
        target = str(items[0])
        args = {k: v for k, v in items[1:]}
        return ("workflow", target, args)

    def cron_decl(self, meta, items):
        name = str(items[0])
        schedule = _unquote(str(items[1]))
        action_kind, target, args = items[2]
        return CronDecl(
            name=name,
            schedule=schedule,
            action_kind=action_kind,
            target=target,
            args=args,
            span=_meta_span(meta),
        )

    def default_principal_decl(self, meta, items):
        return ("default_principal", str(items[0]))

    def rp_retries(self, meta, items):
        return ("retries", self._workflow_integer(items[0]))

    def rp_timeout(self, meta, items):
        return ("timeout_ms", self._workflow_integer(items[0]))

    def retry_policy_decl(self, meta, items):
        name = str(items[0])
        retries = None
        timeout_ms = None
        for key, value in items[1:]:
            if key == "retries":
                if retries is not None:
                    raise ParseError(f"duplicate retries option in retry_policy {name!r}")
                retries = value
            elif key == "timeout_ms":
                if timeout_ms is not None:
                    raise ParseError(f"duplicate timeout option in retry_policy {name!r}")
                timeout_ms = value
        return RetryPolicyDecl(name=name, retries=retries, timeout_ms=timeout_ms, span=_meta_span(meta))

    def workflow_policy(self, meta, items):
        return {"policy": str(items[0])}

    def workflow_retries(self, meta, items):
        return {"retries": self._workflow_integer(items[0]), "retries_explicit": True}

    def workflow_timeout(self, meta, items):
        return {"timeout_ms": self._workflow_integer(items[0])}

    @staticmethod
    def _workflow_integer(token):
        value = str(token)
        if not value.isdecimal() or len(value) > 10 or int(value) > 2_147_483_647:
            raise ParseError("workflow retries and timeout must be non-negative 32-bit integers")
        return int(value)

    def workflow_call_step(self, meta, items):
        options = {}
        args = []
        for item in items[2:]:
            if isinstance(item, dict):
                options.update(item)
            elif isinstance(item, tuple) and len(item) == 3:
                _, options["compensate_contract"], options["compensate_args"] = item
            elif item is not None:
                args.append(item)
        return WorkflowCallStep(str(items[0]), items[1], args, span=_meta_span(meta), **options)

    def workflow_then_block(self, meta, items):
        return ("then", [item for item in items if isinstance(item, (WorkflowStep, WorkflowCallStep, WorkflowIfStep))])

    def workflow_else_block(self, meta, items):
        return ("else", [item for item in items if isinstance(item, (WorkflowStep, WorkflowCallStep, WorkflowIfStep))])

    def workflow_if_step(self, meta, items):
        condition = items[0]
        then_steps: List = []
        else_steps: List = []
        for item in items[1:]:
            if isinstance(item, tuple) and item[0] == "then":
                then_steps = item[1]
            elif isinstance(item, tuple) and item[0] == "else":
                else_steps = item[1]
        return WorkflowIfStep(condition=condition, then_steps=then_steps, else_steps=else_steps, span=_meta_span(meta))

    def workflow_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        params: List[Param] = []
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        steps = [item for item in items[idx:] if isinstance(item, (WorkflowStep, WorkflowCallStep, WorkflowIfStep))]
        return WorkflowDecl(name=name, params=params, steps=steps, span=_meta_span(meta))

    def def_decl(self, meta, items):
        name = str(items[0])
        params: List[Param] = []
        idx = 1
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        ret_type, _ = items[idx]
        idx += 1
        body = items[idx]
        return DefDecl(
            name=name,
            params=params,
            return_type=ret_type,
            body=body,
            span=_meta_span(meta),
        )

    def refinement_decl(self, meta, items):
        name = str(items[0])
        base_type, base_args = items[1]
        predicate = items[2]
        return RefinementDecl(
            name=name,
            base_type=base_type,
            base_args=list(base_args),
            predicate=predicate,
            span=_meta_span(meta),
        )

    def error_decl(self, meta, items):
        name = str(items[0])
        code = _unquote(str(items[1])) if len(items) > 1 else name
        return ErrorDecl(name=name, code=code, span=_meta_span(meta))

    def guard_call(self, meta, items):
        name = str(items[0])
        pos_args: List[Expression] = []
        named_args: List[tuple[str, Expression]] = []
        for item in items[1:]:
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
                named_args.append((item[0], item[1]))
            else:
                pos_args.append(item)
        return GuardCall(name=name, positional_args=pos_args, named_args=named_args, span=_meta_span(meta))

    def guard_uses(self, meta, items):
        return ("guards", list(items))

    def guard_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        params: List[Param] = []
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        guards: List[GuardCall] = []
        if idx < len(items) and isinstance(items[idx], tuple) and items[idx][0] == "guards":
            guards.extend(items[idx][1])
            idx += 1
        body = list(items[idx:])
        return GuardDecl(name=name, params=params, guards=guards, body=body, span=_meta_span(meta))

    def reject_str(self, meta, items):
        return (_unquote(str(items[0])), False)

    def reject_ident(self, meta, items):
        return (str(items[0]), True)

    def query_ensures(self, meta, items):
        return ("ensures", items[0])

    def query_decl(self, meta, items):
        name = str(items[0])
        params: List[Param] = []
        idx = 1
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        ret_type, _ = items[idx]
        idx += 1
        guards: List[GuardCall] = []
        if idx < len(items) and isinstance(items[idx], tuple) and items[idx][0] == "guards":
            guards.extend(items[idx][1])
            idx += 1
        ensures: List[Expression] = []
        while idx < len(items) and isinstance(items[idx], tuple) and items[idx][0] == "ensures":
            ensures.append(items[idx][1])
            idx += 1
        body = list(items[idx:])
        return QueryDecl(
            name=name,
            params=params,
            return_type=ret_type,
            ensures=ensures,
            body=body,
            guards=guards,
            span=_meta_span(meta),
        )

    def unique_decl(self, meta, items):
        if items and not isinstance(items[-1], Token):
            return UniqueConstraint(
                fields=[str(i) for i in items[:-1]],
                where=items[-1],
                span=_meta_span(meta),
            )
        return UniqueConstraint(fields=[str(i) for i in items], span=_meta_span(meta))

    def index_decl(self, meta, items):
        return IndexConstraint(fields=[str(i) for i in items], span=_meta_span(meta))

    def transition_rule(self, meta, items):
        return TransitionRule(
            from_state=str(items[0]),
            to_states=[str(i) for i in items[1:]],
            span=_meta_span(meta),
        )

    def transitions_decl(self, meta, items):
        return TransitionsDecl(
            field_name=str(items[0]),
            rules=[i for i in items[1:] if isinstance(i, TransitionRule)],
            span=_meta_span(meta),
        )

    def where_include(self, meta, items):
        name = items[0]
        if "." in name or len(items) > 1:
            raise ParseError(
                "Db.where include depth cannot exceed 1; hint: list only direct FK fields in include: [field]",
                span=_meta_span(meta),
            )
        return name

    def where_includes(self, meta, items):
        return tuple(items)

    def where_limit(self, meta, items):
        bound = str(items[0])
        if not bound.isdecimal():
            raise ParseError("Db.where limit must be an integer", span=_meta_span(meta))
        return "limit", int(bound)

    def where_include_option(self, meta, items):
        return "include", items[0]

    def where_order_key(self, meta, items):
        return str(items[0]), str(items[1])

    def where_order_by(self, meta, items):
        return "order_by", tuple(items)

    def where_stmt(self, meta, items):
        options = {}
        for name, value in items[5:]:
            if name in options:
                raise ParseError(f"duplicate Db.where option {name}", span=_meta_span(meta))
            options[name] = value
        return WhereStatement(
            binding=str(items[0]),
            store=str(items[1]),
            entity=str(items[2]),
            row_var=str(items[3]),
            predicate=items[4],
            limit=options.get("limit"),
            span=_meta_span(meta),
            includes=options.get("include", ()),
            order_by=options.get("order_by", ()),
        )

    def aggregate_field(self, meta, items):
        return str(items[0]), str(items[1])

    def aggregate_count(self, meta, items):
        binding, store, entity, row = map(str, items[:4])
        return AggregateStatement(binding, store, "count", entity, row, items[4], span=_meta_span(meta))

    def aggregate_numeric(self, meta, items):
        binding, store, method, entity, selector = map(str, items[:5])
        owner, field = items[5]
        if owner != selector:
            raise ParseError(f"{method[1:]} selector must use {selector}.{field}", span=_meta_span(meta))
        return AggregateStatement(
            binding, store, method[1:], entity, str(items[6]), items[7], field=field, span=_meta_span(meta),
        )

    def group_by(self, meta, items):
        return "by", items[0]

    def group_limit(self, meta, items):
        bound = str(items[0])
        if not bound.isdecimal() or not 1 <= int(bound) <= 32:
            raise ParseError("Db.group limit must be an integer in 1..32", span=_meta_span(meta))
        return "limit", int(bound)

    def group_count(self, meta, items):
        return "count", True

    def group_sum(self, meta, items):
        return "sum", items[0]

    def aggregate_group(self, meta, items):
        binding, store, entity, row = map(str, items[:4])
        options = {}
        for name, value in items[5:]:
            if name in options:
                raise ParseError(f"duplicate Db.group option {name}", span=_meta_span(meta))
            options[name] = value
        if options.keys() != {"by", "limit", "count", "sum"}:
            raise ParseError("Db.group requires by, limit, count: true, and sum", span=_meta_span(meta))
        by_owner, key = options["by"]
        sum_owner, field = options["sum"]
        if by_owner != row or sum_owner != row:
            raise ParseError(f"Db.group selectors must use the row variable {row}", span=_meta_span(meta))
        return AggregateStatement(
            binding, store, "group", entity, row, items[4], field=field,
            group_by=key, limit=options["limit"], span=_meta_span(meta),
        )

    def return_stmt(self, meta, items):
        return ReturnStatement(value=items[0], span=_meta_span(meta))

    def forge_requires(self, meta, items):
        return ("requires", items[0])

    def forge_ensures(self, meta, items):
        return ("ensures", items[0])

    def unbounded_kw(self, _meta, _items):
        return ("unbounded", True)

    def effect_kw(self, _meta, _items):
        return ("effect", True)

    def forge_fn_sig(self, meta, items):
        items = [i for i in items if i is not None]
        idx = 0
        is_unbounded = items[idx] == ("unbounded", True)
        if is_unbounded:
            idx += 1
        is_effect = items[idx] == ("effect", True)
        if is_effect:
            idx += 1
        name = str(items[idx])
        idx += 1
        params: List[Param] = []
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        ret_type, ret_args = items[idx]
        idx += 1
        requires: List[Any] = []
        ensures: List[Any] = []
        while idx < len(items):
            kind, expr = items[idx]
            if kind == "requires":
                requires.append(expr)
            else:
                ensures.append(expr)
            idx += 1
        return ForgeFnSig(
            name=name,
            params=params,
            return_type=ret_type,
            requires=requires,
            ensures=ensures,
            is_unbounded=is_unbounded,
            span=_meta_span(meta),
            is_effect=is_effect,
            return_type_args=ret_args,
        )

    def forge_joint_decl(self, meta, items):
        name = str(items[0])
        path = _unquote(str(items[1]))
        fns = [item for item in items[2:] if isinstance(item, ForgeFnSig)]
        return ForgeJointDecl(name=name, path=path, functions=fns, span=_meta_span(meta))

    def system_item(self, meta, items):
        return items[0]

    def entity_decl(self, meta, items):
        name = str(items[0])
        fields: List[Field] = []
        invariants: List[Invariant] = []
        uniques: List[UniqueConstraint] = []
        indexes: List[IndexConstraint] = []
        transitions: List[TransitionsDecl] = []
        seen_fields: set[str] = set()
        seen_invariants: set[str] = set()
        for item in items[1:]:
            if isinstance(item, Field):
                if item.name in seen_fields:
                    raise ParseError(
                        f"invalid or duplicate field {item.name!r} in entity {name}"
                    )
                seen_fields.add(item.name)
                fields.append(item)
            elif isinstance(item, Invariant):
                if item.name in seen_invariants:
                    raise ParseError(
                        f"invalid or duplicate invariant {item.name!r} in {name}"
                    )
                seen_invariants.add(item.name)
                invariants.append(item)
            elif isinstance(item, UniqueConstraint):
                uniques.append(item)
            elif isinstance(item, IndexConstraint):
                indexes.append(item)
            elif isinstance(item, TransitionsDecl):
                transitions.append(item)
            else:
                raise ParseError(f"unexpected entity item {type(item).__name__}")
        return Entity(
            name=name,
            fields=fields,
            invariants=invariants,
            uniques=uniques,
            indexes=indexes,
            transitions=transitions,
            span=_meta_span(meta),
        )

    def entity_item(self, meta, items):
        return items[0]

    def record_decl(self, meta, items):
        name = str(items[0])
        fields: List[Field] = []
        seen_fields: set[str] = set()
        for item in items[1:]:
            if isinstance(item, Field):
                if item.name in seen_fields:
                    raise ParseError(
                        f"invalid or duplicate field {item.name!r} in record {name}"
                    )
                seen_fields.add(item.name)
                fields.append(item)
            else:
                raise ParseError(f"unexpected record item {type(item).__name__}")
        return RecordDecl(name=name, fields=fields, span=_meta_span(meta))

    def field_decl(self, meta, items):
        type_name, type_args = items[1]
        return Field(
            name=str(items[0]),
            type_name=type_name,
            type_args=type_args,
            span=_meta_span(meta),
        )

    def invariant_decl(self, meta, items):
        if len(items) == 3 and items[1] is not None:
            scope = str(items[1]).split()[-1]
            return Invariant(
                name=str(items[0]),
                expression=items[2],
                scope=scope,
                span=_meta_span(meta),
            )
        return Invariant(
            name=str(items[0]), expression=items[-1], scope=None, span=_meta_span(meta)
        )

    def pairwise_invariant_decl(self, meta, items):
        name = str(items[0])
        va = str(items[1])
        vb = str(items[2])
        expr = items[3]
        if va == vb:
            raise ParseError(f"pairwise invariant {name} variables must be distinct, got {va!r}")
        return Invariant(
            name=name,
            expression=expr,
            scope="pairwise",
            pairwise_vars=(va, vb),
            span=_meta_span(meta),
        )

    def store_decl(self, meta, items):
        type_name, type_args = items[1]
        return Store(
            name=str(items[0]), kind=type_name, entities=type_args, span=_meta_span(meta)
        )

    def stream_decl(self, meta, items):
        type_name, type_args = items[1]
        return Stream(
            name=str(items[0]),
            kind=type_name,
            payload=type_args[0] if type_args else "",
            span=_meta_span(meta),
        )

    def surface_decl(self, meta, items):
        props = {key: value for key, value in items[2:]}
        return SurfaceDecl(
            name=str(items[0]),
            media=str(items[1]),
            path=str(props.get("path", "")),
            mode=str(props.get("mode", "ImportExport")),
            authority=str(props.get("authority", "Shared")),
            props=props,
            span=_meta_span(meta),
        )

    def surface_prop(self, meta, items):
        value = items[1]
        if isinstance(value, Token) and value.type == "STRING":
            return str(items[0]), _unquote(str(value))
        return str(items[0]), str(value)

    def contract_decl(self, meta, items):
        modifiers: List[str] = []
        idx = 0
        while idx < len(items) and isinstance(items[idx], str) and items[idx].startswith("@"):
            modifiers.append(items[idx])
            idx += 1
        name = str(items[idx])
        idx += 1
        params: List[Param] = []
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        guarantees: List[str] = []
        idempotency = None
        dof_spec = None
        outcomes: List[str] = []
        ensures: List[Expression] = []
        guards: List[GuardCall] = []
        body: List = []
        while idx < len(items):
            item = items[idx]
            if isinstance(item, tuple):
                kind = item[0]
                if kind == "guarantee":
                    guarantees.extend(item[1])
                elif kind == "idempotency":
                    idempotency = item[1]
                elif kind == "dof":
                    dof_spec = item[1]
                elif kind == "outcomes":
                    outcomes.extend(item[1])
                elif kind == "ensures":
                    ensures.append(item[1])
                elif kind == "guards":
                    guards.extend(item[1])
            else:
                body.append(item)
            idx += 1
        return Contract(
            name=name,
            params=params,
            guarantees=guarantees,
            body=body,
            idempotency=idempotency,
            modifiers=modifiers,
            dof_spec=dof_spec,
            outcomes=outcomes,
            ensures=ensures,
            guards=guards,
            span=_meta_span(meta),
        )

    def param(self, meta, items):
        type_name, type_args = items[1]
        return Param(
            name=str(items[0]),
            type_name=type_name,
            type_args=type_args,
            span=_meta_span(meta),
        )

    def stitch_decl(self, meta, items):
        name = str(items[0])
        stitch_items: List[StitchItem] = []
        seen_items: set[str] = set()
        for item in items[1:]:
            if isinstance(item, StitchItem):
                if item.name in seen_items:
                    raise ParseError(
                        f"invalid or duplicate constructor {item.name!r} in stitch {name}"
                    )
                seen_items.add(item.name)
                stitch_items.append(item)
            else:
                raise ParseError(f"unexpected stitch item {type(item).__name__}")
        return StitchDecl(name=name, items=stitch_items, span=_meta_span(meta))

    def stitch_item(self, meta, items):
        name = str(items[0])
        params = list(items[1:])
        return StitchItem(name=name, params=params, span=_meta_span(meta))

    def screen_decl(self, meta, items):
        screen = ScreenDecl(str(items[0]), str(items[1]), span=_meta_span(meta))
        for kind, item in items[2:]:
            getattr(screen, kind).append(item)
        return screen

    def screen_state(self, meta, items):
        name, (type_name, type_args), expression, *mirrors = items
        entity_field = (str(mirrors[0]), str(mirrors[1])) if mirrors else None
        return "state", ScreenValue(str(name), type_name, type_args, expression,
                                    span=_meta_span(meta), mirrors=entity_field)

    def screen_scope(self, meta, items):
        return "scopes", ScreenScope(str(items[0]), span=_meta_span(meta))

    def screen_scoped_state(self, meta, items):
        kind, value = self.screen_state(meta, items)
        value.scoped = True
        return kind, value

    def screen_collection(self, meta, items):
        return "collections", ScreenCollection(str(items[0]), str(items[1]), span=_meta_span(meta))

    def screen_derive(self, meta, items):
        return "derives", self.screen_state(meta, items)[1]

    def screen_invariant(self, meta, items):
        return "invariants", Invariant(str(items[0]), items[1], span=_meta_span(meta))

    def screen_route(self, meta, items):
        return "routes", ScreenRoute(str(items[0]), list(items[1:]), span=_meta_span(meta))

    def route_arm(self, meta, items):
        return str(items[0]), _unquote(str(items[1]))

    def screen_on_stitch(self, meta, items):
        return self._screen_handler("stitch", meta, items)

    def screen_on_navigate(self, meta, items):
        return self._screen_handler("navigate", meta, ["navigate", *items])

    def screen_on_accept(self, meta, items):
        return self._screen_handler("accept", meta, items)

    def screen_on_reject(self, meta, items):
        return self._screen_handler("reject", meta, items)

    def reject_case_str(self, meta, items):
        return (_unquote(str(items[0])), False)

    def reject_case_ident(self, meta, items):
        return (str(items[0]), True)

    def screen_on_reject_case(self, meta, items):
        target = str(items[0])
        code, is_ident = items[1]
        body = items[2]
        return "reject_cases", ScreenRejectCase(
            target=target,
            code=code,
            code_is_ident=is_ident,
            body=body,
            span=_meta_span(meta),
        )

    def screen_when(self, meta, items):
        condition = items[0]
        inner = [item for _, item in items[1:]]
        return "when_blocks", ScreenWhenBlock(
            condition=condition,
            items=inner,
            span=_meta_span(meta),
        )

    def _screen_handler(self, kind, meta, items):
        name, *params, body = items
        return "handlers", ScreenHandler(kind, str(name), list(map(str, params)), body, span=_meta_span(meta))

    def screen_block(self, meta, items):
        return list(items)

    def screen_send_target(self, meta, items):
        return "send"

    def screen_assign(self, meta, items):
        return SeamAssignStatement(str(items[0]), "=", items[1], span=_meta_span(meta))

    def screen_if(self, meta, items):
        condition, then_body, *other = items
        return ScreenIf(condition, then_body, other[0] if other else [], span=_meta_span(meta))

    def screen_ensure(self, meta, items):
        code, is_ident = items[1]
        return SeamEnsureStatement(items[0], code, span=_meta_span(meta), reject_is_ident=is_ident)

    def screen_send(self, meta, items):
        return ScreenSend(str(items[0]), list(items[1:]), span=_meta_span(meta))

    def seam_on_run(self, meta, items):
        return ("onRun", list(items))

    def seam_on_stitch(self, meta, items):
        return ("onStitch", str(items[0]), list(items[1:]))

    def seam_decl(self, meta, items):
        name = str(items[0])
        params: List[Param] = []
        binds: Optional[str] = None
        guarantees: List[str] = []
        idempotency: Optional[str] = None
        decreases: Optional[str] = None
        waivers: List[str] = []
        body: List = []
        stitch_param: Optional[str] = None
        on_stitch_body: List = []

        idx = 1
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1

        if idx < len(items) and isinstance(items[idx], Token) and items[idx].type == "IDENT":
            binds = str(items[idx])
            idx += 1

        while idx < len(items):
            item = items[idx]
            if isinstance(item, tuple):
                kind = item[0]
                if kind == "guarantee":
                    guarantees.extend(item[1])
                elif kind == "idempotency":
                    idempotency = item[1]
                elif kind == "decreases":
                    decreases = item[1]
                elif kind == "waiver":
                    waivers.append(item[1])
                elif kind == "onRun":
                    body.extend(item[1])
                elif kind == "onStitch":
                    if stitch_param is not None:
                        raise ParseError(f"duplicate 'on stitch' handler in seam {name}")
                    stitch_param = item[1]
                    on_stitch_body.extend(item[2])
            else:
                body.append(item)
            idx += 1

        return SeamDecl(
            name=name,
            params=params,
            binds=binds,
            guarantees=guarantees,
            idempotency=idempotency,
            decreases=decreases,
            waivers=waivers,
            body=body,
            stitch_param=stitch_param,
            on_stitch_body=on_stitch_body,
            span=_meta_span(meta),
        )

    def seam_block(self, meta, items):
        return list(items)

    def seam_if_stmt(self, meta, items):
        condition = items[0]
        then_body = list(items[1])
        else_body = list(items[2]) if len(items) > 2 else []
        return SeamIfStatement(
            condition=condition,
            then_body=then_body,
            else_body=else_body,
            span=_meta_span(meta),
        )

    def seam_pat_ctor(self, meta, items):
        return ("ctor", str(items[0]), [str(i) for i in items[1:]])

    def seam_pat_wildcard(self, meta, items):
        return ("wildcard", None, [])

    def seam_pat_bare(self, meta, items):
        return ("bare", str(items[0]), [])

    def seam_match_arm(self, meta, items):
        kind, name, bindings = items[0]
        return SeamMatchArm(
            pattern_kind=kind,
            name=name,
            bindings=bindings,
            body=list(items[1:]),
            span=_meta_span(meta),
        )

    def seam_match_stmt(self, meta, items):
        return SeamMatchStatement(
            subject=items[0],
            arms=list(items[1:]),
            span=_meta_span(meta),
        )

    def seam_stmt(self, meta, items):
        return items[0]

    def invoke_stmt(self, meta, items):
        contract_name = str(items[0])
        args = {name: expr for name, expr in items[1:]}
        return InvokeStatement(contract=contract_name, args=args, span=_meta_span(meta))

    def seam_while_stmt(self, meta, items):
        condition = items[0]
        body = list(items[1:])
        return SeamWhileStatement(condition=condition, body=body, span=_meta_span(meta))

    def seam_assign_stmt(self, meta, items):
        target = str(items[0])
        op = str(items[1])
        value = items[2]
        return SeamAssignStatement(target=target, op=op, value=value, span=_meta_span(meta))

    def seam_ensure_stmt(self, meta, items):
        code, is_ident = items[1]
        return SeamEnsureStatement(
            condition=items[0],
            reject_code=code,
            span=_meta_span(meta),
            reject_is_ident=is_ident,
        )

    def patch_code(self, meta, items):
        fabric = str(items[0])
        code = _unquote(str(items[1]))
        return PatchFabric(fabric=fabric, code=code, span=_meta_span(meta))

    def patch_import(self, meta, items):
        fabric = str(items[0])
        path = _unquote(str(items[1]))
        return PatchFabric(fabric=fabric, path=path, span=_meta_span(meta))

    def patch_expr(self, meta, items):
        return PatchExpr(patches=list(items), span=_meta_span(meta))

    def patch(self, meta, items):
        return items[0]

    def import_patch_decl(self, meta, items):
        name = str(items[0])
        patches = list(items[1:])
        return ImportPatchDecl(name=name, patches=patches, span=_meta_span(meta))

    def patch_stmt(self, meta, items):
        target = str(items[0])
        expr = items[1]
        return PatchStatement(target=target, expr=expr, span=_meta_span(meta))

    def transition_decl(self, meta, items):
        name = str(items[0])
        from_system = str(items[1])
        to_system = str(items[2])
        body = list(items[3:])
        return TransitionDecl(
            name=name,
            from_system=from_system,
            to_system=to_system,
            body=body,
            span=_meta_span(meta),
        )

    def migrate_for_each(self, meta, items):
        entity = str(items[0])
        binding = str(items[1])
        body = list(items[2:])
        return MigrateForEach(
            entity=entity,
            binding=binding,
            body=body,
            span=_meta_span(meta),
        )

    def migrate_assign(self, meta, items):
        target = str(items[0])
        field_name = str(items[1])
        op = str(items[2])
        value = items[3]
        return MigrateAssign(
            target=target,
            field=field_name,
            op=op,
            value=value,
            span=_meta_span(meta),
        )

    def migrate_patch(self, meta, items):
        return MigratePatch(expr=items[0], span=_meta_span(meta))

    def migrate_stmt(self, meta, items):
        return items[0]

    def meta_decreases(self, meta, items):
        return ("decreases", str(items[0]))

    def meta_infinite(self, meta, items):
        return ("waiver", "@infinite")

    def meta_unchecked(self, meta, items):
        return ("waiver", "@unchecked")

    def meta_guarantee(self, meta, items):
        return ("guarantee", [str(item) for item in items])

    def meta_idempotency(self, meta, items):
        return ("idempotency", str(items[0]))

    def guarantee(self, meta, items):
        return str(items[0])

    def modifier(self, meta, items):
        texts = [str(item) for item in items]
        joined = "".join(texts)
        if joined.startswith("@"):
            return joined
        if "target" in texts[0].lower() or (texts and texts[0] == "target"):
            return f"@target({texts[-1]})"
        # !modifier keeps '@unsafe' as token children
        return joined if joined.startswith("@") else f"@{joined}"

    def view_decl(self, meta, items):
        view = View(name=str(items[0]), binds=str(items[1]), span=_meta_span(meta))
        for item in items[2:]:
            if isinstance(item, tuple) and item[0] == "layout":
                view.layout = item[1]
            elif isinstance(item, tuple) and item[0] == "style":
                view.style = item[1]
            elif isinstance(item, ViewInput):
                view.inputs.append(item)
            elif isinstance(item, ViewAction):
                view.actions.append(item)
            elif isinstance(item, ViewError):
                view.errors.append(item)
            elif isinstance(item, ViewOutcome):
                view.outcomes.append(item)
            else:
                raise ParseError(f"unexpected view item {type(item).__name__}")
        return view

    def view_layout(self, meta, items):
        return ("layout", str(items[0]))

    def view_style(self, meta, items):
        return ("style", items[0])

    def view_item(self, meta, items):
        return items[0]

    def input_decl(self, meta, items):
        return ViewInput(
            name=str(items[0]),
            props={k: v for k, v in items[1:]},
            span=_meta_span(meta),
        )

    def action_decl(self, meta, items):
        return ViewAction(
            name=str(items[0]),
            props={k: v for k, v in items[1:]},
            span=_meta_span(meta),
        )

    def error_handler(self, meta, items):
        return ViewError(
            code=str(items[0]),
            props={k: v for k, v in items[1:]},
            span=_meta_span(meta),
        )

    def outcome_handler(self, meta, items):
        return ViewOutcome(
            name=str(items[0]),
            props={k: v for k, v in items[1:]},
            span=_meta_span(meta),
        )

    def prop_name(self, meta, items):
        return str(items[0]) if items else "type"

    def prop(self, meta, items):
        return str(items[0]), _prop_value(items[1])

    def type_ref(self, meta, items):
        return items[0]

    def type_currency(self, meta, items):
        return ("Currency", [str(items[0])])

    def type_enum(self, meta, items):
        return ("Enum", [str(item) for item in items])

    def type_relational(self, meta, items):
        return ("Relational", [str(item) for item in items])

    def type_event_queue(self, meta, items):
        return ("EventQueue", [str(items[0])])

    def type_optional(self, meta, items):
        inner_name, inner_args = items[0]
        return (f"Optional<{inner_name}>", list(inner_args))

    def type_ref_entity(self, meta, items):
        target = str(items[0])
        return (f"Ref<{target}>", [target])

    def type_list(self, meta, items):
        elem_name, elem_args = items[0]
        bound_str = str(items[1])
        return (f"List<{elem_name},{bound_str}>", [elem_name, bound_str, *elem_args])

    def type_page(self, meta, items):
        entity, bound = map(str, items)
        return (f"Page<{entity},{bound}>", [entity, bound])

    def type_map(self, meta, items):
        k_type, _ = items[0]
        v_type, _ = items[1]
        bound_str = str(items[2])
        return (f"Map<{k_type},{v_type},{bound_str}>", [k_type, v_type, bound_str])

    def type_ident(self, meta, items):
        return (str(items[0]), [])

    def statement(self, meta, items):
        return items[0]

    def block(self, meta, items):
        return list(items)

    def if_stmt(self, meta, items):
        cond = items[0]
        then_body = list(items[1])
        else_body = list(items[2]) if len(items) > 2 else []
        return IfStatement(
            condition=cond,
            then_body=then_body,
            else_body=else_body,
            span=_meta_span(meta),
        )

    def for_stmt(self, meta, items):
        return ForStatement(
            binding=str(items[0]),
            iterable=items[1],
            body=list(items[2]),
            span=_meta_span(meta),
        )

    def while_inv(self, meta, items):
        return ("invariant", items[0])

    def while_dec(self, meta, items):
        return ("decreases", items[0])

    def while_stmt(self, meta, items):
        condition = items[0]
        invariants: List[Expression] = []
        decreases: Optional[Expression] = None
        body: List = []
        for item in items[1:]:
            if isinstance(item, tuple) and item[0] == "invariant":
                invariants.append(item[1])
            elif isinstance(item, tuple) and item[0] == "decreases":
                decreases = item[1]
            else:
                body = list(item)
        return WhileStatement(
            condition=condition,
            invariants=invariants,
            decreases=decreases,
            body=body,
            span=_meta_span(meta),
        )

    def set_stmt(self, meta, items):
        return SetStatement(
            target=str(items[0]),
            op=str(items[1]),
            value=items[2],
            span=_meta_span(meta),
        )

    def lookup_stmt(self, meta, items):
        code, is_ident = items[4]
        return LookupStatement(
            binding=str(items[0]),
            store=str(items[1]),
            entity=str(items[2]),
            key=items[3],
            reject_code=code,
            span=_meta_span(meta),
            reject_is_ident=is_ident,
        )

    def ensure_stmt(self, meta, items):
        code, is_ident = items[1]
        return EnsureStatement(
            condition=items[0],
            reject_code=code,
            span=_meta_span(meta),
            reject_is_ident=is_ident,
        )

    def outcome_stmt(self, meta, items):
        return OutcomeStatement(name=str(items[0]), span=_meta_span(meta))

    def assign_stmt(self, meta, items):
        return AssignmentStatement(
            target=FieldExpr(
                NameExpr(str(items[0])), str(items[1]), span=_meta_span(meta)
            ),
            op=str(items[2]),
            value=items[3],
            span=_meta_span(meta),
        )

    def assign_op(self, meta, items):
        return str(items[0])

    def construct_stmt(self, meta, items):
        fields: Dict[str, Expression] = {}
        for name, value in items[2:]:
            if name in fields:
                raise ParseError(f"invalid or duplicate constructor field {name!r}")
            fields[name] = value
        return ConstructStatement(
            binding=str(items[0]),
            entity=str(items[1]),
            fields=fields,
            span=_meta_span(meta),
        )

    def named_arg(self, meta, items):
        return str(items[0]), items[1]

    def save_stmt(self, meta, items):
        return SaveStatement(
            store=str(items[0]), values=list(items[1:]), span=_meta_span(meta)
        )

    def delete_stmt(self, meta, items):
        return DeleteStatement(
            store=str(items[0]), values=list(items[1:]), span=_meta_span(meta)
        )

    def emit_stmt(self, meta, items):
        return EmitStatement(
            stream=str(items[0]), value=items[1], span=_meta_span(meta)
        )

    def binop(self, meta, items):
        return BinaryExpr(items[0], str(items[1]), items[2], span=_meta_span(meta))

    def unaryop(self, meta, items):
        return UnaryExpr(str(items[0]), items[1], span=_meta_span(meta))

    def if_expr(self, meta, items):
        return IfExpr(
            condition=items[0],
            then_expr=items[1],
            else_expr=items[2],
            span=_meta_span(meta),
        )

    def field_access(self, meta, items):
        return FieldExpr(items[0], str(items[1]), span=_meta_span(meta))

    def array_access(self, meta, items):
        return ArrayAccess(array=items[0], index=items[1], span=_meta_span(meta))

    def lambda_arg(self, meta, items):
        return ("__lambda__", str(items[0]), items[1])

    def call(self, meta, items):
        fn_name = _call_function(items[0])
        args = list(items[1:])
        if any(isinstance(a, tuple) and a and a[0] == "__lambda__" for a in args):
            if (
                fn_name not in {"forall", "exists", "sum", "count"}
                or len(args) != 2
                or isinstance(args[0], tuple)
                or not (isinstance(args[1], tuple) and args[1][0] == "__lambda__")
            ):
                raise ParseError(
                    "lambda argument 'x => ...' is only valid as the second argument of "
                    "forall/exists/sum/count(list, x => expr)"
                )
            return QuantifierExpr(
                kind=fn_name,
                collection=args[0],
                var_name=args[1][1],
                body=args[1][2],
                span=_meta_span(meta),
            )
        return CallExpr(fn_name, args, span=_meta_span(meta))

    def number(self, meta, items):
        text = str(items[0])
        value: Union[int, Decimal] = Decimal(text) if "." in text else int(text)
        return LiteralExpr(value, span=_meta_span(meta))

    def string(self, meta, items):
        return LiteralExpr(_unquote(str(items[0])), span=_meta_span(meta))

    def name(self, meta, items):
        text = str(items[0])
        if text == "true":
            return LiteralExpr(True, span=_meta_span(meta))
        if text == "false":
            return LiteralExpr(False, span=_meta_span(meta))
        if text == "none":
            return LiteralExpr(None, span=_meta_span(meta))
        return NameExpr(text, span=_meta_span(meta))

    def dotted_name(self, meta, items):
        return ".".join(str(item) for item in items)

    def adt_decl(self, meta, items):
        name = str(items[0])
        variants = [item for item in items[1:] if isinstance(item, VariantDef)]
        return ADTDecl(name=name, variants=variants, span=_meta_span(meta))

    def variant_def(self, meta, items):
        name = str(items[0])
        fields = [item for item in items[1:] if isinstance(item, Field)]
        return VariantDef(name=name, fields=fields, span=_meta_span(meta))

    def match_expr(self, meta, items):
        expr = items[0]
        arms = [item for item in items[1:] if isinstance(item, MatchArm)]
        return MatchExpr(expr=expr, arms=arms, span=_meta_span(meta))

    def match_arm(self, meta, items):
        pattern = items[0]
        if len(items) == 3:
            guard = items[1]
            body = items[2]
        else:
            guard = None
            body = items[1]
        return MatchArm(pattern=pattern, body=body, guard=guard, span=_meta_span(meta))

    def pattern(self, meta, items):
        return items[0]

    def pat_constructor(self, meta, items):
        name = str(items[0])
        args = [
            item
            for item in items[1:]
            if isinstance(item, (ConstructorPattern, VarPattern, WildcardPattern, LiteralPattern))
        ]
        return ConstructorPattern(name=name, args=args, span=_meta_span(meta))

    def pat_number(self, meta, items):
        text = str(items[0])
        val: Union[int, Decimal] = Decimal(text) if "." in text else int(text)
        return LiteralPattern(value=val, span=_meta_span(meta))

    def pat_string(self, meta, items):
        return LiteralPattern(value=_unquote(str(items[0])), span=_meta_span(meta))

    def pat_wildcard(self, meta, items):
        return WildcardPattern(span=_meta_span(meta))

    def pat_var(self, meta, items):
        return VarPattern(name=str(items[0]), span=_meta_span(meta))

    def let_stmt(self, meta, items):
        idx = 0
        is_linear = False
        if idx < len(items) and isinstance(items[idx], Token) and items[idx].type == "LINEAR":
            is_linear = True
            idx += 1

        binding = str(items[idx])
        idx += 1

        type_ref_val = None
        if idx < len(items) - 1:
            raw_type = items[idx]
            if isinstance(raw_type, tuple):
                type_ref_val = raw_type[0]
            elif isinstance(raw_type, str):
                type_ref_val = raw_type
            idx += 1

        value = items[idx]
        return LetStatement(
            binding=binding,
            value=value,
            is_linear=is_linear,
            type_ref=type_ref_val,
            span=_meta_span(meta),
        )

    def clay_program(self, meta, items):
        adts: List[ADTDecl] = []
        functions: List[FnDecl] = []
        for item in items:
            if isinstance(item, ADTDecl):
                adts.append(item)
            elif isinstance(item, FnDecl):
                functions.append(item)
            else:
                raise ParseError(f"unexpected clay item {type(item).__name__}")
        return ClayProgram(adts=adts, functions=functions, span=_meta_span(meta))

    def clay_item(self, meta, items):
        return items[0]

    def fn_decl(self, meta, items):
        name = str(items[0])
        idx = 1
        params: List[Param] = []
        while idx < len(items) and isinstance(items[idx], Param):
            params.append(items[idx])
            idx += 1
        return_type = None
        if idx < len(items) and isinstance(items[idx], tuple):
            return_type = items[idx][0]
            idx += 1
        body = list(items[idx:])
        return FnDecl(
            name=name,
            params=params,
            return_type=return_type,
            body=body,
            span=_meta_span(meta),
        )

    def clay_stmt(self, meta, items):
        return items[0]

    def clay_while_stmt(self, meta, items):
        condition = items[0]
        body = list(items[1:])
        return SeamWhileStatement(condition=condition, body=body, span=_meta_span(meta))

    def clay_assign_stmt(self, meta, items):
        target = str(items[0])
        op = str(items[1])
        value = items[2]
        return SeamAssignStatement(target=target, op=op, value=value, span=_meta_span(meta))

    def clay_ensure_stmt(self, meta, items):
        return SeamEnsureStatement(
            condition=items[0],
            reject_code=_unquote(str(items[1])),
            span=_meta_span(meta),
        )

    def clay_return_stmt(self, meta, items):
        return ExprStatement(expression=items[0], span=_meta_span(meta))


@lru_cache(maxsize=4)
def _lalr_parser() -> Lark:
    grammar = GRAMMAR_PATH.read_text(encoding="utf-8")
    return Lark(
        grammar,
        parser="lalr",
        lexer="contextual",
        propagate_positions=True,
        maybe_placeholders=False,
        strict=True,
        start=list(BLOCK_STARTS),
    )


def _earley_parser() -> Lark:
    grammar = GRAMMAR_PATH.read_text(encoding="utf-8")
    return Lark(
        grammar,
        parser="earley",
        lexer="dynamic_complete",
        ambiguity="explicit",
        propagate_positions=True,
        maybe_placeholders=False,
        start=list(BLOCK_STARTS),
    )


def _span_from_error(exc: UnexpectedToken | UnexpectedCharacters | UnexpectedEOF, source: str) -> SourceSpan:
    line = getattr(exc, "line", 1) or 1
    column = (getattr(exc, "column", 1) or 1) - 1
    pos = getattr(exc, "pos_in_stream", None)
    if pos is None:
        pos = 0
        current = 1
        for index, char in enumerate(source):
            if current == line:
                pos = index + column
                break
            if char == "\n":
                current += 1
    return SourceSpan(
        start=pos,
        end=min(len(source), pos + 1),
        line=line,
        column=column,
        end_line=line,
        end_column=column + 1,
    )


def _excerpt(source: str, span: SourceSpan, radius: int = 40) -> str:
    left = max(0, span.start - radius)
    right = min(len(source), span.end + radius)
    return source[left:right].replace("\n", "\\n")


def _strip_strings_and_line_comment(raw_line: str) -> str:
    import re

    no_strings = re.sub(r'"(?:\\.|[^"\\])*"', '""', raw_line)
    return no_strings.split("//", 1)[0].strip()


def _in_seam_block(prefix: str) -> bool:
    import re

    cleaned = re.sub(r'"(?:\\.|[^"\\])*"', '""', prefix)
    cleaned = re.sub(r"//[^\n]*", "", cleaned)
    matches = list(re.finditer(r"\b(seam|contract|query)\b", cleaned))
    if not matches:
        return False
    last = matches[-1]
    if last.group(1) != "seam":
        return False
    tail = cleaned[last.end() :]
    return tail.count("{") > tail.count("}")


def _syntax_hint(source: str, span: SourceSpan, *, start: str = "program") -> str:
    import re

    lines = source.splitlines()
    if not (1 <= span.line <= len(lines)):
        return ""
    line = _strip_strings_and_line_comment(lines[span.line - 1])
    prev_line = ""
    for idx in range(span.line - 2, -1, -1):
        cand = _strip_strings_and_line_comment(lines[idx])
        if cand:
            prev_line = cand
            break
    if (
        prev_line.endswith(")")
        and prev_line.count("(") == prev_line.count(")")
        and re.search(r"^[A-Za-z_][A-Za-z0-9_]*\s*=\s*[A-Za-z_][A-Za-z0-9_]*\.get\s*\(", prev_line)
        and not re.search(r"\belse\b", prev_line)
    ):
        return '; hint: Db.get(...) must handle missing rows with \'else reject("NOT_FOUND")\''
    if re.search(r"\.(is_none|is_some|unwrap|len)\s*\(", line):
        return (
            "; hint: use Loom property access (.isNone, .isSome, .unwrap, .length), "
            "unwrapOr(opt, default), or str.len(s)"
        )
    if re.search(r"[\)\]]\.[A-Za-z_][A-Za-z0-9_]*\s*[+\-]?=", line):
        return "; hint: field mutation requires a named entity binding ('row.field = ...')"
    suppress_set_hint = (
        start == "clay_program"
        or start.startswith("clay_")
        or start == "seam_decl"
        or _in_seam_block(source[: span.start])
    )
    if not suppress_set_hint:
        m = re.match(r"^([a-z_][A-Za-z0-9_]*)\s*([+\-]?=)\s*(.+)$", line)
        if m:
            rhs = m.group(3).strip()
            is_ctor_lookup_or_patch = bool(
                re.match(r"^[A-Z][A-Za-z0-9_]*\s*\(", rhs)
                or re.match(r"^[A-Za-z_][A-Za-z0-9_]*\.(get|where)\s*\(", rhs)
                or re.match(r"^patch\b", rhs)
            )
            if not is_ctor_lookup_or_patch:
                return "; hint: declare new locals with 'let x = ...' and reassign locals with 'set x = ...'"
    return ""


def _raise_parse_error(exc: Exception, source: str, *, start: str = "program") -> None:
    if isinstance(exc, VisitError):
        exc = exc.orig_exc
    if isinstance(exc, ParseError):
        raise exc
    if isinstance(exc, (UnexpectedToken, UnexpectedCharacters, UnexpectedEOF)):
        span = _span_from_error(exc, source)
        expected = sorted(str(item) for item in getattr(exc, "expected", []) or [])
        base_msg = str(exc).split("\n", 1)[0]
        hint = _syntax_hint(source, span, start=start)
        raise ParseError(
            f"{base_msg}{hint}",
            span=span,
            expected=expected,
            excerpt=_excerpt(source, span),
        ) from exc
    raise ParseError(str(exc)) from exc


def parse_block(source: str, start: str = "program"):
    """Parse a Language X fragment under an explicit grammar start rule."""
    if start not in BLOCK_STARTS:
        raise ParseError(f"unknown block start rule {start!r}", code="LXP002")
    try:
        tree = _lalr_parser().parse(source, start=start)
        return LanguageXTransformer().transform(tree)
    except Exception as exc:
        _raise_parse_error(exc, source, start=start)
        raise  # pragma: no cover


def parse_source(source: str) -> Program:
    from skylang.loom.pythonic import desugar_pythonic_loom, is_pythonic_loom

    if is_pythonic_loom(source):
        source = desugar_pythonic_loom(source)
    result = parse_block(source, start="program")
    assert isinstance(result, Program)
    return result


def parse_clay(source: str) -> ClayProgram:
    """Parse a Language Y clay module (`fn` / top-level `type`)."""
    result = parse_block(source, start="clay_program")
    assert isinstance(result, ClayProgram)
    return result


def parse_file(path: str | Path) -> Program:
    return parse_source(Path(path).read_text(encoding="utf-8"))


def parse_expression(source: str) -> Expression:
    result = parse_block(source, start="expression")
    assert isinstance(
        result, (NameExpr, LiteralExpr, UnaryExpr, FieldExpr, BinaryExpr, CallExpr, PatchExpr, MatchExpr)
    )
    return result


def audit_ambiguity(source: str, start: str = "program"):
    """Earley explicit-ambiguity audit. Returns the raw tree; raises if `_ambig`."""
    tree = _earley_parser().parse(source, start=start)

    def walk(node):
        if getattr(node, "data", None) == "_ambig":
            raise ParseError(
                f"syntactic ambiguity under start={start!r}",
                code="LXP003",
            )
        for child in getattr(node, "children", []) or []:
            walk(child)

    walk(tree)
    return tree
