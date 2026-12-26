"""R9 tests: zero-Python `skylang studio` server and Studio UI membrane dogfooding."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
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

STARTER_LX = """system StudioDemo {
  entity Wallet {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Wallet>
  contract Deposit(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 10000 else reject("BAD_AMT")
      w = Db.get(Wallet, id) else reject("NO_WALLET")
      ensure w.balance <= 1000000 else reject("BAL_CAP")
      w.balance = w.balance + amount
      Db.save(w)
    }
  }
}
"""


def _zero_python_env() -> dict[str, str]:
    env: dict[str, str] = {"PATH": ""}
    for key in ("SystemRoot", "WINDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _run(args: list[str], *, expect_rc: int = 0) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        [str(SKYLANG_BIN), *args],
        capture_output=True,
        timeout=TIMEOUT_S,
        env=_zero_python_env(),
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\n"
        f"stdout={proc.stdout.decode('utf-8', errors='replace')}\n"
        f"stderr={proc.stderr.decode('utf-8', errors='replace')}"
    )
    return proc


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(method: str, url: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"content-type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@needs_skylang
def test_r9_studio_ui_membrane_dogfood() -> None:
    wb_lx = ROOT / "studio" / "StudioWorkbench.lx"
    assert wb_lx.is_file()

    # Zero-Python emit-screens matches committed studio/src/generated/screens/
    emitted = json.loads(
        _run(["emit-screens", str(wb_lx)]).stdout.decode("utf-8")
    )
    for rel, content in emitted.items():
        committed = ROOT / "studio" / "src" / "generated" / rel
        assert committed.is_file(), f"missing committed generated file {committed}"
        assert committed.read_text(encoding="utf-8") == content, f"drift in {rel}"

    # Zero-Python check-ui passes cleanly on studio/src (InspectorPane fetch fixed)
    ui_rep = json.loads(
        _run(["check-ui", str(ROOT / "studio" / "src"), "--allow", "api.ts", "--json"]).stdout.decode("utf-8")
    )
    assert ui_rep["ok"] is True, ui_rep
    assert ui_rep["violations"] == []


@needs_skylang
def test_r9_rust_studio_server_lifecycle_zero_python(tmp_path: Path) -> None:
    proj = tmp_path / "demo_proj"
    proj.mkdir()
    main_lx = proj / "main.lx"
    main_lx.write_text(STARTER_LX, encoding="utf-8", newline="\n")
    dist_dir = ROOT / "studio" / "dist"
    port = _free_port()

    srv = subprocess.Popen(
        [str(SKYLANG_BIN), "studio", str(proj), "--host", "127.0.0.1", "--port", str(port), "--dist", str(dist_dir)],
        env=_zero_python_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(50):
            try:
                st, health = _http_json("GET", f"{base}/api/health")
                if st == 200 and health.get("engine") == "rust-native":
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "rust-native studio server did not start"

        st, project = _http_json("GET", f"{base}/api/project")
        assert st == 200
        assert project["system"] == "StudioDemo"
        assert project["compile"]["verify"]["passed"] is True
        assert "CREATE TABLE wallets" in project["emissions"]["sql"]

        # Path escape rejected with 403
        st, _ = _http_json("PUT", f"{base}/api/file", {"path": "../escape.lx", "content": "bad"})
        assert st == 403

        # Lock baseline
        st, lk = _http_json("POST", f"{base}/api/lock", {})
        assert st == 200 and lk["ok"] is True
        assert (proj / "skylang.lock.json").is_file()

        # Additive edit + migrate creates 0002_schema_evolution.sql
        additive = STARTER_LX.replace("balance: Quantity", "balance: Quantity\n    memo: Optional<String>")
        st, _ = _http_json("PUT", f"{base}/api/file", {"path": "main.lx", "content": additive})
        assert st == 200
        st, mig = _http_json("POST", f"{base}/api/migrate", {"apply": True})
        assert st == 200 and mig["ok"] is True
        assert "0002_" in mig["migration_name"]
        assert (proj / "migrations" / mig["migration_name"]).is_file()

        # Narrowing edit (tighten invariant) blocked with 409 LXM001
        narrowed = additive.replace("invariant nonneg: balance >= 0", "invariant nonneg: balance >= 100")
        st, _ = _http_json("PUT", f"{base}/api/file", {"path": "main.lx", "content": narrowed})
        assert st == 200
        st, blocked = _http_json("POST", f"{base}/api/migrate", {"apply": True})
        assert st == 409 and blocked["code"] == "LXM001"

        # Collapse plan endpoint responds
        st, col = _http_json("POST", f"{base}/api/collapse", {"mode": "plan"})
        assert st == 200 and "ok" in col

        # Reset restores baseline
        st, rst = _http_json("POST", f"{base}/api/reset", {})
        assert st == 200 and rst["compile"]["verify"]["passed"] is True

        # Static index served
        with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
            assert resp.status == 200
            assert b"html" in resp.read().lower()
    finally:
        srv.terminate()
        srv.wait(timeout=5)
