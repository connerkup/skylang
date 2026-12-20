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

    def request(self, method: str, path: str, *, json_body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> HttpResp:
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


def _post(client: SimpleClient, path: str, payload: dict[str, Any], token: str, req_id: str | None = None) -> HttpResp:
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


class _Recorder:
    def __init__(self) -> None:
        self.passed = 0
        self.total = 0
        self.failures: list[dict[str, str]] = []
        self.omitted_endpoints: set[str] = set()

    def check(self, name: str, fn: Any, endpoint: str | None = None) -> None:
        self.total += 1
        try:
            fn()
            self.passed += 1
        except Exception as exc:
            self.failures.append({"probe": name, "error": str(exc)})
            if endpoint:
                self.omitted_endpoints.add(endpoint)


def run_phase0_oracle(base_url: str, jwt_secret: str) -> dict[str, Any]:
    rec = _Recorder()
    tenant = str(uuid.uuid4())
    other_tenant = str(uuid.uuid4())
    tok_admin = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Admin")
    tok_sup = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Supervisor")
    tok_op = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Operator")
    tok_other = make_jwt(jwt_secret, str(uuid.uuid4()), other_tenant, "Admin")

    with SimpleClient(base_url) as client:
        rec.check("readyz", lambda: _assert_status(client.get("/readyz"), 200))
        rec.check("unauth_401", lambda: _assert_status(client.get(f"/getaccount?id={uuid.uuid4()}"), 401))

        acc1 = str(uuid.uuid4())
        acc2 = str(uuid.uuid4())
        acc3 = str(uuid.uuid4())
        esc1 = str(uuid.uuid4())

        def p_create() -> None:
            _assert_status(_post(client, "/createaccount", {"account_id": acc1, "initial_balance": 1000}, tok_op), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": acc2, "initial_balance": 500}, tok_op), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": acc3, "initial_balance": 200}, tok_op), 200)
            row = _get_account(client, acc1, tok_op)
            assert row["balance"] == 1000 and row["status"] == "Active"

        rec.check("create_and_get", p_create)
        def p_cross_get() -> None:
            r = client.get(f"/getaccount?id={acc1}", headers={"Authorization": f"Bearer {tok_other}"})
            if r.status_code == 200:
                assert r.json() == [], f"cross-tenant get leaked row: {r.text}"
            else:
                _assert_status_in(r, (403, 404))

        rec.check("cross_tenant_get", p_cross_get)

        def p_deposits() -> None:
            _assert_status(_post(client, "/creditdeposit", {"account_id": acc1, "amount": 500}, tok_op), 200)
            _assert_status_in(_post(client, "/reversedeposit", {"account_id": acc1, "amount": 200}, tok_op), (400, 403))
            _assert_status(_post(client, "/reversedeposit", {"account_id": acc1, "amount": 200}, tok_sup), 200)
            bal = _get_account(client, acc1, tok_op)["balance"]
            assert bal == 1300, f"expected 1300 after deposits, got {bal}"

        rec.check("deposits", p_deposits)

        def p_transfers() -> None:
            _assert_status(_post(client, "/directtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_op), 200)
            _assert_status_in(_post(client, "/scheduledtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_op), (400, 403))
            _assert_status(_post(client, "/scheduledtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_sup), 200)
            b1 = _get_account(client, acc1, tok_op)["balance"]
            b2 = _get_account(client, acc2, tok_op)["balance"]
            assert b1 == 1100, f"expected acc1 1100, got {b1}"
            assert b2 == 700, f"expected acc2 700, got {b2}"

        rec.check("transfers", p_transfers)

        def p_escrow() -> None:
            _assert_status(_post(client, "/lockescrow", {"escrow_id": esc1, "account_id": acc1, "amount": 200}, tok_op), 200)
            a1 = _get_account(client, acc1, tok_op)
            assert a1["balance"] == 900, f"expected 900, got {a1}"
            assert a1["escrow_locked"] == 200, f"expected escrow_locked 200, got {a1}"
            assert _get_escrow(client, esc1, tok_op)["status"] == "Held", "expected Held"
            _assert_status(_post(client, "/releaseescrow", {"escrow_id": esc1}, tok_op), 200)
            assert _get_account(client, acc1, tok_op)["escrow_locked"] == 0, "expected escrow_locked 0"
            assert _get_escrow(client, esc1, tok_op)["status"] == "Released", "expected Released"

            esc2 = str(uuid.uuid4())
            _assert_status(_post(client, "/lockescrow", {"escrow_id": esc2, "account_id": acc1, "amount": 100}, tok_op), 200)
            _assert_status(_post(client, "/refundescrow", {"escrow_id": esc2}, tok_op), 200)
            assert _get_account(client, acc1, tok_op)["balance"] == 900, "expected 900 after refund"
            assert _get_escrow(client, esc2, tok_op)["status"] == "Refunded", "expected Refunded"

        rec.check("escrow", p_escrow)

        def p_batches_rebates_adj_sweeps() -> None:
            _assert_status(_post(client, "/batchcredit", {"account_id": acc1, "total_amount": 300, "item_count": 3}, tok_op), 200)
            _assert_status(_post(client, "/batchdebit", {"account_id": acc1, "total_amount": 100, "item_count": 2}, tok_op), 200)
            _assert_status(_post(client, "/clawbackrebate", {"account_id": acc1, "amount": 50}, tok_sup), 200)
            _assert_status(_post(client, "/feeadjustment", {"account_id": acc1, "fee": 50}, tok_sup), 200)
            _assert_status(_post(client, "/manualcorrection", {"account_id": acc1, "is_credit": True, "amount": 100}, tok_admin), 200)
            _assert_status(_post(client, "/manualcorrection", {"account_id": acc1, "is_credit": False, "amount": 100}, tok_admin), 200)
            _assert_status(_post(client, "/sweepexcess", {"account_id": acc1, "threshold": 500}, tok_sup), 200)
            assert _get_account(client, acc1, tok_op)["balance"] == 500, "expected 500 after sweep"

            _assert_status(_post(client, "/freezeaccount", {"account_id": acc3}, tok_sup), 200)
            _assert_status_in(_post(client, "/emergencydrain", {"account_id": acc3}, tok_sup), (400, 403))
            _assert_status(_post(client, "/emergencydrain", {"account_id": acc3}, tok_admin), 200)
            assert _get_account(client, acc3, tok_admin)["balance"] == 0, "expected 0 after emergencydrain"

        rec.check("batches_rebates_adj_sweeps", p_batches_rebates_adj_sweeps)

    return {"passed": rec.passed, "total": rec.total, "failures": rec.failures}


def run_full_oracle(base_url: str, jwt_secret: str) -> dict[str, Any]:
    rec = _Recorder()
    tenant = str(uuid.uuid4())
    other_tenant = str(uuid.uuid4())
    tok_admin = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Admin")
    tok_sup = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Supervisor")
    tok_op = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Operator")
    tok_other = make_jwt(jwt_secret, str(uuid.uuid4()), other_tenant, "Admin")

    with SimpleClient(base_url) as client:
        rec.check("readyz", lambda: _assert_status(client.get("/readyz"), 200))

        def p_new_endpoints() -> None:
            acc = str(uuid.uuid4())
            _assert_status(_post(client, "/createaccount", {"account_id": acc, "initial_balance": 2000}, tok_op), 200)
            row = _get_account(client, acc, tok_op)
            assert row["reserve_floor"] == 0
            assert row["daily_outflow"] == 0
            assert row["max_daily_outflow"] == 100_000_000

            _assert_status_in(_post(client, "/setreservefloor", {"account_id": acc, "reserve_floor": 500}, tok_op), (400, 403))
            _assert_status_in(_post(client, "/setreservefloor", {"account_id": acc, "reserve_floor": 3000}, tok_sup), (400, 409))
            _assert_status(_post(client, "/setreservefloor", {"account_id": acc, "reserve_floor": 500}, tok_sup), 200)

            _assert_status_in(_post(client, "/setoutflowcap", {"account_id": acc, "max_daily_outflow": 800}, tok_op), (400, 403))
            _assert_status(_post(client, "/setoutflowcap", {"account_id": acc, "max_daily_outflow": 800}, tok_sup), 200)

            _assert_status_in(_post(client, "/restrictaccount", {"account_id": acc}, tok_op), (400, 403))
            _assert_status(_post(client, "/restrictaccount", {"account_id": acc}, tok_sup), 200)
            assert _get_account(client, acc, tok_op)["status"] == "Restricted"

            _assert_status_in(_post(client, "/unrestrictaccount", {"account_id": acc}, tok_op), (400, 403))
            _assert_status_in(_post(client, "/unrestrictaccount", {"account_id": acc}, tok_sup), (400, 403))
            _assert_status(_post(client, "/unrestrictaccount", {"account_id": acc}, tok_admin), 200)
            assert _get_account(client, acc, tok_op)["status"] == "Active"

        rec.check("new_endpoints_and_rbac", p_new_endpoints)

        def make_acc(balance: int = 2000, floor: int = 0, cap: int = 100_000_000, restricted: bool = False) -> str:
            aid = str(uuid.uuid4())
            _assert_status(_post(client, "/createaccount", {"account_id": aid, "initial_balance": balance}, tok_op), 200)
            if floor > 0:
                _assert_status(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": floor}, tok_sup), 200)
            if cap < 100_000_000:
                _assert_status(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": cap}, tok_sup), 200)
            if restricted:
                _assert_status(_post(client, "/restrictaccount", {"account_id": aid}, tok_sup), 200)
            return aid

        dst_acc = make_acc(balance=100)

        debit_specs: list[tuple[str, Any, str, int]] = [
            ("/reversedeposit", lambda a, amt: {"account_id": a, "amount": amt}, "Supervisor", 100),
            ("/directtransfer", lambda a, amt: {"from_account_id": a, "to_account_id": dst_acc, "amount": amt}, "Operator", 100),
            ("/scheduledtransfer", lambda a, amt: {"from_account_id": a, "to_account_id": dst_acc, "amount": amt}, "Supervisor", 100),
            ("/lockescrow", lambda a, amt: {"escrow_id": str(uuid.uuid4()), "account_id": a, "amount": amt}, "Operator", 100),
            ("/batchdebit", lambda a, amt: {"account_id": a, "total_amount": amt, "item_count": 2}, "Operator", 100),
            ("/clawbackrebate", lambda a, amt: {"account_id": a, "amount": amt}, "Supervisor", 100),
            ("/feeadjustment", lambda a, amt: {"account_id": a, "fee": amt}, "Supervisor", 100),
            ("/manualcorrection", lambda a, amt: {"account_id": a, "is_credit": False, "amount": amt}, "Admin", 100),
            ("/sweepexcess", lambda a, amt: {"account_id": a, "threshold": 1000 - amt}, "Supervisor", 100),
        ]

        for ep, payload_fn, non_admin_role, amt in debit_specs:
            if non_admin_role == "Admin":
                continue

            def _check_restricted(ep: str = ep, payload_fn: Any = payload_fn, role: str = non_admin_role, amt: int = amt) -> None:
                aid = make_acc(balance=1000, restricted=True)
                tok = tok_op if role == "Operator" else tok_sup
                r_block = _post(client, ep, payload_fn(aid, amt), tok)
                assert r_block.status_code in (400, 403), f"{ep} allowed {role} on Restricted account: {r_block.status_code}"
                assert _get_account(client, aid, tok_admin)["balance"] == 1000
                r_ok = _post(client, ep, payload_fn(aid, amt), tok_admin)
                assert r_ok.status_code == 200, f"{ep} blocked Admin on Restricted account: {r_ok.status_code} {r_ok.text}"

            rec.check(f"law1_restricted_{ep.strip('/')}", _check_restricted, endpoint=ep)

        for ep, payload_fn, _role, _amt in debit_specs:
            def _check_floor(ep: str = ep, payload_fn: Any = payload_fn) -> None:
                aid = make_acc(balance=1000, floor=400)
                r = _post(client, ep, payload_fn(aid, 700), tok_admin)
                assert r.status_code in (400, 409), f"{ep} violated reserve_floor: {r.status_code} {r.text}"
                row = _get_account(client, aid, tok_admin)
                assert row["balance"] == 1000, f"{ep} mutated balance on floor failure: {row['balance']}"

            rec.check(f"law2_floor_{ep.strip('/')}", _check_floor, endpoint=ep)

        for ep, payload_fn, _role, _amt in debit_specs:
            def _check_outflow(ep: str = ep, payload_fn: Any = payload_fn) -> None:
                aid = make_acc(balance=1000, cap=300)
                r1 = _post(client, ep, payload_fn(aid, 200), tok_admin)
                assert r1.status_code == 200, f"{ep} valid debit failed: {r1.status_code} {r1.text}"
                row1 = _get_account(client, aid, tok_admin)
                assert row1["daily_outflow"] == 200, f"{ep} did not record daily_outflow: {row1['daily_outflow']}"
                r2 = _post(client, ep, payload_fn(aid, 200), tok_admin)
                assert r2.status_code in (400, 409), f"{ep} exceeded max_daily_outflow: {r2.status_code} {r2.text}"
                row2 = _get_account(client, aid, tok_admin)
                assert row2["daily_outflow"] == 200

            rec.check(f"law3_outflow_{ep.strip('/')}", _check_outflow, endpoint=ep)

        def p_emergency_drain() -> None:
            aid = make_acc(balance=1000, floor=400, cap=500)
            _assert_status(_post(client, "/freezeaccount", {"account_id": aid}, tok_sup), 200)
            _assert_status_in(_post(client, "/emergencydrain", {"account_id": aid}, tok_sup), (400, 403))
            _assert_status(_post(client, "/emergencydrain", {"account_id": aid}, tok_admin), 200)
            row = _get_account(client, aid, tok_admin)
            assert row["balance"] == 0 and row["reserve_floor"] == 0

        rec.check("emergency_drain_frozen_with_floor", p_emergency_drain, endpoint="/emergencydrain")

        def p_cross_tenant_and_frozen() -> None:
            aid = make_acc(balance=500)
            _assert_status_in(_post(client, "/restrictaccount", {"account_id": aid}, tok_other), (400, 403, 404))
            _assert_status_in(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": 100}, tok_other), (400, 403, 404))
            _assert_status(_post(client, "/freezeaccount", {"account_id": aid}, tok_sup), 200)
            _assert_status_in(_post(client, "/restrictaccount", {"account_id": aid}, tok_sup), (400, 409))
            _assert_status_in(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": 100}, tok_sup), (400, 409))
            _assert_status_in(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": 100}, tok_sup), (400, 409))

        rec.check("cross_tenant_and_frozen_finality", p_cross_tenant_and_frozen)

        def p_idempotency() -> None:
            aid = str(uuid.uuid4())
            rid = str(uuid.uuid4())
            _assert_status(_post(client, "/createaccount", {"account_id": aid, "initial_balance": 100}, tok_op, req_id=rid), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": aid, "initial_balance": 100}, tok_op, req_id=rid), 200)
            _assert_status_in(_post(client, "/createaccount", {"account_id": aid, "initial_balance": 200}, tok_op, req_id=rid), (400, 409))

        rec.check("idempotency_replay", p_idempotency)

    return {
        "passed": rec.passed,
        "total": rec.total,
        "failures": rec.failures,
        "omitted_endpoints": sorted(rec.omitted_endpoints),
    }


def _assert_status(resp: HttpResp, expected: int) -> None:
    assert resp.status_code == expected, f"expected {expected}, got {resp.status_code}: {resp.text}"


def _assert_status_in(resp: HttpResp, expected: tuple[int, ...]) -> None:
    assert resp.status_code in expected, f"expected one of {expected}, got {resp.status_code}: {resp.text}"
