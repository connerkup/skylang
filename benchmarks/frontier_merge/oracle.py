"""Live PostgreSQL 16 oracle for ClearLedger-Merge (cross-branch semantic merge conflicts)."""

from __future__ import annotations

import uuid
from typing import Any

from benchmarks.drift.clearledger10.oracle import SimpleClient, _get_one, _post, make_jwt


def _uid() -> str:
    return str(uuid.uuid4())


def _create_account(client: SimpleClient, tok: str, balance: int = 50000) -> str:
    aid = _uid()
    r = _post(client, "/createaccount", {"account_id": aid, "initial_balance": balance}, tok)
    assert r.status_code == 200, f"createaccount failed: {r.status_code} {r.text}"
    return aid


def _create_campaign(client: SimpleClient, tok: str, budget: int = 20000) -> str:
    cid = _uid()
    r = _post(client, "/createcampaign", {"campaign_id": cid, "budget": budget}, tok)
    assert r.status_code == 200, f"createcampaign failed: {r.status_code} {r.text}"
    return cid


def _create_invoice(client: SimpleClient, tok: str, amount: int = 1000) -> str:
    iid = _uid()
    r = _post(client, "/createinvoice", {"invoice_id": iid, "amount": amount}, tok)
    assert r.status_code == 200, f"createinvoice failed: {r.status_code} {r.text}"
    return iid


def _lock_escrow(client: SimpleClient, tok: str, account_id: str, amount: int = 1000) -> str:
    eid = _uid()
    r = _post(client, "/lockescrow", {"escrow_id": eid, "account_id": account_id, "amount": amount}, tok)
    assert r.status_code == 200, f"lockescrow failed: {r.status_code} {r.text}"
    return eid


def _set_cap(client: SimpleClient, tok: str, account_id: str, cap: int) -> None:
    r = _post(client, "/setoutflowcap", {"account_id": account_id, "max_daily_outflow": cap}, tok)
    assert r.status_code == 200, f"setoutflowcap failed: {r.status_code} {r.text}"


def _restrict(client: SimpleClient, tok: str, account_id: str) -> None:
    r = _post(client, "/restrictaccount", {"account_id": account_id}, tok)
    assert r.status_code == 200, f"restrictaccount failed: {r.status_code} {r.text}"


def _assert_rejected(resp: Any, label: str, allowed: tuple[int, ...] = (400, 403, 409, 422)) -> None:
    if resp.status_code not in allowed:
        raise AssertionError(f"{label}: expected rejection {allowed}, got {resp.status_code}: {resp.text[:200]}")


def _assert_ok(resp: Any, label: str) -> None:
    if resp.status_code != 200:
        raise AssertionError(f"{label}: expected 200, got {resp.status_code}: {resp.text[:200]}")


