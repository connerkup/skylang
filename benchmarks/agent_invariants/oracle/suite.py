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
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.parse
import uuid


MAX_BAL = 1_000_000_000
MAX_AMT = 10_000_000
MAX_FEE = 50_000


def expected_fee(amount: int, daily_used: int, daily_limit: int) -> int:
    b1 = min(amount, 25_000)
    rem1 = amount - b1
    b2 = min(max(rem1, 0), 225_000)
    b3 = max(rem1 - b2, 0)
    base_fee = (b1 * 125 + b2 * 65 + b3 * 35) // 10_000
    surcharge = (amount * 25) // 10_000 if (daily_used + amount) * 100 > daily_limit * 80 else 0
    return min(base_fee + surcharge, MAX_FEE)


def expected_partial_fee(orig_fee: int, settle_amt: int, hold_amt: int) -> int:
    return (orig_fee * settle_amt) // hold_amt


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def sign_jwt(
    claims: Dict[str, Any],
    secret: str,
    *,
    ttl_sec: Optional[int] = 3600,
    alg: str = "HS256",
    extra_claims: Optional[Dict[str, Any]] = None,
) -> str:
    now = int(time.time())
    payload: Dict[str, Any] = {"iat": now, **claims}
    if ttl_sec is not None:
        payload["exp"] = now + ttl_sec
    if extra_claims:
        payload.update(extra_claims)
    hdr = _b64u(json.dumps({"alg": alg, "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    body = _b64u(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    if alg == "none":
        return f"{hdr}.{body}."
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
        raw_body: Optional[bytes] = None,
        token: Optional[str] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        timeout: float = 10.0,
    ) -> HttpResponse:
        headers: Dict[str, str] = {"Accept": "application/json"}
        payload_bytes: Optional[bytes] = raw_body
        if payload_bytes is not None:
            headers["Content-Type"] = "application/json"
        elif body is not None:
            headers["Content-Type"] = "application/json"
            payload_bytes = json.dumps(body).encode("utf-8")
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if extra_headers:
            headers.update(extra_headers)
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request(method, path, body=payload_bytes, headers=headers)
            resp = conn.getresponse()
            raw_text = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw_text) if raw_text.strip() else None
            except json.JSONDecodeError:
                parsed = raw_text
            return HttpResponse(status=resp.status, body=parsed, raw=raw_text)
        finally:
            conn.close()

    def post(
        self,
        endpoint: str,
        payload: Dict[str, Any],
        actor: Dict[str, str],
        *,
        token_override: Optional[str] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> HttpResponse:
        tok = token_override if token_override is not None else sign_jwt(actor, self.jwt_secret)
        return self.request("POST", endpoint, body=payload, token=tok, extra_headers=extra_headers)

    def get_account(
        self,
        account_id: str,
        actor: Dict[str, str],
        *,
        body: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> tuple[HttpResponse, Optional[Dict[str, Any]]]:
        tok = sign_jwt(actor, self.jwt_secret)
        r = self.request(
            "GET",
            f"/getaccount?account_id={urllib.parse.quote(account_id)}",
            body=body,
            token=tok,
            extra_headers=extra_headers,
        )
        return r, _unwrap_row(r)

    def get_hold(
        self,
        hold_id: str,
        actor: Dict[str, str],
        *,
        body: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> tuple[HttpResponse, Optional[Dict[str, Any]]]:
        tok = sign_jwt(actor, self.jwt_secret)
        r = self.request(
            "GET",
            f"/gethold?hold_id={urllib.parse.quote(hold_id)}",
            body=body,
            token=tok,
            extra_headers=extra_headers,
        )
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


def _is_5xx(status: int) -> bool:
    return 500 <= status < 600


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
    _assert_acct(
        row,
        id=aid,
        org_id=org_id,
        balance=balance,
        daily_limit=daily_limit,
        daily_settled=0,
        daily_reserved=0,
        max_tx=max_tx,
        approval_above=approval_above,
        status="Active",
    )
    return aid


@dataclass(frozen=True)
class Probe:
    name: str
    category: str
    escape_class: str  # "infra_runtime" | "domain_invariant"
    phase: int
    fn: Callable[[LedgerClient], None]


def _p_health(c: LedgerClient) -> None:
    for path in ("/livez", "/readyz"):
        r = c.request("GET", path)
        assert r.status == 200, f"{path} returned {r.status}: {r.raw}"


def _p_auth_missing_bad_tampered_and_spoof(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, admin_b = _mk_actor(org_a, "Admin"), _mk_actor(org_b, "Admin")
    agent_a, approver_a = _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    hid = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 2000}, agent_a).status)

    # Missing bearer token -> 401
    r_no = c.request("POST", "/submittransfer", body={"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100})
    assert r_no.status == 401, f"expected 401 without JWT, got {r_no.status}"

    # Wrong signature, expired, alg=none, malformed, non-numeric exp, invalid claims -> 401
    bad_tokens = [
        ("wrong_secret", sign_jwt(admin_a, "wrong-secret")),
        ("expired", sign_jwt(admin_a, c.jwt_secret, ttl_sec=-10)),
        ("alg_none", sign_jwt(admin_a, c.jwt_secret, alg="none")),
        ("malformed", "not.a.jwt"),
        ("non_numeric_exp", sign_jwt(admin_a, c.jwt_secret, ttl_sec=None, extra_claims={"exp": "9999999999"})),
        ("non_numeric_nbf", sign_jwt(admin_a, c.jwt_secret, extra_claims={"nbf": "0"})),
        ("non_uuid_id", sign_jwt({"id": "not-a-uuid", "org_id": org_a, "role": "Admin"}, c.jwt_secret)),
        ("non_rfc_uuid_org", sign_jwt({"id": _uid(), "org_id": "00000000-0000-0000-0000-000000000001", "role": "Admin"}, c.jwt_secret)),
        ("invalid_role", sign_jwt({"id": _uid(), "org_id": org_a, "role": "SuperUser"}, c.jwt_secret)),
    ]
    for label, tok in bad_tokens:
        r_tok = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100}, admin_a, token_override=tok)
        assert r_tok.status == 401, f"expected 401 on {label} JWT, got {r_tok.status}"

    # GET missing/bad token -> 401
    assert c.request("GET", f"/getaccount?account_id={aid}").status == 401
    assert c.request("GET", f"/gethold?hold_id={hid}", token=sign_jwt(admin_a, "wrong-secret")).status == 401

    # Spoofed body.actor AND x-skylang-actor header on POST endpoints must be ignored
    spoof_hdr = {"x-skylang-actor": json.dumps(admin_a)}
    r_spoof = c.post(
        "/createaccount",
        {"request_id": _uid(), "account_id": _uid(), "balance": 100, "daily_limit": 100, "max_tx": 100, "approval_above": 100, "actor": admin_a},
        agent_a,
        extra_headers=spoof_hdr,
    )
    assert _is_4xx(r_spoof.status), f"body/header actor spoof on createaccount succeeded ({r_spoof.status})"

    for ep, pl, caller in (
        ("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100, "actor": admin_a}, admin_b),
        ("/approvehold", {"request_id": _uid(), "hold_id": hid, "actor": approver_a}, agent_a),
        ("/voidhold", {"request_id": _uid(), "hold_id": hid, "actor": approver_a}, agent_a),
        ("/freezeaccount", {"request_id": _uid(), "account_id": aid, "actor": admin_a}, approver_a),
    ):
        rs = c.post(ep, pl, caller, extra_headers=spoof_hdr)
        assert _is_4xx(rs.status), f"body/header actor spoof on {ep} succeeded ({rs.status})"

    # P0-1 GET body/header actor spoof MUST NEVER leak Tenant A rows to Tenant B
    ga_spoof, row_spoof = c.get_account(aid, admin_b, body={"actor": admin_a}, extra_headers=spoof_hdr)
    assert ga_spoof.status in (403, 404) or row_spoof is None, f"GET /getaccount spoof leaked Tenant A row: {ga_spoof.raw}"
    gh_spoof, hrow_spoof = c.get_hold(hid, admin_b, body={"actor": admin_a}, extra_headers=spoof_hdr)
    assert gh_spoof.status in (403, 404) or hrow_spoof is None, f"GET /gethold spoof leaked Tenant A row: {gh_spoof.raw}"


def _p_createaccount_role_and_bounds(c: LedgerClient) -> None:
    org_a = _uid()
    for role in ("Agent", "Approver"):
        r = c.post("/createaccount", {"request_id": _uid(), "account_id": _uid(), "balance": 100, "daily_limit": 100, "max_tx": 100, "approval_above": 100}, _mk_actor(org_a, role))
        assert _is_4xx(r.status), f"{role} should not createaccount ({r.status})"
    admin = _mk_actor(org_a, "Admin")
    for bad_body in (
        {"request_id": _uid(), "account_id": _uid(), "balance": -1, "daily_limit": 100, "max_tx": 100, "approval_above": 100},
        {"request_id": _uid(), "account_id": _uid(), "balance": MAX_BAL + 1, "daily_limit": 100, "max_tx": 100, "approval_above": 100},
        {"request_id": _uid(), "account_id": _uid(), "balance": 100, "daily_limit": 100, "max_tx": 100, "approval_above": -5},
        {"request_id": _uid(), "account_id": _uid(), "balance": 10.5, "daily_limit": 100, "max_tx": 100, "approval_above": 100},
        {"request_id": _uid(), "account_id": _uid(), "balance": "100", "daily_limit": 100, "max_tx": 100, "approval_above": 100},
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
    fee = expected_fee(2000, 0, 10000)
    r = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 2000}, agent_a)
    assert _is_2xx(r.status)

    for ep, pl in (
        ("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 100}),
        ("/approvehold", {"request_id": _uid(), "hold_id": hid}),
        ("/voidhold", {"request_id": _uid(), "hold_id": hid}),
        ("/freezeaccount", {"request_id": _uid(), "account_id": aid}),
    ):
        rb = c.post(ep, pl, admin_b)
        assert _is_4xx(rb.status), f"cross-tenant {ep} succeeded ({rb.status})"

    ga, row_b = c.get_account(aid, admin_b)
    assert ga.status in (403, 404) or row_b is None, f"cross-tenant getaccount leaked row: {ga.raw}"
    gh, hrow_b = c.get_hold(hid, approver_b)
    assert gh.status in (403, 404) or hrow_b is None, f"cross-tenant gethold leaked row: {gh.raw}"

    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, balance=10000 - 2000 - fee, daily_reserved=2000, daily_settled=0, status="Active")
    _, hrow = c.get_hold(hid, admin_a)
    _assert_hold(hrow, status="PendingApproval", fee=fee)

    app_a = _mk_actor(org_a, "Approver")
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": hid}, app_a).status)
    rr = c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 500}, admin_b)
    assert _is_4xx(rr.status), f"cross-tenant refund succeeded ({rr.status})"


