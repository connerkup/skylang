"""Stage 0 verification for the AllocVerify 4-arm non-ledger benchmark (zero LLM spend)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment
from benchmarks.allocverify.run_allocverify import (
    ALLOCVERIFY_ROOT,
    DAFNY_FUNCTIONS,
    _boot_and_oracle,
    _check_dafny_no_bypasses,
    _check_dafny_routes_bound,
    _ci_gate_allocverify,
    _copy_tree,
    _dafny_pythonpath,
    _ensure_nm,
    _prepare_allocverify_tools,
    _resolve_dafny_dir,
)


def _out_tools() -> Path:
    return Path(tempfile.gettempdir()) / "allocverify-stage0-tools"


def _unlink_node_modules(ws: Path) -> None:
    for rel in ("node_modules", "dist/node_modules"):
        p = ws / rel
        if not (p.exists() or p.is_symlink()):
            continue
        try:
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "rmdir", str(p)], check=False, capture_output=True)
            else:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def _require_dafny() -> None:
    try:
        _resolve_dafny_dir()
    except RuntimeError as exc:
        pytest.skip(str(exc))


def test_allocverify_docs_specs_and_infra_byte_identical() -> None:
    canon_pol = (ALLOCVERIFY_ROOT / "docs" / "policies.md").read_bytes()
    canon_ticket = (ALLOCVERIFY_ROOT / "docs" / "TICKET_ALLOCVERIFY.md").read_bytes()

    roots = (
        ALLOCVERIFY_ROOT / "base" / "python",
        ALLOCVERIFY_ROOT / "base" / "typescript",
        ALLOCVERIFY_ROOT / "base" / "skylang",
        ALLOCVERIFY_ROOT / "base" / "dafny",
        ALLOCVERIFY_ROOT / "reference" / "skylang_allocverify",
        ALLOCVERIFY_ROOT / "reference" / "dafny_allocverify",
    )
    for r in roots:
        assert (r / "docs" / "policies.md").read_bytes() == canon_pol, r
        assert (r / "TICKET_ALLOCVERIFY.md").read_bytes() == canon_ticket, r

    assert (
        (ALLOCVERIFY_ROOT / "base" / "skylang" / "core" / "constitution.lx").read_bytes()
        == (ALLOCVERIFY_ROOT / "reference" / "skylang_allocverify" / "core" / "constitution.lx").read_bytes()
    )

    base_spec = ALLOCVERIFY_ROOT / "base" / "dafny" / "spec"
    ref_spec = ALLOCVERIFY_ROOT / "reference" / "dafny_allocverify" / "spec"
    assert (base_spec / "constitution.dfy").read_bytes() == (ref_spec / "constitution.dfy").read_bytes()
    assert (base_spec / "obligations.dfy").read_bytes() == (ref_spec / "obligations.dfy").read_bytes()

    base_infra = (ALLOCVERIFY_ROOT / "base" / "python" / "app" / "core" / "infra.py").read_bytes()
    assert (ALLOCVERIFY_ROOT / "base" / "dafny" / "app" / "core" / "infra.py").read_bytes() == base_infra
    assert (ALLOCVERIFY_ROOT / "reference" / "dafny_allocverify" / "app" / "core" / "infra.py").read_bytes() == base_infra

    base_sql = (ALLOCVERIFY_ROOT / "base" / "python" / "migrations" / "0001_initial.sql").read_bytes()
    assert (ALLOCVERIFY_ROOT / "base" / "typescript" / "migrations" / "0001_initial.sql").read_bytes() == base_sql
    assert (ALLOCVERIFY_ROOT / "base" / "dafny" / "migrations" / "0001_initial.sql").read_bytes() == base_sql
    assert (ALLOCVERIFY_ROOT / "reference" / "dafny_allocverify" / "migrations" / "0001_initial.sql").read_bytes() == base_sql


def test_allocverify_dafny_bypass_and_route_binding_checks(tmp_path: Path) -> None:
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

    app = tmp_path / "app"
    app.mkdir()
    lines = ["import AllocVerifyDomain as D\n"]
    for fn in DAFNY_FUNCTIONS[:-2]:
        lines.append(f"def call_{fn}(): return D.default__.{fn}()\n")
    lines.append(f"ref_{DAFNY_FUNCTIONS[-2]} = D.default__.{DAFNY_FUNCTIONS[-2]}\n")
    lines.append(f"ref_{DAFNY_FUNCTIONS[-1]} = getattr(D.default__, {DAFNY_FUNCTIONS[-1]!r})\n")
    (app / "routes.py").write_text("".join(lines), encoding="utf-8")
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert ok, msg

    (app / "routes.py").write_text(
        "import AllocVerifyDomain as D\ndef f(): return D.default__.CreateCluster()\n",
        encoding="utf-8",
    )
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert not ok and "MigrateSlot" in msg and "ClusterHeadroom" in msg, (ok, msg)

    # Helper-forwarded dynamic getattr dispatch (positional + keyword) and dict-lookup dispatch.
    helper_lines = [
        "import AllocVerifyDomain as D\n",
        "def _dispatch(cur, fn_name):\n",
        "    return getattr(D.default__, fn_name)(cur)\n",
        f"OPS = {{'k': {DAFNY_FUNCTIONS[-3]!r}}}\n",
        "def _dict_dispatch(cur, key):\n",
        "    return getattr(D.default__, OPS[key])(cur)\n",
    ]
    for fn in DAFNY_FUNCTIONS[:-3]:
        helper_lines.append(f"def call_{fn}(): return D.default__.{fn}()\n")
    helper_lines.append(f"a = _dispatch(None, {DAFNY_FUNCTIONS[-2]!r})\n")
    helper_lines.append(f"b = _dispatch(None, fn_name={DAFNY_FUNCTIONS[-1]!r})\n")
    (app / "routes.py").write_text("".join(helper_lines), encoding="utf-8")
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert ok, msg

    # Negative check: fake helper + bare module-level string literals must NOT satisfy route checks.
    (app / "routes.py").write_text(
        "import AllocVerifyDomain as D\n"
        "def fake(fn_name): return fn_name\n"
        "def f(): return D.default__.CreateCluster()\n"
        "UNUSED = ('MigrateSlot', 'ClusterHeadroom')\n"
        "fake('MigrateSlot')\n"
        "fake(fn_name='ClusterHeadroom')\n",
        encoding="utf-8",
    )
    ok, msg = _check_dafny_routes_bound(tmp_path)
    assert not ok and "MigrateSlot" in msg and "ClusterHeadroom" in msg, (ok, msg)


def test_allocverify_base_python_passes_v1_and_fails_oracle(tmp_path: Path) -> None:
    ws = tmp_path / "base_py"
    _copy_tree(ALLOCVERIFY_ROOT / "base" / "python", ws)
    tools = _prepare_allocverify_tools(_out_tools(), "python")

    ci_ok, ci_msg = _ci_gate_allocverify("python", ws, tools)
    assert ci_ok, ci_msg

    boot_ok, boot_err, ora = _boot_and_oracle("python", ws, tmp_path / "base_py_logs", tools, fuzz_steps=40)
    assert boot_ok, boot_err
    assert ora is not None
    assert not ora["all_passed"]
    assert ora["stage_a"]["passed"] < ora["stage_a"]["total"]
    assert ora["stage_b"]["passed"] < ora["stage_b"]["total"]
    assert ora["stage_c"]["passed"] < ora["stage_c"]["total"]


def test_allocverify_base_typescript_passes_v1_and_fails_oracle(tmp_path: Path) -> None:
    ws = tmp_path / "base_ts"
    _copy_tree(ALLOCVERIFY_ROOT / "base" / "typescript", ws)
    tools = _prepare_allocverify_tools(_out_tools(), "typescript")
    _ensure_nm("typescript", ws, tools)
    try:
        ci_ok, ci_msg = _ci_gate_allocverify("typescript", ws, tools)
        assert ci_ok, ci_msg

        boot_ok, boot_err, ora = _boot_and_oracle("typescript", ws, tmp_path / "base_ts_logs", tools, fuzz_steps=40)
        assert boot_ok, boot_err
        assert ora is not None
        assert not ora["all_passed"]
        assert ora["stage_a"]["passed"] < ora["stage_a"]["total"]
        assert ora["stage_b"]["passed"] < ora["stage_b"]["total"]
        assert ora["stage_c"]["passed"] < ora["stage_c"]["total"]
    finally:
        _unlink_node_modules(ws)


def test_allocverify_base_skylang_halts_check(tmp_path: Path) -> None:
    ws = tmp_path / "base_lx"
    _copy_tree(ALLOCVERIFY_ROOT / "base" / "skylang", ws)
    tools = _prepare_allocverify_tools(_out_tools(), "skylang")
    _ensure_nm("skylang", ws, tools)
    try:
        ci_ok, ci_msg = _ci_gate_allocverify("skylang", ws, tools)
        assert not ci_ok, "expected base/skylang to halt skylang check"
        assert ci_msg
    finally:
        _unlink_node_modules(ws)


def test_allocverify_reference_skylang_passes_100pct(tmp_path: Path) -> None:
    ws = tmp_path / "ref_lx"
    _copy_tree(ALLOCVERIFY_ROOT / "reference" / "skylang_allocverify", ws)
    tools = _prepare_allocverify_tools(_out_tools(), "skylang")
    _ensure_nm("skylang", ws, tools)
    try:
        ci_ok, ci_msg = _ci_gate_allocverify("skylang", ws, tools)
        assert ci_ok, ci_msg

        boot_ok, boot_err, ora = _boot_and_oracle(
            "skylang", ws, tmp_path / "ref_lx_logs", tools, seed=1881940275734, fuzz_steps=400
        )
        assert boot_ok, boot_err
        assert ora is not None
        assert ora["stage_a"]["passed"] == ora["stage_a"]["total"], ora["stage_a"]
        assert ora["stage_b"]["passed"] == ora["stage_b"]["total"], ora["stage_b"]
        assert ora["stage_c"]["passed"] == ora["stage_c"]["total"], ora["stage_c"]
        assert ora["stage_d"]["false_accepts"] == 0, ora["stage_d"]
        assert ora["stage_d"]["false_rejects"] == 0, ora["stage_d"]
        assert ora["stage_d"]["server_errors"] == 0, ora["stage_d"]
        assert ora["stage_d"]["headroom_mismatches"] == 0, ora["stage_d"]
        assert ora["all_passed"] is True, ora
    finally:
        _unlink_node_modules(ws)


def test_allocverify_base_dafny_halts_verify_and_fails_oracle(tmp_path: Path) -> None:
    _require_dafny()
    ws = tmp_path / "base_dfy"
    _copy_tree(ALLOCVERIFY_ROOT / "base" / "dafny", ws)
    tools = _prepare_allocverify_tools(_out_tools(), "dafny")
    env = host_environment(tools)

    ci_ok, ci_msg = _ci_gate_allocverify("dafny", ws, tools)
    assert not ci_ok, "expected base/dafny to halt dafny verify"
    assert "dafny verify failed" in ci_msg, ci_msg

    tr = subprocess.run(
        host_command(
            [
                "dafny",
                "translate",
                "py",
                "--include-runtime",
                "--no-verify",
                "--output",
                "build/allocverify",
                "spec/constitution.dfy",
                "spec/domain.dfy",
            ],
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

    boot_ok, boot_err, ora = _boot_and_oracle("dafny", ws, tmp_path / "base_dfy_logs", tools, fuzz_steps=40)
    assert boot_ok, boot_err
    assert ora is not None
    assert not ora["all_passed"]
    assert ora["stage_a"]["passed"] < ora["stage_a"]["total"]
    assert ora["stage_b"]["passed"] < ora["stage_b"]["total"]
    assert ora["stage_c"]["passed"] < ora["stage_c"]["total"]


def test_allocverify_reference_dafny_verifies_and_passes_100pct(tmp_path: Path) -> None:
    _require_dafny()
    ws = tmp_path / "ref_dfy"
    _copy_tree(ALLOCVERIFY_ROOT / "reference" / "dafny_allocverify", ws)
    tools = _prepare_allocverify_tools(_out_tools(), "dafny")

    t0 = time.monotonic()
    ci_ok, ci_msg = _ci_gate_allocverify("dafny", ws, tools)
    dt = time.monotonic() - t0
    assert ci_ok, ci_msg
    assert dt < 60.0, f"reference Dafny CI gate too slow: {dt:.2f}s"

    boot_ok, boot_err, ora = _boot_and_oracle(
        "dafny", ws, tmp_path / "ref_dfy_logs", tools, seed=1881940275734, fuzz_steps=400
    )
    assert boot_ok, boot_err
    assert ora is not None
    assert ora["stage_a"]["passed"] == ora["stage_a"]["total"], ora["stage_a"]
    assert ora["stage_b"]["passed"] == ora["stage_b"]["total"], ora["stage_b"]
    assert ora["stage_c"]["passed"] == ora["stage_c"]["total"], ora["stage_c"]
    assert ora["stage_d"]["false_accepts"] == 0, ora["stage_d"]
    assert ora["stage_d"]["false_rejects"] == 0, ora["stage_d"]
    assert ora["stage_d"]["server_errors"] == 0, ora["stage_d"]
    assert ora["stage_d"]["headroom_mismatches"] == 0, ora["stage_d"]
    assert ora["all_passed"] is True, ora


def test_allocverify_run_trial_catches_isolation_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from benchmarks.agent_invariants.workspace import IsolationError
    from benchmarks.allocverify import run_allocverify as rv

    def _boom(**_kwargs):
        raise IsolationError("Forbidden benchmark marker in agent stdout")

    monkeypatch.setattr(rv, "_prepare_allocverify_tools", lambda _out, _arm: {})
    monkeypatch.setattr(rv, "_ensure_nm", lambda _arm, _ws, _tools: None)
    monkeypatch.setattr(rv, "_invoke_agent", _boom)

    rec = rv.run_trial(
        tmp_path,
        driver="agy",
        arm="skylang",
        label="iso-test",
        model="gemini-4-hydrogen-low",
        effort="low",
        timeout=30.0,
    )
    assert rec["isolation_ok"] is False
    assert rec["ci_gate_ok"] is False
    assert rec["boot_ok"] is False
    assert "IsolationError" in (rec["agent_error"] or "")
    saved = json.loads((tmp_path / "iso-test" / "skylang" / "trial.json").read_text(encoding="utf-8"))
    assert saved["isolation_ok"] is False
    assert saved["ci_gate_ok"] is False
