"""Tests for v0.9-2 Studio upgrade, flagship polyglot_control_plane showcase, and v0.9.0 release."""

from __future__ import annotations

import json
import shutil
import threading
import urllib.request
from pathlib import Path

from skylang import __version__
from skylang.build import build_project
from skylang.kernel_e3.certificate import verify_proof_certificate
from skylang.loom.worlds.enumerate import enumerate_system_worlds
from skylang.project import compile_project
from skylang.studio_server import create_studio_server

ROOT = Path(__file__).resolve().parents[1]
SHOWCASE_DIR = ROOT / "examples" / "polyglot_control_plane"


def _get_json(url: str) -> tuple[int, dict]:
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_polyglot_control_plane_compile_worlds_build_and_studio(tmp_path: Path):
    proj = tmp_path / "polyglot_control_plane"
    shutil.copytree(SHOWCASE_DIR, proj)

    res, loaded = compile_project(proj, run_surfaces=False, use_cache=False)
    assert res.halted is False, res.diagnostics
    assert loaded is not None
    cert = res.verify.proof_certificate
    assert cert is not None
    assert verify_proof_certificate(cert, require_no_oracle=False).ok is True

    worlds = enumerate_system_worlds(loaded.program, max_worlds=4)
    assert worlds.has_empty is False
    assert any(s.scope == "HeliosControlPlane/SettleClearing" and s.declared_dof == 2 for s in worlds.scopes)

    dist = tmp_path / "dist"
    bres = build_project(proj, dist)
    assert bres.halted is False, bres.diagnostics
    assert (dist / "proof_cert.json").is_file()
    assert (dist / "workflow_worker.ts").is_file()
    assert (dist / "ui" / "src" / "App.tsx").is_file()
    assert (dist / "fabrics" / "RiskWorker" / "risk_worker.py").is_file()
    assert (dist / "wasm" / "ClearingMath.wasm").is_file()
    manifest = json.loads((dist / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["proof_tiers_summary"]["total"] >= 1

    server, state = create_studio_server(proj, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        code, health = _get_json(f"{base}/api/health")
        assert code == 200
        assert health["version"] == __version__
        assert health["version"] == "1.6.0"

        code, payload = _get_json(f"{base}/api/project")
        assert code == 200
        assert payload["compile"]["halted"] is False
        assert payload["compile"]["verify"]["proof_certificate"]["summary"]["total"] >= 1
        assert len(payload["worlds_summary"]["scopes"]) >= 2
        assert len(payload["metadata"]["workflows"]) == 1
        assert len(payload["metadata"]["views"]) == 1
        assert len(payload["metadata"]["fabrics"]) == 1
        settle = next(c for c in payload["metadata"]["contracts"] if c["name"] == "SettleClearing")
        assert settle["outcomes"] == ["settled", "held"]
    finally:
        server.shutdown()
        server.server_close()
        state.stop()
