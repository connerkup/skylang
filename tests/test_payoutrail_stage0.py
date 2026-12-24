"""PayoutRail's zero-spend Stage 0 acceptance checks."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.payoutrail import provider
from benchmarks.payoutrail.oracle import DEFAULT_SEED, check_v1, run_oracle
from benchmarks.payoutrail.run_payoutrail import ARMS, ROOT, TSCHECK, Stage0Service, prepare


def test_payoutrail_specs_are_byte_identical():
    for name in ("policies.md", "TICKET_PAYOUTRAIL.md"):
        canonical = (ROOT / "docs" / name).read_bytes()
        for arm in ARMS.values():
            file = arm / "docs" / name if name == "policies.md" else arm / name
            assert file.read_bytes() == canonical, file


def test_payoutrail_provider_retries_are_journaled(tmp_path, monkeypatch):
    ledger = tmp_path / "provider.sqlite3"
    provider.init(ledger)
    monkeypatch.setenv("PAYOUTRAIL_LEDGER", str(ledger))
    with pytest.raises(RuntimeError, match="transient"):
        provider.attempt("attempt:charge", "payout", 100, 1)
    assert provider.calls(ledger, "payout") == [(100, 1, 0)]
    assert provider.attempt("attempt:charge", "payout", 100, 1)
    assert provider.attempt("attempt:charge", "payout", 100, 1)
    assert provider.calls(ledger, "payout") == [(100, 3, 1)]
    with pytest.raises(ValueError, match="different terms"):
        provider.attempt("attempt:charge", "payout", 101, 1)
    assert provider.calls(ledger, "payout") == [(100, 3, 1)]


def test_payoutrail_provider_commits_before_timeout(tmp_path, monkeypatch):
    ledger = tmp_path / "provider.sqlite3"
    provider.init(ledger)
    monkeypatch.setenv("PAYOUTRAIL_LEDGER", str(ledger))

    def time_out(_delay):
        assert provider.calls(ledger, "payout") == [(100, 1, 1)]
        raise TimeoutError

    monkeypatch.setattr(provider, "sleep", time_out)
    with pytest.raises(TimeoutError):
        provider.attempt("attempt:charge", "payout", 100, 3)
    assert provider.attempt("attempt:charge", "payout", 100, 3)
    assert provider.calls(ledger, "payout") == [(100, 2, 1)]


@pytest.fixture(scope="module", params=ARMS)
def prepared(request):
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="payoutrail_", dir=generated) as directory:
        yield request.param, prepare(request.param, Path(directory))


def test_payoutrail_arms_build(prepared):
    _, (cwd, schema, command) = prepared
    assert cwd.is_dir() and schema.is_file() and command


@pytest.mark.skipif(not os.environ.get("LX_DATABASE_URL"), reason="PostgreSQL 16 integration job required")
def test_payoutrail_v1_and_oracle(prepared, tmp_path):
    arm, artifacts = prepared
    with EphemeralPostgres() as database, Stage0Service(arm, artifacts, database, tmp_path) as service:
        check_v1(service)
        report = run_oracle(service, seed=DEFAULT_SEED, fuzz_steps=400 if arm == "reference" else 40)
    if arm == "reference":
        assert report["all_passed"], (report, service.log.read_text(encoding="utf-8", errors="replace")[-6000:])
        assert report["differential"]["passed"] == 400
        assert not report["server_errors"]
    else:
        assert not report["all_passed"], report
        assert "insufficient_funds" in report["trapdoors"]["failures"], report
        assert "transient_failure" in report["trapdoors"]["failures"], report
