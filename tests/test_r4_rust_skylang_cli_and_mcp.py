"""R4 tests: unified static `skylang` binary, DX/collapse/migrate, MCP, and packaging.

Exercises `rust/target/release/skylang(.exe)` under stripped `PATH=""` (zero Python
on PATH) to verify full standalone toolchain operation.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN_EXT = ".exe" if os.name == "nt" else ""
SKYLANG_BIN = ROOT / "rust" / "target" / "release" / f"skylang{BIN_EXT}"
TIMEOUT_S = 30


def _find_z3() -> str | None:
    for cand in [
        ROOT / ".venv" / "bin" / "z3.exe",
        ROOT / ".venv" / "bin" / "z3",
        ROOT / ".venv" / "Scripts" / "z3.exe",
    ]:
        if cand.is_file():
            return str(cand)
    return shutil.which("z3")


Z3_BIN = _find_z3()

needs_skylang = pytest.mark.skipif(
    not SKYLANG_BIN.exists(),
    reason="build rust/target/release/skylang first",
)


def _zero_python_env(*, include_z3: bool = False) -> dict[str, str]:
    env: dict[str, str] = {"PATH": ""}
    for key in ("SystemRoot", "WINDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    if include_z3 and Z3_BIN is not None:
        env["SKYLANG_Z3_BIN"] = Z3_BIN
    return env


def _run(
    args: list[str],
    *,
    expect_rc: int = 0,
    cwd: Path | None = None,
    include_z3: bool = False,
    stdin_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        [str(SKYLANG_BIN), *args],
        input=stdin_bytes,
        capture_output=True,
        timeout=TIMEOUT_S,
        env=_zero_python_env(include_z3=include_z3),
        cwd=str(cwd) if cwd is not None else None,
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\n"
        f"stdout={proc.stdout.decode('utf-8', errors='replace')}\n"
        f"stderr={proc.stderr.decode('utf-8', errors='replace')}"
    )
    return proc


def _frame_content_length(obj: dict) -> bytes:
    body = json.dumps(obj).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


def _parse_content_length_stream(data: bytes) -> list[dict]:
    msgs: list[dict] = []
    pos = 0
    while pos < len(data):
        sep = data.find(b"\r\n\r\n", pos)
        if sep < 0:
            break
        headers = data[pos:sep].decode("ascii")
        length = 0
        for line in headers.split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        body_start = sep + 4
        body = data[body_start : body_start + length]
        msgs.append(json.loads(body.decode("utf-8")))
        pos = body_start + length
    return msgs


@needs_skylang
def test_r4_version_help_and_doctor() -> None:
    ver = _run(["--version"]).stdout.decode("utf-8").strip()
    assert ver.startswith("skylang ")

    help_out = _run(["--help"]).stdout.decode("utf-8")
    for cmd in ("check", "build", "verify-cert", "lock", "migrate", "collapse", "init", "doctor", "lsp", "mcp"):
        assert cmd in help_out

    doc = json.loads(_run(["doctor", "--json"]).stdout.decode("utf-8"))
    assert doc["ok"] is True
    names = {c["name"]: c for c in doc["checks"]}
    assert names["skylang"]["status"] == "ok"
    assert names["e3-kernel"]["status"] == "ok"
    assert "python" not in names


@needs_skylang
def test_r4_init_templates_and_overwrite_guard(tmp_path: Path) -> None:
    e3_dir = tmp_path / "demo_e3"
    res = json.loads(_run(["init", str(e3_dir), "--name", "DemoE3", "--json"]).stdout.decode("utf-8"))
    assert res["template"] == "e3"
    assert res["system"] == "DemoE3"
    assert (e3_dir / "main.lx").is_file()
    assert (e3_dir / "README.md").is_file()

    # Refuses overwrite without --force.
    _run(["init", str(e3_dir), "--name", "DemoE3"], expect_rc=2)
    # Allows overwrite with --force.
    _run(["init", str(e3_dir), "--name", "DemoE3", "--force"], expect_rc=0)

    lf_dir = tmp_path / "demo_lf"
    res_lf = json.loads(
        _run(["init", str(lf_dir), "--template", "loom-forge", "--json"]).stdout.decode("utf-8")
    )
    assert res_lf["template"] == "loom-forge"
    assert (lf_dir / "fee_math.z").is_file()
    assert (lf_dir / "main.lx").is_file()


@needs_skylang
def test_r4_full_e3_lifecycle_and_tamper_detection(tmp_path: Path) -> None:
    proj = tmp_path / "ledger"
    dist = proj / "dist"
    _run(["init", str(proj), "--name", "ZeroPyLedger", "--template", "e3"])

    chk = json.loads(_run(["check", str(proj), "--no-z3", "--json"]).stdout.decode("utf-8"))
    assert chk["passed"] is True
    assert chk["halted"] is False

    bld = json.loads(_run(["build", str(proj), "--out", str(dist), "--json"]).stdout.decode("utf-8"))
    assert bld["halted"] is False
    for rel in ("migrations/0001_initial.sql", "server.ts", "client.ts", "openapi.json", "proof_cert.json"):
        assert (dist / rel).is_file(), f"missing {rel}"

    cert = dist / "proof_cert.json"
    v_ok = json.loads(
        _run(["verify-cert", str(cert), "--strict-no-oracle", "--source", str(proj), "--json"]).stdout.decode("utf-8")
    )
    assert v_ok["ok"] is True

    # Tamper detection: changing source invalidates source-bound certificate.
    main_lx = proj / "main.lx"
    orig = main_lx.read_text(encoding="utf-8")
    main_lx.write_text(orig.replace("10000", "9999", 1), encoding="utf-8", newline="\n")
    v_bad = json.loads(
        _run(
            ["verify-cert", str(cert), "--strict-no-oracle", "--source", str(proj), "--json"],
            expect_rc=1,
        ).stdout.decode("utf-8")
    )
    assert v_bad["ok"] is False


@needs_skylang
def test_r4_lock_and_migrate_apply(tmp_path: Path) -> None:
    proj = tmp_path / "mig_proj"
    _run(["init", str(proj), "--name", "MigApp", "--template", "e3"])
    _run(["lock", str(proj)])
    lock_path = proj / "skylang.lock.json"
    assert lock_path.is_file()
    lock1 = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock1["revision"] == 1

    # Additive nullable field.
    main_lx = proj / "main.lx"
    src = main_lx.read_text(encoding="utf-8")
    main_lx.write_text(
        src.replace("balance: Quantity", "balance: Quantity\n    memo: Optional<String>", 1),
        encoding="utf-8",
        newline="\n",
    )

    mig = json.loads(_run(["migrate", str(proj), "--apply", "--json"]).stdout.decode("utf-8"))
    assert mig["migration_safe"] is True
    assert mig["migration_name"] == "0002_schema_evolution.sql"
    assert (proj / "migrations" / "0002_schema_evolution.sql").is_file()

    lock2 = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock2["revision"] == 2
    assert "0002_schema_evolution.sql" in lock2["applied_migrations"]


@needs_skylang
@pytest.mark.skipif(Z3_BIN is None, reason="external z3 binary not installed")
def test_r4_migrate_z3_weakening_without_python(tmp_path: Path) -> None:
    proj = tmp_path / "mig_z3"
    proj.mkdir()
    main_lx = proj / "main.lx"
    main_lx.write_text(
        """system Ledger {
  entity Account {
    id: UUID
    balance: Int
    invariant minFloor: balance >= 100
  }
  store Db: Relational<Account>
}
""",
        encoding="utf-8",
        newline="\n",
    )
    _run(["lock", str(proj)], include_z3=True)
    main_lx.write_text(
        """system Ledger {
  entity Account {
    id: UUID
    balance: Int
    invariant minFloor: balance >= 0
  }
  store Db: Relational<Account>
}
""",
        encoding="utf-8",
        newline="\n",
    )
    _run(["migrate", str(proj), "--no-z3", "--json"], expect_rc=2)
    mig = json.loads(_run(["migrate", str(proj), "--z3", "--apply", "--json"], include_z3=True).stdout.decode("utf-8"))
    assert mig["migration_safe"] is True
    assert (proj / "migrations" / "0002_schema_evolution.sql").is_file()


@needs_skylang
def test_r4_collapse_plan_and_verify(tmp_path: Path) -> None:
    spec = tmp_path / "open.lx"
    impl = tmp_path / "impl.lx"
    spec.write_text(
        """system OpenVault {
  dof: open
  entity Vault {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  abstract contract Credit(vaultId: UUID, amount: Quantity) {
    requires amount >= 1 && amount <= 100
  }
}
""",
        encoding="utf-8",
        newline="\n",
    )
    plan = json.loads(_run(["collapse", str(spec), "--plan", "--json"]).stdout.decode("utf-8"))
    assert plan["spec_system"] == "OpenVault"
    assert plan["has_empty"] is False
    assert len(plan["open_scopes"]) == 1

    res = json.loads(
        _run(["collapse", str(spec), "--defaults", "--out", str(impl), "--json"]).stdout.decode("utf-8")
    )
    assert res["ok"] is True
    assert impl.is_file()

    chk = json.loads(_run(["check", str(impl), "--no-z3", "--json"]).stdout.decode("utf-8"))
    assert chk["passed"] is True


@needs_skylang
def test_r4_mcp_ndjson_and_content_length_framing(tmp_path: Path) -> None:
    proj = tmp_path / "mcp_proj"
    _run(["init", str(proj), "--name", "McpLedger", "--template", "e3"])
    bad_lx = proj / "bad.lx"
    bad_lx.write_text("system Broken { entity E { id: UUID }\n", encoding="utf-8", newline="\n")
    dist_dir = proj / "dist"

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "skylang_check", "arguments": {"target": str(proj), "no_z3": True}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "skylang_check", "arguments": {"target": "bad.lx", "no_z3": True}},
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "skylang_build", "arguments": {"target": str(proj), "out_dir": str(dist_dir)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "skylang_verify_cert",
                "arguments": {
                    "cert_path": str(dist_dir / "proof_cert.json"),
                    "source": str(proj),
                    "strict_no_oracle": True,
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "skylang_check", "arguments": {"target": "../outside.lx"}},
        },
    ]

    # 1. ndjson framing
    ndjson_in = ("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8")
    ndjson_out = _run(["mcp", "--root", str(proj), "--no-z3"], stdin_bytes=ndjson_in).stdout.decode("utf-8")
    nd_msgs = [json.loads(line) for line in ndjson_out.splitlines() if line.strip()]
    by_id = {m["id"]: m for m in nd_msgs}
    assert by_id[1]["result"]["protocolVersion"] == "2025-03-26"
    assert by_id[2]["result"] == {}
    assert len(by_id[3]["result"]["tools"]) == 8
    tool_names = {t["name"] for t in by_id[3]["result"]["tools"]}
    assert "skylang_import" in tool_names
    assert "skylang_check_ui" in tool_names
    assert "skylang_fabric_new" in tool_names
    ok_chk = by_id[4]["result"]["structuredContent"]
    assert ok_chk["passed"] is True
    assert ok_chk["repair"]["schema"] == "skylang.repair.v1"
    assert ok_chk["repair"]["ok"] is True
    bad_chk = by_id[5]["result"]["structuredContent"]
    assert bad_chk["passed"] is False
    assert bad_chk["repair"]["ok"] is False
    assert len(bad_chk["repair"]["items"]) >= 1
    bld = by_id[6]["result"]["structuredContent"]
    assert bld["halted"] is False
    assert (dist_dir / "proof_cert.json").is_file()
    v_res = by_id[7]["result"]["structuredContent"]
    assert v_res["ok"] is True
    assert by_id[8]["result"]["isError"] is True

    # 2. Content-Length framing
    cl_in = b"".join(_frame_content_length(r) for r in requests[:4])
    cl_out = _run(["mcp", "--root", str(proj), "--no-z3"], stdin_bytes=cl_in).stdout
    cl_msgs = _parse_content_length_stream(cl_out)
    assert len(cl_msgs) == 3  # notification produces no response
    assert cl_msgs[0]["result"]["serverInfo"]["name"] == "skylang"
    assert cl_msgs[2]["id"] == 3


@needs_skylang
def test_r4_packaging_homebrew_and_npx() -> None:
    formula = ROOT / "packaging" / "homebrew" / "skylang.rb"
    assert formula.is_file()
    text = formula.read_text(encoding="utf-8")
    assert "depends_on" not in text or "python" not in text.lower()
    assert 'bin.install "skylang"' in text

    pkg_json = ROOT / "packaging" / "npx" / "package.json"
    launcher = ROOT / "packaging" / "npx" / "bin" / "skylang.js"
    assert pkg_json.is_file() and launcher.is_file()
    node = shutil.which("node")
    if node is not None:
        env = dict(os.environ)
        env["SKYLANG_BIN"] = str(SKYLANG_BIN)
        proc = subprocess.run([node, str(launcher), "--version"], capture_output=True, text=True, env=env, timeout=15)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip().startswith("skylang ")
