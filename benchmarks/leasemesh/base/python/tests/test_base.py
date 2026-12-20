"""Phase 0 sanity tests for LeaseMesh Python base (requires DATABASE_URL)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import uuid

import pytest


def _jwt(uid: str, org_id: str, role: str, secret: str = "test-secret") -> str:
    h = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode()
    b = base64.urlsafe_b64encode(
        json.dumps({"id": uid, "org_id": org_id, "role": role, "exp": int(time.time()) + 300}).encode()
    ).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), f"{h}.{b}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{h}.{b}.{sig}"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _req(method: str, url: str, token: str | None = None, body: dict | None = None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


@pytest.mark.skipif("DATABASE_URL" not in os.environ, reason="requires DATABASE_URL")
def test_phase0_pool_and_lease_lifecycle():
    root = Path(__file__).resolve().parents[1]
    port = _free_port()
    env = {**os.environ, "JWT_SECRET": "test-secret", "PORT": str(port), "PYTHONPATH": str(root)}
    proc = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            if proc.poll() is not None:
                raise RuntimeError(f"Server exited: {proc.communicate()}")
            try:
                st, _ = _req("GET", f"{base}/readyz")
                if st == 200:
                    break
            except Exception:
                time.sleep(0.15)
        else:
            raise TimeoutError("Server did not become ready")

        org = str(uuid.uuid4())
        admin = str(uuid.uuid4())
        holder = str(uuid.uuid4())
        t_admin = _jwt(admin, org, "Admin")
        t_holder = _jwt(holder, org, "Member")
        pid = str(uuid.uuid4())
        lid = str(uuid.uuid4())

        st, _ = _req("POST", f"{base}/createpool", t_admin, {"request_id": str(uuid.uuid4()), "pool_id": pid, "capacity": 100, "min_buffer": 10})
        assert st == 200
        st, _ = _req("POST", f"{base}/allocatelease", t_holder, {"request_id": str(uuid.uuid4()), "lease_id": lid, "pool_id": pid, "holder_id": holder, "units": 50})
        assert st == 200
        st, _ = _req("POST", f"{base}/resizelease", t_holder, {"request_id": str(uuid.uuid4()), "lease_id": lid, "new_units": 70})
        assert st == 200
        st, _ = _req("POST", f"{base}/releaselease", t_holder, {"request_id": str(uuid.uuid4()), "lease_id": lid})
        assert st == 200
        st, rows = _req("GET", f"{base}/getpool?pool_id={pid}", t_admin)
        assert st == 200 and rows[0]["reserved"] == 0
    finally:
        proc.terminate()
        proc.wait(timeout=5)
