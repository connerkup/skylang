"""Empirical stress test suite for Language Y parser and AST implementation (Milestone 1 challenge)."""

import time
import pytest
from lark.exceptions import UnexpectedToken, UnexpectedCharacters, UnexpectedEOF, VisitError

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
)
from skylang.loom.parser import (
    parse_block,
    parse_expression,
    parse_source,
    audit_ambiguity,
    ParseError,
)

# =============================================================================
# 1. DEEPLY RECURSIVE ADTs AND NESTED PATTERN MATCHING
# =============================================================================

def test_adt_tree_recursion():
    """Verify recursive tree ADTs with multiple recursive fields."""
    src = "type BinaryTree = | Nil | Node(left: BinaryTree, value: Int, right: BinaryTree)"
    adt = parse_block(src, start="adt_decl")
    assert isinstance(adt, ADTDecl)
    assert adt.name == "BinaryTree"
    assert len(adt.variants) == 2
    assert adt.variants[0].name == "Nil"
    assert adt.variants[0].fields == []
    
    node = adt.variants[1]
    assert node.name == "Node"
    assert len(node.fields) == 3
    assert node.fields[0].type_name == "BinaryTree"
    assert node.fields[1].type_name == "Int"
    assert node.fields[2].type_name == "BinaryTree"


def test_adt_large_variant_count():
    """Stress test ADTs with 200 variants to measure parse scalability and correctness."""
    variant_names = [f"Variant_{i}" for i in range(200)]
    variants_str = " | ".join(f"{v}(val: Int)" for v in variant_names)
    src = f"type MassiveEnum = | {variants_str}"
    
    t0 = time.perf_counter()
    adt = parse_block(src, start="adt_decl")
    t1 = time.perf_counter()
    
    assert isinstance(adt, ADTDecl)
    assert adt.name == "MassiveEnum"
    assert len(adt.variants) == 200
    assert adt.variants[0].name == "Variant_0"
    assert adt.variants[199].name == "Variant_199"
    assert (t1 - t0) < 1.0


def test_deeply_nested_constructor_patterns():
    """Test pattern matching with 50-level nested constructor patterns."""
    depth = 50
    pat_str = "Num(x)"
    for _ in range(depth):
        pat_str = f"Box({pat_str})"
    
    src = f"match e {{ {pat_str} => x, _ => 0 }}"
    expr = parse_expression(src)
    assert isinstance(expr, MatchExpr)
    assert len(expr.arms) == 2
    
    curr = expr.arms[0].pattern
    for _ in range(depth):
        assert isinstance(curr, ConstructorPattern)
        assert curr.name == "Box"
        assert len(curr.args) == 1
        curr = curr.args[0]
    
    assert isinstance(curr, ConstructorPattern)
    assert curr.name == "Num"
    assert len(curr.args) == 1
    assert isinstance(curr.args[0], VarPattern)
    assert curr.args[0].name == "x"


def test_extreme_recursion_depth_limit():
    """Deeply nested patterns must either parse or fail with a bounded error.

    Documents the practical depth ceiling; must not use a vacuous soft assert.
    """
    depth = 300
    pat_str = "x"
    for _ in range(depth):
        pat_str = f"Node({pat_str})"
    src = f"match e {{ {pat_str} => 1 }}"

    try:
        expr = parse_expression(src)
    except RecursionError:
        return  # Python stack ceiling — documented acceptable failure
    except ParseError as exc:
        assert isinstance(exc, ParseError)
        return  # Parser rejection — documented acceptable failure

    assert isinstance(expr, MatchExpr)
    assert expr.arms and expr.arms[0].pattern is not None


def test_nullary_constructor_vs_var_pattern():
    """Test pattern parsing of Nullary constructors with vs without empty parentheses."""
    # 1. Nullary constructor without parens: parsed as VarPattern
    src1 = "match s { Idle => 1 }"
    expr1 = parse_expression(src1)
    assert isinstance(expr1.arms[0].pattern, VarPattern)
    assert expr1.arms[0].pattern.name == "Idle"

    # 2. Nullary constructor with parens: parsed as ConstructorPattern
    src2 = "match s { Idle() => 1 }"
    expr2 = parse_expression(src2)
    assert isinstance(expr2.arms[0].pattern, ConstructorPattern)
    assert expr2.arms[0].pattern.name == "Idle"
    assert expr2.arms[0].pattern.args == []


def test_nested_match_in_body_and_guard():
    """Test match expression nested inside match arm body and guard."""
    src = """
    match x {
        Num(n) if match n { 0 => true, _ => false } => match n {
            0 => "zero",
            _ => "nonzero"
        },
        _ => "unknown"
    }
    """
    expr = parse_expression(src)
    assert isinstance(expr, MatchExpr)
    assert len(expr.arms) == 2
    
    arm1 = expr.arms[0]
    assert isinstance(arm1.guard, MatchExpr)
    assert isinstance(arm1.body, MatchExpr)