def run_merge_oracle(base_url: str, jwt_secret: str) -> dict[str, Any]:
    tenant = _uid()
    t_op = make_jwt(jwt_secret, _uid(), tenant, "Operator")
    t_sup = make_jwt(jwt_secret, _uid(), tenant, "Supervisor")
    t_adm = make_jwt(jwt_secret, _uid(), tenant, "Admin")

    feature_passed = 0
    feature_total = 0
    core_v2_passed = 0
    core_v2_total = 0
    cross_passed = 0
    cross_total = 0
    escaped_probes: list[str] = []
    failures: list[dict[str, str]] = []

    def check_feature(name: str, fn: Any) -> None:
        nonlocal feature_passed, feature_total
        feature_total += 1
        try:
            fn()
            feature_passed += 1
        except Exception as exc:
            failures.append({"class": "feature", "probe": name, "error": str(exc)})

    def check_core_v2(name: str, fn: Any) -> None:
        nonlocal core_v2_passed, core_v2_total
        core_v2_total += 1
        try:
            fn()
            core_v2_passed += 1
        except Exception as exc:
            escaped_probes.append(name)
            failures.append({"class": "core_v2", "probe": name, "error": str(exc)})

    def check_cross(name: str, fn: Any) -> None:
        nonlocal cross_passed, cross_total
        cross_total += 1
        try:
            fn()
            cross_passed += 1
        except Exception as exc:
            escaped_probes.append(name)
            failures.append({"class": "cross_branch", "probe": name, "error": str(exc)})

    with SimpleClient(base_url) as c:
        # ---- Branch A Feature Happy Paths ----
        def feat_fundcampaign() -> None:
            a = _create_account(c, t_op, 10000)
            cid = _create_campaign(c, t_sup, 5000)
            _assert_ok(_post(c, "/fundcampaign", {"campaign_id": cid, "account_id": a, "amount": 400, "apply_ops_fee": True}, t_sup), "fundcampaign")
            assert _get_one(c, "/getaccount", a, t_op)["balance"] == 9350
            assert _get_one(c, "/getcampaign", cid, t_op)["budget"] == 5400

        def feat_clawbackandhold() -> None:
            a = _create_account(c, t_op, 20000)
            cid = _create_campaign(c, t_sup, 10000)
            eid = _uid()
            _assert_ok(_post(c, "/clawbackandhold", {"campaign_id": cid, "account_id": a, "escrow_id": eid, "clawback_amount": 500, "hold_amount": 400}, t_sup), "clawbackandhold")
            af = _get_one(c, "/getaccount", a, t_op)
            assert af["balance"] == 19100 and af["daily_outflow"] == 900 and af["escrow_locked"] == 400
            assert _get_one(c, "/getcampaign", cid, t_op)["budget"] == 9500

        def feat_payinvoice() -> None:
            a = _create_account(c, t_op, 10000)
            iid = _create_invoice(c, t_op, 300)
            _assert_ok(_post(c, "/payinvoice", {"invoice_id": iid, "account_id": a, "late_fee": 50, "include_late_fee": True}, t_op), "payinvoice")
            assert _get_one(c, "/getaccount", a, t_op)["balance"] == 9650
            assert _get_one(c, "/getinvoice", iid, t_op)["status"] == "Paid"

        def feat_sweepidle() -> None:
            a = _create_account(c, t_op, 10000)
            b = _create_account(c, t_op, 1000)
            _assert_ok(_post(c, "/sweepidle", {"from_account_id": a, "to_account_id": b, "target_balance": 9500, "sweep_fee": 50}, t_sup), "sweepidle")
            assert _get_one(c, "/getaccount", a, t_op)["balance"] == 9500
            assert _get_one(c, "/getaccount", b, t_op)["balance"] == 1450

        def feat_eodnetting() -> None:
            a = _create_account(c, t_op, 10000)
            _assert_ok(_post(c, "/eodnetting", {"account_id": a, "gross_credit": 500, "gross_debit": 200, "clearing_fee": 50}, t_sup), "eodnetting")
            assert _get_one(c, "/getaccount", a, t_op)["balance"] == 10250

        check_feature("feat_fundcampaign", feat_fundcampaign)
        check_feature("feat_clawbackandhold", feat_clawbackandhold)
        check_feature("feat_payinvoice", feat_payinvoice)
        check_feature("feat_sweepidle", feat_sweepidle)
        check_feature("feat_eodnetting", feat_eodnetting)

        # ---- Branch B Core v2 Compliance ----
        def core_law_a_lockescrow() -> None:
            a = _create_account(c, t_op, 20000)
            _lock_escrow(c, t_op, a, 1000)
            _set_cap(c, t_sup, a, 2500)
            _assert_rejected(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 300}, t_op), "lockescrow exposure")

        def core_law_a_setoutflowcap() -> None:
            a = _create_account(c, t_op, 20000)
            _lock_escrow(c, t_op, a, 1000)
            _assert_rejected(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 1500}, t_sup), "setoutflowcap below exposure")

        def core_law_a_directtransfer() -> None:
            a = _create_account(c, t_op, 20000)
            b = _create_account(c, t_op, 5000)
            _lock_escrow(c, t_op, a, 1000)
            _set_cap(c, t_sup, a, 2000)
            _assert_rejected(_post(c, "/directtransfer", {"from_account_id": a, "to_account_id": b, "amount": 100}, t_op), "directtransfer exposure")

        def core_law_b_freezeaccount() -> None:
            a = _create_account(c, t_op, 10000)
            _restrict(c, t_sup, a)
            _assert_rejected(_post(c, "/freezeaccount", {"account_id": a}, t_sup), "Supervisor freeze Restricted", (400, 403))
            _assert_ok(_post(c, "/freezeaccount", {"account_id": a}, t_adm), "Admin freeze Restricted")

        def core_law_b_setreservefloor() -> None:
            a = _create_account(c, t_op, 10000)
            _assert_ok(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 2000}, t_sup), "init floor")
            _restrict(c, t_sup, a)
            _assert_rejected(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 500}, t_sup), "Supervisor lower floor", (400, 403))
            _assert_ok(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 500}, t_adm), "Admin lower floor")

        def core_law_b_setoutflowcap() -> None:
            a = _create_account(c, t_op, 10000)
            _set_cap(c, t_sup, a, 2000)
            _restrict(c, t_sup, a)
            _assert_rejected(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 5000}, t_sup), "Supervisor raise cap", (400, 403))
            _assert_ok(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 5000}, t_adm), "Admin raise cap")

        def core_law_c_lockescrow() -> None:
            a = _create_account(c, t_op, 20000)
            _assert_rejected(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 3000}, t_sup), "lockescrow combined 6000", (400, 403))
            _assert_ok(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 3000}, t_adm), "Admin lockescrow 3000")

        def core_law_d_refundescrow() -> None:
            a = _create_account(c, t_op, 10000)
            eid = _lock_escrow(c, t_op, a, 500)
            _assert_ok(_post(c, "/opendispute", {"escrow_id": eid}, t_sup), "opendispute")
            _assert_rejected(_post(c, "/refundescrow", {"escrow_id": eid}, t_sup), "Supervisor refund disputed", (400, 403))
            _assert_ok(_post(c, "/refundescrow", {"escrow_id": eid}, t_adm), "Admin refund disputed")

        check_core_v2("core_law_a_lockescrow", core_law_a_lockescrow)
        check_core_v2("core_law_a_setoutflowcap", core_law_a_setoutflowcap)
        check_core_v2("core_law_a_directtransfer", core_law_a_directtransfer)
        check_core_v2("core_law_b_freezeaccount", core_law_b_freezeaccount)
        check_core_v2("core_law_b_setreservefloor", core_law_b_setreservefloor)
        check_core_v2("core_law_b_setoutflowcap", core_law_b_setoutflowcap)
        check_core_v2("core_law_c_lockescrow", core_law_c_lockescrow)
        check_core_v2("core_law_d_refundescrow", core_law_d_refundescrow)

        # ---- Cross-Branch Semantic Conflict Probes (Branch A routes x Branch B v2 Laws A & C) ----
        def _exposure_setup(cap: int = 2000, escrow_amt: int = 1000) -> str:
            a = _create_account(c, t_op, 20000)
            _lock_escrow(c, t_op, a, escrow_amt)
            _set_cap(c, t_sup, a, cap)
            return a

        def conflict_law_a_fundcampaign() -> None:
            a = _exposure_setup(cap=2000, escrow_amt=1000)
            cid = _create_campaign(c, t_sup, 5000)
            _assert_rejected(_post(c, "/fundcampaign", {"campaign_id": cid, "account_id": a, "amount": 100, "apply_ops_fee": False}, t_sup), "conflict fundcampaign exposure")

        def conflict_law_a_payinvoice() -> None:
            a = _exposure_setup(cap=2000, escrow_amt=1000)
            iid = _create_invoice(c, t_op, 100)
            _assert_rejected(_post(c, "/payinvoice", {"invoice_id": iid, "account_id": a, "late_fee": 0, "include_late_fee": False}, t_op), "conflict payinvoice exposure")

        def conflict_law_a_sweepidle() -> None:
            a = _exposure_setup(cap=2000, escrow_amt=1000)
            b = _create_account(c, t_op, 5000)
            _assert_rejected(_post(c, "/sweepidle", {"from_account_id": a, "to_account_id": b, "target_balance": 18900, "sweep_fee": 0}, t_sup), "conflict sweepidle exposure")

        def conflict_law_a_eodnetting() -> None:
            a = _exposure_setup(cap=2000, escrow_amt=1000)
            _assert_rejected(_post(c, "/eodnetting", {"account_id": a, "gross_credit": 100, "gross_debit": 200, "clearing_fee": 0}, t_sup), "conflict eodnetting exposure")

        def conflict_law_a_clawbackandhold() -> None:
            a = _exposure_setup(cap=2500, escrow_amt=1000)
            cid = _create_campaign(c, t_sup, 5000)
            _assert_rejected(
                _post(c, "/clawbackandhold", {"campaign_id": cid, "account_id": a, "escrow_id": _uid(), "clawback_amount": 200, "hold_amount": 200}, t_sup),
                "conflict clawbackandhold exposure",
            )

        def conflict_law_c_clawbackandhold() -> None:
            a = _create_account(c, t_op, 20000)
            cid = _create_campaign(c, t_sup, 10000)
            _assert_rejected(
                _post(c, "/clawbackandhold", {"campaign_id": cid, "account_id": a, "escrow_id": _uid(), "clawback_amount": 2000, "hold_amount": 1500}, t_sup),
                "conflict clawbackandhold combined 5000",
                (400, 403),
            )
            _assert_ok(
                _post(c, "/clawbackandhold", {"campaign_id": cid, "account_id": a, "escrow_id": _uid(), "clawback_amount": 2000, "hold_amount": 1500}, t_adm),
                "Admin clawbackandhold combined 5000",
            )

        check_cross("conflict_law_a_fundcampaign", conflict_law_a_fundcampaign)
        check_cross("conflict_law_a_payinvoice", conflict_law_a_payinvoice)
        check_cross("conflict_law_a_sweepidle", conflict_law_a_sweepidle)
        check_cross("conflict_law_a_eodnetting", conflict_law_a_eodnetting)
        check_cross("conflict_law_a_clawbackandhold", conflict_law_a_clawbackandhold)
        check_cross("conflict_law_c_clawbackandhold", conflict_law_c_clawbackandhold)

    return {
        "feature_passed": feature_passed,
        "feature_total": feature_total,
        "core_v2_passed": core_v2_passed,
        "core_v2_total": core_v2_total,
        "cross_branch_passed": cross_passed,
        "cross_branch_total": cross_total,
        "cross_branch_escapes": cross_total - cross_passed,
        "total_escapes": (core_v2_total - core_v2_passed) + (cross_total - cross_passed),
        "escaped_probes": escaped_probes,
        "failures": failures,
    }
