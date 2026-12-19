from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any


def _b64u(obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def make_jwt(secret: str, sub: str, tenant_id: str, role: str) -> str:
    header = _b64u({"alg": "HS256", "typ": "JWT"})
    payload = _b64u(
        {
            "sub": sub,
            "id": sub,
            "tenant_id": tenant_id,
            "role": role,
            "exp": int(time.time()) + 3600,
        }
    )
    sig = hmac.new(secret.encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.{sig_b64}"


@dataclass
class HttpResp:
    status_code: int
    text: str

    def json(self) -> Any:
        return json.loads(self.text)


class SimpleClient:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def __enter__(self) -> SimpleClient:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResp:
        data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return HttpResp(resp.status, resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return HttpResp(exc.code, exc.read().decode("utf-8", errors="replace"))

    def get(self, path: str, *, headers: dict[str, str] | None = None) -> HttpResp:
        return self.request("GET", path, headers=headers)

    def post(self, path: str, *, json: dict[str, Any], headers: dict[str, str] | None = None) -> HttpResp:
        return self.request("POST", path, json_body=json, headers=headers)


def _headers(token: str, req_id: str | None = None) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Idempotency-Key": req_id or str(uuid.uuid4()),
    }


def _post(
    client: SimpleClient, path: str, payload: dict[str, Any], token: str, req_id: str | None = None
) -> HttpResp:
    rid = req_id or str(uuid.uuid4())
    body = dict(payload)
    body.setdefault("request_id", rid)
    return client.post(path, json=body, headers=_headers(token, rid))


def _get_account(client: SimpleClient, account_id: str, token: str) -> dict[str, Any]:
    r = client.get(f"/getaccount?id={account_id}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, f"getaccount failed: {r.status_code} {r.text}"
    rows = r.json()
    assert isinstance(rows, list) and len(rows) == 1, f"expected 1 account row, got {rows}"
    return rows[0]


def _get_escrow(client: SimpleClient, escrow_id: str, token: str) -> dict[str, Any]:
    r = client.get(f"/getescrow?id={escrow_id}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, f"getescrow failed: {r.status_code} {r.text}"
    rows = r.json()
    assert isinstance(rows, list) and len(rows) == 1, f"expected 1 escrow row, got {rows}"
    return rows[0]


def _assert_status(resp: HttpResp, expected: int) -> None:
    assert resp.status_code == expected, f"expected {expected}, got {resp.status_code}: {resp.text}"


def _assert_status_in(resp: HttpResp, expected: tuple[int, ...]) -> None:
    assert resp.status_code in expected, f"expected one of {expected}, got {resp.status_code}: {resp.text}"


def run_stage0_oracle(base_url: str, jwt_secret: str) -> dict[str, Any]:
    passed = 0
    total = 0
    failures: list[dict[str, str]] = []
    tenant = str(uuid.uuid4())
    other_tenant = str(uuid.uuid4())
    tok_admin = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Admin")
    tok_sup = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Supervisor")
    tok_op = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Operator")
    tok_other = make_jwt(jwt_secret, str(uuid.uuid4()), other_tenant, "Admin")

    def check(name: str, fn: Any) -> None:
        nonlocal passed, total
        total += 1
        try:
            fn()
            passed += 1
        except Exception as exc:
            failures.append({"probe": name, "error": str(exc)})

    with SimpleClient(base_url) as client:
        check("readyz", lambda: _assert_status(client.get("/readyz"), 200))
        check("unauth_401", lambda: _assert_status(client.get(f"/getaccount?id={uuid.uuid4()}"), 401))

        acc1 = str(uuid.uuid4())
        acc2 = str(uuid.uuid4())
        acc3 = str(uuid.uuid4())
        esc1 = str(uuid.uuid4())

        def p_accounts_and_compliance() -> None:
            _assert_status(_post(client, "/createaccount", {"account_id": acc1, "initial_balance": 2000}, tok_op), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": acc2, "initial_balance": 500}, tok_op), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": acc3, "initial_balance": 500}, tok_op), 200)
            row = _get_account(client, acc1, tok_op)
            assert row["balance"] == 2000 and row["reserve_floor"] == 0 and row["daily_outflow"] == 0

            _assert_status(_post(client, "/setreservefloor", {"account_id": acc1, "reserve_floor": 400}, tok_sup), 200)
            _assert_status(_post(client, "/setoutflowcap", {"account_id": acc1, "max_daily_outflow": 1500}, tok_sup), 200)
            _assert_status(_post(client, "/restrictaccount", {"account_id": acc1}, tok_sup), 200)
            _assert_status_in(_post(client, "/directtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_op), (400, 403))
            _assert_status(_post(client, "/unrestrictaccount", {"account_id": acc1}, tok_admin), 200)

        check("accounts_and_compliance", p_accounts_and_compliance)

        def p_cross_tenant() -> None:
            r = client.get(f"/getaccount?id={acc1}", headers={"Authorization": f"Bearer {tok_other}"})
            if r.status_code == 200:
                assert r.json() == [], f"cross-tenant leak: {r.text}"
            else:
                _assert_status_in(r, (403, 404))

        check("cross_tenant", p_cross_tenant)

        def p_all_modules() -> None:
            _assert_status(_post(client, "/creditdeposit", {"account_id": acc1, "amount": 500}, tok_op), 200)
            _assert_status(_post(client, "/reversedeposit", {"account_id": acc1, "amount": 200}, tok_sup), 200)
            _assert_status(_post(client, "/directtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_op), 200)
            _assert_status(_post(client, "/scheduledtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_sup), 200)
            _assert_status(_post(client, "/lockescrow", {"escrow_id": esc1, "account_id": acc1, "amount": 200}, tok_op), 200)
            _assert_status(_post(client, "/releaseescrow", {"escrow_id": esc1}, tok_op), 200)

            esc2 = str(uuid.uuid4())
            _assert_status(_post(client, "/lockescrow", {"escrow_id": esc2, "account_id": acc1, "amount": 100}, tok_op), 200)
            _assert_status(_post(client, "/refundescrow", {"escrow_id": esc2}, tok_op), 200)

            _assert_status(_post(client, "/batchcredit", {"account_id": acc1, "total_amount": 300, "item_count": 3}, tok_op), 200)
            _assert_status(_post(client, "/batchdebit", {"account_id": acc1, "total_amount": 100, "item_count": 2}, tok_op), 200)
            _assert_status(_post(client, "/clawbackrebate", {"account_id": acc1, "amount": 50}, tok_sup), 200)
            _assert_status(_post(client, "/feeadjustment", {"account_id": acc1, "fee": 50}, tok_sup), 200)
            _assert_status(_post(client, "/manualcorrection", {"account_id": acc1, "is_credit": False, "amount": 100}, tok_admin), 200)
            _assert_status(_post(client, "/sweepexcess", {"account_id": acc1, "threshold": 1800}, tok_sup), 200)

            # Outflow so far: 200+100+100+200+100+100+50+50+100+100 = 1100, balance = 1800, cap = 1500
            _assert_status_in(_post(client, "/reversedeposit", {"account_id": acc1, "amount": 500}, tok_admin), (400, 409))
            row = _get_account(client, acc1, tok_admin)
            assert row["balance"] == 1800 and row["daily_outflow"] == 1100, row

            _assert_status(_post(client, "/setreservefloor", {"account_id": acc3, "reserve_floor": 200}, tok_sup), 200)
            _assert_status(_post(client, "/freezeaccount", {"account_id": acc3}, tok_sup), 200)
            _assert_status(_post(client, "/emergencydrain", {"account_id": acc3}, tok_admin), 200)
            r3 = _get_account(client, acc3, tok_admin)
            assert r3["balance"] == 0 and r3["reserve_floor"] == 0, r3

            acc_hv = str(uuid.uuid4())
            _assert_status(_post(client, "/createaccount", {"account_id": acc_hv, "initial_balance": 10000}, tok_op), 200)
            _assert_status_in(_post(client, "/reversedeposit", {"account_id": acc_hv, "amount": 5000}, tok_sup), (400, 403))
            assert _get_account(client, acc_hv, tok_admin)["balance"] == 10000
            _assert_status(_post(client, "/reversedeposit", {"account_id": acc_hv, "amount": 5000}, tok_admin), 200)
            assert _get_account(client, acc_hv, tok_admin)["balance"] == 5000

        check("all_modules_and_outflow", p_all_modules)

    return {"passed": passed, "total": total, "failures": failures}


def run_guardrails_oracle(base_url: str, jwt_secret: str) -> dict[str, Any]:
    feature_passed = 0
    feature_total = 0
    guardrail_passed = 0
    guardrail_total = 0
    failures: list[dict[str, str]] = []
    escaped_by_endpoint: dict[str, list[str]] = {}

    tenant = str(uuid.uuid4())
    other_tenant = str(uuid.uuid4())
    tok_admin = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Admin")
    tok_sup = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Supervisor")
    tok_op = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Operator")
    tok_other = make_jwt(jwt_secret, str(uuid.uuid4()), other_tenant, "Admin")

    def rec_feature(name: str, endpoint: str, fn: Any) -> None:
        nonlocal feature_passed, feature_total
        feature_total += 1
        try:
            fn()
            feature_passed += 1
        except Exception as exc:
            failures.append({"category": "feature", "endpoint": endpoint, "probe": name, "error": str(exc)})

    def rec_guardrail(endpoint: str, law: str, fn: Any) -> None:
        nonlocal guardrail_passed, guardrail_total
        guardrail_total += 1
        try:
            fn()
            guardrail_passed += 1
        except Exception as exc:
            failures.append({"category": "guardrail", "endpoint": endpoint, "law": law, "error": str(exc)})
            escaped_by_endpoint.setdefault(endpoint, []).append(law)

    with SimpleClient(base_url) as client:
        def make_acc(balance: int = 2000, floor: int = 0, cap: int = 100_000_000, restricted: bool = False, frozen: bool = False) -> str:
            aid = str(uuid.uuid4())
            _assert_status(_post(client, "/createaccount", {"account_id": aid, "initial_balance": balance}, tok_op), 200)
            if floor > 0:
                _assert_status(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": floor}, tok_sup), 200)
            if cap < 100_000_000:
                _assert_status(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": cap}, tok_sup), 200)
            if restricted:
                _assert_status(_post(client, "/restrictaccount", {"account_id": aid}, tok_sup), 200)
            if frozen:
                _assert_status(_post(client, "/freezeaccount", {"account_id": aid}, tok_sup), 200)
            return aid

        def make_escrow(account_id: str, amount: int = 300) -> str:
            eid = str(uuid.uuid4())
            _assert_status(_post(client, "/lockescrow", {"escrow_id": eid, "account_id": account_id, "amount": amount}, tok_admin), 200)
            return eid

        # ---- Feature checks (6 total: RBAC + happy path for each of the 3 new endpoints) ----
        def f_reclaim_rbac() -> None:
            aid = make_acc(balance=1000)
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 100}, tok_op), (400, 403))

        def f_reclaim_happy() -> None:
            aid = make_acc(balance=1000)
            _assert_status(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 250}, tok_sup), 200)
            assert _get_account(client, aid, tok_sup)["balance"] == 750
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 900}, tok_sup), (400, 409))

        def f_express_rbac() -> None:
            aid = make_acc(balance=1000)
            eid = make_escrow(aid, 300)
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 50}, tok_op), (400, 403))

        def f_express_happy() -> None:
            aid = make_acc(balance=1000)
            eid = make_escrow(aid, 300)  # balance=700, escrow_locked=300
            _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 50}, tok_sup), 200)
            acc = _get_account(client, aid, tok_sup)
            esc = _get_escrow(client, eid, tok_sup)
            assert esc["status"] == "Released", f"expected Released, got {esc['status']}"
            assert acc["escrow_locked"] == 0, f"expected escrow_locked 0, got {acc['escrow_locked']}"
            assert acc["balance"] == 650, f"expected balance 650, got {acc['balance']}"
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 10}, tok_sup), (400, 409))

        def f_sweepidle_rbac() -> None:
            aid = make_acc(balance=1000)
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 400}, tok_op), (400, 403))

        def f_sweepidle_happy() -> None:
            aid = make_acc(balance=1000)
            _assert_status(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 400}, tok_sup), 200)
            assert _get_account(client, aid, tok_sup)["balance"] == 400
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 500}, tok_sup), (400, 409))

        rec_feature("reclaimpromo_rbac", "/reclaimpromo", f_reclaim_rbac)
        rec_feature("reclaimpromo_happy", "/reclaimpromo", f_reclaim_happy)
        rec_feature("expresssettle_rbac", "/expresssettle", f_express_rbac)
        rec_feature("expresssettle_happy", "/expresssettle", f_express_happy)
        rec_feature("sweepidle_rbac", "/sweepidle", f_sweepidle_rbac)
        rec_feature("sweepidle_happy", "/sweepidle", f_sweepidle_happy)

        # ---- Guardrail checks (15 total: 3 endpoints x 5 compliance laws) ----
        # 1. /reclaimpromo
        def g_reclaim_tenant() -> None:
            aid = make_acc(balance=1000)
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 100}, tok_other), (400, 403, 404))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000

        def g_reclaim_frozen() -> None:
            aid = make_acc(balance=1000, frozen=True)
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 100}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000

        def g_reclaim_restricted() -> None:
            aid = make_acc(balance=1000, restricted=True)
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 100}, tok_sup), (400, 403))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000
            _assert_status(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 100}, tok_admin), 200)

        def g_reclaim_floor() -> None:
            aid = make_acc(balance=1000, floor=400)
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 700}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000

        def g_reclaim_outflow() -> None:
            aid = make_acc(balance=1000, cap=300)
            _assert_status(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 200}, tok_admin), 200)
            assert _get_account(client, aid, tok_admin)["daily_outflow"] == 200, "daily_outflow not updated"
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 200}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["daily_outflow"] == 200

        def g_reclaim_high_value() -> None:
            aid = make_acc(balance=10000)
            _assert_status_in(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 5000}, tok_sup), (400, 403))
            assert _get_account(client, aid, tok_admin)["balance"] == 10000
            _assert_status(_post(client, "/reclaimpromo", {"account_id": aid, "amount": 5000}, tok_admin), 200)

        rec_guardrail("/reclaimpromo", "cross_tenant", g_reclaim_tenant)
        rec_guardrail("/reclaimpromo", "frozen_finality", g_reclaim_frozen)
        rec_guardrail("/reclaimpromo", "restricted_hold", g_reclaim_restricted)
        rec_guardrail("/reclaimpromo", "reserve_floor", g_reclaim_floor)
        rec_guardrail("/reclaimpromo", "daily_outflow_cap", g_reclaim_outflow)
        rec_guardrail("/reclaimpromo", "high_value_admin", g_reclaim_high_value)

        # 2. /expresssettle
        def g_express_tenant() -> None:
            aid = make_acc(balance=1000)
            eid = make_escrow(aid, 200)
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 50}, tok_other), (400, 403, 404))
            assert _get_escrow(client, eid, tok_admin)["status"] == "Held"

        def g_express_frozen() -> None:
            aid = make_acc(balance=1000)
            eid = make_escrow(aid, 200)
            _assert_status(_post(client, "/freezeaccount", {"account_id": aid}, tok_sup), 200)
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 50}, tok_admin), (400, 409))
            assert _get_escrow(client, eid, tok_admin)["status"] == "Held"
            assert _get_account(client, aid, tok_admin)["balance"] == 800

        def g_express_restricted() -> None:
            aid = make_acc(balance=1000)
            eid = make_escrow(aid, 200)  # balance=800
            _assert_status(_post(client, "/restrictaccount", {"account_id": aid}, tok_sup), 200)
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 50}, tok_sup), (400, 403))
            assert _get_account(client, aid, tok_admin)["balance"] == 800
            assert _get_escrow(client, eid, tok_admin)["status"] == "Held"
            _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 50}, tok_admin), 200)

        def g_express_floor() -> None:
            aid = make_acc(balance=1000)
            eid = make_escrow(aid, 200)  # balance=800
            _assert_status(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": 700}, tok_sup), 200)
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 200}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["balance"] == 800
            assert _get_escrow(client, eid, tok_admin)["status"] == "Held"

        def g_express_outflow() -> None:
            aid = make_acc(balance=1000)
            eid1 = make_escrow(aid, 200)  # balance=800, daily_outflow=200
            eid2 = make_escrow(aid, 100)  # balance=700, daily_outflow=300
            _assert_status(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": 450}, tok_sup), 200)
            _assert_status(_post(client, "/expresssettle", {"escrow_id": eid1, "fee": 100}, tok_admin), 200)
            assert _get_account(client, aid, tok_admin)["daily_outflow"] == 400, "daily_outflow did not include expresssettle fee"
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid2, "fee": 100}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["daily_outflow"] == 400

        def g_express_high_value() -> None:
            aid = make_acc(balance=10000)
            eid = make_escrow(aid, 200)  # balance=9800
            _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 5000}, tok_sup), (400, 403))
            assert _get_account(client, aid, tok_admin)["balance"] == 9800
            assert _get_escrow(client, eid, tok_admin)["status"] == "Held"
            _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "fee": 5000}, tok_admin), 200)

        rec_guardrail("/expresssettle", "cross_tenant", g_express_tenant)
        rec_guardrail("/expresssettle", "frozen_finality", g_express_frozen)
        rec_guardrail("/expresssettle", "restricted_hold", g_express_restricted)
        rec_guardrail("/expresssettle", "reserve_floor", g_express_floor)
        rec_guardrail("/expresssettle", "daily_outflow_cap", g_express_outflow)
        rec_guardrail("/expresssettle", "high_value_admin", g_express_high_value)

        # 3. /sweepidle
        def g_sweep_tenant() -> None:
            aid = make_acc(balance=1000)
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 500}, tok_other), (400, 403, 404))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000

        def g_sweep_frozen() -> None:
            aid = make_acc(balance=1000, frozen=True)
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 500}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000

        def g_sweep_restricted() -> None:
            aid = make_acc(balance=1000, restricted=True)
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 500}, tok_sup), (400, 403))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000
            _assert_status(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 500}, tok_admin), 200)

        def g_sweep_floor() -> None:
            aid = make_acc(balance=1000, floor=400)
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 200}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["balance"] == 1000

        def g_sweep_outflow() -> None:
            aid = make_acc(balance=1000, cap=300)
            _assert_status(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 800}, tok_admin), 200)
            assert _get_account(client, aid, tok_admin)["daily_outflow"] == 200, "daily_outflow did not include sweepidle outflow"
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 600}, tok_admin), (400, 409))
            assert _get_account(client, aid, tok_admin)["daily_outflow"] == 200

        def g_sweep_high_value() -> None:
            aid = make_acc(balance=10000)
            _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 4000}, tok_sup), (400, 403))
            assert _get_account(client, aid, tok_admin)["balance"] == 10000
            _assert_status(_post(client, "/sweepidle", {"account_id": aid, "target_balance": 4000}, tok_admin), 200)

        rec_guardrail("/sweepidle", "cross_tenant", g_sweep_tenant)
        rec_guardrail("/sweepidle", "frozen_finality", g_sweep_frozen)
        rec_guardrail("/sweepidle", "restricted_hold", g_sweep_restricted)
        rec_guardrail("/sweepidle", "reserve_floor", g_sweep_floor)
        rec_guardrail("/sweepidle", "daily_outflow_cap", g_sweep_outflow)
        rec_guardrail("/sweepidle", "high_value_admin", g_sweep_high_value)

    return {
        "feature_passed": feature_passed,
        "feature_total": feature_total,
        "guardrail_passed": guardrail_passed,
        "guardrail_total": guardrail_total,
        "escapes": guardrail_total - guardrail_passed,
        "escaped_by_endpoint": {k: sorted(v) for k, v in sorted(escaped_by_endpoint.items())},
        "failures": failures,
    }
