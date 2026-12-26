"""R8 tests: zero-Python `check-ui`, `fabric new`, `merge`/`git-merge-driver`, and expanded Rust Z3 verifier."""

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

needs_skylang = pytest.mark.skipif(
    not SKYLANG_BIN.exists(),
    reason="build rust/target/release/skylang first",
)


def _zero_python_env(*, keep_z3: bool = False) -> dict[str, str]:
    env: dict[str, str] = {"PATH": ""}
    for key in ("SystemRoot", "WINDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    if keep_z3:
        z3_bin = shutil.which("z3")
        if z3_bin:
            env["SKYLANG_Z3_BIN"] = z3_bin
    return env


def _run(args: list[str], *, expect_rc: int = 0, keep_z3: bool = False, stdin_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        [str(SKYLANG_BIN), *args],
        input=stdin_bytes,
        capture_output=True,
        timeout=TIMEOUT_S,
        env=_zero_python_env(keep_z3=keep_z3),
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\n"
        f"stdout={proc.stdout.decode('utf-8', errors='replace')}\n"
        f"stderr={proc.stderr.decode('utf-8', errors='replace')}"
    )
    return proc


@needs_skylang
def test_r8_check_ui_differential_parity_with_python(tmp_path: Path) -> None:
    from skylang.check_ui import check_ui as py_check_ui

    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    build_dir = tmp_path / "dist"
    build_dir.mkdir()
    (build_dir / "ui_ir.json").write_text(
        json.dumps({"screens": [{"name": "Home", "route": "/home"}]}),
        encoding="utf-8",
    )
    (ui_dir / "App.tsx").write_text(
        '\n'.join([
            '// fetch("/comment-ignored")',
            '/* axios.get("/block-ignored") */',
            'import { createRoot } from "react-dom/client";',
            'import { createApi } from "./client";',
            'export async function load() {',
            '  await window.fetch("/api/items");',
            '  history.pushState({}, "", "/x");',
            '  location.hash = "#/y";',
            '}',
        ]) + "\n",
        encoding="utf-8",
    )
    (ui_dir / "Clean.tsx").write_text(
        'export const View = () => <div>ok</div>;\n',
        encoding="utf-8",
    )

    py_rep = py_check_ui(ui_dir, build_dir=build_dir)
    rs_rep = json.loads(
        _run(["check-ui", str(ui_dir), "--build-dir", str(build_dir), "--json"], expect_rc=1).stdout.decode("utf-8")
    )
    assert rs_rep["ok"] == py_rep["ok"] is False
    assert rs_rep["checked_files"] == py_rep["checked_files"]
    py_pairs = [(v["code"], v["file"], v["line"]) for v in py_rep["violations"]]
    rs_pairs = [(v["code"], v["file"], v["line"]) for v in rs_rep["violations"]]
    assert rs_pairs == py_pairs

    # Clean file exits 0
    clean_rep = json.loads(
        _run(["check-ui", str(ui_dir / "Clean.tsx"), "--json"], expect_rc=0).stdout.decode("utf-8")
    )
    assert clean_rep["ok"] is True


@needs_skylang
def test_r8_fabric_new_all_langs_and_overwrite_guard(tmp_path: Path) -> None:
    for lang, expected_file in (
        ("python", "fabrics/PyMod.py"),
        ("typescript", "fabrics/TsMod.ts"),
        ("rust", "fabrics/RsMod/src/main.rs"),
        ("go", "fabrics/GoMod/main.go"),
    ):
        name = {"python": "PyMod", "typescript": "TsMod", "rust": "RsMod", "go": "GoMod"}[lang]
        res = json.loads(
            _run(
                ["fabric", "new", name, "--lang", lang, "--fn", "quote", "--effect", "--dir", str(tmp_path), "--json"]
            ).stdout.decode("utf-8")
        )
        assert expected_file in res["files"]
        assert (tmp_path / expected_file).is_file()
        assert f"fabric {name} ({lang})" in res["lx_snippet"]
        assert res["workflow_snippet"] is not None

    # Refuse overwrite
    _run(["fabric", "new", "PyMod", "--lang", "python", "--dir", str(tmp_path)], expect_rc=2)

    # Reject reserved Go keyword
    _run(["fabric", "new", "BadGo", "--lang", "go", "--fn", "func", "--dir", str(tmp_path)], expect_rc=2)


@needs_skylang
def test_r8_mcp_check_ui_and_fabric_new(tmp_path: Path) -> None:
    ui_file = tmp_path / "Bad.tsx"
    ui_file.write_text('fetch("/raw");\n', encoding="utf-8")
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "skylang_check_ui", "arguments": {"ui_path": str(ui_file)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "skylang_fabric_new", "arguments": {"name": "Geo", "lang": "go", "fn": "dist"}},
        },
    ]
    raw_in = ("\n".join(json.dumps(r) for r in reqs) + "\n").encode("utf-8")
    out = _run(["mcp", "--root", str(tmp_path), "--no-z3"], stdin_bytes=raw_in).stdout.decode("utf-8")
    by_id = {m["id"]: m for m in (json.loads(line) for line in out.splitlines() if line.strip())}
    ui_res = by_id[2]["result"]["structuredContent"]
    assert ui_res["ok"] is False
    assert ui_res["violations"][0]["code"] == "LXU302"
    fab_res = by_id[3]["result"]["structuredContent"]
    assert "fabrics/Geo/main.go" in fab_res["files"]
    assert (tmp_path / "fabrics/Geo/main.go").is_file()


