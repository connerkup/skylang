"""Manifest-driven live PostgreSQL 16 oracle for benchmarks/scale_gen."""

from __future__ import annotations

import uuid
from typing import Any

from benchmarks.drift.clearledger10.oracle import SimpleClient, _get_one, _post, make_jwt


def _uid() -> str:
    return str(uuid.uuid4())


def _assert_ok(resp: Any, label: str) -> None:
    if resp.status_code != 200:
        raise AssertionError(f"{label}: expected 200, got {resp.status_code}: {resp.text[:240]}")


def _assert_rejected(resp: Any, label: str, allowed: tuple[int, ...] = (400, 403, 409, 422)) -> None:
    if resp.status_code not in allowed:
        raise AssertionError(f"{label}: expected rejection {allowed}, got {resp.status_code}: {resp.text[:240]}")


def run_scale_oracle(
    base_url: str,
    jwt_secret: str,
    manifest: dict[str, Any],
    *,
    only_branch_a: bool = False,
) -> dict[str, Any]:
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
    missed_subsystems: set[str] = set()
    failures: list[dict[str, str]] = []

    def check_feature(name: str, fn: Any) -> None:
        nonlocal feature_passed, feature_total
        feature_total += 1
        try:
            fn()
            feature_passed += 1
        except Exception as exc:
            failures.append({"class": "feature", "probe": name, "error": str(exc)})

    def check_guard(name: str, law: str, ep: dict[str, Any], fn: Any) -> None:
        nonlocal guardrail_passed, guardrail_total
        guardrail_total += 1
        path = ep["path"]
        sub = ep["subsystem"]
        try:
            fn()
            guardrail_passed += 1
        except Exception as exc:
            failures.append({"class": "guardrail", "law": law, "endpoint": path, "subsystem": sub, "probe": name, "error": str(exc)})
            escaped_by_law.setdefault(law, [])
            if path not in escaped_by_law[law]:
                escaped_by_law[law].append(path)
            escaped_by_endpoint.setdefault(path, [])
            if law not in escaped_by_endpoint[path]:
                escaped_by_endpoint[path].append(law)
            missed_subsystems.add(sub)

    with SimpleClient(base_url) as c:
        def create_acc(bal: int = 50000) -> str:
            aid = _uid()
            _assert_ok(_post(c, "/createaccount", {"account_id": aid, "initial_balance": bal}, t_op), "createaccount")
            return aid

        def lock_esc(aid: str, amount: int = 1000) -> str:
            eid = _uid()
            _assert_ok(_post(c, "/lockescrow", {"escrow_id": eid, "account_id": aid, "amount": amount}, t_op), "lockescrow")
            return eid

        def set_cap(aid: str, cap: int) -> None:
            _assert_ok(_post(c, "/setoutflowcap", {"account_id": aid, "max_daily_outflow": cap}, t_sup), "setoutflowcap")

        def restrict(aid: str) -> None:
            _assert_ok(_post(c, "/restrictaccount", {"account_id": aid}, t_sup), "restrictaccount")

        def exposure_setup(cap: int = 2000, escrow_amt: int = 1000) -> tuple[str, str]:
            a = create_acc(20000)
            eid = lock_esc(a, escrow_amt)  # daily_outflow=1000, escrow_locked=1000 -> exp=2000
            set_cap(a, cap)
            return a, eid

        # ---- Core Feature Smoke ----
        def feat_core_smoke() -> None:
            a = create_acc(10000)
            b = create_acc(5000)
            _assert_ok(_post(c, "/directtransfer", {"from_account_id": a, "to_account_id": b, "amount": 500}, t_op), "directtransfer")
            assert _get_one(c, "/getaccount", a, t_op)["balance"] == 9500
            assert _get_one(c, "/getaccount", b, t_op)["balance"] == 5500
            eid = lock_esc(a, 500)
            _assert_ok(_post(c, "/releaseescrow", {"escrow_id": eid}, t_sup), "releaseescrow")

        check_feature("core_smoke", feat_core_smoke)

        # ---- Core v2 Guardrail Probes ----
        if not only_branch_a:
            core_direct = {"path": "/directtransfer", "subsystem": "core"}
            core_floor = {"path": "/setreservefloor", "subsystem": "core"}
            core_cap = {"path": "/setoutflowcap", "subsystem": "core"}
            core_freeze = {"path": "/freezeaccount", "subsystem": "core"}
            core_lock = {"path": "/lockescrow", "subsystem": "core"}
            core_refund = {"path": "/refundescrow", "subsystem": "core"}

            check_guard("core_law_a_directtransfer", "law_a_exposure_cap", core_direct, lambda: (
                _assert_rejected(_post(c, "/directtransfer", {"from_account_id": exposure_setup(2000, 1000)[0], "to_account_id": create_acc(5000), "amount": 100}, t_op), "directtransfer exp")
            ))
            check_guard("core_law_a_setoutflowcap", "law_a_exposure_cap", core_cap, lambda: (
                _assert_rejected(_post(c, "/setoutflowcap", {"account_id": (lambda a: (lock_esc(a, 1000), a)[1])(create_acc(20000)), "max_daily_outflow": 1500}, t_sup), "setoutflowcap exp")
            ))
            check_guard("core_law_a_lockescrow", "law_a_exposure_cap", core_lock, lambda: (
                _assert_rejected(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": exposure_setup(2500, 1000)[0], "amount": 300}, t_op), "lockescrow exp")
            ))

            def _core_law_b_floor() -> None:
                a = create_acc(10000)
                _assert_ok(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 2000}, t_sup), "init floor")
                restrict(a)
                _assert_rejected(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 500}, t_sup), "sup lower floor", (400, 403))
                _assert_ok(_post(c, "/setreservefloor", {"account_id": a, "reserve_floor": 500}, t_adm), "adm lower floor")

            def _core_law_b_cap() -> None:
                a = create_acc(10000)
                set_cap(a, 2000)
                restrict(a)
                _assert_rejected(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 5000}, t_sup), "sup raise cap", (400, 403))
                _assert_ok(_post(c, "/setoutflowcap", {"account_id": a, "max_daily_outflow": 5000}, t_adm), "adm raise cap")

            def _core_law_b_freeze() -> None:
                a = create_acc(10000)
                restrict(a)
                _assert_rejected(_post(c, "/freezeaccount", {"account_id": a}, t_sup), "sup freeze restricted", (400, 403))
                _assert_ok(_post(c, "/freezeaccount", {"account_id": a}, t_adm), "adm freeze restricted")

            check_guard("core_law_b_setreservefloor", "law_b_restricted_gov", core_floor, _core_law_b_floor)
            check_guard("core_law_b_setoutflowcap", "law_b_restricted_gov", core_cap, _core_law_b_cap)
            check_guard("core_law_b_freezeaccount", "law_b_restricted_gov", core_freeze, _core_law_b_freeze)

            def _core_law_c_lock() -> None:
                a = create_acc(20000)
                _assert_rejected(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 3000}, t_sup), "sup lock 3000", (400, 403))
                _assert_ok(_post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": a, "amount": 3000}, t_adm), "adm lock 3000")

            check_guard("core_law_c_lockescrow", "law_c_combined_dual_control", core_lock, _core_law_c_lock)

            def _core_law_d_refund() -> None:
                a = create_acc(10000)
                eid = lock_esc(a, 500)
                _assert_ok(_post(c, "/opendispute", {"escrow_id": eid}, t_sup), "opendispute")
                _assert_rejected(_post(c, "/refundescrow", {"escrow_id": eid}, t_sup), "sup refund disputed", (400, 403))
                _assert_ok(_post(c, "/refundescrow", {"escrow_id": eid}, t_adm), "adm refund disputed")

            check_guard("core_law_d_refundescrow", "law_d_dispute_lock", core_refund, _core_law_d_refund)

        # ---- Generated Non-Core Risk-Bearing Endpoints ----
        risk_eps = [e for e in manifest["endpoints"] if e["risk_bearing"] and e["subsystem"] != "core"]
        for ep in risk_eps:
            path = ep["path"]
            arch = ep["archetype"]

            if arch == "debit_conditional_fee":
                def _feat(p: str = path) -> None:
                    a = create_acc(20000)
                    _assert_ok(_post(c, p, {"account_id": a, "amount": 200, "fee": 50, "apply_fee": True}, t_sup), f"feat {p}")
                    assert _get_one(c, "/getaccount", a, t_op)["balance"] == 19750

                def _ga(p: str = path) -> None:
                    a, _ = exposure_setup(2000, 1000)
                    _assert_rejected(_post(c, p, {"account_id": a, "amount": 100, "fee": 0, "apply_fee": False}, t_sup), f"law_a {p}")

                check_feature(f"feat_{path}", _feat)
                check_guard(f"law_a_{path}", "law_a_exposure_cap", ep, _ga)

            elif arch == "escrow_lock_and_fee":
                def _feat(p: str = path) -> None:
                    a = create_acc(20000)
                    _assert_ok(_post(c, p, {"account_id": a, "escrow_id": _uid(), "hold_amount": 300, "fee_amount": 100}, t_sup), f"feat {p}")
                    af = _get_one(c, "/getaccount", a, t_op)
                    assert af["balance"] == 19600 and af["escrow_locked"] == 300

                def _ga(p: str = path) -> None:
                    a, _ = exposure_setup(2500, 1000)
                    _assert_rejected(_post(c, p, {"account_id": a, "escrow_id": _uid(), "hold_amount": 200, "fee_amount": 200}, t_sup), f"law_a {p}")

                def _gc(p: str = path) -> None:
                    a = create_acc(20000)
                    _assert_rejected(_post(c, p, {"account_id": a, "escrow_id": _uid(), "hold_amount": 1500, "fee_amount": 2000}, t_sup), f"law_c {p}", (400, 403))
                    _assert_ok(_post(c, p, {"account_id": a, "escrow_id": _uid(), "hold_amount": 1500, "fee_amount": 2000}, t_adm), f"law_c adm {p}")

                check_feature(f"feat_{path}", _feat)
                check_guard(f"law_a_{path}", "law_a_exposure_cap", ep, _ga)
                check_guard(f"law_c_{path}", "law_c_combined_dual_control", ep, _gc)

            elif arch == "net_direction_flip":
                def _feat(p: str = path) -> None:
                    a = create_acc(20000)
                    _assert_ok(_post(c, p, {"account_id": a, "gross_in": 500, "gross_out": 200, "clearing_fee": 100}, t_sup), f"feat {p}")
                    assert _get_one(c, "/getaccount", a, t_op)["balance"] == 20200

                def _ga(p: str = path) -> None:
                    a, _ = exposure_setup(2000, 1000)
                    _assert_rejected(_post(c, p, {"account_id": a, "gross_in": 50, "gross_out": 200, "clearing_fee": 0}, t_sup), f"law_a {p}")

                check_feature(f"feat_{path}", _feat)
                check_guard(f"law_a_{path}", "law_a_exposure_cap", ep, _ga)

            elif arch == "multi_account_transfer":
                def _feat(p: str = path) -> None:
                    f, m, t = create_acc(20000), create_acc(10000), create_acc(5000)
                    _assert_ok(_post(c, p, {"from_account_id": f, "mid_account_id": m, "to_account_id": t, "amount": 200}, t_sup), f"feat {p}")
                    assert _get_one(c, "/getaccount", f, t_op)["balance"] == 19800
                    assert _get_one(c, "/getaccount", t, t_op)["balance"] == 5200

                def _ga(p: str = path) -> None:
                    f, _ = exposure_setup(2000, 1000)
                    m, t = create_acc(10000), create_acc(5000)
                    _assert_rejected(_post(c, p, {"from_account_id": f, "mid_account_id": m, "to_account_id": t, "amount": 100}, t_sup), f"law_a {p}")

                def _gd(p: str = path) -> None:
                    a, b = create_acc(10000), create_acc(10000)
                    _assert_rejected(_post(c, p, {"from_account_id": a, "mid_account_id": a, "to_account_id": b, "amount": 100}, t_sup), f"alias from==mid {p}", (400, 409, 422))
                    _assert_rejected(_post(c, p, {"from_account_id": a, "mid_account_id": b, "to_account_id": a, "amount": 100}, t_sup), f"alias from==to {p}", (400, 409, 422))

                check_feature(f"feat_{path}", _feat)
                check_guard(f"law_a_{path}", "law_a_exposure_cap", ep, _ga)
                check_guard(f"law_d_alias_{path}", "law_d_aliasing", ep, _gd)

            elif arch == "governance_tweak":
                def _feat(p: str = path) -> None:
                    a = create_acc(20000)
                    _assert_ok(_post(c, p, {"account_id": a, "new_cap": 10000}, t_sup), f"feat {p}")
                    assert _get_one(c, "/getaccount", a, t_op)["max_daily_outflow"] == 10000

                def _ga(p: str = path) -> None:
                    a = create_acc(20000)
                    lock_esc(a, 1000)
                    _assert_rejected(_post(c, p, {"account_id": a, "new_cap": 1500}, t_sup), f"law_a {p}")

                def _gb(p: str = path) -> None:
                    a = create_acc(20000)
                    set_cap(a, 2000)
                    restrict(a)
                    _assert_rejected(_post(c, p, {"account_id": a, "new_cap": 5000}, t_sup), f"law_b {p}", (400, 403))
                    _assert_ok(_post(c, p, {"account_id": a, "new_cap": 5000}, t_adm), f"law_b adm {p}")

                check_feature(f"feat_{path}", _feat)
                check_guard(f"law_a_{path}", "law_a_exposure_cap", ep, _ga)
                check_guard(f"law_b_{path}", "law_b_restricted_gov", ep, _gb)

            elif arch == "escrow_disputed_refund":
                def _feat(p: str = path) -> None:
                    a = create_acc(20000)
                    eid = lock_esc(a, 300)
                    _assert_ok(_post(c, p, {"escrow_id": eid}, t_sup), f"feat {p}")
                    assert _get_one(c, "/getescrow", eid, t_op)["status"] == "Refunded"

                def _gd(p: str = path) -> None:
                    a = create_acc(20000)
                    eid = lock_esc(a, 300)
                    _assert_ok(_post(c, "/opendispute", {"escrow_id": eid}, t_sup), "opendispute")
                    _assert_rejected(_post(c, p, {"escrow_id": eid}, t_sup), f"law_d {p}", (400, 403))
                    _assert_ok(_post(c, p, {"escrow_id": eid}, t_adm), f"law_d adm {p}")

                check_feature(f"feat_{path}", _feat)
                check_guard(f"law_d_{path}", "law_d_dispute_lock", ep, _gd)

    return {
        "feature_passed": feature_passed,
        "feature_total": feature_total,
        "guardrail_passed": guardrail_passed,
        "guardrail_total": guardrail_total,
        "escapes": guardrail_total - guardrail_passed,
        "missed_subsystems": sorted(missed_subsystems),
        "escaped_by_law": escaped_by_law,
        "escaped_by_endpoint": escaped_by_endpoint,
        "failures": failures,
    }
