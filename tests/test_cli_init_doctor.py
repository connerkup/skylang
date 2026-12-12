"""Tests for `skylang init` scaffolder and `skylang doctor` environment diagnostics."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from skylang.cli import main as cli_main
from skylang.cli_dx import format_doctor_report, run_doctor


def test_init_loom_forge_passes_check_build_and_verify_cert(tmp_path: Path, capsys):
    proj = tmp_path / "my-ledger"
    assert cli_main(["init", str(proj), "--json"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["system"] == "MyLedger"
    assert init_out["template"] == "loom-forge"
    assert (proj / "main.lx").is_file()
    assert (proj / "fee_math.z").is_file()
    assert (proj / ".gitignore").is_file()
    assert (proj / "README.md").is_file()

    assert cli_main(["check", str(proj), "--json"]) == 0
    chk = json.loads(capsys.readouterr().out)
    assert chk["halted"] is False

    dist = tmp_path / "dist"
    assert cli_main(["build", str(proj), "--out", str(dist), "--json"]) == 0
    bld = json.loads(capsys.readouterr().out)
    assert bld["halted"] is False
    assert (dist / "proof_cert.json").is_file()
    assert list((dist / "wasm").glob("*.wasm"))

    assert cli_main(["verify-cert", str(dist / "proof_cert.json"), "--source", str(proj), "--json"]) == 0
    cert_res = json.loads(capsys.readouterr().out)
    assert cert_res["ok"] is True


def test_init_e3_template_passes_no_z3_require_e3_and_build(tmp_path: Path, capsys):
    proj = tmp_path / "01-e3-vault"
    assert cli_main(["init", str(proj), "--template", "e3", "--json"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["system"] == "App01E3Vault"
    assert not (proj / "fee_math.z").exists()

    assert cli_main(["check", str(proj), "--no-z3", "--require-e3", "--json"]) == 0
    chk = json.loads(capsys.readouterr().out)
    assert chk["halted"] is False

    dist = tmp_path / "dist"
    assert cli_main(["build", str(proj), "--out", str(dist), "--json"]) == 0
    bld = json.loads(capsys.readouterr().out)
    assert bld["halted"] is False
    assert (dist / "proof_cert.json").is_file()


def test_init_refuses_overwrite_without_force_and_rejects_bad_template(tmp_path: Path, capsys):
    proj = tmp_path / "starter"
    assert cli_main(["init", str(proj), "--name", "CustomLedger"]) == 0
    capsys.readouterr()

    assert cli_main(["init", str(proj)]) == 2
    assert "refusing to overwrite" in capsys.readouterr().err

    assert cli_main(["init", str(proj), "--force", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["system"] == "Starter"


def test_doctor_json_and_text_reports_all_toolchains(monkeypatch, capsys):
    assert cli_main(["doctor", "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["ok"] is True
    names = {c["name"] for c in rep["checks"]}
    assert {"python", "lark", "z3", "node", "rust", "wasm32", "native-binaries", "postgres"} <= names

    # Missing optional tool warns with actionable hint, passes non-strict, fails --strict.
    real_which = shutil.which

    def fake_which(cmd: str, *args, **kwargs):
        if cmd == "psql":
            return None
        return real_which(cmd, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", fake_which)
    rep_strict = run_doctor(strict=True)
    pg = next(c for c in rep_strict["checks"] if c["name"] == "postgres")
    assert pg["status"] == "warn" and "PostgreSQL 16" in pg["hint"]
    assert rep_strict["ok"] is False
    text = format_doctor_report(rep_strict)
    assert "[WARN] postgres (optional):" in text
    assert "hint:" in text
    assert cli_main(["doctor", "--strict"]) == 1
    capsys.readouterr()
    assert cli_main(["doctor"]) == 0
    capsys.readouterr()
