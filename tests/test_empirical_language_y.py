"""Empirical stress tests for Language Y Lark LALR grammar extension and AST transformer.

Constructed by challenger_m1_2 to test:
1. ADT declarations (multiple variants, empty variants, multi-field variants, recursive ADTs).
2. Match expressions (guards, literal patterns, wildcard patterns, variable patterns, constructor patterns).
3. LALR grammar strictness, Earley ambiguity audits, extreme inputs, and edge case behaviors.
"""

import pytest
from decimal import Decimal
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
    FieldExpr,
    Program,
    SourceSpan,
)
from skylang.loom.parser import (
    parse_block,
    parse_expression,
    parse_source,
    audit_ambiguity,
    ParseError,
    GRAMMAR_PATH,
)


# =============================================================================
# Category 1: ADT Declarations & AST Transformer
# =============================================================================

def test_adt_multiple_variants():
    """Test ADT declarations with multiple variants (2, 5, 20 variants)."""
    # 2 variants
    src2 = "type Bool = True | False"
    adt2 = parse_block(src2, start="adt_decl")
    assert isinstance(adt2, ADTDecl)
    assert adt2.name == "Bool"
    assert len(adt2.variants) == 2
    assert [v.name for v in adt2.variants] == ["True", "False"]

    # 5 variants with leading pipe
    src5 = "type Shape = | Circle(r: Int) | Rect(w: Int, h: Int) | Square(s: Int) | Point | Empty()"
    adt5 = parse_block(src5, start="adt_decl")
    assert isinstance(adt5, ADTDecl)
    assert adt5.name == "Shape"
    assert len(adt5.variants) == 5
    assert adt5.variants[0].name == "Circle"
    assert adt5.variants[1].name == "Rect"
    assert adt5.variants[2].name == "Square"
    assert adt5.variants[3].name == "Point"
    assert adt5.variants[4].name == "Empty"

    # 20 variants
    variant_strs = [f"V{i}(x{i}: Int)" for i in range(20)]
    src20 = "type BigADT = " + " | ".join(variant_strs)
    adt20 = parse_block(src20, start="adt_decl")
    assert isinstance(adt20, ADTDecl)
    assert adt20.name == "BigADT"
    assert len(adt20.variants) == 20
    for i in range(20):
        assert adt20.variants[i].name == f"V{i}"
        assert len(adt20.variants[i].fields) == 1
        assert adt20.variants[i].fields[0].name == f"x{i}"


def test_adt_empty_variants_and_formatting():
    """Test empty variants (no parens, empty parens, whitespace parens)."""
    # Variant without parens: Idle
    src1 = "type Status = Idle | Running(pid: Int)"
    adt1 = parse_block(src1, start="adt_decl")
    v_idle = adt1.variants[0]
    assert v_idle.name == "Idle"
    assert v_idle.fields == []

    # Variant with empty parens: Idle()
    src2 = "type Status = Idle() | Running(pid: Int)"
    adt2 = parse_block(src2, start="adt_decl")
    v_idle2 = adt2.variants[0]
    assert v_idle2.name == "Idle"
    assert v_idle2.fields == []

    # Variant with whitespace in empty parens: Idle(   )
    src3 = "type Status = Idle(   ) | Running(pid: Int)"
    adt3 = parse_block(src3, start="adt_decl")
    v_idle3 = adt3.variants[0]
    assert v_idle3.name == "Idle"
    assert v_idle3.fields == []


def test_adt_variants_with_multiple_fields_and_complex_types():
    """Test variants with multiple fields and complex type references."""
    src = """
    type MultiField = 
        | Data(id: Int, payload: String, price: Currency(USD), rel: Relational<A, B>, queue: EventQueue<Ev>)
        | Empty
    """
    adt = parse_block(src, start="adt_decl")
    assert isinstance(adt, ADTDecl)
    v_data = adt.variants[0]
    assert v_data.name == "Data"
    assert len(v_data.fields) == 5

    f_id, f_payload, f_price, f_rel, f_queue = v_data.fields
    assert f_id.name == "id" and f_id.type_name == "Int"
    assert f_payload.name == "payload" and f_payload.type_name == "String"
    assert f_price.name == "price" and f_price.type_name == "Currency" and f_price.type_args == ["USD"]
    assert f_rel.name == "rel" and f_rel.type_name == "Relational" and f_rel.type_args == ["A", "B"]
    assert f_queue.name == "queue" and f_queue.type_name == "EventQueue" and f_queue.type_args == ["Ev"]