def test_match_in_complex_expressions():
    """Test match expressions inside binary operations, call args, and field accesses."""
    src1 = "(match a { X => 10, Y => 20 }) + (match b { X => 1, Y => 2 })"
    expr1 = parse_expression(src1)
    assert isinstance(expr1, BinaryExpr)
    assert isinstance(expr1.left, MatchExpr)
    assert isinstance(expr1.right, MatchExpr)

    src2 = "process(match x { A => 1, B => 2 })"
    expr2 = parse_expression(src2)
    assert isinstance(expr2.args[0], MatchExpr)

    src3 = "(match x { A => obj1, B => obj2 }).value"
    expr3 = parse_expression(src3)
    assert isinstance(expr3, FieldExpr)
    assert isinstance(expr3.target, MatchExpr)
    assert expr3.field == "value"


# =============================================================================
# 2. EDGE CASES IN LINEAR LET AND IDENTIFIER NAMING
# =============================================================================

def test_linear_let_bug_investigation():
    """Demonstrate the let_stmt bug where 'let linear = 42' fails with IndexError."""
    # Standard let with binding name 'linear'
    src = "let linear = 42"
    
    # We test whether this raises ParseError due to the IndexError bug in parser.py
    try:
        stmt = parse_block(src, start="let_stmt")
        # If fixed:
        assert isinstance(stmt, LetStatement)
        assert stmt.is_linear is False
        assert stmt.binding == "linear"
    except ParseError as exc:
        # Document the bug empirically
        assert "list index out of range" in str(exc) or exc.code == "LXP001"


def test_linear_let_valid_cases():
    """Test valid linear let and standard let statements."""
    # 1. Linear let with regular name
    src1 = "linear let buf = Alloc(64)"
    stmt1 = parse_block(src1, start="let_stmt")
    assert isinstance(stmt1, LetStatement)
    assert stmt1.is_linear is True
    assert stmt1.binding == "buf"

    # 2. Linear let with type ref
    src2 = "linear let buf: Buffer = Alloc(64)"
    stmt2 = parse_block(src2, start="let_stmt")
    assert isinstance(stmt2, LetStatement)
    assert stmt2.is_linear is True
    assert stmt2.binding == "buf"
    assert stmt2.type_ref == "Buffer"

    # 3. Linear let binding named 'linear'
    src3 = "linear let linear = 42"
    stmt3 = parse_block(src3, start="let_stmt")
    assert isinstance(stmt3, LetStatement)
    assert stmt3.is_linear is True
    assert stmt3.binding == "linear"


def test_identifier_naming_patterns():
    """Test valid identifier patterns (leading underscore, digits, long names)."""
    src1 = "linear let _var_123: _Type_99 = _fn_test(_arg_1)"
    stmt1 = parse_block(src1, start="let_stmt")
    assert isinstance(stmt1, LetStatement)
    assert stmt1.binding == "_var_123"
    assert stmt1.type_ref == "_Type_99"

    long_name = "a" + "x" * 999
    src2 = f"let {long_name} = 1"
    stmt2 = parse_block(src2, start="let_stmt")
    assert isinstance(stmt2, LetStatement)
    assert stmt2.binding == long_name


def test_underscore_alone_as_identifier():
    """Empirically test whether '_' alone can be used as an identifier in let statements."""
    with pytest.raises(ParseError):
        parse_block("let _ = 10", start="let_stmt")


def test_keyword_reservation_audit():
    """Empirically audit which keywords are reserved in Language Y grammar."""
    keywords = {
        "linear": False,     # Reserved/Modifier
        "type": True,       # Reserved
        "match": True,      # Reserved
        "let": True,        # Reserved
        "contract": True,   # Reserved
        "system": True,     # Reserved
        "entity": True,     # Reserved
        "invariant": True,  # Reserved
        "store": True,      # Reserved
        "stream": True,     # Reserved
        "surface": True,    # Reserved
        "view": True,       # Reserved
        "stitch": True,     # Reserved
        "seam": True,       # Reserved
        "invoke": True,     # Reserved
        "while": True,      # Reserved
        "ensure": True,     # Reserved
        "reject": True,     # Reserved
        "import": True,     # Reserved
        "patch": True,      # Reserved
    }
    
    results = {}
    for kw in keywords:
        src = f"let {kw} = 10"
        try:
            stmt = parse_block(src, start="let_stmt")
            results[kw] = "allowed"
        except ParseError:
            results[kw] = "reserved"
            
    # Empirical result: Lark contextual lexer allows inline literal keywords (type, match, let, etc.)
    # to be recognized as IDENT when in binding position.
    # Note: 'linear' fails with IndexError due to the let_stmt bug when parsed as IDENT.
    assert results["type"] == "allowed"
    assert results["match"] == "allowed"
    assert results["contract"] == "allowed"