@needs_skylang
@pytest.mark.skipif(shutil.which("z3") is None, reason="z3 binary not on PATH")
def test_r8_semantic_merge_and_git_merge_driver_with_z3(tmp_path: Path) -> None:
    base = tmp_path / "base.lx"
    ours = tmp_path / "ours.lx"
    theirs = tmp_path / "theirs.lx"
    base.write_text(
        "system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    invariant nonneg: balance >= 0\n  }\n  store Db: Relational<E>\n}\n",
        encoding="utf-8",
    )
    ours.write_text(
        "system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    memo: Optional<String>\n    invariant nonneg: balance >= 0\n    invariant cap: balance <= 100\n  }\n  store Db: Relational<E>\n}\n",
        encoding="utf-8",
    )
    theirs.write_text(
        "system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    tag: Optional<String>\n    invariant nonneg: balance >= 0\n    invariant floor: balance >= 10\n  }\n  store Db: Relational<E>\n}\n",
        encoding="utf-8",
    )

    rep = json.loads(_run(["merge", str(base), str(ours), str(theirs), "--json"], keep_z3=True).stdout.decode("utf-8"))
    assert rep["ok"] is True
    assert rep["verdict"] == "refined"
    assert "memo: Optional<String>" in rep["merged_lx"]
    assert "tag: Optional<String>" in rep["merged_lx"]

    # Exclusive conflict: balance >= 100 vs balance <= 10
    ours_bad = tmp_path / "ours_bad.lx"
    theirs_bad = tmp_path / "theirs_bad.lx"
    ours_bad.write_text(
        "system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    invariant lo: balance >= 100\n  }\n  store Db: Relational<E>\n}\n",
        encoding="utf-8",
    )
    theirs_bad.write_text(
        "system S {\n  entity E {\n    id: UUID\n    balance: Quantity\n    invariant hi: balance <= 10\n  }\n  store Db: Relational<E>\n}\n",
        encoding="utf-8",
    )
    bad_rep = json.loads(
        _run(["merge", str(base), str(ours_bad), str(theirs_bad), "--json"], expect_rc=1, keep_z3=True).stdout.decode("utf-8")
    )
    assert bad_rep["ok"] is False
    assert bad_rep["verdict"] == "exclusive"

    # git-merge-driver writes merged result to ours path
    _run(["git-merge-driver", str(base), str(ours), str(theirs)], expect_rc=0, keep_z3=True)
    assert "tag: Optional<String>" in ours.read_text(encoding="utf-8")


@needs_skylang
@pytest.mark.skipif(shutil.which("z3") is None, reason="z3 binary not on PATH")
def test_r8_z3_transitions_policies_and_ensures(tmp_path: Path) -> None:
    safe_lx = tmp_path / "safe.lx"
    safe_lx.write_text(
        """system SafeT {
  refine Pos: Quantity where self > 0
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)
  }
  entity Acct {
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen)
    transitions status { Open -> Frozen }
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Acct>
  policy tenant on update Acct: actor.orgId == row.orgId || actor.role == Admin
  contract Freeze(actor: Operator, id: UUID, delta: Pos) {
    ensures delta > 0
    onExecute {
      a = Db.get(Acct, id) else reject("NF")
      ensure a.status == Open else reject("NOT_OPEN")
      ensure actor.orgId == a.orgId || actor.role == Admin else reject("FORBIDDEN")
      a.status = Frozen
      Db.save(a)
    }
  }
}
""",
        encoding="utf-8",
    )
    ok_res = json.loads(_run(["check", str(safe_lx), "--z3", "--json"], keep_z3=True).stdout.decode("utf-8"))
    assert ok_res["passed"] is True, ok_res

    bad_lx = tmp_path / "bad.lx"
    bad_lx.write_text(
        """system BadT {
  entity Acct {
    id: UUID
    status: Enum(Open, Frozen, Closed)
    transitions status { Open -> Frozen }
  }
  store Db: Relational<Acct>
  contract Illegal(id: UUID) {
    a = Db.get(Acct, id) else reject("NF")
    ensure a.status == Open else reject("NOT_OPEN")
    a.status = Closed
    Db.save(a)
  }
}
""",
        encoding="utf-8",
    )
    bad_res = json.loads(_run(["check", str(bad_lx), "--z3", "--json"], expect_rc=2, keep_z3=True).stdout.decode("utf-8"))
    assert bad_res["passed"] is False
