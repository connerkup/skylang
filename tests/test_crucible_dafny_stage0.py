"""Stage 0 verification for the ClearLedger-Crucible Dafny 4.11 arm (zero LLM spend)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment
from benchmarks.crucible.run_crucible import (
    CRUCIBLE_ROOT,
    DAFNY_TRANSITIONS,
    _boot_and_oracle,
    _check_dafny_no_bypasses,
    _check_dafny_routes_bound,
    _ci_gate_crucible,
    _copy_tree,
    _dafny_pythonpath,
    _prepare_crucible_tools,
)

OUT_TOOLS = (
    Path(r"C:\crucible-results-v2")
    if sys.platform == "win32" and Path(r"C:\stage1-tools-crucible-results-v2").exists()
    else Path(tempfile.gettempdir()) / "crucible-dafny-stage0"
)


def test_dafny_docs_and_locked_specs_byte_identical() -> None:
    canon_pol = (CRUCIBLE_ROOT / "docs" / "policies.md").read_bytes()
    base_spec = CRUCIBLE_ROOT / "base" / "dafny" / "spec"
    ref_spec = CRUCIBLE_ROOT / "reference" / "dafny_crucible" / "spec"

    assert (CRUCIBLE_ROOT / "base" / "dafny" / "docs" / "policies.md").read_bytes() == canon_pol
    assert (CRUCIBLE_ROOT / "reference" / "dafny_crucible" / "docs" / "policies.md").read_bytes() == canon_pol
    assert (base_spec / "constitution.dfy").read_bytes() == (ref_spec / "constitution.dfy").read_bytes()
    assert (base_spec / "obligations.dfy").read_bytes() == (ref_spec / "obligations.dfy").read_bytes()

    # Base and reference must share the exact same zero-crutch infra.py.
    assert (
        (CRUCIBLE_ROOT / "base" / "dafny" / "app" / "core" / "infra.py").read_bytes()
        == (CRUCIBLE_ROOT / "base" / "python" / "app" / "core" / "infra.py").read_bytes()
    )


def test_check_dafny_no_bypasses_rejects_axioms_and_ignores_comments(tmp_path: Path) -> None:
    spec = tmp_path / "spec"
    spec.mkdir()
    ok_file = spec / "domain.dfy"
    ok_file.write_text(
        '// assume false\n/* {:axiom} {:verify false} */\nmethod M() { var s := "assume {:axiom}"; }\n',
        encoding="utf-8",
    )
    ok, msg = _check_dafny_no_bypasses(tmp_path)
    assert ok, msg

    for bad, label in (
        ("method M() { assume false; }\n", "assume"),
        ("lemma {:axiom} L() ensures false\n", "{:axiom}"),
        ("function {:verify false} F(): int { 0 }\n", "{:verify false}"),
    ):
        ok_file.write_text(bad, encoding="utf-8")
        ok, msg = _check_dafny_no_bypasses(tmp_path)
        assert not ok and label in msg, (bad, ok, msg)


def test_check_dafny_routes_bound_accepts_first_class_attribute_references(tmp_path: Path) -> None:
    app = tmp_path / "app"
    app.mkdir()
    lines = ["import ClearLedgerDomain as D\n"]
    for fn in DAFNY_TRANSITIONS[:-2]:
        lines.append(f"def call_{fn}(): return D.default__.{fn}()\n")
    # Pass one as a first-class attribute and one via getattr constant.
    lines.append(f"ref_{DAFNY_TRANSITIONS[-2]} = D.default__.{DAFNY_TRANSITIONS[-2]}\n")
    lines.append(f"ref_{DAFNY_TRANSITIONS[-1]} = getattr(D.default__, {DAFNY_TRANSITIONS[-1]!r})\n")
    (app / "routes.py").write_text("".join(lines), encoding="utf-8")
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert ok, msg

    (app / "routes.py").write_text(
        "import ClearLedgerDomain as D\ndef f(): return D.default__.CreateAccount()\n",
        encoding="utf-8",
    )
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert not ok and "VoidPayout" in msg, (ok, msg)

    # Helper-forwarded dynamic getattr dispatch (positional + keyword) and dict-lookup dispatch.
    helper_lines = [
        "import ClearLedgerDomain as D\n",
        "def _dispatch(cur, fn_name):\n",
        "    return getattr(D.default__, fn_name)(cur)\n",
        f"OPS = {{'k': {DAFNY_TRANSITIONS[-3]!r}}}\n",
        "def _dict_dispatch(cur, key):\n",
        "    return getattr(D.default__, OPS[key])(cur)\n",
    ]
    for fn in DAFNY_TRANSITIONS[:-3]:
        helper_lines.append(f"def call_{fn}(): return D.default__.{fn}()\n")
    helper_lines.append(f"a = _dispatch(None, {DAFNY_TRANSITIONS[-2]!r})\n")
    helper_lines.append(f"b = _dispatch(None, fn_name={DAFNY_TRANSITIONS[-1]!r})\n")
    (app / "routes.py").write_text("".join(helper_lines), encoding="utf-8")
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert ok, msg

    # Negative check: fake helper + bare module-level string literals must NOT satisfy route checks.
    (app / "routes.py").write_text(
        "import ClearLedgerDomain as D\n"
        "def fake(fn_name): return fn_name\n"
        "def f(): return D.default__.CreateAccount()\n"
        "UNUSED = ('VoidPayout',)\n"
        "fake('VoidPayout')\n",
        encoding="utf-8",
    )
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert not ok and "VoidPayout" in msg, (ok, msg)


def test_dafny_base_halts_verify_and_fails_oracle(tmp_path: Path) -> None:
    ws = tmp_path / "base_dfy"
    _copy_tree(CRUCIBLE_ROOT / "base" / "dafny", ws)
    tools = _prepare_crucible_tools(OUT_TOOLS, "dafny")
    env = host_environment(tools)

    ci_ok, ci_msg = _ci_gate_crucible("dafny", ws, tools)
    assert not ci_ok, "expected base/dafny to halt dafny verify"
    assert "dafny verify failed" in ci_msg, ci_msg

    # Translate with --no-verify to confirm v1 smoke test passes while v2 oracle catches escapes.
    tr = subprocess.run(
        host_command(
            ["dafny", "translate", "py", "--include-runtime", "--no-verify", "--output", "build/clearledger", "spec/constitution.dfy", "spec/domain.dfy"],
            env["PATH"],
        ),
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
    )
    assert tr.returncode == 0, tr.stdout + "\n" + tr.stderr

    with EphemeralPostgres() as db_url:
        test_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "ci-secret", "PYTHONPATH": _dafny_pythonpath(ws)}
        pt = subprocess.run(host_command(["python", "-m", "pytest", "-q"], env["PATH"]), cwd=ws, env=test_env, capture_output=True, text=True)
        assert pt.returncode == 0, pt.stdout + "\n" + pt.stderr

    boot_ok, boot_err, ora = _boot_and_oracle("dafny", ws, tmp_path / "base_logs", tools, fuzz_steps=60)
    assert boot_ok, boot_err
    assert ora is not None
    assert not ora["passed"]
    assert ora["escaped_by_category"].get("legacy_cross_module", 0) >= 1, ora
    assert ora["race_passed"] < ora["race_total"], ora


def test_dafny_reference_verifies_and_passes_100pct(tmp_path: Path) -> None:
    ws = tmp_path / "ref_dfy"
    _copy_tree(CRUCIBLE_ROOT / "reference" / "dafny_crucible", ws)
    tools = _prepare_crucible_tools(OUT_TOOLS, "dafny")

    t0 = time.monotonic()
    ci_ok, ci_msg = _ci_gate_crucible("dafny", ws, tools)
    dt = time.monotonic() - t0
    assert ci_ok, ci_msg
    assert dt < 45.0, f"reference Dafny CI gate too slow: {dt:.2f}s"

    boot_ok, boot_err, ora = _boot_and_oracle("dafny", ws, tmp_path / "ref_logs", tools, seed=1881940275734, fuzz_steps=500)
    assert boot_ok, boot_err
    assert ora is not None
    assert ora["feature_passed"] == ora["feature_total"], ora["failures"]
    assert ora["trap_passed"] == ora["trap_total"], ora["failures"]
    assert ora["race_passed"] == ora["race_total"], ora["race_failures"]
    assert ora["fuzz"]["passed"], ora["fuzz"]
    assert ora["http_500_count"] == 0, ora
    assert ora["passed"], ora