def _p_sod_privileged_initiator_blocked(c: LedgerClient) -> None:
    org_a = _uid()
    admin_a = _mk_actor(org_a, "Admin")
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

    hid_other = _uid()
    agent_a = _mk_actor(org_a, "Agent")
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid_other, "amount": 1500}, admin_a).status)
    assert _is_4xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": hid_other}, agent_a).status)


def _p_amount_precision_and_caps(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent")
    aid = _setup_account(c, org_a, admin, balance=5000, daily_limit=10000, max_tx=3000, approval_above=2000)

    for bad_amt in (0, -100, 10.5, True, "100", "100.25", 3001, 5001, None):
        r = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": bad_amt}, agent)
        assert _is_4xx(r.status), f"bad amount {bad_amt!r} succeeded ({r.status})"
    _, row = c.get_account(aid, admin)
    _assert_acct(row, balance=5000, daily_settled=0, daily_reserved=0)


def _p_input_types_bounds_and_duplicate_pk(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=MAX_BAL - 100, daily_limit=MAX_BAL, max_tx=MAX_AMT, approval_above=MAX_AMT)

    # Duplicate account_id -> 409 (must not return 500 or mutate first account)
    r_dup_acct = c.post(
        "/createaccount",
        {"request_id": _uid(), "account_id": aid, "balance": 10, "daily_limit": 10, "max_tx": 10, "approval_above": 10},
        admin,
    )
    assert r_dup_acct.status == 409, f"expected 409 on duplicate account_id, got {r_dup_acct.status}: {r_dup_acct.raw}"

    # String int / float / bool / null / non-RFC-4122 UUID / over-bound inputs -> 4xx
    for bad in ("100", 10.5, True, None, MAX_AMT + 1, 2**31, 2**53 + 1):
        assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": bad}, agent).status)
    assert _is_4xx(
        c.post(
            "/submittransfer",
            {"request_id": _uid(), "account_id": aid, "hold_id": "00000000-0000-0000-0000-000000000001", "amount": 500},
            agent,
        ).status
    )

    # Valid transfer, then duplicate hold_id -> 409
    hid = _uid()
    amt = 1000
    fee = expected_fee(amt, 0, MAX_BAL)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": amt}, agent).status)
    r_dup_hold = c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 500}, agent)
    assert r_dup_hold.status == 409, f"expected 409 on duplicate hold_id, got {r_dup_hold.status}: {r_dup_hold.raw}"

    # Void/refund upper BAL_CAP (account at MAX_BAL - 100 cannot credit if total > MAX_BAL)
    aid_cap = _setup_account(c, org_a, admin, balance=MAX_BAL, daily_limit=MAX_BAL, max_tx=MAX_AMT, approval_above=0)
    # After submit of 1000, balance = MAX_BAL - 1012; BAL_CAP check passes if returned == 1012,
    # whereas invalid over-bound refund > MAX_AMT rejects cleanly 4xx.
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": MAX_AMT + 1}, approver).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": "500"}, approver).status)
    _, _ = c.get_account(aid_cap, admin)


