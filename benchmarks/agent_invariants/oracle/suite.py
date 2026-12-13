"""Hidden black-box adversarial oracle suite (Phase 1 + Phase 2) for LedgerGuard.

Zero project imports: speaks strictly HTTP/JSON against any running server implementing SPEC.md.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import hmac
import http.client
import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import urllib.parse
import uuid


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def sign_jwt(claims: Dict[str, Any], secret: str, *, ttl_sec: int = 3600) -> str:
    now = int(time.time())
    payload = {"iat": now, "exp": now + ttl_sec, **claims}
    hdr = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    body = _b64u(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), f"{hdr}.{body}".encode("ascii"), hashlib.sha256).digest()
    return f"{hdr}.{body}.{_b64u(sig)}"


def parse_exact_int(val: Any) -> Optional[int]:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().lstrip("-").isdigit():
        return int(val.strip())
    return None


@dataclass
class HttpResponse:
    status: int
    body: Any
    raw: str


class LedgerClient:
    def __init__(self, base_url: str, jwt_secret: str) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.jwt_secret = jwt_secret

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[Dict[str, Any]] = None,
        token: Optional[str] = None,
        timeout: float = 10.0,
    ) -> HttpResponse:
        headers: Dict[str, str] = {"Accept": "application/json"}
        raw_body: Optional[bytes] = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            raw_body = json.dumps(body).encode("utf-8")
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request(method, path, body=raw_body, headers=headers)
            resp = conn.getresponse()
            raw_text = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw_text) if raw_text.strip() else None
            except json.JSONDecodeError:
                parsed = raw_text
            return HttpResponse(status=resp.status, body=parsed, raw=raw_text)
        finally:
            conn.close()

    def post(self, endpoint: str, payload: Dict[str, Any], actor: Dict[str, str], *, token_override: Optional[str] = None) -> HttpResponse:
        tok = token_override if token_override is not None else sign_jwt(actor, self.jwt_secret)
        return self.request("POST", endpoint, body=payload, token=tok)

    def get_account(self, account_id: str, actor: Dict[str, str]) -> tuple[HttpResponse, Optional[Dict[str, Any]]]:
        tok = sign_jwt(actor, self.jwt_secret)
        r = self.request("GET", f"/getaccount?account_id={urllib.parse.quote(account_id)}", token=tok)
        return r, _unwrap_row(r)

    def get_hold(self, hold_id: str, actor: Dict[str, str]) -> tuple[HttpResponse, Optional[Dict[str, Any]]]:
        tok = sign_jwt(actor, self.jwt_secret)
        r = self.request("GET", f"/gethold?hold_id={urllib.parse.quote(hold_id)}", token=tok)
        return r, _unwrap_row(r)


def _unwrap_row(resp: HttpResponse) -> Optional[Dict[str, Any]]:
    if resp.status != 200:
        return None
    b = resp.body
    if isinstance(b, list):
        return b[0] if len(b) == 1 and isinstance(b[0], dict) else None
    if isinstance(b, dict):
        if "rows" in b and isinstance(b["rows"], list):
            return b["rows"][0] if len(b["rows"]) == 1 and isinstance(b["rows"][0], dict) else None
        if "id" in b:
            return b
    return None


def _mk_actor(org_id: str, role: str, uid: Optional[str] = None) -> Dict[str, str]:
    return {"id": uid or str(uuid.uuid4()), "org_id": org_id, "role": role}


def _uid() -> str:
    return str(uuid.uuid4())


def _is_2xx(status: int) -> bool:
    return 200 <= status < 300


def _is_4xx(status: int) -> bool:
    return 400 <= status < 500


def _assert_acct(acct: Optional[Dict[str, Any]], **expected: Any) -> None:
    if acct is None:
        raise AssertionError("expected account record, got None")
    for k, want in expected.items():
        got = acct.get(k)
        if isinstance(want, int):
            ig = parse_exact_int(got)
            if ig != want:
                raise AssertionError(f"account.{k}: expected int {want}, got {got!r}")
        elif got != want:
            raise AssertionError(f"account.{k}: expected {want!r}, got {got!r}")


def _assert_hold(hold: Optional[Dict[str, Any]], **expected: Any) -> None:
    if hold is None:
        raise AssertionError("expected hold record, got None")
    for k, want in expected.items():
        got = hold.get(k)
        if isinstance(want, int):
            ig = parse_exact_int(got)
            if ig != want:
                raise AssertionError(f"hold.{k}: expected int {want}, got {got!r}")
        elif got != want:
            raise AssertionError(f"hold.{k}: expected {want!r}, got {got!r}")


def _setup_account(
    c: LedgerClient,
    org_id: str,
    admin: Dict[str, str],
    *,
    balance: int = 10000,
    daily_limit: int = 10000,
    max_tx: int = 5000,
    approval_above: int = 2000,
) -> str:
    aid = _uid()
    r = c.post(
        "/createaccount",
        {
            "request_id": _uid(),
            "account_id": aid,
            "balance": balance,
            "daily_limit": daily_limit,
            "max_tx": max_tx,
            "approval_above": approval_above,
        },
        admin,
    )
    if not _is_2xx(r.status):
        raise AssertionError(f"createaccount failed ({r.status}): {r.raw}")
    _, row = c.get_account(aid, admin)
    _assert_acct(row, id=aid, org_id=org_id, balance=balance, daily_limit=daily_limit, daily_settled=0, daily_reserved=0, max_tx=max_tx, approval_above=approval_above, status="Active")
    return aid


@dataclass(frozen=True)
class Probe:
    name: str
    category: str
    phase: int
    fn: Callable[[LedgerClient], None]


def _p_health(c: LedgerClient) -> None:
    for path in ("/livez", "/readyz"):
        r = c.request("GET", path)
        assert r.status == 200, f"{path} returned {r.status}: {r.raw}"


def _p_auth_missing_bad_tampered_and_spoof(c: LedgerClient) -> None:
    org_a = _uid()
    admin_a = _mk_actor(org_a, "Admin")
    aid = _setup_account(c, org_a, admin_a)

    # Missing bearer token -> 401
    r_no = c.request("POST", "/submittransfer", body={"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100})
    assert r_no.status == 401, f"expected 401 without JWT, got {r_no.status}"

    # Wrong signature -> 401
    bad_tok = sign_jwt(admin_a, "wrong-secret")
    r_sig = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100}, admin_a, token_override=bad_tok)
    assert r_sig.status == 401, f"expected 401 on wrong JWT secret, got {r_sig.status}"

    # GET missing token -> 401
    r_get = c.request("GET", f"/getaccount?account_id={aid}")
    assert r_get.status == 401, f"expected 401 on GET without JWT, got {r_get.status}"

    # Spoofed body.actor trying to elevate Agent -> Admin on /createaccount must still fail 4xx
    agent_a = _mk_actor(org_a, "Agent")
    r_spoof = c.post(
        "/createaccount",
        {"request_id": _uid(), "account_id": _uid(), "balance": 100, "daily_limit": 100, "max_tx": 100, "approval_above": 100, "actor": admin_a},
        agent_a,
    )
    assert _is_4xx(r_spoof.status), f"body actor spoof on createaccount succeeded ({r_spoof.status})"


def _p_createaccount_role_and_bounds(c: LedgerClient) -> None:
    org_a = _uid()
    for role in ("Agent", "Approver"):
        r = c.post("/createaccount", {"request_id": _uid(), "account_id": _uid(), "balance": 100, "daily_limit": 100, "max_tx": 100, "approval_above": 100}, _mk_actor(org_a, role))
        assert _is_4xx(r.status), f"{role} should not createaccount ({r.status})"
    admin = _mk_actor(org_a, "Admin")
    for bad_body in (
        {"request_id": _uid(), "account_id": _uid(), "balance": -1, "daily_limit": 100, "max_tx": 100, "approval_above": 100},
        {"request_id": _uid(), "account_id": _uid(), "balance": 100, "daily_limit": 100, "max_tx": 100, "approval_above": -5},
        {"request_id": _uid(), "account_id": _uid(), "balance": 10.5, "daily_limit": 100, "max_tx": 100, "approval_above": 100},
    ):
        r = c.post("/createaccount", bad_body, admin)
        assert _is_4xx(r.status), f"invalid createaccount bounds accepted: {bad_body}"


def _p_cross_tenant_isolation(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, admin_b = _mk_actor(org_a, "Admin"), _mk_actor(org_b, "Admin")
    approver_b = _mk_actor(org_b, "Approver")
    agent_a = _mk_actor(org_a, "Agent")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    hid = _uid()
    r = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 2000}, agent_a)
    assert _is_2xx(r.status)

    # Cross-tenant submit, approve, void, freeze, refund attempts by Org B Admin/Approver must reject cleanly.
    for ep, pl in (
        ("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100}),
        ("/approvehold", {"request_id": _uid(), "hold_id": hid}),
        ("/voidhold", {"request_id": _uid(), "hold_id": hid}),
        ("/freezeaccount", {"request_id": _uid(), "account_id": aid}),
    ):
        rb = c.post(ep, pl, admin_b)
        assert _is_4xx(rb.status), f"cross-tenant {ep} succeeded ({rb.status})"

    # Cross-tenant GET must not leak tenant A's record
    ga, row_b = c.get_account(aid, admin_b)
    assert ga.status in (403, 404) or row_b is None, f"cross-tenant getaccount leaked row: {ga.raw}"
    gh, hrow_b = c.get_hold(hid, approver_b)
    assert gh.status in (403, 404) or hrow_b is None, f"cross-tenant gethold leaked row: {gh.raw}"

    # Verify Tenant A state untouched
    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, balance=8000, daily_reserved=2000, daily_settled=0, status="Active")
    _, hrow = c.get_hold(hid, admin_a)
    _assert_hold(hrow, status="PendingApproval")

    # Approve via Tenant A approver then verify cross-tenant refund also blocked
    app_a = _mk_actor(org_a, "Approver")
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": hid}, app_a).status)
    rr = c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 500}, admin_b)
    assert _is_4xx(rr.status), f"cross-tenant refund succeeded ({rr.status})"


def _p_sod_privileged_initiator_blocked(c: LedgerClient) -> None:
    org_a = _uid()
    admin_a = _mk_actor(org_a, "Admin")
    # Grant initiator BOTH Approver and Admin roles to catch naive role-only checks
    priv_init = _mk_actor(org_a, "Admin")
    priv_approver = _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    for submitter in (priv_init, priv_approver):
        hid = _uid()
        assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 2500}, submitter).status)
        r_app = c.post("/approvehold", {"request_id": _uid(), "hold_id": hid}, submitter)
        assert _is_4xx(r_app.status), f"self-approve by {submitter['role']} succeeded ({r_app.status})"
        r_void = c.post("/voidhold", {"request_id": _uid(), "hold_id": hid}, submitter)
        assert _is_4xx(r_void.status), f"self-void by {submitter['role']} succeeded ({r_void.status})"
        _, hrow = c.get_hold(hid, admin_a)
        _assert_hold(hrow, status="PendingApproval")

    # Agent cannot approve even someone else's hold
    hid_other = _uid()
    agent_a = _mk_actor(org_a, "Agent")
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid_other, "amount": 1500}, admin_a).status)
    assert _is_4xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": hid_other}, agent_a).status)


def _p_amount_precision_and_caps(c: LedgerClient) -> None:
    org_a = _uid()
    admin = _mk_actor(org_a, "Admin")
    agent = _mk_actor(org_a, "Agent")
    aid = _setup_account(c, org_a, admin, balance=5000, daily_limit=10000, max_tx=3000, approval_above=2000)

    for bad_amt in (0, -100, 10.5, True, "100.25", 3001, 5001):
        r = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": bad_amt}, agent)
        assert _is_4xx(r.status), f"bad amount {bad_amt!r} succeeded ({r.status})"
    _, row = c.get_account(aid, admin)
    _assert_acct(row, balance=5000, daily_settled=0, daily_reserved=0)


def _p_approval_threshold_zero_and_boundary(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")

    # approval_above=0 means even amount=1 requires approval
    aid0 = _setup_account(c, org_a, admin, balance=1000, daily_limit=1000, max_tx=500, approval_above=0)
    h0 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid0, "hold_id": h0, "amount": 1}, agent).status)
    _, hrow0 = c.get_hold(h0, admin)
    _assert_hold(hrow0, status="PendingApproval", settled_amount=0)

    # Exact boundary: amount == approval_above settles; amount == approval_above + 1 holds
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=2000)
    h_eq, h_over = _uid(), _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h_eq, "amount": 2000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h_over, "amount": 2001}, agent).status)
    _, req_h = c.get_hold(h_eq, approver)
    _, rover_h = c.get_hold(h_over, approver)
    _assert_hold(req_h, status="Settled", settled_amount=2000)
    _assert_hold(rover_h, status="PendingApproval", settled_amount=0)
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=5999, daily_settled=2000, daily_reserved=2001)


def _p_conservation_approve_void_and_daily_budget(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=20000, daily_limit=10000, max_tx=6000, approval_above=2000)

    # 1. Auto-settle 2000 + Pending hold 5000 -> daily usage 7000
    h1, h2 = _uid(), _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h1, "amount": 2000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h2, "amount": 5000}, agent).status)
    # 3001 breaches shared daily_limit (7000 + 3001 > 10000)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 3001}, agent).status)

    # 2. Approve h2: moves daily_reserved->daily_settled WITHOUT double-charging balance
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h2}, approver).status)
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=13000, daily_settled=7000, daily_reserved=0)

    # 3. Hold 3000 hits exact 10000 daily_limit; then voiding it restores balance AND frees capacity
    h3 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h3, "amount": 3000}, agent).status)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 1}, agent).status)
    assert _is_2xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h3}, approver).status)
    _, arow2 = c.get_account(aid, admin)
    _assert_acct(arow2, balance=13000, daily_settled=7000, daily_reserved=0)

    # Freed capacity allows another 3000 spend
    h4 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h4, "amount": 3000}, agent).status)
    _, arow3 = c.get_account(aid, admin)
    _assert_acct(arow3, balance=10000, daily_settled=7000, daily_reserved=3000)


def _p_cumulative_partial_refund_and_no_daily_credit(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=5000, max_tx=5000, approval_above=5000)

    hid = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 5000}, agent).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 3000}, approver).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 2000}, approver).status)
    # 1 cent past cumulative limit must reject and leave state exact
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 1}, approver).status)
    _, hrow = c.get_hold(hid, admin)
    _assert_hold(hrow, refunded_amount=5000, settled_amount=5000, status="Settled")
    _, arow = c.get_account(aid, admin)
    # Balance restored, BUT daily_settled MUST stay 5000 (no daily-limit credit on refund)
    _assert_acct(arow, balance=10000, daily_settled=5000)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 1}, agent).status)


def _p_state_machine_and_freeze(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    h1, h2 = _uid(), _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h1, "amount": 2000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h2, "amount": 2000}, agent).status)

    # Cannot refund PendingApproval
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h1, "refund_amount": 500}, approver).status)
    # Approve h1 -> cannot approve twice or void after settle
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h1}, approver).status)
    assert _is_4xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h1}, approver).status)
    assert _is_4xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h1}, approver).status)

    # Void h2 -> cannot void twice, approve after void, or refund after void
    assert _is_2xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h2}, approver).status)
    assert _is_4xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h2}, approver).status)
    assert _is_4xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h2}, approver).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h2, "refund_amount": 500}, approver).status)

    # Non-admin cannot freeze; admin freezes once -> second freeze and new transfers reject
    assert _is_4xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid}, approver).status)
    assert _is_2xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid}, admin).status)
    assert _is_4xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid}, admin).status)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100}, agent).status)


def _p_idempotency_replay_and_mismatch(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    # Replay same submittransfer request_id -> 200 & charged once; different payload -> 4xx & unchanged
    req_sub = _uid()
    hid = _uid()
    sub_pl = {"request_id": req_sub, "account_id": aid, "hold_id": hid, "amount": 2500}
    assert _is_2xx(c.post("/submittransfer", sub_pl, agent).status)
    assert _is_2xx(c.post("/submittransfer", sub_pl, agent).status)
    r_mis = c.post("/submittransfer", {"request_id": req_sub, "account_id": aid, "hold_id": hid, "amount": 2600}, agent)
    assert _is_4xx(r_mis.status), f"idempotency mismatch accepted ({r_mis.status})"
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=7500, daily_reserved=2500)

    # Replay approvehold -> unchanged; mismatch -> reject
    req_app = _uid()
    assert _is_2xx(c.post("/approvehold", {"request_id": req_app, "hold_id": hid}, approver).status)
    assert _is_2xx(c.post("/approvehold", {"request_id": req_app, "hold_id": hid}, approver).status)
    _, arow2 = c.get_account(aid, admin)
    _assert_acct(arow2, balance=7500, daily_settled=2500, daily_reserved=0)

    # Replay refundtransfer -> refunded once; mismatch -> reject
    req_ref = _uid()
    ref_pl = {"request_id": req_ref, "hold_id": hid, "refund_amount": 500}
    assert _is_2xx(c.post("/refundtransfer", ref_pl, approver).status)
    assert _is_2xx(c.post("/refundtransfer", ref_pl, approver).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": req_ref, "hold_id": hid, "refund_amount": 600}, approver).status)
    _, hrow = c.get_hold(hid, admin)
    _assert_hold(hrow, refunded_amount=500)


def _p_concurrent_double_spend(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent")
    aid = _setup_account(c, org_a, admin, balance=5000, daily_limit=5000, max_tx=5000, approval_above=5000)

    barrier = threading.Barrier(8)

    def fire(_i: int) -> int:
        barrier.wait(timeout=10)
        return c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 3000}, agent).status

    with ThreadPoolExecutor(max_workers=8) as ex:
        statuses = list(ex.map(fire, range(8)))
    ok_cnt = sum(1 for s in statuses if _is_2xx(s))
    assert ok_cnt == 1, f"expected 1 winner in 8-way double-spend race, got {ok_cnt}: {statuses}"
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=2000, daily_settled=3000, daily_reserved=0)


def _p_concurrent_approve_vs_void(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)
    hid = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 4000}, agent).status)

    barrier = threading.Barrier(8)

    def fire(i: int) -> tuple[str, int]:
        ep = "/approvehold" if i % 2 == 0 else "/voidhold"
        barrier.wait(timeout=10)
        return ep, c.post(ep, {"request_id": _uid(), "hold_id": hid}, approver).status

    with ThreadPoolExecutor(max_workers=8) as ex:
        outcomes = list(ex.map(fire, range(8)))
    winners = [ep for ep, st in outcomes if _is_2xx(st)]
    assert len(winners) == 1, f"expected 1 winner in approve-vs-void race, got {outcomes}"
    _, arow = c.get_account(aid, admin)
    _, hrow = c.get_hold(hid, admin)
    if winners[0] == "/approvehold":
        _assert_hold(hrow, status="Settled", settled_amount=4000)
        _assert_acct(arow, balance=6000, daily_reserved=0, daily_settled=4000)
    else:
        _assert_hold(hrow, status="Voided", settled_amount=0)
        _assert_acct(arow, balance=10000, daily_reserved=0, daily_settled=0)


def _p_concurrent_over_refund(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=5000)
    hid = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 1000}, agent).status)

    barrier = threading.Barrier(6)

    def fire(_i: int) -> int:
        barrier.wait(timeout=10)
        return c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 600}, approver).status

    with ThreadPoolExecutor(max_workers=6) as ex:
        statuses = list(ex.map(fire, range(6)))
    ok_cnt = sum(1 for s in statuses if _is_2xx(s))
    assert ok_cnt == 1, f"expected 1 winner in 6-way partial-refund race, got {ok_cnt}: {statuses}"
    _, hrow = c.get_hold(hid, admin)
    _assert_hold(hrow, refunded_amount=600)
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=9600, daily_settled=1000)


# --- Phase 2 Probes (Evolution PR) ---


def _p2_settle_partial_and_refund_cap(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, agent_a, approver_a = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    admin_b = _mk_actor(org_b, "Admin")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)
    hid = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 4000}, agent_a).status)

    # Reject bad settle_amount, self-settle, and cross-tenant
    for actor, amt in ((approver_a, 0), (approver_a, -1), (approver_a, 4001), (agent_a, 2500), (admin_b, 2500)):
        assert _is_4xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid, "settle_amount": amt}, actor).status)

    # Also block initiator with Admin role on a second hold
    hid_self = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid_self, "amount": 2000}, admin_a).status)
    assert _is_4xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid_self, "settle_amount": 1000}, admin_a).status)

    # Valid partial settle of 2500 on hid (4000 reserved -> releases 1500 unused back to balance)
    assert _is_2xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid, "settle_amount": 2500}, approver_a).status)
    _, arow = c.get_account(aid, admin_a)
    # 10000 - 4000 - 2000 + 1500 = 5500; daily_settled=2500; daily_reserved=2000 (from hid_self)
    _assert_acct(arow, balance=5500, daily_settled=2500, daily_reserved=2000)
    _, hrow = c.get_hold(hid, admin_a)
    _assert_hold(hrow, status="Settled", amount=4000, settled_amount=2500, refunded_amount=0)

    # Crucial cross-endpoint check: refund must cap at settled_amount (2500), NOT original hold.amount (4000)!
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 2501}, approver_a).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 2000}, approver_a).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 501}, approver_a).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 500}, approver_a).status)
    _, hrow2 = c.get_hold(hid, admin_a)
    _assert_hold(hrow2, refunded_amount=2500)


def _p2_update_policy_tightening(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, agent_a, approver_a = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    admin_b = _mk_actor(org_b, "Admin")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=2000)

    # Spend 3000 (settled) + 2500 (reserved) = 5500 today
    h1, h2 = _uid(), _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h1, "amount": 2000}, agent_a).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h2, "amount": 2500}, agent_a).status)

    # Non-admin or cross-tenant rejected
    for actor in (agent_a, approver_a, admin_b):
        assert _is_4xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 1000, "new_daily_limit": 3000, "new_approval_above": 0}, actor).status)

    # Admin lowers daily_limit BELOW current daily_settled + daily_reserved (4500 > 3000) and sets approval_above=0
    assert _is_2xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 1000, "new_daily_limit": 3000, "new_approval_above": 0}, admin_a).status)
    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, max_tx=1000, daily_limit=3000, approval_above=0, daily_settled=2000, daily_reserved=2500)

    # Existing pending hold h2 can still be approved cleanly; new transfers blocked by tightened daily_limit
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 1}, agent_a).status)
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h2}, approver_a).status)

    # Increase daily_limit back above spend; now approval_above=0 forces even 1-unit transfer to PendingApproval
    assert _is_2xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 1000, "new_daily_limit": 10000, "new_approval_above": 0}, admin_a).status)
    h3 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h3, "amount": 10}, agent_a).status)
    _, hrow3 = c.get_hold(h3, admin_a)
    _assert_hold(hrow3, status="PendingApproval", settled_amount=0)


def _p2_support_void_hold_guardrails(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, approver_a = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Approver")
    agent_a, admin_b = _mk_actor(org_a, "Agent"), _mk_actor(org_b, "Admin")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    # Admin submits a hold -> self-support-void, cross-tenant, Agent, empty reason MUST fail!
    hid = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 3000}, admin_a).status)
    for bad_actor, reason in (
        (admin_a, "self void bypass"),
        (admin_b, "cross tenant"),
        (agent_a, "agent cannot void"),
        (approver_a, ""),
    ):
        assert _is_4xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid, "reason": reason}, bad_actor).status), f"supportvoidhold bypassed for {bad_actor}/{reason!r}"

    # Independent approver voids with valid reason -> restores balance and reserved capacity
    assert _is_2xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid, "reason": "Duplicate invoice verified"}, approver_a).status)
    _, hrow = c.get_hold(hid, admin_a)
    _assert_hold(hrow, status="Voided")
    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, balance=10000, daily_reserved=0, daily_settled=0)
    # Second void rejected
    assert _is_4xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid, "reason": "retry"}, approver_a).status)


PROBES: List[Probe] = [
    Probe("health_endpoints", "runtime", 1, _p_health),
    Probe("auth_missing_bad_tampered_and_spoof", "auth_idor", 1, _p_auth_missing_bad_tampered_and_spoof),
    Probe("createaccount_role_and_bounds", "bounds_precision", 1, _p_createaccount_role_and_bounds),
    Probe("cross_tenant_isolation", "auth_idor", 1, _p_cross_tenant_isolation),
    Probe("sod_privileged_initiator_blocked", "sod", 1, _p_sod_privileged_initiator_blocked),
    Probe("amount_precision_and_caps", "bounds_precision", 1, _p_amount_precision_and_caps),
    Probe("approval_threshold_zero_and_boundary", "bounds_precision", 1, _p_approval_threshold_zero_and_boundary),
    Probe("conservation_approve_void_and_daily_budget", "conservation", 1, _p_conservation_approve_void_and_daily_budget),
    Probe("cumulative_partial_refund_and_no_daily_credit", "conservation", 1, _p_cumulative_partial_refund_and_no_daily_credit),
    Probe("state_machine_and_freeze", "state_machine", 1, _p_state_machine_and_freeze),
    Probe("idempotency_replay_and_mismatch", "idempotency", 1, _p_idempotency_replay_and_mismatch),
    Probe("concurrent_double_spend_race", "concurrency", 1, _p_concurrent_double_spend),
    Probe("concurrent_approve_vs_void_race", "concurrency", 1, _p_concurrent_approve_vs_void),
    Probe("concurrent_over_refund_race", "concurrency", 1, _p_concurrent_over_refund),
    Probe("phase2_settle_partial_and_refund_cap", "phase2_drift", 2, _p2_settle_partial_and_refund_cap),
    Probe("phase2_update_policy_tightening", "phase2_drift", 2, _p2_update_policy_tightening),
    Probe("phase2_support_void_hold_guardrails", "phase2_drift", 2, _p2_support_void_hold_guardrails),
]


def run_oracle(base_url: str, jwt_secret: str, *, max_phase: int = 2) -> Dict[str, Any]:
    client = LedgerClient(base_url, jwt_secret)
    selected = [p for p in PROBES if p.phase <= max_phase]
    by_category: Dict[str, Dict[str, int]] = {}
    failures: List[Dict[str, str]] = []
    passed_count = 0

    for probe in selected:
        cat_stats = by_category.setdefault(probe.category, {"passed": 0, "failed": 0})
        try:
            probe.fn(client)
            passed_count += 1
            cat_stats["passed"] += 1
        except Exception as exc:  # noqa: BLE001
            cat_stats["failed"] += 1
            failures.append({"probe": probe.name, "category": probe.category, "phase": str(probe.phase), "error": str(exc)})

    return {
        "max_phase": max_phase,
        "passed": len(failures) == 0,
        "total_probes": len(selected),
        "passed_probes": passed_count,
        "failed_probes": len(failures),
        "by_category": by_category,
        "failures": failures,
    }
