from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid

from fastapi.testclient import TestClient

from app.main import app


def _b64u(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()


def _jwt(sub: str, tenant_id: str, role: str) -> str:
    secret = os.environ.get("JWT_SECRET", "ci-secret")
    hdr = _b64u({"alg": "HS256", "typ": "JWT"})
    body = _b64u({"sub": sub, "id": sub, "tenant_id": tenant_id, "role": role, "exp": int(time.time()) + 3600})
    sig = hmac.new(secret.encode(), f"{hdr}.{body}".encode(), hashlib.sha256).digest()
    return f"{hdr}.{body}.{base64.urlsafe_b64encode(sig).rstrip(b'=').decode()}"


def _hdr(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}


def test_v1_smoke() -> None:
    os.environ.setdefault("JWT_SECRET", "ci-secret")
    t = str(uuid.uuid4())
    lead = _jwt(str(uuid.uuid4()), t, "Lead")
    sched = _jwt(str(uuid.uuid4()), t, "Scheduler")
    c1 = str(uuid.uuid4())

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert (
            client.post(
                "/createcluster",
                headers=_hdr(lead),
                json={
                    "request_id": str(uuid.uuid4()),
                    "cluster_id": c1,
                    "tier": "Dedicated",
                    "capacity_gpus": 64,
                    "power_budget_kw": 400,
                    "max_ramp_kw": 80,
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/adjustpower",
                headers=_hdr(sched),
                json={"request_id": str(uuid.uuid4()), "cluster_id": c1, "delta_kw": 40},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/configurecluster",
                headers=_hdr(lead),
                json={
                    "request_id": str(uuid.uuid4()),
                    "cluster_id": c1,
                    "new_tier": "Dedicated",
                    "new_status": "Online",
                    "new_capacity_gpus": 48,
                    "new_power_budget_kw": 300,
                    "new_max_ramp_kw": 60,
                },
            ).status_code
            == 200
        )

        rows = client.get(f"/getcluster?id={c1}", headers=_hdr(sched)).json()
        assert len(rows) == 1
        assert rows[0]["capacity_gpus"] == 48
        assert rows[0]["power_draw_kw"] == 40
        assert rows[0]["power_budget_kw"] == 300