def test_adt_recursive_and_nested():
    """Test recursive ADT definitions (e.g. List, Tree)."""
    src_list = "type IntList = Nil | Cons(head: Int, tail: IntList)"
    adt_list = parse_block(src_list, start="adt_decl")
    assert adt_list.variants[1].fields[1].type_name == "IntList"

    src_tree = "type Tree = Leaf(val: Int) | Node(left: Tree, right: Tree)"
    adt_tree = parse_block(src_tree, start="adt_decl")
    assert adt_tree.variants[1].fields[0].type_name == "Tree"
    assert adt_tree.variants[1].fields[1].type_name == "Tree"


def test_adt_syntax_errors():
    """Test invalid ADT declarations produce ParseError."""
    # Missing type name
    with pytest.raises(ParseError):
        parse_block("type = A | B", start="adt_decl")

    # Missing variants
    with pytest.raises(ParseError):
        parse_block("type Foo =", start="adt_decl")

    # Trailing comma in fields list
    with pytest.raises(ParseError):
        parse_block("type Foo = Bar(x: Int,)", start="adt_decl")


def test_adt_duplicate_names_parser_behavior():
    """Observe parser behavior when duplicate variant names or duplicate field names are present.

    Note: Unlike EntityDecl and StitchDecl which enforce duplicate field/item validation in parser.py,
    ADTDecl and VariantDef currently pass duplicate names through to the AST without parser rejection.
    """
    # Duplicate variants in ADT declaration
    src_dup_variant = "type Color = Red | Red(x: Int)"
    adt = parse_block(src_dup_variant, start="adt_decl")
    assert len(adt.variants) == 2
    assert adt.variants[0].name == "Red"
    assert adt.variants[1].name == "Red"

    # Duplicate field names in variant definition
    src_dup_field = "type Point = Pt(x: Int, x: Int)"
    adt_pt = parse_block(src_dup_field, start="adt_decl")
    v_pt = adt_pt.variants[0]
    assert len(v_pt.fields) == 2
    assert v_pt.fields[0].name == "x"
    assert v_pt.fields[1].name == "x"


# =============================================================================
# Category 2: Match Expressions & AST Transformer
# =============================================================================

def test_match_guards():
    """Test match arms with various guard expressions."""
    # Simple guard
    src1 = "match x { Num(v) if v > 0 => v, _ => 0 }"
    expr1 = parse_expression(src1)
    assert isinstance(expr1, MatchExpr)
    arm1 = expr1.arms[0]
    assert arm1.guard is not None
    assert isinstance(arm1.guard, BinaryExpr)
    assert arm1.guard.op == ">"

    # Complex guard with binary operators and function call
    src2 = "match item { Box(v) if v > 0 + 1 * 2 => v, _ => 0 }"
    expr2 = parse_expression(src2)
    arm2 = expr2.arms[0]
    assert isinstance(arm2.guard, BinaryExpr)

    # Guard with field access
    src3 = "match p { Point(x, y) if p.x == 0 => y, _ => 0 }"
    expr3 = parse_expression(src3)
    arm3 = expr3.arms[0]
    assert isinstance(arm3.guard, BinaryExpr)
    assert isinstance(arm3.guard.left, FieldExpr)

    # Guard with nested match expression
    src4 = "match v { x if match x { 0 => true, _ => false } => 1, _ => 0 }"
    expr4 = parse_expression(src4)
    arm4 = expr4.arms[0]
    assert isinstance(arm4.guard, MatchExpr)


def test_match_literal_patterns():
    """Test match arms with integer, float, and string literal patterns."""
    src = 'match val { 0 => "zero", 42 => "answer", 3.14 => "pi", "hello" => "world", _ => "unknown" }'
    expr = parse_expression(src)
    assert isinstance(expr, MatchExpr)
    assert len(expr.arms) == 5

    # Integer literal pattern
    arm0 = expr.arms[0]
    assert isinstance(arm0.pattern, LiteralPattern)
    assert arm0.pattern.value == 0

    arm1 = expr.arms[1]
    assert isinstance(arm1.pattern, LiteralPattern)
    assert arm1.pattern.value == 42

    # Float literal pattern (parsed as Decimal)
    arm2 = expr.arms[2]
    assert isinstance(arm2.pattern, LiteralPattern)
    assert arm2.pattern.value == Decimal("3.14")

    # String literal pattern
    arm3 = expr.arms[3]
    assert isinstance(arm3.pattern, LiteralPattern)
    assert arm3.pattern.value == "hello"