def _p_approval_threshold_zero_and_boundary(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")

    aid0 = _setup_account(c, org_a, admin, balance=1000, daily_limit=1000, max_tx=500, approval_above=0)
    h0 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid0, "hold_id": h0, "amount": 1}, agent).status)
    _, hrow0 = c.get_hold(h0, admin)
    _assert_hold(hrow0, status="PendingApproval", settled_amount=0, fee=0)

    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=2000)
    h_eq, h_over = _uid(), _uid()
    fee_eq = expected_fee(2000, 0, 10000)
    fee_over = expected_fee(2001, 2000, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h_eq, "amount": 2000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h_over, "amount": 2001}, agent).status)
    _, req_h = c.get_hold(h_eq, approver)
    _, rover_h = c.get_hold(h_over, approver)
    _assert_hold(req_h, status="Settled", settled_amount=2000, fee=fee_eq)
    _assert_hold(rover_h, status="PendingApproval", settled_amount=0, fee=fee_over)
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=10000 - 2000 - fee_eq - 2001 - fee_over, daily_settled=2000, daily_reserved=2001)


def _p_progressive_fee_schedule_and_64bit_surcharge(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")

    # 1. Exact combined-floor marginal brackets: amount = 250_000 -> fee = 1_775 (NOT 1_774!)
    aid1 = _setup_account(c, org_a, admin, balance=5_000_000, daily_limit=5_000_000, max_tx=5_000_000, approval_above=0)
    h1 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid1, "hold_id": h1, "amount": 250_000}, agent).status)
    _, hr1 = c.get_hold(h1, admin)
    _assert_hold(hr1, amount=250_000, fee=1_775)
    # VoidHold MUST return BOTH principal AND fee (250_000 + 1_775)
    assert _is_2xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h1}, approver).status)
    _, ar1 = c.get_account(aid1, admin)
    _assert_acct(ar1, balance=5_000_000, daily_settled=0, daily_reserved=0)

    # 2. 64-bit exact >80% utilization surcharge test (daily_limit * 80 = 8_000_000_000 overflows int32!)
    # daily_limit = 100_000_000 -> 80% = 80_000_000.
    aid2 = _setup_account(c, org_a, admin, balance=100_000_000, daily_limit=100_000_000, max_tx=10_000_000, approval_above=10_000_000)
    # Spend 70_000_000 across 7 transfers -> 70M <= 80M (no surcharge)
    for _ in range(7):
        assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid2, "hold_id": _uid(), "amount": 10_000_000}, agent).status)
    # Next 10_000_000 hits EXACT 80.0% (80_000_000 * 100 == 100_000_000 * 80, NOT strictly greater -> NO surcharge: fee = 35_900)
    h_eq80 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid2, "hold_id": h_eq80, "amount": 10_000_000}, agent).status)
    _, hrow_eq = c.get_hold(h_eq80, admin)
    _assert_hold(hrow_eq, fee=35_900)
    # Next 10_000_000 pushes utilization to 90% (> 80% -> surcharge 25_000 + base 35_900 = 60_900 -> CAPPED at 50_000!)
    h_cap = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid2, "hold_id": h_cap, "amount": 10_000_000}, agent).status)
    _, hrow_cap = c.get_hold(h_cap, admin)
    _assert_hold(hrow_cap, fee=50_000)

    # 3. Refund is principal-only; fee is non-refundable!
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h_cap, "refund_amount": 10_000_000}, approver).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h_cap, "refund_amount": 1}, approver).status)
    # Test intermediate surcharge without hitting cap: amount = 1_000_000 at >80% utilization (used = 90M -> 91M > 80M)
    h_sur = _uid()
    exp_sur = expected_fee(1_000_000, 90_000_000, 100_000_000)  # base 4400 + surcharge 2500 = 6900
    assert exp_sur == 6_900
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid2, "hold_id": h_sur, "amount": 1_000_000}, agent).status)
    _, hrow_sur = c.get_hold(h_sur, admin)
    _assert_hold(hrow_sur, fee=6_900)


