import pytest
import z3
from skylang.loom.ast.nodes import (
    ADTDecl,
    ArrayAccess,
    BinaryExpr,
    CallExpr,
    ConstructorPattern,
    Contract,
    EnsureStatement,
    LetStatement,
    LiteralExpr,
    MatchArm,
    MatchExpr,
    NameExpr,
    Program,
    System,
    VariantDef,
    VarPattern,
)
from skylang.loom.verifier.smt_verifier import (
    VerificationErrorCode,
    verify_module,
)


def test_z3_runtime_tracing_and_model_verification():
    """Forensic audit test: Hook Z3 solver calls and verify genuine execution & model generation."""
    z3_calls_log = []

    orig_solver_init = z3.Solver.__init__
    orig_solver_add = z3.Solver.add
    orig_solver_check = z3.Solver.check
    orig_solver_model = z3.Solver.model
    orig_datatype_init = z3.Datatype.__init__

    def hooked_solver_init(self, *args, **kwargs):
        z3_calls_log.append(("Solver.__init__", args, kwargs))
        orig_solver_init(self, *args, **kwargs)

    def hooked_solver_add(self, *args, **kwargs):
        z3_calls_log.append(("Solver.add", [str(a) for a in args]))
        return orig_solver_add(self, *args, **kwargs)

    def hooked_solver_check(self, *args, **kwargs):
        res = orig_solver_check(self, *args, **kwargs)
        z3_calls_log.append(("Solver.check", str(res)))
        return res

    def hooked_solver_model(self, *args, **kwargs):
        m = orig_solver_model(self, *args, **kwargs)
        z3_calls_log.append(("Solver.model", str(m)))
        return m

    def hooked_datatype_init(self, name, *args, **kwargs):
        z3_calls_log.append(("Datatype.__init__", name))
        orig_datatype_init(self, name, *args, **kwargs)

    # Apply hooks
    z3.Solver.__init__ = hooked_solver_init
    z3.Solver.add = hooked_solver_add
    z3.Solver.check = hooked_solver_check
    z3.Solver.model = hooked_solver_model
    z3.Datatype.__init__ = hooked_datatype_init

    try:
        # Trace Case 1: ADT Non-exhaustive Match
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
            ],
        )
        prog1 = Program(
            systems=[
                System(
                    name="S",
                    adts=[color_adt],
                    contracts=[Contract(name="C", body=[LetStatement(binding="res", value=match_expr)])],
                )
            ]
        )

        z3_calls_log.clear()
        res1 = verify_module(prog1)

        # Assertions for Trace Case 1
        assert res1.passed is False
        assert len(res1.errors) == 1
        assert res1.errors[0].code == VerificationErrorCode.VERIFY_NON_EXHAUSTIVE_MATCH
        assert res1.errors[0].details["unhandled_variant"] == "Blue"

        # Check Z3 trace logs
        check_calls = [log for log in z3_calls_log if log[0] == "Solver.check"]
        model_calls = [log for log in z3_calls_log if log[0] == "Solver.model"]
        assert len(check_calls) >= 1, "Z3 Solver.check must be called"
        assert check_calls[0][1] == "sat", "Z3 Solver.check must return sat for non-exhaustive match"
        assert len(model_calls) >= 1, "Z3 Solver.model must be called to extract counterexample"
        assert "Blue" in model_calls[0][1], "Z3 model must contain unhandled variant 'Blue'"

        # Trace Case 2: Array Out Of Bounds (Upper)
        decl2 = LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)]))
        access2 = LetStatement(binding="val", value=ArrayAccess(array=NameExpr("arr"), index=LiteralExpr(10)))
        prog2 = Program(
            systems=[
                System(
                    name="S",
                    adts=[],
                    contracts=[Contract(name="C", body=[decl2, access2])],
                )
            ]
        )

        z3_calls_log.clear()
        res2 = verify_module(prog2)

        # Assertions for Trace Case 2
        assert res2.passed is False
        assert len(res2.errors) == 1
        assert res2.errors[0].code == VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS
        assert res2.errors[0].details["index"] == "10"
        assert res2.errors[0].details["length"] == "5"

        # Check Z3 trace logs for Case 2
        check_calls2 = [log for log in z3_calls_log if log[0] == "Solver.check"]
        model_calls2 = [log for log in z3_calls_log if log[0] == "Solver.model"]
        assert len(check_calls2) >= 1, "Z3 Solver.check must be called for array bounds"
        assert check_calls2[0][1] == "sat", "Z3 Solver.check must return sat for out of bounds"
        assert len(model_calls2) >= 1, "Z3 Solver.model must be called to evaluate counterexample"

    finally:
        # Restore original functions
        z3.Solver.__init__ = orig_solver_init
        z3.Solver.add = orig_solver_add
        z3.Solver.check = orig_solver_check
        z3.Solver.model = orig_solver_model
        z3.Datatype.__init__ = orig_datatype_init


def test_z3_anti_cheating_bypass_verification():
    """Verify that spoofing Z3 solver check results dynamically alters verification outcomes."""
    orig_solver_check = z3.Solver.check

    # Force Z3 solver to always return unsat (simulating no bug found)
    def fake_solver_check_unsat(self, *args, **kwargs):
        return z3.unsat

    z3.Solver.check = fake_solver_check_unsat

    try:
        # Given a non-exhaustive match (missing Blue)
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
            ],
        )
        prog = Program(
            systems=[
                System(
                    name="S",
                    adts=[color_adt],
                    contracts=[Contract(name="C", body=[LetStatement(binding="res", value=match_expr)])],
                )
            ]
        )

        res = verify_module(prog)
        # When Z3 returns unsat, the verifier reports passed=True
        # This proves the verifier dynamically relies on Z3's actual solver output and has no hardcoded error dictionary!
        assert res.passed is True
        assert len(res.errors) == 0

    finally:
        z3.Solver.check = orig_solver_check