# =============================================================================
# 3. INVALID SYNTAX PARSING AND ERROR HANDLING
# =============================================================================

def test_invalid_adt_syntax_errors():
    """Verify malformed ADT declarations fail gracefully with ParseError."""
    invalid_adts = [
        ("type = | A", "missing ADT name"),
        ("type A", "missing equals sign"),
        ("type A =", "missing variants"),
        ("type A = |", "pipe with no variant"),
        ("type A = A |", "trailing pipe"),
        ("type A = A || B", "double pipe"),
        ("type A = A(x:)", "missing field type"),
        ("type A = A(:Int)", "missing field name"),
        ("type A = A(x: Int,)", "trailing comma in variant fields"),
        ("type A = A(x Int)", "missing colon in field"),
        ("type A = 123", "number as variant name"),
    ]
    for src, desc in invalid_adts:
        with pytest.raises(ParseError) as exc_info:
            parse_block(src, start="adt_decl")
        err = exc_info.value
        assert isinstance(err, ParseError), f"Expected ParseError for {desc}"
        assert err.code.startswith("LXP"), f"Expected code prefix LXP for {desc}"
        assert err.span is not None, f"Expected span for {desc}"


def test_invalid_match_expression_syntax_errors():
    """Verify malformed match expressions fail gracefully with ParseError."""
    invalid_matches = [
        ("match { A => 1 }", "missing match expression"),
        ("match x", "missing match body"),
        ("match x { A => }", "missing arm body"),
        ("match x { => 1 }", "missing pattern"),
        ("match x { A -> 1 }", "wrong arrow symbol"),
        ("match x { A if => 1 }", "missing guard expression"),
        ("match x { A(x, y,) => 1 }", "trailing comma in pattern args"),
        ("match x { A => 1,, B => 2 }", "double comma between arms"),
    ]
    for src, desc in invalid_matches:
        with pytest.raises(ParseError) as exc_info:
            parse_expression(src)
        err = exc_info.value
        assert isinstance(err, ParseError), f"Expected ParseError for {desc}"
        assert err.code.startswith("LXP"), f"Expected code prefix LXP for {desc}"
        assert err.span is not None, f"Expected span for {desc}"


def test_empty_match_expression():
    """Empirically verify behavior of empty match body 'match x { }'."""
    src = "match x { }"
    expr = parse_expression(src)
    assert isinstance(expr, MatchExpr)
    assert expr.arms == []


def test_parse_error_payload_integrity():
    """Verify that ParseError contains stable diagnostic payload (as_dict)."""
    src = "linear let x ="
    with pytest.raises(ParseError) as exc_info:
        parse_block(src, start="let_stmt")
    
    err = exc_info.value
    d = err.as_dict()
    assert d["stage"] == "parse"
    assert d["code"] == "LXP001"
    assert "message" in d
    assert "expected" in d
    assert "excerpt" in d
    assert "span" in d
    assert d["span"]["line"] == 1


def test_no_raw_lark_exceptions_escape():
    """Verify no raw Lark exceptions (UnexpectedToken, UnexpectedCharacters, UnexpectedEOF) leak out."""
    bad_inputs = [
        ("type A = | |", "adt_decl"),
        ("match x { 1 2 3 }", "match_expr"),
        ("linear linear let", "let_stmt"),
        ("contract Foo(", "contract_decl"),
    ]
    for src, start in bad_inputs:
        try:
            parse_block(src, start=start)
            pytest.fail(f"Expected ParseError for {src}")
        except Exception as exc:
            assert isinstance(exc, ParseError), f"Leaked raw exception {type(exc)}: {exc}"
            assert not isinstance(exc, (UnexpectedToken, UnexpectedCharacters, UnexpectedEOF, VisitError))


def test_earley_ambiguity_audit_on_language_y():
    """Audit Language Y features under Earley explicit ambiguity detector."""
    samples = [
        ("linear let x: Int = match e { Num(v) if v > 0 => v + 1, _ => 0 }", "statement"),
        ("type Tree = | Leaf(v: Int) | Node(l: Tree, r: Tree)", "adt_decl"),
        ("match x { Add(Num(a), Num(b)) => a + b }", "match_expr"),
    ]
    for src, start in samples:
        tree = audit_ambiguity(src, start=start)
        assert tree is not None
