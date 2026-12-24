"""Tests for standardized `skylang.repair.v1` JSON repair payloads and `skylang mcp` (#10)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from skylang.build import build_project
from skylang.cli import main as cli_main
from skylang.repair import REPAIR_SCHEMA

ROOT = Path(__file__).resolve().parents[1]

BROKEN_CORE = """system Vault {
  entity Account {
    id: UUID
    balance: Int
    invariant NonNeg: balance >= 0
  }
  store Db: Relational<Account>
  contract Withdraw(id: UUID, amt: Int) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      acc.balance -= amt
      Db.save(acc)
    }
  }
}
"""

BROKEN_PYTHONIC = """system Vault:
  dof: 1
  entity Account:
    id: UUID
    balance: Quantity
    invariant NonNeg: balance >= 0
  store Db: Relational<Account>

  contract Withdraw(id: UUID, amt: Quantity):
    guarantee: Atomic
    acc = Db.get(Account, id) else "MISSING"
    acc.balance = acc.balance - amt
    Db.save(acc)
"""

DOF_ZERO = """system EmptySpec {
  entity Item {
    id: UUID
    price: Int
    invariant Low: price <= 10
    invariant High: price >= 20
  }
  store Db: Relational<Item>
  contract Create(id: UUID, price: Int) {
    guarantee: Atomic
    onExecute {
      item = Item(id: id, price: price)
      Db.save(item)
    }
  }
}
"""

OPEN_SPEC = """system OpenSpec {
  dof: open
  entity Job {
    id: UUID
    tier: Int
    invariant NonNeg: tier >= 0
    invariant Cap: tier <= 10
  }
  store Db: Relational<Job>
  contract Schedule(j_id: UUID, level: Int) {
    dof: open
    guarantee: Atomic
    onExecute {
      j = Db.get(Job, j_id) else reject("NF")
      ensure level >= 1 && level <= 5 else reject("BAD_LVL")
      j.tier = level
      Db.save(j)
    }
  }
}
"""

MERGE_BASE = """system Probe {
  entity Item {
    id: UUID
    stock: Int
    invariant NonNeg: stock >= 0
  }
  store Db: Relational<Item>
  contract Adjust(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      ensure qty > 0 else reject("BAD_QTY")
      ensure item.stock >= qty else reject("FULL")
      item.stock -= qty
      Db.save(item)
    }
  }
}
"""


def test_check_json_repair_core_pythonic_dof_zero_and_hint(tmp_path: Path, capsys):
    # 1. Core brace LXV001 with exact span + counterexample + hint + dedup
    core_file = tmp_path / "core.lx"
    core_file.write_text(BROKEN_CORE, encoding="utf-8")
    assert cli_main(["check", str(core_file), "--json"]) == 2
    core_out = json.loads(capsys.readouterr().out)
    rep = core_out["repair"]
    assert rep["schema"] == REPAIR_SCHEMA
    assert rep["ok"] is False
    assert rep["action_required"] == "discharge_proof_obligations"
    nonneg = next(it for it in rep["items"] if it["invariant"] == "NonNeg")
    assert nonneg["code"] == "LXV001"
    assert nonneg["file"] == "core.lx"
    assert nonneg["span"]["line"] == 8
    assert nonneg["counterexample"]
    assert "ensure" in nonneg["hint"].lower()
    # Redundant generic summary message must be suppressed
    assert not any(it["message"] == "transition proof gate failed" for it in rep["items"])

    # 2. Pythonic Loom LXV001 reports raw disk line (contract Withdraw on line 9)
    py_file = tmp_path / "py_vault.lx"
    py_file.write_text(BROKEN_PYTHONIC, encoding="utf-8")
    assert cli_main(["check", str(py_file), "--json"]) == 2
    py_out = json.loads(capsys.readouterr().out)
    py_nonneg = next(it for it in py_out["repair"]["items"] if it["contract"] == "Withdraw")
    assert py_nonneg["span"]["line"] == 9
    assert py_nonneg["file"] == "py_vault.lx"

    # 3. DoF = 0 parses unsat_core into list[str]
    dof_file = tmp_path / "dof_zero.lx"
    dof_file.write_text(DOF_ZERO, encoding="utf-8")
    assert cli_main(["check", str(dof_file), "--json"]) == 2
    dof_out = json.loads(capsys.readouterr().out)
    dof_rep = dof_out["repair"]
    assert dof_rep["action_required"] == "resolve_dof_conflict"
    dof_item = next(it for it in dof_rep["items"] if it["code"] == "LXV002")
    assert isinstance(dof_item["unsat_core"], list)
    assert len(dof_item["unsat_core"]) >= 1

    # 4. Syntax/lowering error extracts embedded `; hint: `
    bad_syntax = tmp_path / "bad.lx"
    bad_syntax.write_text(
        BROKEN_CORE.replace("acc.balance -= amt", "x = 1\n      acc.balance -= x"),
        encoding="utf-8",
    )
    assert cli_main(["check", str(bad_syntax), "--json"]) == 2
    syn_out = json.loads(capsys.readouterr().out)
    assert syn_out["repair"]["action_required"] == "fix_parse_or_syntax"
    assert any(it["hint"] for it in syn_out["repair"]["items"])


def test_build_collapse_and_merge_repair_payloads(tmp_path: Path, capsys):
    # Open-DoF build halt -> collapse_open_dof
    open_file = tmp_path / "open.lx"
    open_file.write_text(OPEN_SPEC, encoding="utf-8")
    bres = build_project(open_file, tmp_path / "dist")
    assert bres.halted is True
    assert bres.repair["schema"] == REPAIR_SCHEMA
    assert bres.repair["action_required"] == "collapse_open_dof"
    assert any(it["code"] == "LXD002" for it in bres.repair["items"])

    # Collapse --plan --json
    assert cli_main(["collapse", str(open_file), "--plan", "--json"]) == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["repair"]["schema"] == REPAIR_SCHEMA
    assert plan_out["repair"]["ok"] is True

    # Exclusive merge -> resolve_semantic_merge
    b = tmp_path / "b.lx"
    o = tmp_path / "o.lx"
    t = tmp_path / "t.lx"
    b.write_text(MERGE_BASE, encoding="utf-8")
    o.write_text(
        MERGE_BASE.replace(
            'ensure qty > 0 else reject("BAD_QTY")',
            'ensure qty >= 10 else reject("MIN_10")',
        ),
        encoding="utf-8",
    )
    t.write_text(
        MERGE_BASE.replace(
            'ensure item.stock >= qty else reject("FULL")',
            'ensure qty <= 5 else reject("MAX_5")\n      ensure item.stock >= qty else reject("FULL")',
        ),
        encoding="utf-8",
    )
    assert cli_main(["merge", str(b), str(o), str(t)]) == 1
    merge_out = json.loads(capsys.readouterr().out)
    assert merge_out["verdict"] == "exclusive"
    assert merge_out["repair"]["action_required"] == "resolve_semantic_merge"
    assert merge_out["repair"]["items"][0]["code"] == "LXW008"

    # Multi-contract ProgramMergeResult-shaped container aggregates child items
    from types import SimpleNamespace
    from skylang.repair import build_merge_repair

    fake_child_ok = SimpleNamespace(
        verdict="clean",
        scope={"system": "Probe", "contract": "Ok"},
        witnesses=[],
        failures=[],
    )
    fake_child_bad = SimpleNamespace(
        verdict="exclusive",
        scope={"system": "Probe", "contract": "Conflict"},
        witnesses=[SimpleNamespace(as_dict=lambda: {"region": "joint", "notes": "disjoint"})],
        failures=[],
    )
    fake_prog = SimpleNamespace(
        verdict="exclusive",
        system="Probe",
        results={"Probe/Ok": fake_child_ok, "Probe/Conflict": fake_child_bad},
        failures=[SimpleNamespace(code="LXW003", message="missing contract")],
    )
    prog_rep = build_merge_repair(fake_prog)
    assert prog_rep["schema"] == REPAIR_SCHEMA
    assert prog_rep["ok"] is False
    assert prog_rep["action_required"] == "resolve_semantic_merge"
    assert [it["code"] for it in prog_rep["items"]] == ["LXW008", "LXW003"]

    # Real multi-contract CLI merge + MCP skylang_merge return three_way_program + repair
    multi_base = """system Probe {
  entity Item {
    id: UUID
    stock: Int
    invariant NonNeg: stock >= 0
  }
  store Db: Relational<Item>
  contract Add(id: UUID, qty: Int) {
    guarantee: Atomic
    onExecute {
      item = Db.get(Item, id) else reject("MISSING")
      ensure qty > 0 && qty <= 1000 && item.stock <= 1000000 - qty else reject("BAD_QTY")
      item.stock += qty
      Db.save(item)
    }
  }
  contract Sub(id: UUID, qty: Int) {
    guarantee: Atomic
    onExecute {
      item = Db.get(Item, id) else reject("MISSING")
      ensure qty > 0 && item.stock >= qty else reject("LOW")
      item.stock -= qty
      Db.save(item)
    }
  }
}
"""
    mb = tmp_path / "mb.lx"
    mo = tmp_path / "mo.lx"
    mt = tmp_path / "mt.lx"
    mb.write_text(multi_base, encoding="utf-8")
    mo.write_text(multi_base, encoding="utf-8")
    mt.write_text(multi_base, encoding="utf-8")
    assert cli_main(["merge", str(mb), str(mo), str(mt)]) == 0
    m_out = json.loads(capsys.readouterr().out)
    assert m_out["kind"] == "three_way_program"
    assert m_out["repair"]["schema"] == REPAIR_SCHEMA
    assert m_out["repair"]["ok"] is True

    from skylang.mcp.server import McpServer

    mcp = McpServer(workspace_root=tmp_path)
    mcp_res = mcp.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "skylang_merge",
                "arguments": {"base_path": "mb.lx", "ours_path": "mo.lx", "theirs_path": "mt.lx"},
            },
        }
    )
    assert mcp_res is not None
    mcp_payload = mcp_res["result"]["structuredContent"]
    assert mcp_payload["kind"] == "three_way_program"
    assert mcp_payload["repair"]["schema"] == REPAIR_SCHEMA
    assert mcp_payload["repair"]["ok"] is True


def test_mcp_stdio_ndjson_content_length_and_root_confinement(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    broken = ws / "broken.lx"
    broken.write_text(BROKEN_CORE, encoding="utf-8")
    outside = tmp_path / "outside.lx"
    outside.write_text(BROKEN_CORE, encoding="utf-8")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )

    # 1. Standard MCP newline-delimited JSON framing
    proc = subprocess.Popen(
        [sys.executable, "-m", "skylang", "mcp", "--root", str(ws)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        def send_ndjson(obj: dict) -> None:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
            proc.stdin.flush()

        def recv_ndjson() -> dict:
            assert proc.stdout is not None
            line = proc.stdout.readline()
            assert line
            return json.loads(line.decode("utf-8"))

        send_ndjson(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
            }
        )
        init = recv_ndjson()
        assert init["result"]["serverInfo"]["name"] == "skylang-mcp"
        assert init["result"]["capabilities"] == {"tools": {"listChanged": False}}
        send_ndjson({"jsonrpc": "2.0", "method": "notifications/initialized"})

        send_ndjson({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = {t["name"] for t in recv_ndjson()["result"]["tools"]}
        assert tools == {"skylang_check", "skylang_collapse", "skylang_world_diff", "skylang_merge", "fabric_scaffold"}

        send_ndjson(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "skylang_check", "arguments": {"target": "broken.lx"}},
            }
        )
        chk = recv_ndjson()["result"]
        assert chk["isError"] is False
        assert chk["structuredContent"]["repair"]["schema"] == REPAIR_SCHEMA
        assert chk["structuredContent"]["repair"]["ok"] is False

        # Path escape must be rejected with isError=True
        send_ndjson(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "skylang_check", "arguments": {"target": str(outside)}},
            }
        )
        esc = recv_ndjson()["result"]
        assert esc["isError"] is True
        assert "escapes configured workspace root" in esc["content"][0]["text"]

        # NUL byte rejected cleanly
        send_ndjson(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "skylang_check", "arguments": {"target": "bad\x00.lx"}},
            }
        )
        nul = recv_ndjson()["result"]
        assert nul["isError"] is True

        # Strict JSON-RPC 2.0: explicit "id": null receives a response (not treated as notification)
        send_ndjson({"jsonrpc": "2.0", "id": None, "method": "ping", "params": {}})
        null_resp = recv_ndjson()
        assert "id" in null_resp and null_resp["id"] is None and null_resp["result"] == {}
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)

    # 2. Content-Length framing auto-detection
    proc2 = subprocess.Popen(
        [sys.executable, "-m", "skylang", "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc2.stdin is not None and proc2.stdout is not None
    try:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}).encode("utf-8")
        proc2.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
        proc2.stdin.flush()
        header = proc2.stdout.readline().decode("ascii")
        assert header.lower().startswith("content-length:")
        length = int(header.split(":", 1)[1].strip())
        assert proc2.stdout.readline().strip() == b""
        resp = json.loads(proc2.stdout.read(length).decode("utf-8"))
        assert resp["id"] == 1 and resp["result"] == {}
    finally:
        proc2.stdin.close()
        proc2.wait(timeout=10)
