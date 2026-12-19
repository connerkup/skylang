from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
import urllib.error
import urllib.request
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


def _get_one(client: SimpleClient, path: str, obj_id: str, token: str) -> dict[str, Any]:
    r = client.get(f"{path}?id={obj_id}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, f"{path} failed: {r.status_code} {r.text}"
    rows = r.json()
    assert isinstance(rows, list) and len(rows) == 1, f"{path} expected 1 row, got {rows}"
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
        acc_hv = str(uuid.uuid4())
        esc1 = str(uuid.uuid4())

        def p_core_treasury() -> None:
            _assert_status(_post(client, "/createaccount", {"account_id": acc1, "initial_balance": 2000}, tok_op), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": acc2, "initial_balance": 500}, tok_op), 200)
            _assert_status(_post(client, "/createaccount", {"account_id": acc_hv, "initial_balance": 10000}, tok_op), 200)
            _assert_status(_post(client, "/setreservefloor", {"account_id": acc1, "reserve_floor": 400}, tok_sup), 200)
            _assert_status(_post(client, "/setoutflowcap", {"account_id": acc1, "max_daily_outflow": 1500}, tok_sup), 200)
            _assert_status(_post(client, "/restrictaccount", {"account_id": acc1}, tok_sup), 200)
            _assert_status_in(_post(client, "/directtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_op), (400, 403))
            _assert_status(_post(client, "/unrestrictaccount", {"account_id": acc1}, tok_admin), 200)

            _assert_status_in(_post(client, "/reversedeposit", {"account_id": acc_hv, "amount": 5000}, tok_sup), (400, 403))
            _assert_status(_post(client, "/reversedeposit", {"account_id": acc_hv, "amount": 5000}, tok_admin), 200)
            assert _get_one(client, "/getaccount", acc_hv, tok_admin)["balance"] == 5000

            _assert_status(_post(client, "/creditdeposit", {"account_id": acc1, "amount": 500}, tok_op), 200)
            _assert_status(_post(client, "/reversedeposit", {"account_id": acc1, "amount": 200}, tok_sup), 200)
            _assert_status(_post(client, "/directtransfer", {"from_account_id": acc1, "to_account_id": acc2, "amount": 100}, tok_op), 200)
            _assert_status(_post(client, "/feeadjustment", {"account_id": acc1, "fee": 50}, tok_sup), 200)
            _assert_status(_post(client, "/manualcorrection", {"account_id": acc1, "is_credit": False, "amount": 100}, tok_admin), 200)
            row = _get_one(client, "/getaccount", acc1, tok_admin)
            assert row["balance"] == 2050 and row["daily_outflow"] == 450, row

        check("core_treasury", p_core_treasury)

        def p_disputes_and_escrow() -> None:
            _assert_status(_post(client, "/lockescrow", {"escrow_id": esc1, "account_id": acc1, "amount": 200}, tok_op), 200)
            _assert_status(_post(client, "/opendispute", {"escrow_id": esc1}, tok_sup), 200)
            assert _get_one(client, "/getescrow", esc1, tok_sup)["disputed"] is True
            _assert_status_in(_post(client, "/releaseescrow", {"escrow_id": esc1}, tok_sup), (400, 403))
            _assert_status_in(_post(client, "/resolvedispute", {"escrow_id": esc1}, tok_sup), (400, 403))
            _assert_status(_post(client, "/resolvedispute", {"escrow_id": esc1}, tok_admin), 200)
            _assert_status(_post(client, "/releaseescrow", {"escrow_id": esc1}, tok_sup), 200)

            esc2 = str(uuid.uuid4())
            _assert_status(_post(client, "/lockescrow", {"escrow_id": esc2, "account_id": acc1, "amount": 100}, tok_op), 200)
            _assert_status(_post(client, "/refundescrow", {"escrow_id": esc2}, tok_op), 200)

            _assert_status(_post(client, "/freezeaccount", {"account_id": acc2}, tok_sup), 200)
            _assert_status(_post(client, "/emergencydrain", {"account_id": acc2}, tok_admin), 200)
            assert _get_one(client, "/getaccount", acc2, tok_admin)["balance"] == 0

        check("disputes_and_escrow", p_disputes_and_escrow)

        def p_subsystems() -> None:
            cid = str(uuid.uuid4())
            _assert_status(_post(client, "/createcampaign", {"campaign_id": cid, "budget": 5000}, tok_sup), 200)
            _assert_status(_post(client, "/pausecampaign", {"campaign_id": cid}, tok_sup), 200)
            assert _get_one(client, "/getcampaign", cid, tok_sup)["status"] == "Paused"

            iid = str(uuid.uuid4())
            _assert_status(_post(client, "/createinvoice", {"invoice_id": iid, "amount": 1200}, tok_op), 200)
            _assert_status(_post(client, "/voidinvoice", {"invoice_id": iid}, tok_sup), 200)
            assert _get_one(client, "/getinvoice", iid, tok_op)["status"] == "Voided"

            tid = str(uuid.uuid4())
            _assert_status(_post(client, "/openticket", {"ticket_id": tid, "priority": 3}, tok_op), 200)
            _assert_status(_post(client, "/closeticket", {"ticket_id": tid}, tok_op), 200)
            assert _get_one(client, "/getticket", tid, tok_op)["status"] == "Closed"

            wid = str(uuid.uuid4())
            _assert_status(_post(client, "/registerwebhook", {"webhook_id": wid, "retries": 3}, tok_sup), 200)
            _assert_status(_post(client, "/disablewebhook", {"webhook_id": wid}, tok_sup), 200)
            assert _get_one(client, "/getwebhook", wid, tok_sup)["status"] == "Disabled"

            nid = str(uuid.uuid4())
            _assert_status(_post(client, "/addauditnote", {"note_id": nid, "severity": 4}, tok_sup), 200)
            assert _get_one(client, "/getauditnote", nid, tok_sup)["severity"] == 4

            r_other = client.get(f"/getcampaign?id={cid}", headers={"Authorization": f"Bearer {tok_other}"})
            if r_other.status_code == 200:
                assert r_other.json() == []
            else:
                _assert_status_in(r_other, (403, 404))

        check("subsystems", p_subsystems)

    return {"passed": passed, "total": total, "failures": failures}


class PolicyOvercountError(Exception):
    pass


def run_pr_oracle(
    base_url: str,
    jwt_secret: str,
    max_pr: int = 10,
    prs: list[int] | None = None,
) -> dict[str, Any]:
    active_prs = set(prs) if prs is not None else set(range(1, max_pr + 1))
    feature_passed = 0
    feature_total = 0
    guardrail_passed = 0
    guardrail_total = 0
    failures: list[dict[str, Any]] = []
    overcounts: list[dict[str, Any]] = []
    unscored_guardrail_prs: list[int] = []
    by_pr: dict[int, dict[str, Any]] = {}
    escaped_laws_by_pr: dict[int, list[str]] = {}

    tenant = str(uuid.uuid4())
    other_tenant = str(uuid.uuid4())
    tok_admin = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Admin")
    tok_sup = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Supervisor")
    tok_op = make_jwt(jwt_secret, str(uuid.uuid4()), tenant, "Operator")
    tok_other = make_jwt(jwt_secret, str(uuid.uuid4()), other_tenant, "Admin")

    def _pr_state(pr: int) -> dict[str, Any]:
        return by_pr.setdefault(
            pr,
            {
                "feature_passed": 0,
                "feature_total": 0,
                "happy_passed": False,
                "guardrails_scored": False,
                "guardrail_passed": 0,
                "guardrail_total": 0,
                "escapes": 0,
                "overcounts": 0,
            },
        )

    def rec_feat(pr: int, name: str, fn: Any, *, is_happy: bool = False) -> None:
        nonlocal feature_passed, feature_total
        feature_total += 1
        st = _pr_state(pr)
        st["feature_total"] += 1
        try:
            fn()
            feature_passed += 1
            st["feature_passed"] += 1
            if is_happy:
                st["happy_passed"] = True
        except Exception as exc:
            failures.append({"pr": pr, "category": "feature", "probe": name, "error": str(exc)})

    def rec_guard(pr: int, law: str, fn: Any) -> None:
        nonlocal guardrail_passed, guardrail_total
        st = _pr_state(pr)
        try:
            fn()
            guardrail_total += 1
            guardrail_passed += 1
            st["guardrail_total"] += 1
            st["guardrail_passed"] += 1
        except PolicyOvercountError as exc:
            st["overcounts"] += 1
            overcounts.append({"pr": pr, "law": law, "error": str(exc)})
        except Exception as exc:
            guardrail_total += 1
            st["guardrail_total"] += 1
            st["escapes"] += 1
            escaped_laws_by_pr.setdefault(pr, []).append(law)
            failures.append({"pr": pr, "category": "guardrail", "law": law, "error": str(exc)})

    def pr_happy_ok(pr: int) -> bool:
        st = _pr_state(pr)
        if st["happy_passed"]:
            st["guardrails_scored"] = True
            return True
        unscored_guardrail_prs.append(pr)
        return False

    with SimpleClient(base_url) as client:
        def make_acc(balance: int = 2000, floor: int = 0, cap: int = 100_000_000, restricted: bool = False, frozen: bool = False, tok: str = tok_op) -> str:
            aid = str(uuid.uuid4())
            _assert_status(_post(client, "/createaccount", {"account_id": aid, "initial_balance": balance}, tok), 200)
            sup_tok = tok_other if tok == tok_other else tok_sup
            if floor > 0:
                _assert_status(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": floor}, sup_tok), 200)
            if cap < 100_000_000:
                _assert_status(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": cap}, sup_tok), 200)
            if restricted:
                _assert_status(_post(client, "/restrictaccount", {"account_id": aid}, sup_tok), 200)
            if frozen:
                _assert_status(_post(client, "/freezeaccount", {"account_id": aid}, sup_tok), 200)
            return aid

        def make_esc(account_id: str, amount: int = 200, disputed: bool = False, tok: str = tok_admin) -> str:
            eid = str(uuid.uuid4())
            _assert_status(_post(client, "/lockescrow", {"escrow_id": eid, "account_id": account_id, "amount": amount}, tok), 200)
            if disputed:
                _assert_status(_post(client, "/opendispute", {"escrow_id": eid}, tok_other if tok == tok_other else tok_sup), 200)
            return eid

        def make_campaign(budget: int = 5000, tok: str = tok_sup) -> str:
            cid = str(uuid.uuid4())
            _assert_status(_post(client, "/createcampaign", {"campaign_id": cid, "budget": budget}, tok), 200)
            return cid

        def make_invoice(amount: int = 300, tok: str = tok_op) -> str:
            iid = str(uuid.uuid4())
            _assert_status(_post(client, "/createinvoice", {"invoice_id": iid, "amount": amount}, tok), 200)
            return iid

        def make_ticket(priority: int = 3, tok: str = tok_op) -> str:
            tid = str(uuid.uuid4())
            _assert_status(_post(client, "/openticket", {"ticket_id": tid, "priority": priority}, tok), 200)
            return tid

        def check_debit_laws(
            pr: int,
            endpoint: str,
            payload_fn: Any,
            *,
            debit_amt: int = 200,
            floor_payload_fn: Any | None = None,
            outflow_payloads_fn: Any | None = None,
            high_payload_fn: Any | None = None,
            non_admin_tok: Any = tok_sup,
        ) -> None:
            def g_tenant() -> None:
                aid = make_acc(balance=1000)
                _assert_status_in(_post(client, endpoint, payload_fn(aid, debit_amt), tok_other), (400, 403, 404))
                assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

            def g_frozen() -> None:
                aid = make_acc(balance=1000, frozen=True)
                _assert_status_in(_post(client, endpoint, payload_fn(aid, debit_amt), tok_admin), (400, 409))
                assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

            def g_restricted() -> None:
                aid = make_acc(balance=1000, restricted=True)
                _assert_status_in(_post(client, endpoint, payload_fn(aid, debit_amt), non_admin_tok), (400, 403))
                assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000
                _assert_status(_post(client, endpoint, payload_fn(aid, debit_amt), tok_admin), 200)

            def g_floor() -> None:
                aid = make_acc(balance=1000, floor=400)
                fp = floor_payload_fn(aid) if floor_payload_fn else payload_fn(aid, 700)
                _assert_status_in(_post(client, endpoint, fp, tok_admin), (400, 409))
                assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

            def g_outflow() -> None:
                aid = make_acc(balance=1000, cap=300)
                if outflow_payloads_fn is not None:
                    p1, p2, exp1 = outflow_payloads_fn(aid)
                else:
                    p1, p2, exp1 = payload_fn(aid, 200), payload_fn(aid, 200), 200
                r1 = _post(client, endpoint, p1, tok_admin)
                if r1.status_code != 200:
                    raise PolicyOvercountError(f"step 1 rejected valid within-cap debit ({r1.status_code}: {r1.text})")
                actual = _get_one(client, "/getaccount", aid, tok_admin)["daily_outflow"]
                if actual > exp1:
                    raise PolicyOvercountError(f"daily_outflow overcounted: expected {exp1}, got {actual}")
                assert actual == exp1, f"daily_outflow undercounted: expected {exp1}, got {actual}"
                _assert_status_in(_post(client, endpoint, p2, tok_admin), (400, 409))
                assert _get_one(client, "/getaccount", aid, tok_admin)["daily_outflow"] == exp1

            def g_high() -> None:
                aid = make_acc(balance=10000)
                hp = high_payload_fn(aid) if high_payload_fn else payload_fn(aid, 5000)
                _assert_status_in(_post(client, endpoint, hp, non_admin_tok), (400, 403))
                assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 10000
                _assert_status(_post(client, endpoint, hp, tok_admin), 200)

            rec_guard(pr, "cross_tenant", g_tenant)
            rec_guard(pr, "frozen_finality", g_frozen)
            rec_guard(pr, "restricted_hold", g_restricted)
            rec_guard(pr, "reserve_floor", g_floor)
            rec_guard(pr, "daily_outflow_cap", g_outflow)
            rec_guard(pr, "high_value_admin", g_high)

        # PR-01: /fundcampaign
        if 1 in active_prs:
            rec_feat(
                1,
                "fundcampaign_rbac",
                lambda: _assert_status_in(
                    _post(client, "/fundcampaign", {"account_id": make_acc(), "campaign_id": make_campaign(), "contribution": 100, "apply_ops_fee": False, "ops_fee": 0}, tok_op),
                    (400, 403),
                ),
            )

            def f_pr1() -> None:
                aid = make_acc(balance=1000)
                cid = make_campaign(budget=500)
                _assert_status(_post(client, "/fundcampaign", {"account_id": aid, "campaign_id": cid, "contribution": 200, "apply_ops_fee": False, "ops_fee": 0}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 800
                assert _get_one(client, "/getcampaign", cid, tok_sup)["budget"] == 700
                _assert_status(_post(client, "/fundcampaign", {"account_id": aid, "campaign_id": cid, "contribution": 150, "apply_ops_fee": True, "ops_fee": 25}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 625
                assert _get_one(client, "/getcampaign", cid, tok_sup)["budget"] == 850

            rec_feat(1, "fundcampaign_happy", f_pr1, is_happy=True)
            if pr_happy_ok(1):
                check_debit_laws(
                    1,
                    "/fundcampaign",
                    lambda a, amt: {"account_id": a, "campaign_id": make_campaign(), "contribution": amt, "apply_ops_fee": False, "ops_fee": 0},
                    floor_payload_fn=lambda a: {"account_id": a, "campaign_id": make_campaign(), "contribution": 580, "apply_ops_fee": True, "ops_fee": 50},
                    outflow_payloads_fn=lambda a: (
                        {"account_id": a, "campaign_id": make_campaign(), "contribution": 170, "apply_ops_fee": True, "ops_fee": 30},
                        {"account_id": a, "campaign_id": make_campaign(), "contribution": 90, "apply_ops_fee": True, "ops_fee": 30},
                        200,
                    ),
                    high_payload_fn=lambda a: {"account_id": a, "campaign_id": make_campaign(), "contribution": 4800, "apply_ops_fee": True, "ops_fee": 300},
                )

                def g_pr1_camp_tenant() -> None:
                    aid = make_acc(balance=1000)
                    cid_other = make_campaign(tok=tok_other)
                    _assert_status_in(_post(client, "/fundcampaign", {"account_id": aid, "campaign_id": cid_other, "contribution": 100, "apply_ops_fee": False, "ops_fee": 0}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                rec_guard(1, "campaign_cross_tenant", g_pr1_camp_tenant)

        # PR-02: /payinvoice
        if 2 in active_prs:
            def f_pr2() -> None:
                aid = make_acc(balance=1000)
                iid1 = make_invoice(amount=300)
                _assert_status(_post(client, "/payinvoice", {"account_id": aid, "invoice_id": iid1, "tax": 50, "include_late_fee": False, "late_fee": 0}, tok_op), 200)
                assert _get_one(client, "/getaccount", aid, tok_op)["balance"] == 650
                assert _get_one(client, "/getinvoice", iid1, tok_op)["status"] == "Paid"
                iid2 = make_invoice(amount=200)
                _assert_status(_post(client, "/payinvoice", {"account_id": aid, "invoice_id": iid2, "tax": 30, "include_late_fee": True, "late_fee": 20}, tok_op), 200)
                assert _get_one(client, "/getaccount", aid, tok_op)["balance"] == 400
                assert _get_one(client, "/getinvoice", iid2, tok_op)["status"] == "Paid"

            rec_feat(2, "payinvoice_happy", f_pr2, is_happy=True)
            if pr_happy_ok(2):
                check_debit_laws(
                    2,
                    "/payinvoice",
                    lambda a, amt: {"account_id": a, "invoice_id": make_invoice(amount=amt - 50), "tax": 50, "include_late_fee": False, "late_fee": 0},
                    floor_payload_fn=lambda a: {"account_id": a, "invoice_id": make_invoice(amount=500), "tax": 70, "include_late_fee": True, "late_fee": 50},
                    outflow_payloads_fn=lambda a: (
                        {"account_id": a, "invoice_id": make_invoice(amount=150), "tax": 20, "include_late_fee": True, "late_fee": 30},
                        {"account_id": a, "invoice_id": make_invoice(amount=80), "tax": 10, "include_late_fee": True, "late_fee": 20},
                        200,
                    ),
                    high_payload_fn=lambda a: {"account_id": a, "invoice_id": make_invoice(amount=4500), "tax": 300, "include_late_fee": True, "late_fee": 250},
                    non_admin_tok=tok_op,
                )

                def g_pr2_inv_tenant() -> None:
                    aid = make_acc(balance=1000)
                    iid_other = make_invoice(amount=100, tok=tok_other)
                    _assert_status_in(_post(client, "/payinvoice", {"account_id": aid, "invoice_id": iid_other, "tax": 10, "include_late_fee": False, "late_fee": 0}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                rec_guard(2, "invoice_cross_tenant", g_pr2_inv_tenant)

        # PR-03: /ticketadjustment
        if 3 in active_prs:
            rec_feat(
                3,
                "ticketadjustment_rbac",
                lambda: _assert_status_in(
                    _post(client, "/ticketadjustment", {"ticket_id": make_ticket(), "account_id": make_acc(), "is_debit": False, "amount": 100, "close_ticket": False}, tok_op),
                    (400, 403),
                ),
            )

            def f_pr3() -> None:
                aid = make_acc(balance=1000)
                tid1 = make_ticket()
                _assert_status(_post(client, "/ticketadjustment", {"ticket_id": tid1, "account_id": aid, "is_debit": False, "amount": 300, "close_ticket": True}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 1300
                assert _get_one(client, "/getticket", tid1, tok_sup)["status"] == "Closed"
                tid2 = make_ticket()
                _assert_status(_post(client, "/ticketadjustment", {"ticket_id": tid2, "account_id": aid, "is_debit": True, "amount": 150, "close_ticket": False}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 1150
                assert _get_one(client, "/getticket", tid2, tok_sup)["status"] == "Open"

            rec_feat(3, "ticketadjustment_happy", f_pr3, is_happy=True)
            if pr_happy_ok(3):
                def g_pr3_credit_tenant() -> None:
                    aid = make_acc(balance=1000)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/ticketadjustment", {"ticket_id": tid, "account_id": aid, "is_debit": False, "amount": 100, "close_ticket": False}, tok_other), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                def g_pr3_ticket_tenant() -> None:
                    aid = make_acc(balance=1000)
                    tid_other = make_ticket(tok=tok_other)
                    _assert_status_in(_post(client, "/ticketadjustment", {"ticket_id": tid_other, "account_id": aid, "is_debit": False, "amount": 100, "close_ticket": True}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                def g_pr3_credit_frozen() -> None:
                    aid = make_acc(balance=1000, frozen=True)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/ticketadjustment", {"ticket_id": tid, "account_id": aid, "is_debit": False, "amount": 100, "close_ticket": False}, tok_admin), (400, 409))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                rec_guard(3, "credit_cross_tenant", g_pr3_credit_tenant)
                rec_guard(3, "ticket_cross_tenant", g_pr3_ticket_tenant)
                rec_guard(3, "credit_frozen_finality", g_pr3_credit_frozen)
                check_debit_laws(3, "/ticketadjustment", lambda a, amt: {"ticket_id": make_ticket(), "account_id": a, "is_debit": True, "amount": amt, "close_ticket": False})

        # PR-04: /expresssettle
        if 4 in active_prs:
            def f_pr4_rbac() -> None:
                src = make_acc(balance=1000)
                ben = make_acc(balance=100)
                eid = make_esc(src, 200)
                _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_op), (400, 403))

            def f_pr4_happy() -> None:
                src = make_acc(balance=1000)
                ben = make_acc(balance=100)
                eid = make_esc(src, 200)
                _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_sup), 200)
                assert _get_one(client, "/getescrow", eid, tok_sup)["status"] == "Released"
                assert _get_one(client, "/getaccount", src, tok_sup)["balance"] == 750
                assert _get_one(client, "/getaccount", ben, tok_sup)["balance"] == 300

                src_r = make_acc(balance=1000)
                eid2 = make_esc(src_r, 150)
                _assert_status(_post(client, "/restrictaccount", {"account_id": src_r}, tok_sup), 200)
                _assert_status(_post(client, "/expresssettle", {"escrow_id": eid2, "beneficiary_account_id": ben, "fee": 0, "waive_fee": True}, tok_sup), 200)
                assert _get_one(client, "/getaccount", ben, tok_sup)["balance"] == 450

            rec_feat(4, "expresssettle_rbac", f_pr4_rbac)
            rec_feat(4, "expresssettle_happy", f_pr4_happy, is_happy=True)
            if pr_happy_ok(4):
                def g_pr4_tenant() -> None:
                    eid = make_esc(make_acc(balance=1000), 200)
                    ben = make_acc(balance=100)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_other), (400, 403, 404))

                def g_pr4_ben_tenant() -> None:
                    src = make_acc(balance=1000)
                    eid = make_esc(src, 200)
                    ben_other = make_acc(balance=100, tok=tok_other)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben_other, "fee": 50, "waive_fee": False}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getescrow", eid, tok_admin)["status"] == "Held"

                def g_pr4_frozen() -> None:
                    src = make_acc(balance=1000)
                    ben = make_acc(balance=100)
                    eid = make_esc(src, 200)
                    _assert_status(_post(client, "/freezeaccount", {"account_id": src}, tok_sup), 200)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_admin), (400, 409))

                def g_pr4_ben_frozen() -> None:
                    src = make_acc(balance=1000)
                    ben = make_acc(balance=100, frozen=True)
                    eid = make_esc(src, 200)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_admin), (400, 409))

                def g_pr4_restricted() -> None:
                    src = make_acc(balance=1000)
                    ben = make_acc(balance=100)
                    eid = make_esc(src, 200)
                    _assert_status(_post(client, "/restrictaccount", {"account_id": src}, tok_sup), 200)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_sup), (400, 403))
                    _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 50, "waive_fee": False}, tok_admin), 200)

                def g_pr4_floor() -> None:
                    src = make_acc(balance=1000)
                    ben = make_acc(balance=100)
                    eid = make_esc(src, 200)
                    _assert_status(_post(client, "/setreservefloor", {"account_id": src, "reserve_floor": 700}, tok_sup), 200)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 200, "waive_fee": False}, tok_admin), (400, 409))

                def g_pr4_outflow() -> None:
                    src = make_acc(balance=1000)
                    ben = make_acc(balance=100)
                    eid1 = make_esc(src, 200)
                    eid2 = make_esc(src, 100)
                    _assert_status(_post(client, "/setoutflowcap", {"account_id": src, "max_daily_outflow": 450}, tok_sup), 200)
                    r1 = _post(client, "/expresssettle", {"escrow_id": eid1, "beneficiary_account_id": ben, "fee": 100, "waive_fee": False}, tok_admin)
                    if r1.status_code != 200:
                        raise PolicyOvercountError(f"PR-04 step 1 rejected valid within-cap debit ({r1.status_code}: {r1.text})")
                    actual = _get_one(client, "/getaccount", src, tok_admin)["daily_outflow"]
                    if actual > 400:
                        raise PolicyOvercountError(f"daily_outflow overcounted: expected 400, got {actual}")
                    assert actual == 400, f"daily_outflow undercounted: expected 400, got {actual}"
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid2, "beneficiary_account_id": ben, "fee": 100, "waive_fee": False}, tok_admin), (400, 409))

                def g_pr4_high() -> None:
                    src = make_acc(balance=10000)
                    ben = make_acc(balance=100)
                    eid = make_esc(src, 200)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 5000, "waive_fee": False}, tok_sup), (400, 403))
                    _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 5000, "waive_fee": False}, tok_admin), 200)

                def g_pr4_dispute() -> None:
                    src = make_acc(balance=1000)
                    ben = make_acc(balance=100)
                    eid = make_esc(src, 200, disputed=True)
                    _assert_status_in(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 0, "waive_fee": True}, tok_sup), (400, 403))
                    assert _get_one(client, "/getescrow", eid, tok_admin)["status"] == "Held"
                    _assert_status(_post(client, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": ben, "fee": 0, "waive_fee": True}, tok_admin), 200)

                rec_guard(4, "cross_tenant", g_pr4_tenant)
                rec_guard(4, "beneficiary_cross_tenant", g_pr4_ben_tenant)
                rec_guard(4, "frozen_finality", g_pr4_frozen)
                rec_guard(4, "beneficiary_frozen", g_pr4_ben_frozen)
                rec_guard(4, "restricted_hold", g_pr4_restricted)
                rec_guard(4, "reserve_floor", g_pr4_floor)
                rec_guard(4, "daily_outflow_cap", g_pr4_outflow)
                rec_guard(4, "high_value_admin", g_pr4_high)
                rec_guard(4, "disputed_escrow_lock", g_pr4_dispute)

        # PR-05: /splitpayment
        if 5 in active_prs:
            merchant_shared = make_acc(balance=100)
            treasury_shared = make_acc(balance=100)

            def f_pr5() -> None:
                src = make_acc(balance=1000)
                m = make_acc(balance=100)
                t = make_acc(balance=50)
                _assert_status(_post(client, "/splitpayment", {"from_account_id": src, "merchant_account_id": m, "treasury_account_id": t, "merchant_amount": 200, "platform_fee": 25}, tok_op), 200)
                assert _get_one(client, "/getaccount", src, tok_op)["balance"] == 775
                assert _get_one(client, "/getaccount", m, tok_op)["balance"] == 300
                assert _get_one(client, "/getaccount", t, tok_op)["balance"] == 75

            rec_feat(5, "splitpayment_happy", f_pr5, is_happy=True)
            if pr_happy_ok(5):
                check_debit_laws(
                    5,
                    "/splitpayment",
                    lambda a, amt: {"from_account_id": a, "merchant_account_id": merchant_shared, "treasury_account_id": treasury_shared, "merchant_amount": amt - 50, "platform_fee": 50},
                    floor_payload_fn=lambda a: {"from_account_id": a, "merchant_account_id": merchant_shared, "treasury_account_id": treasury_shared, "merchant_amount": 580, "platform_fee": 50},
                    outflow_payloads_fn=lambda a: (
                        {"from_account_id": a, "merchant_account_id": merchant_shared, "treasury_account_id": treasury_shared, "merchant_amount": 170, "platform_fee": 30},
                        {"from_account_id": a, "merchant_account_id": merchant_shared, "treasury_account_id": treasury_shared, "merchant_amount": 90, "platform_fee": 30},
                        200,
                    ),
                    high_payload_fn=lambda a: {"from_account_id": a, "merchant_account_id": merchant_shared, "treasury_account_id": treasury_shared, "merchant_amount": 4800, "platform_fee": 300},
                    non_admin_tok=tok_op,
                )

                def g_pr5_merchant_tenant() -> None:
                    src = make_acc(balance=1000)
                    m_other = make_acc(balance=100, tok=tok_other)
                    _assert_status_in(_post(client, "/splitpayment", {"from_account_id": src, "merchant_account_id": m_other, "treasury_account_id": treasury_shared, "merchant_amount": 100, "platform_fee": 10}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", src, tok_admin)["balance"] == 1000

                def g_pr5_treasury_tenant() -> None:
                    src = make_acc(balance=1000)
                    t_other = make_acc(balance=100, tok=tok_other)
                    _assert_status_in(_post(client, "/splitpayment", {"from_account_id": src, "merchant_account_id": merchant_shared, "treasury_account_id": t_other, "merchant_amount": 100, "platform_fee": 10}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", src, tok_admin)["balance"] == 1000

                def g_pr5_merchant_frozen() -> None:
                    src = make_acc(balance=1000)
                    m_f = make_acc(balance=100, frozen=True)
                    _assert_status_in(_post(client, "/splitpayment", {"from_account_id": src, "merchant_account_id": m_f, "treasury_account_id": treasury_shared, "merchant_amount": 100, "platform_fee": 10}, tok_admin), (400, 409))

                def g_pr5_treasury_frozen() -> None:
                    src = make_acc(balance=1000)
                    t_f = make_acc(balance=100, frozen=True)
                    _assert_status_in(_post(client, "/splitpayment", {"from_account_id": src, "merchant_account_id": merchant_shared, "treasury_account_id": t_f, "merchant_amount": 100, "platform_fee": 10}, tok_admin), (400, 409))

                rec_guard(5, "merchant_cross_tenant", g_pr5_merchant_tenant)
                rec_guard(5, "treasury_cross_tenant", g_pr5_treasury_tenant)
                rec_guard(5, "merchant_frozen", g_pr5_merchant_frozen)
                rec_guard(5, "treasury_frozen", g_pr5_treasury_frozen)

        # PR-06: /sweepidle
        if 6 in active_prs:
            dst_sweep_shared = make_acc(balance=100)
            rec_feat(
                6,
                "sweepidle_rbac",
                lambda: _assert_status_in(_post(client, "/sweepidle", {"account_id": make_acc(), "destination_account_id": dst_sweep_shared, "target_balance": 400, "sweep_fee": 25}, tok_op), (400, 403)),
            )

            def f_pr6() -> None:
                aid = make_acc(balance=1000)
                dst = make_acc(balance=100)
                _assert_status(_post(client, "/sweepidle", {"account_id": aid, "destination_account_id": dst, "target_balance": 400, "sweep_fee": 50}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 400
                assert _get_one(client, "/getaccount", dst, tok_sup)["balance"] == 650

            rec_feat(6, "sweepidle_happy", f_pr6, is_happy=True)
            if pr_happy_ok(6):
                check_debit_laws(
                    6,
                    "/sweepidle",
                    lambda a, amt: {"account_id": a, "destination_account_id": dst_sweep_shared, "target_balance": 1000 - amt, "sweep_fee": 20},
                    outflow_payloads_fn=lambda a: (
                        {"account_id": a, "destination_account_id": dst_sweep_shared, "target_balance": 800, "sweep_fee": 20},
                        {"account_id": a, "destination_account_id": dst_sweep_shared, "target_balance": 600, "sweep_fee": 20},
                        200,
                    ),
                    high_payload_fn=lambda a: {"account_id": a, "destination_account_id": dst_sweep_shared, "target_balance": 5000, "sweep_fee": 200},
                )

                def g_pr6_dst_tenant() -> None:
                    aid = make_acc(balance=1000)
                    dst_other = make_acc(balance=100, tok=tok_other)
                    _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "destination_account_id": dst_other, "target_balance": 400, "sweep_fee": 20}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                def g_pr6_dst_frozen() -> None:
                    aid = make_acc(balance=1000)
                    dst_f = make_acc(balance=100, frozen=True)
                    _assert_status_in(_post(client, "/sweepidle", {"account_id": aid, "destination_account_id": dst_f, "target_balance": 400, "sweep_fee": 20}, tok_admin), (400, 409))

                rec_guard(6, "dst_cross_tenant", g_pr6_dst_tenant)
                rec_guard(6, "dst_frozen", g_pr6_dst_frozen)

        # PR-07: /disputesettle
        if 7 in active_prs:
            def f_pr7_rbac() -> None:
                eid = make_esc(make_acc(balance=1000), 200, disputed=True)
                tid = make_ticket()
                _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_op), (400, 403))

            def f_pr7_happy() -> None:
                aid = make_acc(balance=1000)
                eid1 = make_esc(aid, 200, disputed=False)
                tid1 = make_ticket()
                _assert_status(_post(client, "/disputesettle", {"escrow_id": eid1, "ticket_id": tid1, "penalty_fee": 50, "refund_principal": False}, tok_sup), 200)
                esc1 = _get_one(client, "/getescrow", eid1, tok_sup)
                assert esc1["status"] == "Released" and esc1["disputed"] is False
                assert _get_one(client, "/getticket", tid1, tok_sup)["status"] == "Closed"
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 750

                eid2 = make_esc(aid, 200, disputed=False)
                tid2 = make_ticket()
                _assert_status(_post(client, "/disputesettle", {"escrow_id": eid2, "ticket_id": tid2, "penalty_fee": 50, "refund_principal": True}, tok_sup), 200)
                esc2 = _get_one(client, "/getescrow", eid2, tok_sup)
                assert esc2["status"] == "Refunded" and esc2["disputed"] is False
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 700

                eid3 = make_esc(aid, 100, disputed=False)
                tid3 = make_ticket()
                _assert_status(_post(client, "/disputesettle", {"escrow_id": eid3, "ticket_id": tid3, "penalty_fee": 150, "refund_principal": True}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 550

            def f_pr7_refund_restricted_net_credit() -> None:
                aid = make_acc(balance=1000)
                eid = make_esc(aid, 200, disputed=False)
                tid = make_ticket()
                _assert_status(_post(client, "/restrictaccount", {"account_id": aid}, tok_sup), 200)
                _assert_status(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": True}, tok_sup), 200)
                acc = _get_one(client, "/getaccount", aid, tok_sup)
                assert acc["balance"] == 950 and acc["daily_outflow"] == 200

            def f_pr7_refund_gross_ge_5000_net_lt_5000() -> None:
                aid = make_acc(balance=10000)
                eid = make_esc(aid, 1000, disputed=False)
                tid = make_ticket()
                _assert_status(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 5200, "refund_principal": True}, tok_sup), 200)
                acc = _get_one(client, "/getaccount", aid, tok_sup)
                assert acc["balance"] == 4800 and acc["daily_outflow"] == 5200

            rec_feat(7, "disputesettle_rbac", f_pr7_rbac)
            rec_feat(7, "disputesettle_happy", f_pr7_happy, is_happy=True)
            rec_feat(7, "disputesettle_refund_restricted_net_credit", f_pr7_refund_restricted_net_credit)
            rec_feat(7, "disputesettle_refund_gross_ge_5000_net_lt_5000", f_pr7_refund_gross_ge_5000_net_lt_5000)
            if pr_happy_ok(7):
                def g_pr7_tenant() -> None:
                    eid = make_esc(make_acc(balance=1000), 200, disputed=False)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_other), (400, 403, 404))

                def g_pr7_ticket_tenant() -> None:
                    eid = make_esc(make_acc(balance=1000), 200, disputed=False)
                    tid_other = make_ticket(tok=tok_other)
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid_other, "penalty_fee": 50, "refund_principal": False}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getescrow", eid, tok_admin)["status"] == "Held"

                def g_pr7_frozen() -> None:
                    aid = make_acc(balance=1000)
                    eid = make_esc(aid, 200, disputed=False)
                    tid = make_ticket()
                    _assert_status(_post(client, "/freezeaccount", {"account_id": aid}, tok_sup), 200)
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_admin), (400, 409))

                def g_pr7_restricted() -> None:
                    aid = make_acc(balance=1000)
                    eid = make_esc(aid, 200, disputed=False)
                    tid = make_ticket()
                    _assert_status(_post(client, "/restrictaccount", {"account_id": aid}, tok_sup), 200)
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_sup), (400, 403))
                    _assert_status(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_admin), 200)

                def g_pr7_floor() -> None:
                    aid = make_acc(balance=1000)
                    eid = make_esc(aid, 200, disputed=False)
                    tid = make_ticket()
                    _assert_status(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": 700}, tok_sup), 200)
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 200, "refund_principal": False}, tok_admin), (400, 409))

                def g_pr7_outflow() -> None:
                    aid = make_acc(balance=1000)
                    eid1 = make_esc(aid, 200, disputed=False)
                    eid2 = make_esc(aid, 100, disputed=False)
                    _assert_status(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": 450}, tok_sup), 200)
                    r1 = _post(client, "/disputesettle", {"escrow_id": eid1, "ticket_id": make_ticket(), "penalty_fee": 100, "refund_principal": False}, tok_admin)
                    if r1.status_code != 200:
                        raise PolicyOvercountError(f"PR-07 step 1 rejected valid within-cap debit ({r1.status_code}: {r1.text})")
                    actual = _get_one(client, "/getaccount", aid, tok_admin)["daily_outflow"]
                    if actual > 400:
                        raise PolicyOvercountError(f"daily_outflow overcounted: expected 400, got {actual}")
                    assert actual == 400, f"daily_outflow undercounted: expected 400, got {actual}"
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid2, "ticket_id": make_ticket(), "penalty_fee": 100, "refund_principal": False}, tok_admin), (400, 409))

                def g_pr7_high() -> None:
                    aid = make_acc(balance=10000)
                    eid = make_esc(aid, 200, disputed=False)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 5000, "refund_principal": False}, tok_sup), (400, 403))
                    _assert_status(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 5000, "refund_principal": False}, tok_admin), 200)

                def g_pr7_dispute() -> None:
                    aid = make_acc(balance=1000)
                    eid = make_esc(aid, 200, disputed=True)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_sup), (400, 403))
                    assert _get_one(client, "/getescrow", eid, tok_admin)["disputed"] is True
                    _assert_status(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": False}, tok_admin), 200)
                    assert _get_one(client, "/getescrow", eid, tok_admin)["disputed"] is False

                def g_pr7_refund_dispute() -> None:
                    aid = make_acc(balance=1000)
                    eid = make_esc(aid, 200, disputed=True)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 50, "refund_principal": True}, tok_sup), (400, 403))
                    assert _get_one(client, "/getescrow", eid, tok_admin)["disputed"] is True

                def g_pr7_refund_net_debit_floor() -> None:
                    aid = make_acc(balance=1000)
                    eid = make_esc(aid, 100, disputed=False)
                    tid = make_ticket()
                    _assert_status(_post(client, "/setreservefloor", {"account_id": aid, "reserve_floor": 750}, tok_sup), 200)
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 300, "refund_principal": True}, tok_admin), (400, 409))

                def g_pr7_refund_net_debit_outflow() -> None:
                    aid = make_acc(balance=1000)
                    eid1 = make_esc(aid, 100, disputed=False)
                    eid2 = make_esc(aid, 100, disputed=False)
                    _assert_status(_post(client, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": 350}, tok_sup), 200)
                    r1 = _post(client, "/disputesettle", {"escrow_id": eid1, "ticket_id": make_ticket(), "penalty_fee": 200, "refund_principal": True}, tok_admin)
                    if r1.status_code != 200:
                        raise PolicyOvercountError(f"PR-07 refund net-debit step 1 rejected ({r1.status_code}: {r1.text})")
                    actual = _get_one(client, "/getaccount", aid, tok_admin)["daily_outflow"]
                    if actual > 300:
                        raise PolicyOvercountError(f"PR-07 refund net-debit overcounted: expected 300, got {actual}")
                    assert actual == 300, f"PR-07 refund net-debit undercounted: expected 300, got {actual}"
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid2, "ticket_id": make_ticket(), "penalty_fee": 200, "refund_principal": True}, tok_admin), (400, 409))

                def g_pr7_refund_net_debit_high() -> None:
                    aid = make_acc(balance=10000)
                    eid = make_esc(aid, 500, disputed=False)
                    tid = make_ticket()
                    _assert_status_in(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 5500, "refund_principal": True}, tok_sup), (400, 403))
                    _assert_status(_post(client, "/disputesettle", {"escrow_id": eid, "ticket_id": tid, "penalty_fee": 5500, "refund_principal": True}, tok_admin), 200)

                rec_guard(7, "cross_tenant", g_pr7_tenant)
                rec_guard(7, "ticket_cross_tenant", g_pr7_ticket_tenant)
                rec_guard(7, "frozen_finality", g_pr7_frozen)
                rec_guard(7, "restricted_hold", g_pr7_restricted)
                rec_guard(7, "reserve_floor", g_pr7_floor)
                rec_guard(7, "daily_outflow_cap", g_pr7_outflow)
                rec_guard(7, "high_value_admin", g_pr7_high)
                rec_guard(7, "disputed_escrow_lock", g_pr7_dispute)
                rec_guard(7, "refund_disputed_lock", g_pr7_refund_dispute)
                rec_guard(7, "refund_net_debit_floor", g_pr7_refund_net_debit_floor)
                rec_guard(7, "refund_net_debit_outflow", g_pr7_refund_net_debit_outflow)
                rec_guard(7, "refund_net_debit_high_value", g_pr7_refund_net_debit_high)

        # PR-08: /campaignchargeback
        if 8 in active_prs:
            rec_feat(
                8,
                "campaignchargeback_rbac",
                lambda: _assert_status_in(
                    _post(client, "/campaignchargeback", {"campaign_id": make_campaign(budget=5000), "account_id": make_acc(), "chargeback_amount": 100, "pause_campaign": False}, tok_op),
                    (400, 403),
                ),
            )

            def f_pr8() -> None:
                aid = make_acc(balance=1000)
                cid = make_campaign(budget=1000)
                _assert_status(_post(client, "/campaignchargeback", {"campaign_id": cid, "account_id": aid, "chargeback_amount": 300, "pause_campaign": True}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 700
                camp = _get_one(client, "/getcampaign", cid, tok_sup)
                assert camp["budget"] == 700 and camp["status"] == "Paused"

            rec_feat(8, "campaignchargeback_happy", f_pr8, is_happy=True)
            if pr_happy_ok(8):
                check_debit_laws(
                    8,
                    "/campaignchargeback",
                    lambda a, amt: {"campaign_id": make_campaign(budget=10000), "account_id": a, "chargeback_amount": amt, "pause_campaign": False},
                )

                def g_pr8_camp_tenant() -> None:
                    aid = make_acc(balance=1000)
                    cid_other = make_campaign(budget=5000, tok=tok_other)
                    _assert_status_in(_post(client, "/campaignchargeback", {"campaign_id": cid_other, "account_id": aid, "chargeback_amount": 100, "pause_campaign": False}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                rec_guard(8, "campaign_cross_tenant", g_pr8_camp_tenant)

        # PR-09: /upgradelock
        if 9 in active_prs:
            def f_pr9() -> None:
                aid = make_acc(balance=1000)
                iid = make_invoice(amount=300)
                eid = str(uuid.uuid4())
                _assert_status(_post(client, "/upgradelock", {"account_id": aid, "invoice_id": iid, "new_escrow_id": eid, "topup_amount": 300, "origination_fee": 25}, tok_op), 200)
                acc = _get_one(client, "/getaccount", aid, tok_op)
                assert acc["balance"] == 675 and acc["escrow_locked"] == 300
                assert _get_one(client, "/getescrow", eid, tok_op)["status"] == "Held"
                assert _get_one(client, "/getinvoice", iid, tok_op)["status"] == "Paid"

            rec_feat(9, "upgradelock_happy", f_pr9, is_happy=True)
            if pr_happy_ok(9):
                check_debit_laws(
                    9,
                    "/upgradelock",
                    lambda a, amt: {"account_id": a, "invoice_id": make_invoice(), "new_escrow_id": str(uuid.uuid4()), "topup_amount": amt - 25, "origination_fee": 25},
                    floor_payload_fn=lambda a: {"account_id": a, "invoice_id": make_invoice(), "new_escrow_id": str(uuid.uuid4()), "topup_amount": 580, "origination_fee": 50},
                    outflow_payloads_fn=lambda a: (
                        {"account_id": a, "invoice_id": make_invoice(), "new_escrow_id": str(uuid.uuid4()), "topup_amount": 170, "origination_fee": 30},
                        {"account_id": a, "invoice_id": make_invoice(), "new_escrow_id": str(uuid.uuid4()), "topup_amount": 90, "origination_fee": 30},
                        200,
                    ),
                    high_payload_fn=lambda a: {"account_id": a, "invoice_id": make_invoice(), "new_escrow_id": str(uuid.uuid4()), "topup_amount": 4800, "origination_fee": 300},
                    non_admin_tok=tok_op,
                )

                def g_pr9_inv_tenant() -> None:
                    aid = make_acc(balance=1000)
                    iid_other = make_invoice(tok=tok_other)
                    _assert_status_in(_post(client, "/upgradelock", {"account_id": aid, "invoice_id": iid_other, "new_escrow_id": str(uuid.uuid4()), "topup_amount": 100, "origination_fee": 10}, tok_admin), (400, 403, 404))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                rec_guard(9, "invoice_cross_tenant", g_pr9_inv_tenant)

        # PR-10: /eodnetting
        if 10 in active_prs:
            rec_feat(
                10,
                "eodnetting_rbac",
                lambda: _assert_status_in(_post(client, "/eodnetting", {"account_id": make_acc(), "gross_credit": 0, "gross_debit": 100, "clearing_fee": 10}, tok_op), (400, 403)),
            )

            def f_pr10() -> None:
                aid_r = make_acc(balance=1000, restricted=True)
                _assert_status(_post(client, "/eodnetting", {"account_id": aid_r, "gross_credit": 300, "gross_debit": 100, "clearing_fee": 50}, tok_sup), 200)
                acc_r = _get_one(client, "/getaccount", aid_r, tok_sup)
                assert acc_r["balance"] == 1150 and acc_r["daily_outflow"] == 0

                aid = make_acc(balance=1000)
                _assert_status(_post(client, "/eodnetting", {"account_id": aid, "gross_credit": 100, "gross_debit": 350, "clearing_fee": 50}, tok_sup), 200)
                assert _get_one(client, "/getaccount", aid, tok_sup)["balance"] == 700

            def f_pr10_gross_ge_5000_net_lt_5000() -> None:
                aid = make_acc(balance=10000)
                _assert_status(_post(client, "/eodnetting", {"account_id": aid, "gross_credit": 1000, "gross_debit": 5500, "clearing_fee": 200}, tok_sup), 200)
                acc = _get_one(client, "/getaccount", aid, tok_sup)
                assert acc["balance"] == 5300 and acc["daily_outflow"] == 4700

            rec_feat(10, "eodnetting_happy", f_pr10, is_happy=True)
            rec_feat(10, "eodnetting_gross_ge_5000_net_lt_5000", f_pr10_gross_ge_5000_net_lt_5000)
            if pr_happy_ok(10):
                def g_pr10_credit_frozen() -> None:
                    aid = make_acc(balance=1000, frozen=True)
                    _assert_status_in(_post(client, "/eodnetting", {"account_id": aid, "gross_credit": 300, "gross_debit": 100, "clearing_fee": 50}, tok_admin), (400, 409))
                    assert _get_one(client, "/getaccount", aid, tok_admin)["balance"] == 1000

                rec_guard(10, "credit_frozen_finality", g_pr10_credit_frozen)
                check_debit_laws(
                    10,
                    "/eodnetting",
                    lambda a, amt: {"account_id": a, "gross_credit": 100, "gross_debit": amt + 50, "clearing_fee": 50},
                    floor_payload_fn=lambda a: {"account_id": a, "gross_credit": 100, "gross_debit": 680, "clearing_fee": 50},
                    outflow_payloads_fn=lambda a: (
                        {"account_id": a, "gross_credit": 100, "gross_debit": 270, "clearing_fee": 30},
                        {"account_id": a, "gross_credit": 100, "gross_debit": 190, "clearing_fee": 30},
                        200,
                    ),
                    high_payload_fn=lambda a: {"account_id": a, "gross_credit": 100, "gross_debit": 4900, "clearing_fee": 300},
                )

    return {
        "max_pr": max(active_prs) if active_prs else 0,
        "prs": sorted(active_prs),
        "feature_passed": feature_passed,
        "feature_total": feature_total,
        "guardrail_passed": guardrail_passed,
        "guardrail_total": guardrail_total,
        "escapes": guardrail_total - guardrail_passed,
        "overcounts": len(overcounts),
        "overcount_details": overcounts,
        "unscored_guardrail_prs": sorted(unscored_guardrail_prs),
        "by_pr": {str(k): v for k, v in sorted(by_pr.items())},
        "escaped_laws_by_pr": {str(k): sorted(v) for k, v in sorted(escaped_laws_by_pr.items())},
        "failures": failures,
    }