def test_unary_minus_rejection():
    """Verify that negative literal numbers (unary minus) fail to parse in expression and pattern positions."""
    # Negative number in match body expression: -1
    with pytest.raises(ParseError) as exc_info:
        parse_expression("match x { _ => -1 }")
    assert "Unexpected token" in str(exc_info.value) or exc_info.value.code == "LXP001"

    # Negative number in pattern position: -5 => 0
    with pytest.raises(ParseError):
        parse_expression("match x { -5 => 0, _ => 1 }")


def test_match_wildcard_and_variable_patterns():
    """Test wildcard '_' and variable name patterns."""
    src = "match pair { Pair(_, y) => y, x => x }"
    expr = parse_expression(src)
    assert isinstance(expr, MatchExpr)
    assert len(expr.arms) == 2

    # Arm 0: Constructor pattern with wildcard child and var child
    arm0 = expr.arms[0]
    assert isinstance(arm0.pattern, ConstructorPattern)
    assert isinstance(arm0.pattern.args[0], WildcardPattern)
    assert isinstance(arm0.pattern.args[1], VarPattern)
    assert arm0.pattern.args[1].name == "y"

    # Arm 1: Top-level variable pattern
    arm1 = expr.arms[1]
    assert isinstance(arm1.pattern, VarPattern)
    assert arm1.pattern.name == "x"


def test_nullary_constructor_vs_var_pattern_parsing():
    """Observe AST distinction between nullary constructor with parens (ConstructorPattern) vs without parens (VarPattern)."""
    # Nullary constructor with parens -> ConstructorPattern
    expr_parens = parse_expression("match s { Idle() => 0 }")
    pat_parens = expr_parens.arms[0].pattern
    assert isinstance(pat_parens, ConstructorPattern)
    assert pat_parens.name == "Idle"
    assert pat_parens.args == []

    # Nullary constructor without parens -> VarPattern (grammar matches IDENT rule)
    expr_noparens = parse_expression("match s { Idle => 0 }")
    pat_noparens = expr_noparens.arms[0].pattern
    assert isinstance(pat_noparens, VarPattern)
    assert pat_noparens.name == "Idle"


def test_match_constructor_patterns():
    """Test 0-arg, 1-arg, multi-arg, and deeply nested constructor patterns."""
    # 0-arg constructor pattern: Nil()
    src0 = "match list { Nil() => 0, Cons(h, t) => h }"
    expr0 = parse_expression(src0)
    assert isinstance(expr0.arms[0].pattern, ConstructorPattern)
    assert expr0.arms[0].pattern.name == "Nil"
    assert expr0.arms[0].pattern.args == []

    # Multi-arg constructor pattern: Triple(a, b, c)
    src_multi = "match t { Triple(a, b, c) => a + b + c }"
    expr_multi = parse_expression(src_multi)
    p_multi = expr_multi.arms[0].pattern
    assert isinstance(p_multi, ConstructorPattern)
    assert len(p_multi.args) == 3

    # Trailing comma in constructor pattern args should fail
    with pytest.raises(ParseError):
        parse_expression("match t { Triple(a, b, c,) => 0 }")

    # Deeply nested constructor pattern: Add(Mul(Num(a), Num(b)), Num(c))
    src_nest = "match e { Add(Mul(Num(a), Num(b)), Num(c)) => a * b + c }"
    expr_nest = parse_expression(src_nest)
    p_add = expr_nest.arms[0].pattern
    assert isinstance(p_add, ConstructorPattern)
    assert p_add.name == "Add"
    p_mul = p_add.args[0]
    assert isinstance(p_mul, ConstructorPattern)
    assert p_mul.name == "Mul"
    assert isinstance(p_mul.args[0], ConstructorPattern)
    assert p_mul.args[0].name == "Num"


def test_match_trailing_commas_and_arms():
    """Test match expressions with trailing commas, without trailing commas, and mixed."""
    # Every arm has trailing comma
    src_all = "match x { A => 1, B => 2, _ => 0, }"
    expr_all = parse_expression(src_all)
    assert len(expr_all.arms) == 3

    # No arm has trailing comma
    src_none = "match x { A => 1 B => 2 _ => 0 }"
    expr_none = parse_expression(src_none)
    assert len(expr_none.arms) == 3

    # Empty match body
    src_empty = "match x { }"
    expr_empty = parse_expression(src_empty)
    assert isinstance(expr_empty, MatchExpr)
    assert expr_empty.arms == []


