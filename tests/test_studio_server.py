"""End-to-end tests for SkyLang Studio HTTP/SSE server, Wasm evaluator, scenarios, and runtime."""

from __future__ import annotations

import json
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from skylang import __version__
from skylang.studio_server import STUDIO_DIST_DIR, create_studio_server

ROOT = Path(__file__).resolve().parents[1]
TOWER_DIR = ROOT / "examples" / "grid_control_tower"


def _http_json(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_studio_server_end_to_end(tmp_path: Path):
    proj = tmp_path / "tower_studio"
    shutil.copytree(TOWER_DIR, proj)

    server, state = create_studio_server(proj, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        # 1. Health & root HTML
        code, health = _http_json(f"{base}/api/health")
        assert code == 200
        assert health["ok"] is True
        assert health["version"] == __version__
        assert health["version"] == "1.4.0"
        assert health["db_mode"] == "memory"
        assert health["studio_dist_ready"] is ((STUDIO_DIST_DIR / "index.html").is_file())

        with urllib.request.urlopen(f"{base}/", timeout=10) as root_resp:
            html = root_resp.read().decode("utf-8")
            assert "SkyLang Studio" in html

        # 2. Baseline project payload + cache hit on second fetch
        code, p1 = _http_json(f"{base}/api/project")
        assert code == 200
        assert p1["compile"]["halted"] is False
        assert p1["system"] == "HeliosGridControlTower"
        assert p1["metadata"]["contracts"][0]["lock_order"] is not None
        assert p1["metadata"]["forge_joints"][0]["wasm_bytes"] > 0
        import base64 as _b64

        assert _b64.b64decode(p1["metadata"]["forge_joints"][0]["wasm_b64"])[:4] == b"\x00asm"
        assert {r["name"] for r in p1["metadata"]["records"]} >= {"PackLine", "LoadPlan"}
        assert any(rel["name"] == "order_org_integrity" for rel in p1["metadata"]["relations"])
        assert len(p1["scenarios"]) == 7

        code, p2 = _http_json(f"{base}/api/project")
        assert code == 200
        assert p2["compile"]["verify"]["cache_hits"] >= 1

        # 3. Live .wasm evaluation via Node
        code, w1 = _http_json(
            f"{base}/api/wasm-eval",
            method="POST",
            body={"joint": "Packing", "fn": "pack_crates", "args": [15, 120, 500]},
        )
        assert code == 200 and w1["ok"] is True and w1["result"] == 4

        code, w2 = _http_json(
            f"{base}/api/wasm-eval",
            method="POST",
            body={"joint": "Packing", "fn": "tier_quote_minor", "args": [15, 250000, 1000]},
        )
        assert code == 200 and w2["ok"] is True and w2["result"] == 3375000

        # 4. Path traversal rejection
        code, trav = _http_json(
            f"{base}/api/file",
            method="PUT",
            body={"path": "../escape.lx", "content": "system X {}"},
        )
        assert code in {400, 403} and "error" in trav

        # 5. Scenarios 02, 03, 04, 05, 01
        code, s2 = _http_json(f"{base}/api/scenario", method="POST", body={"id": "02_slop_qc_and_tenant_bypass"})
        assert code == 200 and s2["compile"]["halted"] is True
        assert any(d.get("code") == "LXV001" for d in s2["compile"]["diagnostics"])

        code, s3 = _http_json(f"{base}/api/scenario", method="POST", body={"id": "03_slop_forge_offbyone"})
        assert code == 200 and s3["compile"]["halted"] is True
        assert any(d.get("code") == "LZF001" for d in s3["compile"]["diagnostics"])

        code, s4 = _http_json(f"{base}/api/scenario", method="POST", body={"id": "04_slop_unbackfilled_reserve_floor"})
        assert code == 200 and s4["compile"]["halted"] is False
        assert s4["lock_diff"]["migration_safe"] is False
        code_m4, m4 = _http_json(f"{base}/api/migrate", method="POST", body={"apply": True})
        assert code_m4 == 409 and m4["code"] == "LXM001"

        code, s5 = _http_json(f"{base}/api/scenario", method="POST", body={"id": "05_day2_verified_migration"})
        assert code == 200 and s5["lock_diff"]["migration_safe"] is True
        code_m5, m5 = _http_json(f"{base}/api/migrate", method="POST", body={"apply": True})
        assert code_m5 == 200 and m5["ok"] is True
        assert m5["migration_name"] == "0002_addreservefloor.sql"
        assert (proj / "migrations" / "0002_addreservefloor.sql").is_file()
        lock_v2 = json.loads((proj / "skylang.lock.json").read_text(encoding="utf-8"))
        assert lock_v2["revision"] == 2

        # Restore baseline via /api/reset
        code, s1 = _http_json(f"{base}/api/reset", method="POST", body={})
        assert code == 200 and s1["compile"]["halted"] is False

        # Scenarios 06 (lifecycle jump) and 07 (cross-org relation bypass)
        code, s6 = _http_json(f"{base}/api/scenario", method="POST", body={"id": "06_slop_illegal_lifecycle_jump"})
        assert code == 200 and s6["compile"]["halted"] is True
        assert any(d.get("code") == "LXV001" for d in s6["compile"]["diagnostics"])
        assert any(o.get("invariant") == "transitions.status" and o.get("status") == "sat" for o in s6["compile"]["verify"]["obligations"])

        code, s7 = _http_json(f"{base}/api/scenario", method="POST", body={"id": "07_slop_cross_org_relation_bypass"})
        assert code == 200 and s7["compile"]["halted"] is True
        assert any(d.get("code") == "LXV001" for d in s7["compile"]["diagnostics"])
        assert any(o.get("invariant") == "relation.order_org_integrity" and o.get("status") == "sat" for o in s7["compile"]["verify"]["obligations"])

        code, s1b = _http_json(f"{base}/api/reset", method="POST", body={})
        assert code == 200 and s1b["compile"]["halted"] is False

        # 6. Runtime seed + execute (valid order + RBAC reject) + state
        code, seeded = _http_json(f"{base}/api/runtime/seed", method="POST", body={})
        assert code == 200 and seeded["ok"] is True
        assert len(seeded["tables"]["gridorders"]) == 1
        assert seeded["tables"]["gridorders"][0]["crate_count"] == "2"
        assert seeded["tables"]["gridorders"][0]["quoted_total"] == "18000.00"
        assert len(seeded["outbox"]) >= 3

        code, rbac_fail = _http_json(
            f"{base}/api/runtime/execute",
            method="POST",
            body={
                "operation": "PassDielectricQC",
                "payload": {
                    "requestId": "e0000000-0000-4000-8000-000000000001",
                    "actor": seeded["seededIds"]["whActor"],
                    "lotId": seeded["seededIds"]["lot2"],
                },
            },
        )
        assert code == 200 and rbac_fail["ok"] is False

        code, order_ok = _http_json(
            f"{base}/api/runtime/execute",
            method="POST",
            body={
                "operation": "CreateGridOrder",
                "payload": {
                    "requestId": "e0000000-0000-4000-8000-000000000002",
                    "actor": seeded["seededIds"]["deskActor"],
                    "orderId": "50000000-0000-4000-8000-000000000099",
                    "accountId": seeded["seededIds"]["account1"],
                    "lotId": seeded["seededIds"]["lot1"],
                    "qty": 7,
                },
            },
        )
        assert code == 200 and order_ok["ok"] is True
        assert len(order_ok["tables"]["gridorders"]) == 2

        # 7. SSE external disk-edit detection
        sse_events: list[str] = []

        def read_sse():
            with urllib.request.urlopen(f"{base}/api/events", timeout=20) as stream:
                deadline = time.time() + 15.0
                while time.time() < deadline:
                    line = stream.readline().decode("utf-8", errors="ignore")
                    if line.startswith("event: state_update"):
                        sse_events.append(line.strip())
                        break

        t_sse = threading.Thread(target=read_sse, daemon=True)
        t_sse.start()
        time.sleep(0.35)
        cat_path = proj / "catalog.lx"
        cat_path.write_text(cat_path.read_text(encoding="utf-8") + "\n// external agent edit\n", encoding="utf-8")
        t_sse.join(timeout=16.0)
        assert sse_events == ["event: state_update"]
    finally:
        server.shutdown()
        server.server_close()
        state.stop()