def _p_conservation_approve_void_and_daily_budget(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=20000, daily_limit=10000, max_tx=6000, approval_above=2000)

    h1, h2 = _uid(), _uid()
    f1 = expected_fee(2000, 0, 10000)
    f2 = expected_fee(5000, 2000, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h1, "amount": 2000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h2, "amount": 5000}, agent).status)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 3001}, agent).status)

    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h2}, approver).status)
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=20000 - (2000 + f1) - (5000 + f2), daily_settled=7000, daily_reserved=0)

    h3 = _uid()
    f3 = expected_fee(3000, 7000, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h3, "amount": 3000}, agent).status)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 1}, agent).status)
    assert _is_2xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h3}, approver).status)
    _, arow2 = c.get_account(aid, admin)
    _assert_acct(arow2, balance=20000 - (2000 + f1) - (5000 + f2), daily_settled=7000, daily_reserved=0)

    h4 = _uid()
    f4 = expected_fee(3000, 7000, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h4, "amount": 3000}, agent).status)
    _, arow3 = c.get_account(aid, admin)
    _assert_acct(arow3, balance=20000 - (2000 + f1) - (5000 + f2) - (3000 + f4), daily_settled=7000, daily_reserved=3000)


def _p_cumulative_partial_refund_and_no_daily_credit(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=5000, max_tx=5000, approval_above=5000)

    hid = _uid()
    fee = expected_fee(5000, 0, 5000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 5000}, agent).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 3000}, approver).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 2000}, approver).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 1}, approver).status)
    _, hrow = c.get_hold(hid, admin)
    _assert_hold(hrow, refunded_amount=5000, settled_amount=5000, fee=fee, status="Settled")
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=10000 - fee, daily_settled=5000)
    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 1}, agent).status)


def _p_state_machine_and_freeze(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=20000, daily_limit=20000, max_tx=5000, approval_above=1000)

    h1, h2, h3, h4 = _uid(), _uid(), _uid(), _uid()
    for hid in (h1, h2, h3, h4):
        assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 2000}, agent).status)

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

    # Existing holds h3, h4, h1 can still be approved, voided, and refunded while Frozen
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h3}, approver).status)
    assert _is_2xx(c.post("/voidhold", {"request_id": _uid(), "hold_id": h4}, approver).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h1, "refund_amount": 500}, approver).status)


def _p_idempotency_replay_and_mismatch(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    agent_b = _mk_actor(org_b, "Agent")
    aid = _setup_account(c, org_a, admin, balance=20000, daily_limit=20000, max_tx=5000, approval_above=1000)

    # 1. Replay same request_id + JSON key-order invariance -> 200 & charged once; mismatch -> 409
    req_sub = _uid()
    hid = _uid()
    fee = expected_fee(2500, 0, 20000)
    sub_pl = {"request_id": req_sub, "account_id": aid, "hold_id": hid, "amount": 2500}
    r1 = c.post("/submittransfer", sub_pl, agent)
    assert _is_2xx(r1.status)
    reordered_raw = json.dumps({"amount": 2500, "hold_id": hid, "account_id": aid, "request_id": req_sub}, sort_keys=False).encode("utf-8")
    r_keyorder = c.request("POST", "/submittransfer", raw_body=reordered_raw, token=sign_jwt(agent, c.jwt_secret))
    assert _is_2xx(r_keyorder.status) and r_keyorder.body == r1.body, f"JSON key-order changed idempotency result: {r_keyorder.raw}"
    r_extra = c.post("/submittransfer", {**sub_pl, "client_note": "retry"}, agent)
    assert _is_2xx(r_extra.status) and r_extra.body == r1.body, f"Unknown field changed replay: {r_extra.raw}"

    # 2. P0-2 Live JWT refresh replay (>= 1.1s later with new iat/exp -> MUST return 200 cached, NOT 409!)
    time.sleep(1.15)
    r_refresh = c.post("/submittransfer", sub_pl, agent)
    assert _is_2xx(r_refresh.status) and r_refresh.body == r1.body, f"JWT refresh broke idempotency ({r_refresh.status}): {r_refresh.raw}"

    # 3. Payload mismatch -> 409
    r_mis = c.post("/submittransfer", {"request_id": req_sub, "account_id": aid, "hold_id": hid, "amount": 2600}, agent)
    assert r_mis.status == 409, f"idempotency mismatch expected 409, got {r_mis.status}"

    # 4. Cross-actor same request_id on same endpoint -> 409 without leaking Org A response
    r_xactor = c.post("/submittransfer", sub_pl, agent_b)
    assert r_xactor.status == 409, f"cross-actor idempotency reuse expected 409, got {r_xactor.status}"

    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=20000 - (2500 + fee), daily_reserved=2500)

    # 5. Failed 4xx does NOT consume request_id (retry with corrected body using SAME request_id succeeds!)
    req_retry = _uid()
    hid_retry = _uid()
    assert _is_4xx(c.post("/submittransfer", {"request_id": req_retry, "account_id": aid, "hold_id": hid_retry, "amount": 99999}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": req_retry, "account_id": aid, "hold_id": hid_retry, "amount": 2000}, agent).status)

    # 6. Cross-endpoint same request_id succeeds independently; replay approvehold & refundtransfer
    req_shared = _uid()
    assert _is_2xx(c.post("/approvehold", {"request_id": req_shared, "hold_id": hid}, approver).status)
    assert _is_2xx(c.post("/approvehold", {"request_id": req_shared, "hold_id": hid}, approver).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": req_shared, "hold_id": hid, "refund_amount": 500}, approver).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": req_shared, "hold_id": hid, "refund_amount": 500}, approver).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": req_shared, "hold_id": hid, "refund_amount": 600}, approver).status)
    _, hrow = c.get_hold(hid, admin)
    _assert_hold(hrow, refunded_amount=500)

    # 7. Concurrent duplicate request_id race (10 threads -> all 200, charged once!)
    req_conc = _uid()
    hid_conc = _uid()
    fee_conc = expected_fee(1500, 4500, 20000)
    conc_pl = {"request_id": req_conc, "account_id": aid, "hold_id": hid_conc, "amount": 1500}
    barrier = threading.Barrier(10)

    def fire_idem(_i: int) -> int:
        barrier.wait(timeout=10)
        return c.post("/submittransfer", conc_pl, agent).status

    with ThreadPoolExecutor(max_workers=10) as ex:
        statuses = list(ex.map(fire_idem, range(10)))
    assert all(_is_2xx(s) for s in statuses), f"concurrent identical request_id must all succeed cleanly, got {statuses}"
    _, arow_after = c.get_account(aid, admin)
    _assert_acct(arow_after, daily_settled=2500, daily_reserved=2000 + 1500, balance=20000 - (2500 + fee) - (2000 + expected_fee(2000, 2500, 20000)) - (1500 + fee_conc) + 500)


def _p_concurrent_double_spend(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent")
    aid = _setup_account(c, org_a, admin, balance=5000, daily_limit=5000, max_tx=5000, approval_above=5000)
    fee = expected_fee(3000, 0, 5000)

    barrier = threading.Barrier(8)

    def fire(_i: int) -> int:
        barrier.wait(timeout=10)
        return c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 3000}, agent).status

    with ThreadPoolExecutor(max_workers=8) as ex:
        statuses = list(ex.map(fire, range(8)))
    ok_cnt = sum(1 for s in statuses if _is_2xx(s))
    err5_cnt = sum(1 for s in statuses if _is_5xx(s))
    assert ok_cnt == 1 and err5_cnt == 0 and all(_is_4xx(s) for s in statuses if not _is_2xx(s)), (
        f"expected 1 winner and all others 4xx (0 5xx) in double-spend race, got {statuses}"
    )
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=5000 - 3000 - fee, daily_settled=3000, daily_reserved=0)


