"""Run emitted Language X artifacts against a real PostgreSQL database.

Proves the Atomic and ExactlyOnce claims behave as specified rather than
asserting on generated source text. Skipped unless LX_DATABASE_URL points at a
reachable throwaway database and the Node toolchain is installed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source


ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples" / "ecommerce" / "ECommerceStore.lx"
TSCHECK = ROOT / "tooling" / "tscheck"
DATABASE_URL = os.environ.get("LX_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL
    or shutil.which("npx") is None
    or not (TSCHECK / "node_modules" / "supertest").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)


@pytest.fixture(scope="module")
def report() -> dict:
    result = compile_source(
        REF.read_text(encoding="utf-8"), source_dir=REF.parent, run_surfaces=False
    )
    assert not result.halted, result.diagnostics

    workdir = TSCHECK / "generated" / "integration"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / "schema.sql").write_text(result.emissions["sql"], encoding="utf-8")
    (workdir / "typescript.ts").write_text(
        result.emissions["typescript"], encoding="utf-8"
    )
    (workdir / "dispatcher.ts").write_text(
        result.emissions["dispatcher"], encoding="utf-8"
    )
    shutil.copy(TSCHECK / "integration_infrastructure.ts", workdir / "infrastructure.ts")
    shutil.copy(TSCHECK / "integration_harness.ts", workdir / "harness.ts")

    npx_bin = shutil.which("npx") or "npx"
    completed = subprocess.run(
        [npx_bin, "ts-node", "--transpile-only", "harness.ts"],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "DATABASE_URL": DATABASE_URL},
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    line = next(
        line for line in completed.stdout.splitlines() if line.startswith("LX_RESULT ")
    )
    return json.loads(line[len("LX_RESULT ") :])


def test_identical_retry_returns_stored_response(report: dict):
    retry = report["retry"]
    assert retry["firstStatus"] == 200
    assert retry["retryStatus"] == 200
    assert retry["sameOrderId"]
    assert retry["orders"] == 1
    assert retry["outbox"] == 1
    assert retry["stock"] == 8


def test_key_reuse_with_different_payload_conflicts(report: dict):
    conflict = report["conflict"]
    assert conflict["status"] == 409
    assert conflict["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert conflict["orders"] == 1
    assert conflict["outbox"] == 1
    assert conflict["stock"] == 8


def test_guard_rejection_leaves_no_partial_state(report: dict):
    rejected = report["insufficientStock"]
    assert rejected["status"] == 400
    assert rejected["code"] == "INSUFFICIENT_STOCK"
    assert rejected["orders"] == 0
    assert rejected["outbox"] == 0
    assert rejected["stock"] == 10


def test_concurrent_burst_commits_one_transition(report: dict):
    concurrent = report["concurrent"]
    assert concurrent["orders"] == 1
    assert concurrent["outbox"] == 1
    assert concurrent["stock"] == 8
    assert concurrent["distinctOrderIds"] == 1
    assert set(concurrent["statuses"]) == {200}


def test_abandoned_claim_is_recovered_not_poisoned(report: dict):
    """A claim committed without a completion must not wedge the key forever."""
    recovered = report["abandonedClaim"]
    assert recovered["status"] == 200
    assert recovered["orders"] == 1
    assert recovered["outbox"] == 1
    assert recovered["stock"] == 8


def test_money_is_exact_across_the_database_boundary(report: dict):
    """A discharged proof over exact minor units must hold in the emitted runtime.

    19.99 * 7 is 139.93 exactly, but 139.92999999999998 in float64. The response
    body and outbox payload carry unrounded values, so a router that multiplied
    money as a JS number shows the drift here even though the NUMERIC(12,2)
    column would round it away.
    """
    money = report["money"]
    assert money["status"] == 200
    # Minor units, exactly: 1999 * 7. Float64 would give 139.92999999999998.
    assert money["bodyTotal"] == 13993
    assert isinstance(money["bodyTotal"], int)
    assert money["payloadTotal"] == 13993
    # Postgres returns NUMERIC as an exact decimal string.
    assert money["columnTotal"] == "139.93"


def test_dispatch_is_stable_and_not_duplicated(report: dict):
    dispatch = report["dispatch"]
    assert dispatch["firstBatch"] == 1
    assert dispatch["secondBatch"] == 0
    assert dispatch["sent"] == 1
    assert dispatch["distinctEventIds"] == 1