def test_match_expr_in_let_and_calls():
    """Test match expressions in let statements, call arguments, and binary expressions."""
    src_let = "linear let res = match e { Num(v) => v, _ => 0 }"
    stmt = parse_block(src_let, start="let_stmt")
    assert isinstance(stmt, LetStatement)
    assert stmt.is_linear is True
    assert isinstance(stmt.value, MatchExpr)

    src_call = "compute(match e { Num(v) => v, _ => 0 }, 42)"
    expr_call = parse_expression(src_call)
    assert isinstance(expr_call, CallExpr)
    assert isinstance(expr_call.args[0], MatchExpr)

    src_bin = "10 + match e { Num(v) => v, _ => 0 }"
    expr_bin = parse_expression(src_bin)
    assert isinstance(expr_bin, BinaryExpr)
    assert isinstance(expr_bin.right, MatchExpr)


# =============================================================================
# Category 3: LALR Strictness, Ambiguity Audits & Extreme Inputs
# =============================================================================

def test_lalr_strictness_verification():
    """Verify that loading the Lark grammar in LALR strict mode raises zero conflicts."""
    grammar_text = GRAMMAR_PATH.read_text(encoding="utf-8")
    parser = Lark(
        grammar_text,
        parser="lalr",
        lexer="contextual",
        strict=True,
    )
    assert parser is not None


def test_earley_ambiguity_audits():
    """Audit syntactic ambiguity across Language Y constructs using Earley parser."""
    samples = [
        "type State = | Idle | Active(c: Int)",
        "match x { Num(v) if v > 0 => v + 1, _ => 0 }",
        "linear let buf: Buffer = match input { Raw(b) => b, _ => Alloc(0) }",
        "match a { X(Y(Z(v))) if v == 42 => match v { 42 => 1, _ => 0 }, _ => 99 }",
    ]
    for sample in samples:
        tree = audit_ambiguity(sample, start="statement" if "let" in sample else ("adt_decl" if "type" in sample else "expression"))
        assert tree is not None


def test_extreme_inputs_deep_nesting():
    """Stress-test deep nesting of constructor patterns and match expressions."""
    # 30-level nested constructor pattern: A(A(A(...)))
    depth = 30
    pattern_str = "A(" * depth + "x" + ")" * depth
    src_nest_pat = f"match e {{ {pattern_str} => x, _ => 0 }}"
    expr_nest = parse_expression(src_nest_pat)
    assert isinstance(expr_nest, MatchExpr)

    curr = expr_nest.arms[0].pattern
    for _ in range(depth):
        assert isinstance(curr, ConstructorPattern)
        assert curr.name == "A"
        assert len(curr.args) == 1
        curr = curr.args[0]
    assert isinstance(curr, VarPattern)
    assert curr.name == "x"

    # 15-level nested match expression
    match_nest_str = "x"
    for _ in range(15):
        match_nest_str = f"match {match_nest_str} {{ v => v }}"
    expr_match_nest = parse_expression(match_nest_str)
    assert isinstance(expr_match_nest, MatchExpr)


def test_extreme_inputs_breadth():
    """Stress-test large ADT declarations (100 variants), large match arm count (100 arms), and large field count (50 fields)."""
    # 100 variants in ADT
    variants_100 = " | ".join(f"V{i}(x: Int)" for i in range(100))
    src_adt100 = f"type HugeADT = {variants_100}"
    adt100 = parse_block(src_adt100, start="adt_decl")
    assert len(adt100.variants) == 100

    # 100 fields in ADT variant
    fields_100 = ", ".join(f"f{i}: Int" for i in range(100))
    src_variant100 = f"type WideVariant = Wide({fields_100})"
    adt_wide = parse_block(src_variant100, start="adt_decl")
    assert len(adt_wide.variants[0].fields) == 100

    # 100 arms in match expression
    arms_100 = " ".join(f"{i} => {i}," for i in range(100))
    src_match100 = f"match val {{ {arms_100} _ => 999 }}"
    match100 = parse_expression(src_match100)
    assert len(match100.arms) == 101


def test_ast_source_span_attachment():
    """Verify that SourceSpan is correctly populated on AST nodes."""
    src = "type State = Idle | Active(c: Int)"
    adt = parse_block(src, start="adt_decl")
    assert isinstance(adt.span, SourceSpan)
    assert adt.span.line == 1
    assert adt.span.start == 0

    assert isinstance(adt.variants[0].span, SourceSpan)
    assert isinstance(adt.variants[1].span, SourceSpan)
    assert isinstance(adt.variants[1].fields[0].span, SourceSpan)

    src_match = "match e { Num(v) if v > 0 => v, _ => 0 }"
    match_expr = parse_expression(src_match)
    assert isinstance(match_expr.span, SourceSpan)
    assert isinstance(match_expr.arms[0].span, SourceSpan)
    assert isinstance(match_expr.arms[0].pattern.span, SourceSpan)