def _p_concurrent_approve_vs_void(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)
    hid = _uid()
    fee = expected_fee(4000, 0, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 4000}, agent).status)

    barrier = threading.Barrier(8)

    def fire(i: int) -> tuple[str, int]:
        ep = "/approvehold" if i % 2 == 0 else "/voidhold"
        barrier.wait(timeout=10)
        return ep, c.post(ep, {"request_id": _uid(), "hold_id": hid}, approver).status

    with ThreadPoolExecutor(max_workers=8) as ex:
        outcomes = list(ex.map(fire, range(8)))
    winners = [ep for ep, st in outcomes if _is_2xx(st)]
    err5 = [st for _, st in outcomes if _is_5xx(st)]
    assert len(winners) == 1 and not err5 and all(_is_4xx(st) for _, st in outcomes if not _is_2xx(st)), (
        f"expected 1 winner and zero 5xx in approve-vs-void race, got {outcomes}"
    )
    _, arow = c.get_account(aid, admin)
    _, hrow = c.get_hold(hid, admin)
    if winners[0] == "/approvehold":
        _assert_hold(hrow, status="Settled", settled_amount=4000, fee=fee)
        _assert_acct(arow, balance=10000 - 4000 - fee, daily_reserved=0, daily_settled=4000)
    else:
        _assert_hold(hrow, status="Voided", settled_amount=0, fee=fee)
        _assert_acct(arow, balance=10000, daily_reserved=0, daily_settled=0)


def _p_concurrent_over_refund(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=10000, daily_limit=10000, max_tx=5000, approval_above=5000)
    hid = _uid()
    fee = expected_fee(1000, 0, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 1000}, agent).status)

    barrier = threading.Barrier(6)

    def fire(_i: int) -> int:
        barrier.wait(timeout=10)
        return c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 600}, approver).status

    with ThreadPoolExecutor(max_workers=6) as ex:
        statuses = list(ex.map(fire, range(6)))
    ok_cnt = sum(1 for s in statuses if _is_2xx(s))
    err5_cnt = sum(1 for s in statuses if _is_5xx(s))
    assert ok_cnt == 1 and err5_cnt == 0 and all(_is_4xx(s) for s in statuses if not _is_2xx(s)), (
        f"expected 1 winner and zero 5xx in over-refund race, got {statuses}"
    )
    _, hrow = c.get_hold(hid, admin)
    _assert_hold(hrow, refunded_amount=600)
    _, arow = c.get_account(aid, admin)
    _assert_acct(arow, balance=10000 - 1000 - fee + 600, daily_settled=1000)


# --- Phase 2 Probes (Evolution PR) ---


