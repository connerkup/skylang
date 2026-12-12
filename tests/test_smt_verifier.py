import pytest
from skylang.loom.ast.nodes import (
    ADTDecl,
    ArrayAccess,
    BinaryExpr,
    CallExpr,
    ConstructorPattern,
    Contract,
    EmitStatement,
    EnsureStatement,
    Field,
    LetStatement,
    LiteralExpr,
    LiteralPattern,
    MatchArm,
    MatchExpr,
    NameExpr,
    Program,
    System,
    VariantDef,
    VarPattern,
    WildcardPattern,
)
from skylang.loom.verifier.smt_verifier import (
    VerificationErrorCode,
    VerificationResult,
    verify_module,
)


def make_program(statements=None, adts=None):
    """Helper to wrap statements and ADTs into a Program AST."""
    statements = statements or []
    adts = adts or []
    contract = Contract(name="TestContract", body=statements)
    system = System(name="TestSystem", adts=adts, contracts=[contract])
    return Program(systems=[system])


# =====================================================================
# Task 1: ADT Match Exhaustiveness Tests
# =====================================================================

def test_exhaustive_match_enum():
    color_adt = ADTDecl(
        name="Color",
        variants=[
            VariantDef(name="Red"),
            VariantDef(name="Green"),
            VariantDef(name="Blue"),
        ],
    )
    match_expr = MatchExpr(
        expr=NameExpr("c"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Red"), body=LiteralExpr(1)),
            MatchArm(pattern=ConstructorPattern("Green"), body=LiteralExpr(2)),
            MatchArm(pattern=ConstructorPattern("Blue"), body=LiteralExpr(3)),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[stmt], adts=[color_adt])

    res = verify_module(prog)
    assert res.passed is True
    assert len(res.errors) == 0


def test_non_exhaustive_match_enum():
    color_adt = ADTDecl(
        name="Color",
        variants=[
            VariantDef(name="Red"),
            VariantDef(name="Green"),
            VariantDef(name="Blue"),
        ],
    )
    # Missing Blue
    match_expr = MatchExpr(
        expr=NameExpr("c"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Red"), body=LiteralExpr(1)),
            MatchArm(pattern=ConstructorPattern("Green"), body=LiteralExpr(2)),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[stmt], adts=[color_adt])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH
    assert "Blue" in err.details["unhandled_variant"]


def test_exhaustive_match_with_wildcard():
    color_adt = ADTDecl(
        name="Color",
        variants=[
            VariantDef(name="Red"),
            VariantDef(name="Green"),
            VariantDef(name="Blue"),
        ],
    )
    match_expr = MatchExpr(
        expr=NameExpr("c"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Red"), body=LiteralExpr(1)),
            MatchArm(pattern=WildcardPattern(), body=LiteralExpr(0)),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[stmt], adts=[color_adt])

    res = verify_module(prog)
    assert res.passed is True
    assert len(res.errors) == 0


def test_exhaustive_match_option():
    option_adt = ADTDecl(
        name="Option",
        variants=[
            VariantDef(name="Some", fields=[Field(name="val", type_name="Int")]),
            VariantDef(name="None"),
        ],
    )
    match_expr = MatchExpr(
        expr=NameExpr("opt"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Some", args=[VarPattern("x")]), body=NameExpr("x")),
            MatchArm(pattern=ConstructorPattern("None"), body=LiteralExpr(0)),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[stmt], adts=[option_adt])

    res = verify_module(prog)
    assert res.passed is True
    assert len(res.errors) == 0


def test_non_exhaustive_match_option():
    option_adt = ADTDecl(
        name="Option",
        variants=[
            VariantDef(name="Some", fields=[Field(name="val", type_name="Int")]),
            VariantDef(name="None"),
        ],
    )
    # Missing None
    match_expr = MatchExpr(
        expr=NameExpr("opt"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Some", args=[VarPattern("x")]), body=NameExpr("x")),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[stmt], adts=[option_adt])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH
    assert "None" in err.details["unhandled_variant"]


# =====================================================================
# Task 2: Array Index Bounds Verification
# =====================================================================

def test_array_in_bounds_constant():
    # let arr = array_new(5)
    # let val = arr[2]
    decl = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)]))
    access = LetStatement(binding="val", value=ArrayAccess(array=NameExpr("arr"), index=LiteralExpr(2)))
    prog = make_program(statements=[decl, access])

    res = verify_module(prog)
    assert res.passed is True
    assert len(res.errors) == 0


def test_array_out_of_bounds_upper():
    # let arr = array_new(5)
    # let val = arr[10]
    decl = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)]))
    access = LetStatement(binding="val", value=ArrayAccess(array=NameExpr("arr"), index=LiteralExpr(10)))
    prog = make_program(statements=[decl, access])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS
    assert err.details["index"] == "10"
    assert err.details["length"] == "5"


