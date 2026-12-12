"""Unit tests for Language Y parser and AST extensions (ADTs, MatchExpr, LetStatement)."""

import pytest
from pathlib import Path
from lark import Lark

from skylang.loom.ast.nodes import (
    ADTDecl,
    VariantDef,
    Field,
    MatchExpr,
    MatchArm,
    ConstructorPattern,
    VarPattern,
    WildcardPattern,
    LiteralPattern,
    LetStatement,
    BinaryExpr,
    CallExpr,
    NameExpr,
    LiteralExpr,
    Program,
)
from skylang.loom.parser import (
    parse_block,
    parse_expression,
    parse_source,
    audit_ambiguity,
    GRAMMAR_PATH,
)


def test_grammar_is_lalr_strict():
    """Verify that the Lark grammar remains strictly LALR conflict-free."""
    grammar_text = GRAMMAR_PATH.read_text(encoding="utf-8")
    parser = Lark(
        grammar_text,
        parser="lalr",
        lexer="contextual",
        strict=True,
    )
    assert parser is not None


def test_parse_recursive_adt():
    """Parse recursive ADTs (e.g. Expr with Num and Add)."""
    src = "type Expr = | Num(v: Int) | Add(l: Expr, r: Expr)"
    adt = parse_block(src, start="adt_decl")

    assert isinstance(adt, ADTDecl)
    assert adt.name == "Expr"
    assert len(adt.variants) == 2

    v_num = adt.variants[0]
    assert isinstance(v_num, VariantDef)
    assert v_num.name == "Num"
    assert len(v_num.fields) == 1
    assert v_num.fields[0].name == "v"
    assert v_num.fields[0].type_name == "Int"

    v_add = adt.variants[1]
    assert isinstance(v_add, VariantDef)
    assert v_add.name == "Add"
    assert len(v_add.fields) == 2
    assert v_add.fields[0].name == "l"
    assert v_add.fields[0].type_name == "Expr"
    assert v_add.fields[1].name == "r"
    assert v_add.fields[1].type_name == "Expr"


def test_parse_adt_without_leading_pipe_or_args():
    """Parse ADTs without leading pipe or without variant arguments."""
    src = "type State = Idle | Active(count: Int)"
    adt = parse_block(src, start="adt_decl")

    assert isinstance(adt, ADTDecl)
    assert adt.name == "State"
    assert len(adt.variants) == 2

    assert adt.variants[0].name == "Idle"
    assert adt.variants[0].fields == []

    assert adt.variants[1].name == "Active"
    assert len(adt.variants[1].fields) == 1
    assert adt.variants[1].fields[0].name == "count"
    assert adt.variants[1].fields[0].type_name == "Int"


def test_parse_pattern_match_expression():
    """Parse pattern match expressions with nested and parameterized variants."""
    src = "match expr { Num(v) => v, Add(l, r) => l + r }"
    expr = parse_expression(src)

    assert isinstance(expr, MatchExpr)
    assert isinstance(expr.expr, NameExpr)
    assert expr.expr.name == "expr"
    assert len(expr.arms) == 2

    arm1 = expr.arms[0]
    assert isinstance(arm1, MatchArm)
    assert isinstance(arm1.pattern, ConstructorPattern)
    assert arm1.pattern.name == "Num"
    assert len(arm1.pattern.args) == 1
    assert isinstance(arm1.pattern.args[0], VarPattern)
    assert arm1.pattern.args[0].name == "v"
    assert isinstance(arm1.body, NameExpr)
    assert arm1.body.name == "v"
    assert arm1.guard is None

    arm2 = expr.arms[1]
    assert isinstance(arm2, MatchArm)
    assert isinstance(arm2.pattern, ConstructorPattern)
    assert arm2.pattern.name == "Add"
    assert len(arm2.pattern.args) == 2
    assert isinstance(arm2.pattern.args[0], VarPattern)
    assert isinstance(arm2.pattern.args[1], VarPattern)
    assert isinstance(arm2.body, BinaryExpr)


def test_parse_nested_pattern_and_wildcard_literal():
    """Parse nested constructor patterns, wildcards, and literals."""
    src = "match e { Add(Num(v), _) => v + 1, 0 => 42, _ => 0 }"
    expr = parse_block(src, start="match_expr")

    assert isinstance(expr, MatchExpr)
    assert len(expr.arms) == 3

    # Arm 1: Add(Num(v), _)
    arm1 = expr.arms[0]
    assert isinstance(arm1.pattern, ConstructorPattern)
    assert arm1.pattern.name == "Add"
    assert len(arm1.pattern.args) == 2
    assert isinstance(arm1.pattern.args[0], ConstructorPattern)
    assert arm1.pattern.args[0].name == "Num"
    assert isinstance(arm1.pattern.args[1], WildcardPattern)

    # Arm 2: 0 => 42
    arm2 = expr.arms[1]
    assert isinstance(arm2.pattern, LiteralPattern)
    assert arm2.pattern.value == 0
    assert isinstance(arm2.body, LiteralExpr)
    assert arm2.body.value == 42

    # Arm 3: _ => 0
    arm3 = expr.arms[2]
    assert isinstance(arm3.pattern, WildcardPattern)


def test_parse_match_arm_with_guard():
    """Parse pattern match arms with guard expressions."""
    src = "match x { Num(v) if v > 0 => v, _ => 0 }"
    expr = parse_block(src, start="match_expr")

    assert isinstance(expr, MatchExpr)
    arm1 = expr.arms[0]
    assert arm1.guard is not None
    assert isinstance(arm1.guard, BinaryExpr)
    assert arm1.guard.op == ">"


def test_parse_let_statements():
    """Parse linear let and standard let statements."""
    # Linear let statement
    src1 = "linear let buf = Alloc(64)"
    stmt1 = parse_block(src1, start="statement")
    assert isinstance(stmt1, LetStatement)
    assert stmt1.binding == "buf"
    assert stmt1.is_linear is True
    assert stmt1.type_ref is None
    assert isinstance(stmt1.value, CallExpr)
    assert stmt1.value.function == "Alloc"

    # Standard let statement
    src2 = "let x = 10"
    stmt2 = parse_block(src2, start="let_stmt")
    assert isinstance(stmt2, LetStatement)
    assert stmt2.binding == "x"
    assert stmt2.is_linear is False
    assert stmt2.type_ref is None
    assert isinstance(stmt2.value, LiteralExpr)
    assert stmt2.value.value == 10

    # Typed linear let statement
    src3 = "linear let buf: Buffer = Alloc(64)"
    stmt3 = parse_block(src3, start="let_stmt")
    assert isinstance(stmt3, LetStatement)
    assert stmt3.binding == "buf"
    assert stmt3.is_linear is True
    assert stmt3.type_ref == "Buffer"
    assert isinstance(stmt3.value, CallExpr)


def test_full_system_with_language_y():
    """Parse a full system containing ADTs and linear let statements in a contract."""
    src = """
    system Evaluator {
        type Expr = | Num(v: Int) | Add(l: Expr, r: Expr)

        contract Eval(e: Expr) {
            onExecute {
                linear let res = match e {
                    Num(v) => v,
                    Add(l, r) => l + r
                }
            }
        }
    }
    """
    program = parse_source(src)
    assert isinstance(program, Program)
    sys = program.first_system()
    assert sys.name == "Evaluator"
    assert len(sys.adts) == 1
    assert sys.adts[0].name == "Expr"
    assert len(sys.contracts) == 1
    assert len(sys.contracts[0].body) == 1
    stmt = sys.contracts[0].body[0]
    assert isinstance(stmt, LetStatement)
    assert stmt.is_linear is True
    assert isinstance(stmt.value, MatchExpr)


def test_language_y_ambiguity_audit():
    """Verify that Earley ambiguity audit succeeds on Language Y source."""
    src = "linear let x = match e { Num(v) => v, _ => 0 }"
    tree = audit_ambiguity(src, start="statement")
    assert tree is not None


def test_parse_let_statement_linear_binding():
    """Verify parsing let statement where variable binding is named 'linear' vs modifier."""
    src1 = "let linear = 42"
    stmt1 = parse_block(src1, start="let_stmt")
    assert isinstance(stmt1, LetStatement)
    assert stmt1.binding == "linear"
    assert stmt1.is_linear is False
    assert isinstance(stmt1.value, LiteralExpr)
    assert stmt1.value.value == 42

    src2 = "linear let buf = 64"
    stmt2 = parse_block(src2, start="let_stmt")
    assert isinstance(stmt2, LetStatement)
    assert stmt2.binding == "buf"
    assert stmt2.is_linear is True
    assert isinstance(stmt2.value, LiteralExpr)
    assert stmt2.value.value == 64