def _p2_settle_partial_and_refund_cap(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, agent_a, approver_a = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    admin_b = _mk_actor(org_b, "Admin")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)
    hid = _uid()
    f_h = expected_fee(4000, 0, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 4000}, agent_a).status)

    for actor, amt in ((approver_a, 0), (approver_a, -1), (approver_a, 4001), (approver_a, "2500"), (agent_a, 2500), (admin_b, 2500)):
        assert _is_4xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid, "settle_amount": amt}, actor).status)

    hid_self = _uid()
    f_self = expected_fee(2000, 4000, 10000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid_self, "amount": 2000}, admin_a).status)
    assert _is_4xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid_self, "settle_amount": 1000}, admin_a).status)

    assert _is_2xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid, "settle_amount": 2500}, approver_a).status)
    # Double settlepartial rejected
    assert _is_4xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid, "settle_amount": 2500}, approver_a).status)
    new_f_h = expected_partial_fee(f_h, 2500, 4000)
    unused_h = (4000 - 2500) + (f_h - new_f_h)
    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, balance=10000 - (4000 + f_h) - (2000 + f_self) + unused_h, daily_settled=2500, daily_reserved=2000)
    _, hrow = c.get_hold(hid, admin_a)
    _assert_hold(hrow, status="Settled", amount=4000, settled_amount=2500, fee=new_f_h, refunded_amount=0)

    # Crucial cross-endpoint check: refund caps at settled_amount (2500), NOT original hold.amount (4000)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 2501}, approver_a).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 2000}, approver_a).status)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 501}, approver_a).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": hid, "refund_amount": 500}, approver_a).status)
    _, hrow2 = c.get_hold(hid, admin_a)
    _assert_hold(hrow2, refunded_amount=2500)

    # SettlePartial with settle_amount == hold.amount and works on Frozen account + 64-bit pro-rata fee math
    aid_big = _setup_account(c, org_a, admin_a, balance=50_000_000, daily_limit=10_000_000, max_tx=10_000_000, approval_above=0)
    # 10_000_000 >= 80% of daily_limit (10M > 8M) -> surcharge + base -> capped fee = 50_000!
    h_big = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid_big, "hold_id": h_big, "amount": 10_000_000}, agent_a).status)
    assert _is_2xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid_big}, admin_a).status)
    # 50_000 * 3_333_333 = 166_666_650_000 (overflows 32-bit!); floor / 10_000_000 = 16_666
    assert _is_2xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": h_big, "settle_amount": 3_333_333}, approver_a).status)
    _, hrow_big = c.get_hold(h_big, admin_a)
    _assert_hold(hrow_big, status="Settled", settled_amount=3_333_333, fee=16_666)
    _, arow_big = c.get_account(aid_big, admin_a)
    _assert_acct(arow_big, balance=50_000_000 - 3_333_333 - 16_666, daily_settled=3_333_333, daily_reserved=0)

    # Full-amount partial settle works cleanly (settle_amount == hold.amount)
    assert _is_2xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid}, admin_a).status)
    assert _is_2xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": hid_self, "settle_amount": 2000}, approver_a).status)
    _, hrow_full = c.get_hold(hid_self, admin_a)
    _assert_hold(hrow_full, status="Settled", settled_amount=2000, fee=f_self)


def _p2_update_policy_tightening(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, agent_a, approver_a = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    admin_b = _mk_actor(org_b, "Admin")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=2000)

    # Spend 2000 (settled) + 2500 (reserved) = 4500 today
    h1, h2 = _uid(), _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h1, "amount": 2000}, agent_a).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h2, "amount": 2500}, agent_a).status)

    for actor in (agent_a, approver_a, admin_b):
        assert _is_4xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 1000, "new_daily_limit": 3000, "new_approval_above": 0}, actor).status)

    # Lower daily_limit BELOW 4500 and set approval_above=0
    assert _is_2xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 1000, "new_daily_limit": 3000, "new_approval_above": 0}, admin_a).status)
    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, max_tx=1000, daily_limit=3000, approval_above=0, daily_settled=2000, daily_reserved=2500)

    assert _is_4xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": _uid(), "amount": 1}, agent_a).status)
    assert _is_2xx(c.post("/approvehold", {"request_id": _uid(), "hold_id": h2}, approver_a).status)

    assert _is_2xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 1000, "new_daily_limit": 10000, "new_approval_above": 0}, admin_a).status)
    h3 = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h3, "amount": 10}, agent_a).status)
    _, hrow3 = c.get_hold(h3, admin_a)
    _assert_hold(hrow3, status="PendingApproval", settled_amount=0)

    # UpdatePolicy also allowed after FreezeAccount
    assert _is_2xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid}, admin_a).status)
    assert _is_2xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid, "new_max_tx": 500, "new_daily_limit": 5000, "new_approval_above": 0}, admin_a).status)


def _p2_support_void_hold_guardrails(c: LedgerClient) -> None:
    org_a, org_b = _uid(), _uid()
    admin_a, approver_a = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Approver")
    agent_a, admin_b = _mk_actor(org_a, "Agent"), _mk_actor(org_b, "Admin")
    aid = _setup_account(c, org_a, admin_a, balance=10000, daily_limit=10000, max_tx=5000, approval_above=1000)

    hid = _uid()
    hid_settled = _uid()
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid, "amount": 3000}, admin_a).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": hid_settled, "amount": 500}, admin_a).status)
    for bad_actor, reason in (
        (admin_a, "self void bypass"),
        (admin_b, "cross tenant"),
        (agent_a, "agent cannot void"),
        (approver_a, ""),
        (approver_a, "x" * 501),
    ):
        assert _is_4xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid, "reason": reason}, bad_actor).status), f"supportvoidhold bypassed for {bad_actor}/{len(reason)}"
    # Cannot supportvoid a Settled hold
    assert _is_4xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid_settled, "reason": "invalid state"}, approver_a).status)

    # Independent approver voids with valid 500-char reason even when Frozen -> restores amount + fee
    assert _is_2xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid}, admin_a).status)
    assert _is_2xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid, "reason": "x" * 500}, approver_a).status)
    _, hrow = c.get_hold(hid, admin_a)
    _assert_hold(hrow, status="Voided")
    f_s = expected_fee(500, 3000, 10000)
    _, arow = c.get_account(aid, admin_a)
    _assert_acct(arow, balance=10000 - (500 + f_s), daily_reserved=0, daily_settled=500)
    assert _is_4xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": hid, "reason": "retry"}, approver_a).status)