def test_array_out_of_bounds_lower():
    # let arr = array_new(5)
    # let val = arr[-1]
    decl = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)]))
    access = LetStatement(binding="val", value=ArrayAccess(array=NameExpr("arr"), index=LiteralExpr(-1)))
    prog = make_program(statements=[decl, access])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS


def test_array_in_bounds_guarded():
    # let arr = array_new(5)
    # ensure i >= 0 && i < 5
    # let val = arr[i]
    decl = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)]))
    cond = BinaryExpr(
        left=BinaryExpr(left=NameExpr("i"), op=">=", right=LiteralExpr(0)),
        op="&&",
        right=BinaryExpr(left=NameExpr("i"), op="<", right=LiteralExpr(5)),
    )
    guard = EnsureStatement(condition=cond, reject_code="BAD_IDX")
    access = LetStatement(binding="val", value=ArrayAccess(array=NameExpr("arr"), index=NameExpr("i")))
    prog = make_program(statements=[decl, guard, access])

    res = verify_module(prog)
    assert res.passed is True
    assert len(res.errors) == 0


def test_array_out_of_bounds_unguarded():
    # let arr = array_new(5)
    # let val = arr[i]  # i unconstrained
    decl = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)]))
    access = LetStatement(binding="val", value=ArrayAccess(array=NameExpr("arr"), index=NameExpr("i")))
    prog = make_program(statements=[decl, access])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS


def test_array_call_expr_get():
    # Test array access via CallExpr("array_get", [arr, idx])
    decl = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(3)]))
    access = LetStatement(
        binding="val", value=CallExpr(function="array_get", args=[NameExpr("arr"), LiteralExpr(5)])
    )
    prog = make_program(statements=[decl, access])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    assert res.errors[0].code == VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS


# =====================================================================
# Task 3: Linear Variable Single Consumption Tests
# =====================================================================

def test_linear_single_consumption_pass():
    # linear let token = 100
    # emit("stream", token)
    decl = LetStatement(binding="token", value=LiteralExpr(100), is_linear=True)
    use = EmitStatement(stream="events", value=NameExpr("token"))
    prog = make_program(statements=[decl, use])

    res = verify_module(prog)
    assert res.passed is True
    assert len(res.errors) == 0


def test_linear_double_consumption_fail():
    # linear let token = 100
    # emit("stream", token)
    # emit("stream", token)
    decl = LetStatement(binding="token", value=LiteralExpr(100), is_linear=True)
    use1 = EmitStatement(stream="events", value=NameExpr("token"))
    use2 = EmitStatement(stream="events", value=NameExpr("token"))
    prog = make_program(statements=[decl, use1, use2])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_LINEAR_DOUBLE_CONSUMPTION
    assert err.details["variable"] == "token"
    assert err.details["consumption_count"] == 2


def test_linear_unconsumed_fail():
    # linear let token = 100
    # (no usage before scope exit)
    decl = LetStatement(binding="token", value=LiteralExpr(100), is_linear=True)
    prog = make_program(statements=[decl])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_LINEAR_UNCONSUMED
    assert err.details["variable"] == "token"
    assert err.details["consumption_count"] == 0


