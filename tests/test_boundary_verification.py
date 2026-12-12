import pytest

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program
from skylang.loom.verify.smt import verify_program


def test_valid_loop_termination_verification():
    source = """
    system S {
        stitch Inputs { Tick() }
        seam Pump(budget: Int) binds Inputs {
            decreases budget
            onRun {
                while budget > 0 {
                    budget = budget - 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    report = verify_program(program)
    
    assert report.passed
    assert len(report.obligations) == 2
    
    # Progress obligation should pass (be unsat)
    progress = next(o for o in report.obligations if o.invariant == "progress")
    assert progress.status == "unsat"
    
    # Boundedness obligation should pass (be unsat)
    boundedness = next(o for o in report.obligations if o.invariant == "boundedness")
    assert boundedness.status == "unsat"


def test_invalid_loop_termination_progress_fails():
    source = """
    system S {
        stitch Inputs { Tick() }
        seam Pump(budget: Int) binds Inputs {
            decreases budget
            onRun {
                while budget > 0 {
                    budget = budget + 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    report = verify_program(program)
    
    assert not report.passed
    progress = next(o for o in report.obligations if o.invariant == "progress")
    assert progress.status == "sat"
    assert progress.counterexample


def test_no_loop_decreases_triggers_ambiguity_gate():
    source = """
    system S {
        stitch Inputs { Tick() }
        seam Pump(budget: Int) binds Inputs {
            onRun {
                while budget > 0 {
                    budget = budget - 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    report = verify_program(program)

    assert not report.passed
    gate = next(o for o in report.obligations if o.invariant == "seam.ambiguity_gate")
    assert gate.status == "sat"
    assert gate.counterexample.get("code") == "LXV003"


def test_infinite_waiver_allows_unbounded_seam():
    source = """
    system S {
        stitch Inputs { Tick() }
        seam Pump(budget: Int) binds Inputs {
            @infinite
            onRun {
                while budget > 0 {
                    budget = budget - 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    report = verify_program(program)

    assert report.passed
    assert any(w.get("seam") == "Pump" and "@infinite" in w.get("waivers", []) for w in report.waivers)