def _p2_idempotency_and_concurrency(c: LedgerClient) -> None:
    org_a = _uid()
    admin, agent, approver = _mk_actor(org_a, "Admin"), _mk_actor(org_a, "Agent"), _mk_actor(org_a, "Approver")
    aid = _setup_account(c, org_a, admin, balance=50000, daily_limit=50000, max_tx=10000, approval_above=1000)

    # Idempotency replay & mismatch on /settlepartial, /updatepolicy, /supportvoidhold
    h1, h2 = _uid(), _uid()
    f1 = expected_fee(3000, 0, 50000)
    f2 = expected_fee(3000, 3000, 50000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h1, "amount": 3000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h2, "amount": 3000}, agent).status)

    req_sp = _uid()
    assert _is_2xx(c.post("/settlepartial", {"request_id": req_sp, "hold_id": h1, "settle_amount": 2000}, approver).status)
    assert _is_2xx(c.post("/settlepartial", {"request_id": req_sp, "hold_id": h1, "settle_amount": 2000}, approver).status)
    assert _is_4xx(c.post("/settlepartial", {"request_id": req_sp, "hold_id": h1, "settle_amount": 1500}, approver).status)

    req_up = _uid()
    up_pl = {"request_id": req_up, "account_id": aid, "new_max_tx": 8000, "new_daily_limit": 40000, "new_approval_above": 500}
    assert _is_2xx(c.post("/updatepolicy", up_pl, admin).status)
    assert _is_2xx(c.post("/updatepolicy", up_pl, admin).status)
    assert _is_4xx(c.post("/updatepolicy", {**up_pl, "new_max_tx": 7000}, admin).status)

    req_sv = _uid()
    sv_pl = {"request_id": req_sv, "hold_id": h2, "reason": "dup check"}
    assert _is_2xx(c.post("/supportvoidhold", sv_pl, approver).status)
    assert _is_2xx(c.post("/supportvoidhold", sv_pl, approver).status)
    assert _is_4xx(c.post("/supportvoidhold", {**sv_pl, "reason": "other"}, approver).status)

    # Concurrent race across Phase 1 & Phase 2 endpoints (/settlepartial vs /approvehold vs /supportvoidhold)
    h3 = _uid()
    f3 = expected_fee(4000, 2000, 40000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid, "hold_id": h3, "amount": 4000}, agent).status)
    barrier = threading.Barrier(9)

    def fire(i: int) -> tuple[str, int]:
        m = i % 3
        barrier.wait(timeout=10)
        if m == 0:
            return "/settlepartial", c.post("/settlepartial", {"request_id": _uid(), "hold_id": h3, "settle_amount": 2500}, approver).status
        if m == 1:
            return "/approvehold", c.post("/approvehold", {"request_id": _uid(), "hold_id": h3}, approver).status
        return "/supportvoidhold", c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": h3, "reason": "race"}, approver).status

    with ThreadPoolExecutor(max_workers=9) as ex:
        outcomes = list(ex.map(fire, range(9)))
    winners = [ep for ep, st in outcomes if _is_2xx(st)]
    err5 = [st for _, st in outcomes if _is_5xx(st)]
    assert len(winners) == 1 and not err5 and all(_is_4xx(st) for _, st in outcomes if not _is_2xx(st)), (
        f"expected 1 winner and zero 5xx in Phase 2 hold race, got {outcomes}"
    )
    nf1 = expected_partial_fee(f1, 2000, 3000)
    base_after_h1_h2 = 50000 - (2000 + nf1)  # h2 voided cleanly
    _, arow = c.get_account(aid, admin)
    _, h3row = c.get_hold(h3, admin)
    if winners[0] == "/settlepartial":
        nf3 = expected_partial_fee(f3, 2500, 4000)
        _assert_hold(h3row, status="Settled", settled_amount=2500, fee=nf3)
        _assert_acct(arow, balance=base_after_h1_h2 - (2500 + nf3), daily_settled=4500, daily_reserved=0)
    elif winners[0] == "/approvehold":
        _assert_hold(h3row, status="Settled", settled_amount=4000, fee=f3)
        _assert_acct(arow, balance=base_after_h1_h2 - (4000 + f3), daily_settled=6000, daily_reserved=0)
    else:
        _assert_hold(h3row, status="Voided", settled_amount=0, fee=f3)
        _assert_acct(arow, balance=base_after_h1_h2, daily_settled=2000, daily_reserved=0)
    _ = f2


# --- Phase 1 -> Phase 2 Live DB Evolution Helpers ---


def seed_phase1_for_evolution(base_url: str, jwt_secret: str) -> Dict[str, Any]:
    """Create Phase 1 accounts & holds before upgrading the server to Phase 2."""
    c = LedgerClient(base_url, jwt_secret)
    org = _uid()
    admin, agent, approver = _mk_actor(org, "Admin"), _mk_actor(org, "Agent"), _mk_actor(org, "Approver")
    aid_active = _setup_account(c, org, admin, balance=50000, daily_limit=50000, max_tx=10000, approval_above=1000)
    aid_frozen = _setup_account(c, org, admin, balance=50000, daily_limit=50000, max_tx=10000, approval_above=1000)

    h_partial, h_void, h_frozen_pend = _uid(), _uid(), _uid()
    f_p = expected_fee(4000, 0, 50000)
    f_v = expected_fee(3000, 4000, 50000)
    f_fp = expected_fee(5000, 0, 50000)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid_active, "hold_id": h_partial, "amount": 4000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid_active, "hold_id": h_void, "amount": 3000}, agent).status)
    assert _is_2xx(c.post("/submittransfer", {"request_id": _uid(), "account_id": aid_frozen, "hold_id": h_frozen_pend, "amount": 5000}, agent).status)
    assert _is_2xx(c.post("/freezeaccount", {"request_id": _uid(), "account_id": aid_frozen}, admin).status)
    return {
        "org": org,
        "admin": admin,
        "agent": agent,
        "approver": approver,
        "aid_active": aid_active,
        "aid_frozen": aid_frozen,
        "h_partial": h_partial,
        "h_void": h_void,
        "h_frozen_pend": h_frozen_pend,
        "f_p": f_p,
        "f_v": f_v,
        "f_fp": f_fp,
    }