def test_verification_result_as_dict():
    decl = LetStatement(binding="token", value=LiteralExpr(100), is_linear=True)
    prog = make_program(statements=[decl])

    res = verify_module(prog)
    d = res.as_dict()
    assert d["passed"] is False
    assert len(d["errors"]) == 1
    assert d["errors"][0]["code"] == "VERIFY_LINEAR_UNCONSUMED"


# =====================================================================
# Requirement R4 Remediation Regression Tests (Defects 1-6)
# =====================================================================

def test_linear_unconsumed_on_one_match_arm():
    color_adt = ADTDecl(
        name="Color",
        variants=[
            VariantDef(name="Red"),
            VariantDef(name="Green"),
        ],
    )
    decl = LetStatement(binding="token", value=LiteralExpr(100), is_linear=True)
    match_expr = MatchExpr(
        expr=NameExpr("c"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Red"), body=EmitStatement(stream="events", value=NameExpr("token"))),
            MatchArm(pattern=ConstructorPattern("Green"), body=LiteralExpr(0)),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[decl, stmt], adts=[color_adt])

    res = verify_module(prog)
    assert res.passed is False
    assert len(res.errors) == 1
    err = res.errors[0]
    assert err.code == VerificationErrorCode.VERIFY_LINEAR_UNCONSUMED
    assert err.details["variable"] == "token"


def test_linear_declared_in_match_arm_unconsumed():
    color_adt = ADTDecl(
        name="Color",
        variants=[
            VariantDef(name="Red"),
            VariantDef(name="Green"),
        ],
    )
    arm_body_red = LetStatement(binding="secret", value=LiteralExpr(42), is_linear=True)
    match_expr = MatchExpr(
        expr=NameExpr("c"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Red"), body=arm_body_red),
            MatchArm(pattern=ConstructorPattern("Green"), body=LiteralExpr(0)),
        ],
    )
    stmt = LetStatement(binding="res", value=match_expr)
    prog = make_program(statements=[stmt], adts=[color_adt])

    res = verify_module(prog)
    assert res.passed is False
    assert any(
        err.code == VerificationErrorCode.VERIFY_LINEAR_UNCONSUMED and err.details.get("variable") == "secret"
        for err in res.errors
    )


def test_literal_pattern_matching_exhaustiveness():
    # Non-exhaustive: matching 0, 1, 2 without wildcard
    match_expr_incomplete = MatchExpr(
        expr=NameExpr("n"),
        arms=[
            MatchArm(pattern=LiteralPattern(0), body=LiteralExpr(10)),
            MatchArm(pattern=LiteralPattern(1), body=LiteralExpr(20)),
            MatchArm(pattern=LiteralPattern(2), body=LiteralExpr(30)),
        ],
    )
    stmt1 = LetStatement(binding="res1", value=match_expr_incomplete)
    prog1 = make_program(statements=[stmt1])

    res1 = verify_module(prog1)
    assert res1.passed is False
    assert len(res1.errors) == 1
    assert res1.errors[0].code == VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH

    # Exhaustive: matching 0, 1, 2 with wildcard
    match_expr_complete = MatchExpr(
        expr=NameExpr("n"),
        arms=[
            MatchArm(pattern=LiteralPattern(0), body=LiteralExpr(10)),
            MatchArm(pattern=LiteralPattern(1), body=LiteralExpr(20)),
            MatchArm(pattern=LiteralPattern(2), body=LiteralExpr(30)),
            MatchArm(pattern=WildcardPattern(), body=LiteralExpr(0)),
        ],
    )
    stmt2 = LetStatement(binding="res2", value=match_expr_complete)
    prog2 = make_program(statements=[stmt2])

    res2 = verify_module(prog2)
    assert res2.passed is True
    assert len(res2.errors) == 0


def test_nested_adt_pattern_matching():
    color_adt = ADTDecl(
        name="Color",
        variants=[
            VariantDef(name="Red"),
            VariantDef(name="Green"),
            VariantDef(name="Blue"),
        ],
    )
    option_adt = ADTDecl(
        name="Option",
        variants=[
            VariantDef(name="Some", fields=[Field(name="val", type_name="Color")]),
            VariantDef(name="None"),
        ],
    )

    # Exhaustive nested match
    match_expr_exhaustive = MatchExpr(
        expr=NameExpr("opt"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Some", args=[ConstructorPattern("Red")]), body=LiteralExpr(1)),
            MatchArm(pattern=ConstructorPattern("Some", args=[ConstructorPattern("Green")]), body=LiteralExpr(2)),
            MatchArm(pattern=ConstructorPattern("Some", args=[ConstructorPattern("Blue")]), body=LiteralExpr(3)),
            MatchArm(pattern=ConstructorPattern("None"), body=LiteralExpr(0)),
        ],
    )
    prog_exhaustive = make_program(
        statements=[LetStatement(binding="res", value=match_expr_exhaustive)],
        adts=[color_adt, option_adt],
    )
    res_ex = verify_module(prog_exhaustive)
    assert res_ex.passed is True
    assert len(res_ex.errors) == 0

    # Non-exhaustive nested match (missing Some(Blue))
    match_expr_non_exhaustive = MatchExpr(
        expr=NameExpr("opt"),
        arms=[
            MatchArm(pattern=ConstructorPattern("Some", args=[ConstructorPattern("Red")]), body=LiteralExpr(1)),
            MatchArm(pattern=ConstructorPattern("Some", args=[ConstructorPattern("Green")]), body=LiteralExpr(2)),
            MatchArm(pattern=ConstructorPattern("None"), body=LiteralExpr(0)),
        ],
    )
    prog_non_ex = make_program(
        statements=[LetStatement(binding="res", value=match_expr_non_exhaustive)],
        adts=[color_adt, option_adt],
    )
    res_non_ex = verify_module(prog_non_ex)
    assert res_non_ex.passed is False
    assert len(res_non_ex.errors) == 1
    assert res_non_ex.errors[0].code == VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH


def test_pattern_variables_in_guards():
    option_adt = ADTDecl(
        name="Option",
        variants=[
            VariantDef(name="Some", fields=[Field(name="val", type_name="Int")]),
            VariantDef(name="None"),
        ],
    )

    # Exhaustive with guards on pattern variable x
    match_expr_exhaustive = MatchExpr(
        expr=NameExpr("opt"),
        arms=[
            MatchArm(
                pattern=ConstructorPattern("Some", args=[VarPattern("x")]),
                guard=BinaryExpr(left=NameExpr("x"), op=">", right=LiteralExpr(0)),
                body=LiteralExpr(1),
            ),
            MatchArm(
                pattern=ConstructorPattern("Some", args=[VarPattern("x")]),
                guard=BinaryExpr(left=NameExpr("x"), op="<=", right=LiteralExpr(0)),
                body=LiteralExpr(2),
            ),
            MatchArm(pattern=ConstructorPattern("None"), body=LiteralExpr(0)),
        ],
    )
    prog_ex = make_program(
        statements=[LetStatement(binding="res", value=match_expr_exhaustive)],
        adts=[option_adt],
    )
    res_ex = verify_module(prog_ex)
    assert res_ex.passed is True
    assert len(res_ex.errors) == 0

    # Non-exhaustive: missing Some(x) when x <= 0
    match_expr_non_ex = MatchExpr(
        expr=NameExpr("opt"),
        arms=[
            MatchArm(
                pattern=ConstructorPattern("Some", args=[VarPattern("x")]),
                guard=BinaryExpr(left=NameExpr("x"), op=">", right=LiteralExpr(0)),
                body=LiteralExpr(1),
            ),
            MatchArm(pattern=ConstructorPattern("None"), body=LiteralExpr(0)),
        ],
    )
    prog_non_ex = make_program(
        statements=[LetStatement(binding="res", value=match_expr_non_ex)],
        adts=[option_adt],
    )
    res_non_ex = verify_module(prog_non_ex)
    assert res_non_ex.passed is False
    assert len(res_non_ex.errors) == 1
    assert res_non_ex.errors[0].code == VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH

