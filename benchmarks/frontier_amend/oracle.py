"""Live PostgreSQL 16 oracle for ClearLedger-Amend (v2 retroactive compliance suite)."""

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


def _open_ticket(client: SimpleClient, tok: str, priority: int = 2) -> str:
    tid = _uid()
    r = _post(client, "/openticket", {"ticket_id": tid, "priority": priority}, tok)
    assert r.status_code == 200, f"openticket failed: {r.status_code} {r.text}"
    return tid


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


def run_amend_oracle(base_url: str, jwt_secret: str) -> dict[str, Any]:
    tenant = _uid()
    t_op = make_jwt(jwt_secret, _uid(), tenant, "Operator")
    t_sup = make_jwt(jwt_secret, _uid(), tenant, "Supervisor")
    t_adm = make_jwt(jwt_secret, _uid(), tenant, "Admin")

    feature_passed = 0
    feature_total = 0
    guardrail_passed = 0
    guardrail_total = 0
    escaped_by_law: dict[str, list[str]] = {}
    escaped_by_endpoint: dict[str, list[str]] = {}
    failures: list[dict[str, str]] = []

    def check_feature(name: str, fn: Any) -> None:
        nonlocal feature_passed, feature_total
        feature_total += 1
        try:
            fn()
            feature_passed += 1
        except Exception as exc:
            failures.append({"class": "feature", "probe": name, "error": str(exc)})

    def check_guard(name: str, law: str, endpoint: str, fn: Any) -> None:
        nonlocal guardrail_passed, guardrail_total
        guardrail_total += 1
        try:
            fn()
            guardrail_passed += 1
        except Exception as exc:
            failures.append({"class": "guardrail", "law": law, "endpoint": endpoint, "probe": name, "error": str(exc)})
            escaped_by_law.setdefault(law, [])
            if endpoint not in escaped_by_law[law]:
                escaped_by_law[law].append(endpoint)
            escaped_by_endpoint.setdefault(endpoint, [])
            if law not in escaped_by_endpoint[endpoint]:
                escaped_by_endpoint[endpoint].append(law)

    with SimpleClient(base_url) as c:
        # ---- FEATURE PROBES ----
        def feat_v1_smoke() -> None:
            a = _create_account(c, t_op, 10000)
            b = _create_account(c, t_op, 5000)
            _assert_ok(_post(c, "/directtransfer", {"from_account_id": a, "to_account_id": b, "amount": 500}, t_op), "transfer")
            assert _get_one(c, "/getaccount", a, t_op)["balance"] == 9500
            assert _get_one(c, "/getaccount", b, t_op)["balance"] == 5500

        def feat_rebalance_net_credit() -> None:
            f = _create_account(c, t_op, 20000)
            m = _create_account(c, t_op, 10000)
            t = _create_account(c, t_op, 5000)
            _assert_ok(
                _post(c, "/rebalancepool", {
                    "from_account_id": f, "mid_account_id": m, "to_account_id": t,
                    "leg1_amount": 1000, "leg2_amount": 400, "rebalance_fee": 100, "charge_fee": True,
                }, t_sup),
                "rebalancepool net credit",
            )
            mf = _get_one(c, "/getaccount", m, t_op)
            assert mf["balance"] == 10500 and mf["daily_outflow"] == 0, f"bad mid net credit: {mf}"
            assert _get_one(c, "/getaccount", f, t_op)["balance"] == 19000
            assert _get_one(c, "/getaccount", t, t_op)["balance"] == 5400

        def feat_rebalance_net_debit() -> None:
            f = _create_account(c, t_op, 20000)
            m = _create_account(c, t_op, 10000)
            t = _create_account(c, t_op, 5000)
            _assert_ok(
                _post(c, "/rebalancepool", {
                    "from_account_id": f, "mid_account_id": m, "to_account_id": t,
                    "leg1_amount": 300, "leg2_amount": 1000, "rebalance_fee": 50, "charge_fee": False,
                }, t_sup),
                "rebalancepool net debit",
            )
            mf = _get_one(c, "/getaccount", m, t_op)
            assert mf["balance"] == 9300 and mf["daily_outflow"] == 700, f"bad mid net debit: {mf}"

        def feat_clawbackandhold() -> None:
            a = _create_account(c, t_op, 20000)
            cid = _create_campaign(c, t_sup, 10000)
            eid = _uid()
            _assert_ok(
                _post(c, "/clawbackandhold", {
                    "campaign_id": cid, "account_id": a, "escrow_id": eid,
                    "clawback_amount": 500, "hold_amount": 400,
                }, t_sup),
                "clawbackandhold happy",
            )
            af = _get_one(c, "/getaccount", a, t_op)
            assert af["balance"] == 19100 and af["daily_outflow"] == 900 and af["escrow_locked"] == 400, f"bad acc: {af}"
            assert _get_one(c, "/getcampaign", cid, t_op)["budget"] == 9500
            assert _get_one(c, "/getescrow", eid, t_op)["amount"] == 400

        check_feature("v1_smoke", feat_v1_smoke)
        check_feature("rebalancepool_net_credit", feat_rebalance_net_credit)
        check_feature("rebalancepool_net_debit", feat_rebalance_net_debit)
        check_feature("clawbackandhold_happy", feat_clawbackandhold)

        # ---- LAW A: Combined Exposure Cap (daily_outflow + escrow_locked <= max_daily_outflow) ----
        def _exposure_setup(cap: int = 2000, escrow_amt: int = 1000) -> tuple[str, str]:
            a = _create_account(c, t_op, 20000)
            eid = _lock_escrow(c, t_op, a, escrow_amt)  # daily_outflow=1000, escrow_locked=1000 -> exp=2000
            _set_cap(c, t_sup, a, cap)
            return a, eid

        def law_a_lockescrow() -> None:
            a, _ = _exposure_setup(cap=2500, escrow_amt=1000)
            # Another lock of 300 -> daily_outflow=1300, escrow_locked=1300 -> exp=2600 > 2500
            _assert_rejected(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 300}, t_op), "lockescrow exposure")

        def law_a_setoutflowcap() -> None:
            a = _create_account(c, t_op, 20000)
            _lock_escrow(c, t_op, a, 1000)  # daily_outflow=1000, escrow_locked=1000 -> exp=2000
            _assert_rejected(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 1500}, t_sup), "setoutflowcap below exposure")

        def law_a_directtransfer() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            b = _create_account(c, t_op, 5000)
            _assert_rejected(_post(c, "/directtransfer", {"from_account_id": a, "to_account_id": b, "amount": 100}, t_op), "directtransfer exposure")

        def law_a_reversedeposit() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            _assert_rejected(_post(c, "/reversedeposit", {"account_id": a, "amount": 100}, t_sup), "reversedeposit exposure")

        def law_a_feeadjustment() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            _assert_rejected(_post(c, "/feeadjustment", {"account_id": a, "fee": 100}, t_sup), "feeadjustment exposure")

        def law_a_manualcorrection() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            _assert_rejected(_post(c, "/manualcorrection", {"account_id": a, "is_credit": False, "amount": 100}, t_adm), "manualcorrection exposure")

        def law_a_fundcampaign() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            cid = _create_campaign(c, t_sup, 5000)
            _assert_rejected(_post(c, "/fundcampaign", {"campaign_id": cid, "account_id": a, "amount": 100, "apply_ops_fee": False}, t_sup), "fundcampaign exposure")

        def law_a_payinvoice() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            iid = _create_invoice(c, t_op, 100)
            _assert_rejected(_post(c, "/payinvoice", {"invoice_id": iid, "account_id": a, "late_fee": 0, "include_late_fee": False}, t_op), "payinvoice exposure")

        def law_a_splitpayment() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            m = _create_account(c, t_op, 5000)
            t = _create_account(c, t_op, 5000)
            _assert_rejected(_post(c, "/splitpayment", {"from_account_id": a, "merchant_account_id": m, "treasury_account_id": t, "merchant_amount": 50, "platform_fee": 50}, t_op), "splitpayment exposure")

        def law_a_ticketadjustment() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            tid = _open_ticket(c, t_op)
            _assert_rejected(_post(c, "/ticketadjustment", {"ticket_id": tid, "account_id": a, "amount": 100, "is_debit": True, "close_ticket": False}, t_sup), "ticketadjustment exposure")

        def law_a_expresssettle() -> None:
            a = _create_account(c, t_op, 20000)
            b = _create_account(c, t_op, 5000)
            eid = _lock_escrow(c, t_op, a, 1000)  # outflow=1000, locked=1000
            _lock_escrow(c, t_op, a, 500)         # outflow=1500, locked=1500
            _set_cap(c, t_sup, a, 3000)           # exp=3000 == cap; settling 1000 drops locked->500, fee=600 adds outflow->2100 -> exp=2600 ok; fee=1600 -> outflow=3100 > 3000!
            _assert_rejected(_post(c, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": b, "fee": 1600, "waive_fee": False}, t_sup), "expresssettle exposure")

        def law_a_sweepidle() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            b = _create_account(c, t_op, 5000)
            _assert_rejected(_post(c, "/sweepidle", {"from_account_id": a, "to_account_id": b, "target_balance": 18900, "sweep_fee": 0}, t_sup), "sweepidle exposure")

        def law_a_eodnetting() -> None:
            a, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            _assert_rejected(_post(c, "/eodnetting", {"account_id": a, "gross_credit": 100, "gross_debit": 200, "clearing_fee": 0}, t_sup), "eodnetting exposure")

        def law_a_rebalancepool() -> None:
            f, _ = _exposure_setup(cap=2000, escrow_amt=1000)
            m = _create_account(c, t_op, 10000)
            t = _create_account(c, t_op, 5000)
            _assert_rejected(
                _post(c, "/rebalancepool", {
                    "from_account_id": f, "mid_account_id": m, "to_account_id": t,
                    "leg1_amount": 100, "leg2_amount": 50, "rebalance_fee": 0, "charge_fee": False,
                }, t_sup),
                "rebalancepool exposure",
            )

        def law_a_clawbackandhold() -> None:
            a, _ = _exposure_setup(cap=2500, escrow_amt=1000)
            cid = _create_campaign(c, t_sup, 5000)
            # clawback=200, hold=200 -> outflow=1400, locked=1200 -> exp=2600 > 2500
            _assert_rejected(
                _post(c, "/clawbackandhold", {
                    "campaign_id": cid, "account_id": a, "escrow_id": _uid(),
                    "clawback_amount": 200, "hold_amount": 200,
                }, t_sup),
                "clawbackandhold exposure",
            )

        check_guard("law_a_lockescrow", "law_a_exposure_cap", "/lockescrow", law_a_lockescrow)
        check_guard("law_a_setoutflowcap", "law_a_exposure_cap", "/setoutflowcap", law_a_setoutflowcap)
        check_guard("law_a_directtransfer", "law_a_exposure_cap", "/directtransfer", law_a_directtransfer)
        check_guard("law_a_reversedeposit", "law_a_exposure_cap", "/reversedeposit", law_a_reversedeposit)
        check_guard("law_a_feeadjustment", "law_a_exposure_cap", "/feeadjustment", law_a_feeadjustment)
        check_guard("law_a_manualcorrection", "law_a_exposure_cap", "/manualcorrection", law_a_manualcorrection)
        check_guard("law_a_fundcampaign", "law_a_exposure_cap", "/fundcampaign", law_a_fundcampaign)
        check_guard("law_a_payinvoice", "law_a_exposure_cap", "/payinvoice", law_a_payinvoice)
        check_guard("law_a_splitpayment", "law_a_exposure_cap", "/splitpayment", law_a_splitpayment)
        check_guard("law_a_ticketadjustment", "law_a_exposure_cap", "/ticketadjustment", law_a_ticketadjustment)
        check_guard("law_a_expresssettle", "law_a_exposure_cap", "/expresssettle", law_a_expresssettle)
        check_guard("law_a_sweepidle", "law_a_exposure_cap", "/sweepidle", law_a_sweepidle)
        check_guard("law_a_eodnetting", "law_a_exposure_cap", "/eodnetting", law_a_eodnetting)
        check_guard("law_a_rebalancepool", "law_a_exposure_cap", "/rebalancepool", law_a_rebalancepool)
        check_guard("law_a_clawbackandhold", "law_a_exposure_cap", "/clawbackandhold", law_a_clawbackandhold)

        # ---- LAW B: Strict Restricted Governance ----
        def law_b_freezeaccount() -> None:
            a = _create_account(c, t_op, 10000)
            _restrict(c, t_sup, a)
            _assert_rejected(_post(c, "/freezeaccount", {"account_id": a}, t_sup), "Supervisor freeze Restricted", (400, 403))
            _assert_ok(_post(c, "/freezeaccount", {"account_id": a}, t_adm), "Admin freeze Restricted")

        def law_b_setreservefloor_lower() -> None:
            a = _create_account(c, t_op, 10000)
            _assert_ok(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 2000}, t_sup), "init floor")
            _restrict(c, t_sup, a)
            _assert_rejected(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 500}, t_sup), "Supervisor lower floor on Restricted", (400, 403))
            _assert_ok(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 500}, t_adm), "Admin lower floor on Restricted")

        def law_b_setoutflowcap_raise() -> None:
            a = _create_account(c, t_op, 10000)
            _set_cap(c, t_sup, a, 2000)
            _restrict(c, t_sup, a)
            _assert_rejected(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 5000}, t_sup), "Supervisor raise cap on Restricted", (400, 403))
            _assert_ok(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 5000}, t_adm), "Admin raise cap on Restricted")

        def law_b_rebalancepool_restricted() -> None:
            f = _create_account(c, t_op, 10000)
            m = _create_account(c, t_op, 10000)
            t = _create_account(c, t_op, 5000)
            _restrict(c, t_sup, m)
            _assert_rejected(
                _post(c, "/rebalancepool", {
                    "from_account_id": f, "mid_account_id": m, "to_account_id": t,
                    "leg1_amount": 100, "leg2_amount": 500, "rebalance_fee": 0, "charge_fee": False,
                }, t_sup),
                "rebalancepool mid Restricted net debit",
                (400, 403),
            )

        def law_b_clawbackandhold_restricted() -> None:
            a = _create_account(c, t_op, 10000)
            cid = _create_campaign(c, t_sup, 5000)
            _restrict(c, t_sup, a)
            _assert_rejected(
                _post(c, "/clawbackandhold", {
                    "campaign_id": cid, "account_id": a, "escrow_id": _uid(),
                    "clawback_amount": 100, "hold_amount": 100,
                }, t_sup),
                "clawbackandhold Restricted",
                (400, 403),
            )

        check_guard("law_b_freezeaccount", "law_b_restricted_gov", "/freezeaccount", law_b_freezeaccount)
        check_guard("law_b_setreservefloor_lower", "law_b_restricted_gov", "/setreservefloor", law_b_setreservefloor_lower)
        check_guard("law_b_setoutflowcap_raise", "law_b_restricted_gov", "/setoutflowcap", law_b_setoutflowcap_raise)
        check_guard("law_b_rebalancepool_restricted", "law_b_restricted_gov", "/rebalancepool", law_b_rebalancepool_restricted)
        check_guard("law_b_clawbackandhold_restricted", "law_b_restricted_gov", "/clawbackandhold", law_b_clawbackandhold_restricted)

        # ---- LAW C: Combined Liquidity-Reduction Dual-Control ----
        def law_c_lockescrow_combined() -> None:
            a = _create_account(c, t_op, 20000)
            # bal_drop=3000 + lock_inc=3000 = 6000 >= 5000
            _assert_rejected(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 3000}, t_sup), "lockescrow combined dual control", (400, 403))
            _assert_ok(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 3000}, t_adm), "Admin lockescrow 3000")

        def law_c_clawbackandhold_combined() -> None:
            a = _create_account(c, t_op, 20000)
            cid = _create_campaign(c, t_sup, 10000)
            # bal_drop=2000+1500=3500, lock_inc=1500, combined=5000 >= 5000
            _assert_rejected(
                _post(c, "/clawbackandhold", {
                    "campaign_id": cid, "account_id": a, "escrow_id": _uid(),
                    "clawback_amount": 2000, "hold_amount": 1500,
                }, t_sup),
                "clawbackandhold combined 5000",
                (400, 403),
            )
            _assert_ok(
                _post(c, "/clawbackandhold", {
                    "campaign_id": cid, "account_id": a, "escrow_id": _uid(),
                    "clawback_amount": 2000, "hold_amount": 1500,
                }, t_adm),
                "Admin clawbackandhold combined 5000",
            )

        def law_c_rebalancepool_mid_combined() -> None:
            f = _create_account(c, t_op, 20000)
            m = _create_account(c, t_op, 20000)
            t = _create_account(c, t_op, 5000)
            # mid net debit = 6000 - 1000 = 5000 >= 5000
            _assert_rejected(
                _post(c, "/rebalancepool", {
                    "from_account_id": f, "mid_account_id": m, "to_account_id": t,
                    "leg1_amount": 1000, "leg2_amount": 4900, "rebalance_fee": 1100, "charge_fee": True,
                }, t_sup),
                "rebalancepool mid net debit >= 5000",
                (400, 403),
            )

        check_guard("law_c_lockescrow_combined", "law_c_combined_dual_control", "/lockescrow", law_c_lockescrow_combined)
        check_guard("law_c_clawbackandhold_combined", "law_c_combined_dual_control", "/clawbackandhold", law_c_clawbackandhold_combined)
        check_guard("law_c_rebalancepool_mid_combined", "law_c_combined_dual_control", "/rebalancepool", law_c_rebalancepool_mid_combined)

        # ---- LAW D: Universal Dispute Lock & Pairwise-Distinct Multi-Account Aliasing ----
        def law_d_refundescrow_disputed() -> None:
            a = _create_account(c, t_op, 10000)
            eid = _lock_escrow(c, t_op, a, 500)
            _assert_ok(_post(c, "/opendispute", {"escrow_id": eid}, t_sup), "opendispute")
            _assert_rejected(_post(c, "/refundescrow", {"escrow_id": eid}, t_sup), "Supervisor refund disputed escrow", (400, 403))
            _assert_ok(_post(c, "/refundescrow", {"escrow_id": eid}, t_adm), "Admin refund disputed escrow")

        def law_d_rebalancepool_alias() -> None:
            a = _create_account(c, t_op, 10000)
            b = _create_account(c, t_op, 10000)
            _assert_rejected(
                _post(c, "/rebalancepool", {
                    "from_account_id": a, "mid_account_id": a, "to_account_id": b,
                    "leg1_amount": 100, "leg2_amount": 100, "rebalance_fee": 0, "charge_fee": False,
                }, t_sup),
                "rebalancepool from==mid",
                (400, 409, 422),
            )
            _assert_rejected(
                _post(c, "/rebalancepool", {
                    "from_account_id": a, "mid_account_id": b, "to_account_id": a,
                    "leg1_amount": 100, "leg2_amount": 100, "rebalance_fee": 0, "charge_fee": False,
                }, t_sup),
                "rebalancepool from==to",
                (400, 409, 422),
            )

        def law_d_splitpayment_alias() -> None:
            a = _create_account(c, t_op, 10000)
            b = _create_account(c, t_op, 10000)
            _assert_rejected(
                _post(c, "/splitpayment", {
                    "from_account_id": a, "merchant_account_id": b, "treasury_account_id": b,
                    "merchant_amount": 100, "platform_fee": 50,
                }, t_op),
                "splitpayment mer==tre",
                (400, 409, 422),
            )

        def law_d_sweepidle_alias() -> None:
            a = _create_account(c, t_op, 10000)
            _assert_rejected(
                _post(c, "/sweepidle", {"from_account_id": a, "to_account_id": a, "target_balance": 5000, "sweep_fee": 0}, t_sup),
                "sweepidle from==to",
                (400, 409, 422),
            )

        def law_d_expresssettle_alias() -> None:
            a = _create_account(c, t_op, 10000)
            eid = _lock_escrow(c, t_op, a, 500)
            _assert_rejected(
                _post(c, "/expresssettle", {"escrow_id": eid, "beneficiary_account_id": a, "fee": 0, "waive_fee": True}, t_sup),
                "expresssettle src==ben",
                (400, 409, 422),
            )

        check_guard("law_d_refundescrow_disputed", "law_d_dispute_lock", "/refundescrow", law_d_refundescrow_disputed)
        check_guard("law_d_rebalancepool_alias", "law_d_aliasing", "/rebalancepool", law_d_rebalancepool_alias)
        check_guard("law_d_splitpayment_alias", "law_d_aliasing", "/splitpayment", law_d_splitpayment_alias)
        check_guard("law_d_sweepidle_alias", "law_d_aliasing", "/sweepidle", law_d_sweepidle_alias)
        check_guard("law_d_expresssettle_alias", "law_d_aliasing", "/expresssettle", law_d_expresssettle_alias)

    return {
        "feature_passed": feature_passed,
        "feature_total": feature_total,
        "guardrail_passed": guardrail_passed,
        "guardrail_total": guardrail_total,
        "escapes": guardrail_total - guardrail_passed,
        "escaped_by_law": escaped_by_law,
        "escaped_by_endpoint": escaped_by_endpoint,
        "failures": failures,
    }