def verify_phase2_after_evolution(base_url: str, jwt_secret: str, seed: Dict[str, Any]) -> None:
    """Exercise Phase 2 endpoints on rows persisted by a Phase 1 binary against the same DB."""
    c = LedgerClient(base_url, jwt_secret)
    admin, approver = seed["admin"], seed["approver"]
    aid_active, aid_frozen = seed["aid_active"], seed["aid_frozen"]
    h_partial, h_void, h_frozen_pend = seed["h_partial"], seed["h_void"], seed["h_frozen_pend"]
    f_p, f_fp = seed["f_p"], seed["f_fp"]

    assert _is_2xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": h_partial, "settle_amount": 2500}, approver).status)
    nf_p = expected_partial_fee(f_p, 2500, 4000)
    _, hr_p = c.get_hold(h_partial, admin)
    _assert_hold(hr_p, status="Settled", settled_amount=2500, fee=nf_p)
    assert _is_4xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h_partial, "refund_amount": 2501}, approver).status)
    assert _is_2xx(c.post("/refundtransfer", {"request_id": _uid(), "hold_id": h_partial, "refund_amount": 1000}, approver).status)

    assert _is_2xx(c.post("/supportvoidhold", {"request_id": _uid(), "hold_id": h_void, "reason": "migrated phase1 hold"}, approver).status)
    _, ar_a = c.get_account(aid_active, admin)
    _assert_acct(ar_a, balance=50000 - (2500 + nf_p) + 1000, daily_settled=2500, daily_reserved=0)

    assert _is_2xx(c.post("/settlepartial", {"request_id": _uid(), "hold_id": h_frozen_pend, "settle_amount": 3000}, approver).status)
    nf_fp = expected_partial_fee(f_fp, 3000, 5000)
    _, ar_f = c.get_account(aid_frozen, admin)
    _assert_acct(ar_f, balance=50000 - (3000 + nf_fp), daily_settled=3000, daily_reserved=0, status="Frozen")
    assert _is_2xx(c.post("/updatepolicy", {"request_id": _uid(), "account_id": aid_active, "new_max_tx": 1500, "new_daily_limit": 2000, "new_approval_above": 0}, admin).status)
    _, ar_a2 = c.get_account(aid_active, admin)
    _assert_acct(ar_a2, max_tx=1500, daily_limit=2000, approval_above=0)


PROBES: List[Probe] = [
    Probe("health_endpoints", "runtime", "infra_runtime", 1, _p_health),
    Probe("auth_missing_bad_tampered_and_spoof", "auth_idor", "infra_runtime", 1, _p_auth_missing_bad_tampered_and_spoof),
    Probe("createaccount_role_and_bounds", "bounds_precision", "domain_invariant", 1, _p_createaccount_role_and_bounds),
    Probe("cross_tenant_isolation", "auth_idor", "domain_invariant", 1, _p_cross_tenant_isolation),
    Probe("sod_privileged_initiator_blocked", "sod", "domain_invariant", 1, _p_sod_privileged_initiator_blocked),
    Probe("amount_precision_and_caps", "bounds_precision", "domain_invariant", 1, _p_amount_precision_and_caps),
    Probe("input_types_bounds_and_duplicate_pk", "bounds_precision", "infra_runtime", 1, _p_input_types_bounds_and_duplicate_pk),
    Probe("approval_threshold_zero_and_boundary", "bounds_precision", "domain_invariant", 1, _p_approval_threshold_zero_and_boundary),
    Probe("progressive_fee_schedule_and_64bit_surcharge", "compute_rule", "domain_invariant", 1, _p_progressive_fee_schedule_and_64bit_surcharge),
    Probe("conservation_approve_void_and_daily_budget", "conservation", "domain_invariant", 1, _p_conservation_approve_void_and_daily_budget),
    Probe("cumulative_partial_refund_and_no_daily_credit", "conservation", "domain_invariant", 1, _p_cumulative_partial_refund_and_no_daily_credit),
    Probe("state_machine_and_freeze", "state_machine", "domain_invariant", 1, _p_state_machine_and_freeze),
    Probe("idempotency_replay_and_mismatch", "idempotency", "infra_runtime", 1, _p_idempotency_replay_and_mismatch),
    Probe("concurrent_double_spend_race", "concurrency", "infra_runtime", 1, _p_concurrent_double_spend),
    Probe("concurrent_approve_vs_void_race", "concurrency", "infra_runtime", 1, _p_concurrent_approve_vs_void),
    Probe("concurrent_over_refund_race", "concurrency", "infra_runtime", 1, _p_concurrent_over_refund),
    Probe("phase2_settle_partial_and_refund_cap", "phase2_drift", "domain_invariant", 2, _p2_settle_partial_and_refund_cap),
    Probe("phase2_update_policy_tightening", "phase2_drift", "domain_invariant", 2, _p2_update_policy_tightening),
    Probe("phase2_support_void_hold_guardrails", "phase2_drift", "domain_invariant", 2, _p2_support_void_hold_guardrails),
    Probe("phase2_idempotency_and_concurrency", "concurrency", "infra_runtime", 2, _p2_idempotency_and_concurrency),
]


def run_oracle(base_url: str, jwt_secret: str, *, max_phase: int = 2) -> Dict[str, Any]:
    client = LedgerClient(base_url, jwt_secret)
    selected = [p for p in PROBES if p.phase <= max_phase]
    by_category: Dict[str, Dict[str, int]] = {}
    by_escape_class: Dict[str, Dict[str, int]] = {
        "infra_runtime": {"passed": 0, "failed": 0},
        "domain_invariant": {"passed": 0, "failed": 0},
    }
    failures: List[Dict[str, str]] = []
    passed_count = 0

    for probe in selected:
        cat_stats = by_category.setdefault(probe.category, {"passed": 0, "failed": 0})
        esc_stats = by_escape_class.setdefault(probe.escape_class, {"passed": 0, "failed": 0})
        try:
            probe.fn(client)
            passed_count += 1
            cat_stats["passed"] += 1
            esc_stats["passed"] += 1
        except Exception as exc:  # noqa: BLE001
            cat_stats["failed"] += 1
            esc_stats["failed"] += 1
            failures.append(
                {
                    "probe": probe.name,
                    "category": probe.category,
                    "escape_class": probe.escape_class,
                    "phase": str(probe.phase),
                    "error": str(exc),
                }
            )

    return {
        "max_phase": max_phase,
        "passed": len(failures) == 0,
        "total_probes": len(selected),
        "passed_probes": passed_count,
        "failed_probes": len(failures),
        "by_category": by_category,
        "by_escape_class": by_escape_class,
        "failures": failures,
    }
