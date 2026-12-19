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
    adm = _jwt(str(uuid.uuid4()), t, "Admin")
    sup = _jwt(str(uuid.uuid4()), t, "Supervisor")
    op = _jwt(str(uuid.uuid4()), t, "Operator")

    a1, a2, fee_acc, esc_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/createaccount", headers=_hdr(adm), json={"request_id": str(uuid.uuid4()), "account_id": a1, "initial_balance": 500000, "initial_max_outflow": 400000, "tier": "Standard"}).status_code == 200
        assert client.post("/createaccount", headers=_hdr(adm), json={"request_id": str(uuid.uuid4()), "account_id": a2, "initial_balance": 100000, "initial_max_outflow": 400000, "tier": "Growth"}).status_code == 200
        assert client.post("/createaccount", headers=_hdr(adm), json={"request_id": str(uuid.uuid4()), "account_id": fee_acc, "initial_balance": 0, "initial_max_outflow": 100000, "tier": "Standard"}).status_code == 200
        assert client.post("/topupaccount", headers=_hdr(op), json={"request_id": str(uuid.uuid4()), "account_id": a1, "amount": 50000}).status_code == 200
        assert client.post("/directtransfer", headers=_hdr(op), json={"request_id": str(uuid.uuid4()), "from_id": a1, "to_id": a2, "amount": 10000}).status_code == 200
        assert client.post("/chargefee", headers=_hdr(op), json={"request_id": str(uuid.uuid4()), "account_id": a1, "fee_account_id": fee_acc, "base_amount": 100000, "fee_bps": 150}).status_code == 200
        assert client.post("/configuregovernance", headers=_hdr(sup), json={"request_id": str(uuid.uuid4()), "account_id": a1, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 5000, "new_max_outflow": 400000, "set_override": False, "clear_override": False, "override_value": 0}).status_code == 200
        assert client.post("/lockescrow", headers=_hdr(op), json={"request_id": str(uuid.uuid4()), "escrow_id": esc_id, "account_id": a1, "amount": 20000}).status_code == 200
        assert client.post("/opendispute", headers=_hdr(sup), json={"request_id": str(uuid.uuid4()), "escrow_id": esc_id}).status_code == 200
        assert client.post("/settleescrow", headers=_hdr(adm), json={"request_id": str(uuid.uuid4()), "escrow_id": esc_id, "beneficiary_id": a2, "payout_amount": 12000}).status_code == 200

        a3 = str(uuid.uuid4())
        assert client.post("/createaccount", headers=_hdr(adm), json={"request_id": str(uuid.uuid4()), "account_id": a3, "initial_balance": 1000, "initial_max_outflow": 1000, "tier": "Standard"}).status_code == 200
        assert client.post("/emergencyfreeze", headers=_hdr(sup), json={"request_id": str(uuid.uuid4()), "account_id": a3}).status_code == 200

        rows = client.get(f"/getaccount?id={a1}", headers=_hdr(adm)).json()
        assert len(rows) == 1
        assert rows[0]["balance"] == 500000 + 50000 - 10000 - 1500 - 12000
        esc_rows = client.get(f"/getescrow?id={esc_id}", headers=_hdr(adm)).json()
        assert len(esc_rows) == 1
        assert esc_rows[0]["status"] == "Settled"
