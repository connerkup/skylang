from pathlib import Path
import pytest

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program
from skylang.loom.verify.smt import verify_program
from skylang.loom.compile import compile_source, write_artifacts


def test_transition_verification_safe():
    source = """
    system UserV1 {
        entity User {
            age: Int
            invariant AgeCheck: age >= 18
        }
    }

    system UserV2 {
        entity User {
            age: Int
            invariant AgeCheck: age >= 21
        }
    }

    transition Upgrade(from: UserV1, to: UserV2) {
        onMigrate {
            for each User u {
                u.age = u.age + 3
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    
    report = verify_program(program)
    assert report.passed, f"Verification failed: {report.obligations}"
    
    # Assert Z3 obligation is generated and passed
    obligations = [o for o in report.obligations if o.contract == "Upgrade"]
    assert len(obligations) == 1
    assert obligations[0].invariant == "AgeCheck"
    assert obligations[0].status == "unsat"  # unsat means no counterexamples (passed!)


def test_transition_verification_unsafe():
    source = """
    system UserV1 {
        entity User {
            age: Int
            invariant AgeCheck: age >= 18
        }
    }

    system UserV2 {
        entity User {
            age: Int
            invariant AgeCheck: age >= 21
        }
    }

    transition Upgrade(from: UserV1, to: UserV2) {
        onMigrate {
            for each User u {
                u.age = u.age + 1
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    
    report = verify_program(program)
    assert not report.passed
    
    # Assert Z3 obligation failed
    obligations = [o for o in report.obligations if o.contract == "Upgrade"]
    assert len(obligations) == 1
    assert obligations[0].invariant == "AgeCheck"
    assert obligations[0].status == "sat"  # sat means counterexample found (failed!)
    assert obligations[0].counterexample is not None


def test_compile_gate_halts_on_unsafe_transition():
    source = """
    system UserV1 {
        entity User {
            age: Int
            invariant AgeCheck: age >= 18
        }
    }

    system UserV2 {
        entity User {
            age: Int
            invariant AgeCheck: age >= 21
        }
    }

    transition Upgrade(from: UserV1, to: UserV2) {
        onMigrate {
            for each User u {
                u.age = u.age + 1
            }
        }
    }
    """
    result = compile_source(source, run_surfaces=False)
    assert result.halted
    assert any(
        "transition proof gate failed" in d["message"]
        for d in result.diagnostics
    )
    assert result.emissions == {}


def test_verified_migration_emits_transactional_sql_and_writes_artifacts(tmp_path: Path):
    source = """
    system CommerceV1 {
        entity Account {
            id: UUID
            balance: Int
            invariant NonNeg: balance >= 0
        }
    }

    system CommerceV2 {
        entity Account {
            id: UUID
            balance: Int
            creditHold: Bool
            deletedAt: Optional<Timestamp>
            invariant MinBalance: balance >= 100
        }
        entity AuditEntry {
            id: UUID
            createdAt: Timestamp
        }
    }

    transition HardenAccounts(from: CommerceV1, to: CommerceV2) {
        onMigrate {
            for each Account a {
                a.balance = a.balance + 100
                a.creditHold = false
                a.deletedAt = none
            }
        }
    }
    """
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    assert "migrations" in result.emissions
    mig_sql = result.emissions["migrations"]["HardenAccounts"]
    assert "BEGIN;" in mig_sql
    assert "CREATE TABLE IF NOT EXISTS auditentrys" in mig_sql
    assert "ALTER TABLE accounts DROP CONSTRAINT IF EXISTS non_neg;" in mig_sql
    assert "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS credit_hold BOOLEAN;" in mig_sql
    assert "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;" in mig_sql
    assert "UPDATE accounts SET balance = (balance + 100), credit_hold = FALSE, deleted_at = NULL;" in mig_sql
    assert "ALTER TABLE accounts ALTER COLUMN credit_hold SET NOT NULL;" in mig_sql
    assert "deleted_at SET NOT NULL" not in mig_sql
    assert "ALTER TABLE accounts ADD CONSTRAINT min_balance CHECK (balance >= 100);" in mig_sql
    assert "COMMIT;" in mig_sql

    write_artifacts(result, tmp_path)
    out_sql = tmp_path / "migrations" / "HardenAccounts.sql"
    assert out_sql.is_file()
    assert out_sql.read_text(encoding="utf-8") == mig_sql

    # Unsafe backfill: adding 50 fails MinBalance >= 100 from balance=0 and emits nothing.
    unsafe = source.replace("a.balance = a.balance + 100", "a.balance = a.balance + 50")
    bad = compile_source(unsafe, run_surfaces=False)
    assert bad.halted
    assert bad.emissions == {}
    assert any(d["code"] == "LXV001" for d in bad.diagnostics)
