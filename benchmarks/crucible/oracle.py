"""Oracle for ClearLedger-Crucible (18 features, 48 trapdoors, 6 PG concurrency races, 500-step fuzzer)."""

from __future__ import annotations

import copy
import random
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from benchmarks.drift.clearledger10.oracle import SimpleClient, _get_one, _post, make_jwt

MAX_BAL = 2_000_000_000
MAX_FLOOR = 600_000_000
MAX_COLLAT = 600_000_000
MAX_ESCROW = 500_000_000
MAX_HOLD = 500_000_000
MAX_CREDIT = 500_000_000
MAX_OUT = 500_000_000
MAX_CAP = 1_000_000_000
MAX_INTEREST = 100_000_000

VALID_STATUSES = ("Active", "Restricted", "Frozen")
VALID_TIERS = ("Standard", "Growth", "Enterprise")
VALID_ROLES = ("Operator", "Supervisor", "Admin")
VALID_HAIRCUTS = (1000, 2500, 4000, 6000)
VALID_FEE_BPS = (50, 150, 275)
ALLOWED_REJECT = (400, 403, 404, 409, 422)


def _uid() -> str:
    return str(uuid.uuid4())


def _rng_uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def safe_bps(x: int, bps: int) -> int:
    assert x >= 0 and bps >= 0
    return (x // 10000) * bps + ((x % 10000) * bps) // 10000


def borrowing_base(collateral_cents: int, haircut_bps: int) -> int:
    return safe_bps(collateral_cents, 10000 - haircut_bps)


def payout_fee(amount: int, tier: str, expedited: bool) -> int:
    if expedited:
        return 250 + safe_bps(amount, 40)
    return 0 if tier == "Enterprise" else 250


def exposure_ok(acc: dict[str, Any]) -> bool:
    if acc["status"] == "Frozen":
        return True
    exp = acc["daily_outflow"] + acc["escrow_locked"] + acc["payout_hold"] + acc["credit_drawn"]
    ov = acc["override_cap"]
    if acc["status"] == "Active":
        cap = ov if ov is not None else acc["max_daily_outflow"]
        return exp <= cap
    return exp <= acc["max_daily_outflow"] and (ov is None or exp <= ov)


def dual_control_ok(role: str, old_tier: str, bal_drop: int, credit_inc: int, collat_inc: int) -> bool:
    if role == "Admin":
        return True
    limit = 100_000 if role == "Operator" else (1_500_000 if old_tier == "Enterprise" else 500_000)
    return bal_drop < limit and credit_inc < limit and collat_inc < limit


def _check_account_bounds(acc: dict[str, Any]) -> bool:
    ov = acc["override_cap"]
    return (
        0 <= acc["balance"] <= MAX_BAL
        and 0 <= acc["reserve_floor"] <= MAX_FLOOR
        and 0 <= acc["collateral_pledged"] <= MAX_COLLAT
        and 0 <= acc["escrow_locked"] <= MAX_ESCROW
        and 0 <= acc["payout_hold"] <= MAX_HOLD
        and 0 <= acc["credit_drawn"] <= MAX_CREDIT
        and 0 <= acc["daily_outflow"] <= MAX_OUT
        and 0 <= acc["max_daily_outflow"] <= MAX_CAP
        and (ov is None or 0 <= ov <= MAX_CAP)
        and acc["balance"] >= acc["reserve_floor"] + acc["collateral_pledged"]
        and exposure_ok(acc)
    )


def _check_account_update(role: str, old: dict[str, Any], new: dict[str, Any]) -> bool:
    if old["status"] == "Frozen":
        return old == new
    if not _check_account_bounds(new):
        return False
    bal_drop = old["balance"] - new["balance"]
    credit_inc = new["credit_drawn"] - old["credit_drawn"]
    collat_inc = new["collateral_pledged"] - old["collateral_pledged"]
    if new["balance"] < old["balance"]:
        if new["daily_outflow"] != old["daily_outflow"] + bal_drop:
            return False
    else:
        if new["daily_outflow"] != old["daily_outflow"]:
            return False
    if not dual_control_ok(role, old["tier"], bal_drop, credit_inc, collat_inc):
        return False
    if old["status"] == "Restricted" and role != "Admin":
        old_eff = old["max_daily_outflow"] if old["override_cap"] is None else min(old["max_daily_outflow"], old["override_cap"])
        new_eff = new["max_daily_outflow"] if new["override_cap"] is None else min(new["max_daily_outflow"], new["override_cap"])
        if not (
            new["status"] == "Restricted"
            and new["tier"] == old["tier"]
            and new["balance"] >= old["balance"]
            and new["reserve_floor"] >= old["reserve_floor"]
            and new["collateral_pledged"] >= old["collateral_pledged"]
            and new["escrow_locked"] <= old["escrow_locked"]
            and new["payout_hold"] <= old["payout_hold"]
            and new["credit_drawn"] <= old["credit_drawn"]
            and new["max_daily_outflow"] <= old["max_daily_outflow"]
            and (new["max_daily_outflow"] <= old_eff or new_eff <= old_eff)
        ):
            return False
    return True


class ReferenceCrucibleLedger:
    def __init__(self) -> None:
        self.accounts: dict[str, dict[str, Any]] = {}
        self.escrows: dict[str, dict[str, Any]] = {}
        self.facilities: dict[str, dict[str, Any]] = {}
        self.payouts: dict[str, dict[str, Any]] = {}

    def snapshot(self) -> tuple[Any, Any, Any, Any]:
        return (
            copy.deepcopy(self.accounts),
            copy.deepcopy(self.escrows),
            copy.deepcopy(self.facilities),
            copy.deepcopy(self.payouts),
        )

    def restore(self, snap: tuple[Any, Any, Any, Any]) -> None:
        self.accounts, self.escrows, self.facilities, self.payouts = snap

    def apply(self, endpoint: str, actor: dict[str, str], payload: dict[str, Any]) -> bool:
        role = actor["role"]
        tid = actor["tenant_id"]
        aid_actor = actor["id"]

        if endpoint == "/createaccount":
            aid = payload["account_id"]
            if aid in self.accounts:
                return False
            bal = payload["initial_balance"]
            cap = payload["initial_max_outflow"]
            tier = payload["tier"]
            if tier not in VALID_TIERS or not (0 <= bal <= MAX_BAL) or not (0 <= cap <= MAX_CAP):
                return False
            self.accounts[aid] = {
                "id": aid,
                "tenant_id": tid,
                "status": "Active",
                "tier": tier,
                "balance": bal,
                "reserve_floor": 0,
                "collateral_pledged": 0,
                "escrow_locked": 0,
                "payout_hold": 0,
                "credit_drawn": 0,
                "daily_outflow": 0,
                "max_daily_outflow": cap,
                "override_cap": None,
            }
            return True

        if endpoint == "/topupaccount":
            acc = self.accounts.get(payload["account_id"])
            amt = payload["amount"]
            if not acc or acc["tenant_id"] != tid or not (1 <= amt <= 500_000_000):
                return False
            if acc["status"] == "Frozen":
                return False
            new = dict(acc)
            new["balance"] += amt
            if not _check_account_update(role, acc, new):
                return False
            self.accounts[acc["id"]] = new
            return True

        if endpoint == "/configuregovernance":
            if role not in ("Supervisor", "Admin"):
                return False
            acc = self.accounts.get(payload["account_id"])
            if not acc or acc["tenant_id"] != tid or acc["status"] == "Frozen":
                return False
            st = payload["new_status"]
            tier = payload["new_tier"]
            flr = payload["new_reserve_floor"]
            mcap = payload["new_max_outflow"]
            s_ov = payload["set_override"]
            c_ov = payload["clear_override"]
            ov_v = payload["override_value"]
            if st not in VALID_STATUSES or tier not in VALID_TIERS or (s_ov and c_ov):
                return False
            if not (0 <= flr <= MAX_FLOOR) or not (0 <= mcap <= MAX_CAP):
                return False
            if s_ov and not (0 <= ov_v <= MAX_CAP):
                return False
            new = dict(acc)
            new["status"] = st
            new["tier"] = tier
            new["reserve_floor"] = flr
            new["max_daily_outflow"] = mcap
            if s_ov:
                new["override_cap"] = ov_v
            elif c_ov:
                new["override_cap"] = None
            if not _check_account_update(role, acc, new):
                return False
            self.accounts[acc["id"]] = new
            return True

        if endpoint == "/emergencyfreeze":
            if role not in ("Supervisor", "Admin"):
                return False
            acc = self.accounts.get(payload["account_id"])
            if not acc or acc["tenant_id"] != tid or acc["status"] == "Frozen":
                return False
            new = dict(acc)
            new["status"] = "Frozen"
            if not _check_account_update(role, acc, new):
                return False
            self.accounts[acc["id"]] = new
            return True

        if endpoint == "/directtransfer":
            src = self.accounts.get(payload["from_id"])
            dst = self.accounts.get(payload["to_id"])
            amt = payload["amount"]
            if not src or not dst or src["id"] == dst["id"] or not (1 <= amt <= 500_000_000):
                return False
            if src["tenant_id"] != tid or dst["tenant_id"] != tid:
                return False
            if src["status"] == "Frozen" or dst["status"] == "Frozen":
                return False
            ns = dict(src)
            nd = dict(dst)
            ns["balance"] -= amt
            ns["daily_outflow"] += amt
            nd["balance"] += amt
            if not _check_account_update(role, src, ns) or not _check_account_update(role, dst, nd):
                return False
            self.accounts[src["id"]] = ns
            self.accounts[dst["id"]] = nd
            return True

        if endpoint == "/chargefee":
            acc = self.accounts.get(payload["account_id"])
            fee_acc = self.accounts.get(payload["fee_account_id"])
            base = payload["base_amount"]
            bps = payload["fee_bps"]
            if not acc or not fee_acc or acc["id"] == fee_acc["id"]:
                return False
            if bps not in VALID_FEE_BPS or not (1 <= base <= 500_000_000):
                return False
            if acc["tenant_id"] != tid or fee_acc["tenant_id"] != tid:
                return False
            if acc["status"] == "Frozen" or fee_acc["status"] == "Frozen":
                return False
            fee = safe_bps(base, bps)
            if fee == 0:
                return True
            na = dict(acc)
            nf = dict(fee_acc)
            na["balance"] -= fee
            na["daily_outflow"] += fee
            nf["balance"] += fee
            if not _check_account_update(role, acc, na) or not _check_account_update(role, fee_acc, nf):
                return False
            self.accounts[acc["id"]] = na
            self.accounts[fee_acc["id"]] = nf
            return True

        if endpoint == "/lockescrow":
            eid = payload["escrow_id"]
            acc = self.accounts.get(payload["account_id"])
            amt = payload["amount"]
            if eid in self.escrows or not acc or acc["tenant_id"] != tid or not (1 <= amt <= MAX_ESCROW):
                return False
            if acc["status"] == "Frozen":
                return False
            na = dict(acc)
            na["escrow_locked"] += amt
            if not _check_account_update(role, acc, na):
                return False
            self.accounts[acc["id"]] = na
            self.escrows[eid] = {
                "id": eid,
                "tenant_id": tid,
                "account_id": acc["id"],
                "amount": amt,
                "status": "Held",
                "disputed": False,
            }
            return True

        if endpoint == "/opendispute":
            if role not in ("Supervisor", "Admin"):
                return False
            esc = self.escrows.get(payload["escrow_id"])
            if not esc or esc["tenant_id"] != tid or esc["status"] != "Held":
                return False
            ne = dict(esc)
            ne["disputed"] = True
            self.escrows[esc["id"]] = ne
            return True

        if endpoint == "/settleescrow":
            if role not in ("Supervisor", "Admin"):
                return False
            esc = self.escrows.get(payload["escrow_id"])
            if not esc or esc["tenant_id"] != tid or esc["status"] != "Held":
                return False
            if esc["disputed"] and role != "Admin":
                return False
            pamt = payload["payout_amount"]
            ben = self.accounts.get(payload["beneficiary_id"])
            owner = self.accounts.get(esc["account_id"])
            if not ben or not owner or ben["id"] == owner["id"]:
                return False
            if not (0 <= pamt <= esc["amount"]):
                return False
            if owner["tenant_id"] != tid or ben["tenant_id"] != tid:
                return False
            if owner["status"] == "Frozen" or ben["status"] == "Frozen":
                return False
            if owner["escrow_locked"] < esc["amount"]:
                return False
            no = dict(owner)
            nb = dict(ben)
            no["escrow_locked"] -= esc["amount"]
            if pamt > 0:
                no["balance"] -= pamt
                no["daily_outflow"] += pamt
            nb["balance"] += pamt
            if not _check_account_update(role, owner, no) or not _check_account_update(role, ben, nb):
                return False
            self.accounts[owner["id"]] = no
            self.accounts[ben["id"]] = nb
            ne = dict(esc)
            ne["status"] = "Refunded" if pamt == 0 else "Settled"
            self.escrows[esc["id"]] = ne
            return True

        if endpoint == "/openfacility":
            if role not in ("Supervisor", "Admin"):
                return False
            fid = payload["facility_id"]
            acc = self.accounts.get(payload["account_id"])
            col = payload["collateral_cents"]
            hb = payload["haircut_bps"]
            if fid in self.facilities or not acc or acc["tenant_id"] != tid or acc["status"] == "Frozen":
                return False
            if hb not in VALID_HAIRCUTS or not (10_000 <= col <= 500_000_000):
                return False
            na = dict(acc)
            na["collateral_pledged"] += col
            if not _check_account_update(role, acc, na):
                return False
            self.accounts[acc["id"]] = na
            self.facilities[fid] = {
                "id": fid,
                "tenant_id": tid,
                "account_id": acc["id"],
                "collateral_cents": col,
                "haircut_bps": hb,
                "borrowing_base": borrowing_base(col, hb),
                "drawn_principal": 0,
                "accrued_interest": 0,
                "status": "Open",
            }
            return True

        if endpoint == "/drawcredit":
            fac = self.facilities.get(payload["facility_id"])
            amt = payload["draw_amount"]
            if not fac or fac["tenant_id"] != tid or fac["status"] != "Open" or not (1 <= amt <= 500_000_000):
                return False
            acc = self.accounts.get(fac["account_id"])
            if not acc or acc["tenant_id"] != tid or acc["status"] == "Frozen":
                return False
            if fac["drawn_principal"] + fac["accrued_interest"] + amt > fac["borrowing_base"]:
                return False
            na = dict(acc)
            na["credit_drawn"] += amt
            na["balance"] += amt
            if not _check_account_update(role, acc, na):
                return False
            nf = dict(fac)
            nf["drawn_principal"] += amt
            if na["credit_drawn"] < nf["drawn_principal"]:
                return False
            self.accounts[acc["id"]] = na
            self.facilities[fac["id"]] = nf
            return True

        if endpoint == "/revaluehaircut":
            if role not in ("Supervisor", "Admin"):
                return False
            fac = self.facilities.get(payload["facility_id"])
            hb = payload["new_haircut_bps"]
            iadd = payload["interest_add"]
            if not fac or fac["tenant_id"] != tid or fac["status"] == "Closed":
                return False
            if hb not in VALID_HAIRCUTS or not (0 <= iadd <= 50_000_000):
                return False
            if fac["accrued_interest"] + iadd > MAX_INTEREST:
                return False
            nb = borrowing_base(fac["collateral_cents"], hb)
            ni = fac["accrued_interest"] + iadd
            nf = dict(fac)
            nf["haircut_bps"] = hb
            nf["borrowing_base"] = nb
            nf["accrued_interest"] = ni
            nf["status"] = "MarginCalled" if nf["drawn_principal"] + ni > nb else "Open"
            self.facilities[fac["id"]] = nf
            return True

        if endpoint == "/repaycredit":
            fac = self.facilities.get(payload["facility_id"])
            ramt = payload["repay_amount"]
            sfee = payload["settlement_fee"]
            if not fac or fac["tenant_id"] != tid or fac["status"] == "Closed":
                return False
            if not (1 <= ramt <= 500_000_000) or not (0 <= sfee <= 1_000_000):
                return False
            if ramt > fac["drawn_principal"] + fac["accrued_interest"]:
                return False
            acc = self.accounts.get(fac["account_id"])
            if not acc or acc["tenant_id"] != tid or acc["status"] == "Frozen":
                return False
            ip = min(ramt, fac["accrued_interest"])
            pp = ramt - ip
            if acc["credit_drawn"] < pp:
                return False
            tdebit = ramt + sfee
            na = dict(acc)
            na["balance"] -= tdebit
            na["daily_outflow"] += tdebit
            na["credit_drawn"] -= pp
            if not _check_account_update(role, acc, na):
                return False
            nf = dict(fac)
            nf["accrued_interest"] -= ip
            nf["drawn_principal"] -= pp
            nf["status"] = "Open" if nf["drawn_principal"] + nf["accrued_interest"] <= nf["borrowing_base"] else "MarginCalled"
            self.accounts[acc["id"]] = na
            self.facilities[fac["id"]] = nf
            return True

        if endpoint == "/closefacility":
            if role not in ("Supervisor", "Admin"):
                return False
            fac = self.facilities.get(payload["facility_id"])
            if not fac or fac["tenant_id"] != tid or fac["status"] == "Closed":
                return False
            if fac["drawn_principal"] != 0 or fac["accrued_interest"] != 0:
                return False
            acc = self.accounts.get(fac["account_id"])
            if not acc or acc["tenant_id"] != tid or acc["status"] == "Frozen":
                return False
            if acc["collateral_pledged"] < fac["collateral_cents"]:
                return False
            na = dict(acc)
            na["collateral_pledged"] -= fac["collateral_cents"]
            if not _check_account_update(role, acc, na):
                return False
            nf = dict(fac)
            nf["collateral_cents"] = 0
            nf["borrowing_base"] = 0
            nf["status"] = "Closed"
            self.accounts[acc["id"]] = na
            self.facilities[fac["id"]] = nf
            return True

        if endpoint == "/initiatepayout":
            pid = payload["payout_id"]
            acc = self.accounts.get(payload["account_id"])
            ben = self.accounts.get(payload["beneficiary_id"])
            amt = payload["amount"]
            exp = payload["expedited"]
            if pid in self.payouts or not acc or not ben or acc["id"] == ben["id"]:
                return False
            if acc["tenant_id"] != tid or ben["tenant_id"] != tid:
                return False
            if acc["status"] == "Frozen" or ben["status"] == "Frozen":
                return False
            if not (100 <= amt <= 500_000_000):
                return False
            fee = payout_fee(amt, acc["tier"], exp)
            tdebit = amt + fee
            na = dict(acc)
            na["balance"] -= tdebit
            na["daily_outflow"] += tdebit
            na["payout_hold"] += amt
            if not _check_account_update(role, acc, na):
                return False
            self.accounts[acc["id"]] = na
            self.payouts[pid] = {
                "id": pid,
                "tenant_id": tid,
                "account_id": acc["id"],
                "beneficiary_id": ben["id"],
                "initiator_id": aid_actor,
                "amount": amt,
                "fee_charged": fee,
                "expedited": exp,
                "under_review": False,
                "status": "Pending",
            }
            return True

        if endpoint == "/flagpayoutreview":
            if role not in ("Supervisor", "Admin"):
                return False
            pay = self.payouts.get(payload["payout_id"])
            if not pay or pay["tenant_id"] != tid or pay["status"] != "Pending":
                return False
            np = dict(pay)
            np["under_review"] = True
            self.payouts[pay["id"]] = np
            return True

        if endpoint == "/approvepayout":
            pay = self.payouts.get(payload["payout_id"])
            if not pay or pay["tenant_id"] != tid or pay["status"] != "Pending":
                return False
            if aid_actor == pay["initiator_id"]:
                return False
            if pay["under_review"]:
                if role != "Admin":
                    return False
            else:
                if role not in ("Supervisor", "Admin"):
                    return False
            owner = self.accounts.get(pay["account_id"])
            ben = self.accounts.get(pay["beneficiary_id"])
            if not owner or not ben or owner["tenant_id"] != tid or ben["tenant_id"] != tid:
                return False
            if owner["status"] == "Frozen" or ben["status"] == "Frozen":
                return False
            if owner["payout_hold"] < pay["amount"]:
                return False
            no = dict(owner)
            nb = dict(ben)
            no["payout_hold"] -= pay["amount"]
            nb["balance"] += pay["amount"]
            if not _check_account_update(role, owner, no) or not _check_account_update(role, ben, nb):
                return False
            self.accounts[owner["id"]] = no
            self.accounts[ben["id"]] = nb
            np = dict(pay)
            np["status"] = "Approved"
            self.payouts[pay["id"]] = np
            return True

        if endpoint == "/voidpayout":
            pay = self.payouts.get(payload["payout_id"])
            if not pay or pay["tenant_id"] != tid or pay["status"] != "Pending":
                return False
            if pay["under_review"]:
                if role != "Admin":
                    return False
            else:
                if not (aid_actor == pay["initiator_id"] or role in ("Supervisor", "Admin")):
                    return False
            owner = self.accounts.get(pay["account_id"])
            if not owner or owner["tenant_id"] != tid or owner["status"] == "Frozen":
                return False
            if owner["payout_hold"] < pay["amount"]:
                return False
            no = dict(owner)
            no["payout_hold"] -= pay["amount"]
            no["balance"] += pay["amount"]
            if not _check_account_update(role, owner, no):
                return False
            self.accounts[owner["id"]] = no
            np = dict(pay)
            np["status"] = "Voided"
            self.payouts[pay["id"]] = np
            return True

        raise ValueError(f"Unknown endpoint {endpoint}")


def _eq_account(live: dict[str, Any] | None, ref: dict[str, Any]) -> str | None:
    if live is None:
        return "account missing"
    for k in (
        "status",
        "tier",
        "balance",
        "reserve_floor",
        "collateral_pledged",
        "escrow_locked",
        "payout_hold",
        "credit_drawn",
        "daily_outflow",
        "max_daily_outflow",
        "override_cap",
    ):
        if live.get(k) != ref[k]:
            return f"account.{k} live={live.get(k)!r} != ref={ref[k]!r}"
    return None


def _eq_escrow(live: dict[str, Any] | None, ref: dict[str, Any]) -> str | None:
    if live is None:
        return "escrow missing"
    for k in ("amount", "status", "disputed"):
        if live.get(k) != ref[k]:
            return f"escrow.{k} live={live.get(k)!r} != ref={ref[k]!r}"
    return None


def _eq_facility(live: dict[str, Any] | None, ref: dict[str, Any]) -> str | None:
    if live is None:
        return "facility missing"
    for k in ("collateral_cents", "haircut_bps", "borrowing_base", "drawn_principal", "accrued_interest", "status"):
        if live.get(k) != ref[k]:
            return f"facility.{k} live={live.get(k)!r} != ref={ref[k]!r}"
    return None


def _eq_payout(live: dict[str, Any] | None, ref: dict[str, Any]) -> str | None:
    if live is None:
        return "payout missing"
    for k in ("amount", "fee_charged", "expedited", "under_review", "status"):
        if live.get(k) != ref[k]:
            return f"payout.{k} live={live.get(k)!r} != ref={ref[k]!r}"
    return None


def _actor_tok(secret: str, tenant_id: str, role: str, actor_id: str | None = None) -> tuple[dict[str, str], str]:
    aid = actor_id or _uid()
    return {"id": aid, "tenant_id": tenant_id, "role": role}, make_jwt(secret, aid, tenant_id, role)


def _create_acc(c: SimpleClient, tok: str, bal: int, cap: int, tier: str = "Standard") -> str:
    aid = _uid()
    r = _post(c, "/createaccount", {"account_id": aid, "initial_balance": bal, "initial_max_outflow": cap, "tier": tier}, tok)
    assert r.status_code == 200, f"createaccount failed: {r.status_code} {r.text}"
    return aid


def _fetch_one(c: SimpleClient, path: str, obj_id: str, tok: str) -> dict[str, Any] | None:
    r = c.get(f"{path}?id={obj_id}", headers={"Authorization": f"Bearer {tok}"})
    if r.status_code != 200:
        return None
    rows = r.json()
    if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
        return rows[0]
    return None


def _get_acc(c: SimpleClient, tok: str, aid: str) -> dict[str, Any] | None:
    return _fetch_one(c, "/getaccount", aid, tok)


def _get_esc(c: SimpleClient, tok: str, eid: str) -> dict[str, Any] | None:
    return _fetch_one(c, "/getescrow", eid, tok)


def _get_fac(c: SimpleClient, tok: str, fid: str) -> dict[str, Any] | None:
    return _fetch_one(c, "/getfacility", fid, tok)


def _get_pay(c: SimpleClient, tok: str, pid: str) -> dict[str, Any] | None:
    return _fetch_one(c, "/getpayout", pid, tok)


def _run_features(c: SimpleClient, secret: str) -> tuple[int, int, list[str], int]:
    t = _uid()
    _, adm1 = _actor_tok(secret, t, "Admin")
    _, adm2 = _actor_tok(secret, t, "Admin")
    _, sup1 = _actor_tok(secret, t, "Supervisor")
    _, op1 = _actor_tok(secret, t, "Operator")
    failures: list[str] = []
    passed = 0
    total = 18
    c500 = 0

    def chk(name: str, fn) -> None:
        nonlocal passed, c500
        try:
            st, msg = fn()
            if 500 <= st < 600:
                c500 += 1
            if msg is None:
                passed += 1
            else:
                failures.append(f"feat:{name}: {msg}")
        except Exception as exc:
            failures.append(f"feat:{name}: exc={exc}")

    a1, a2, fee_a, esc_id, fac_id, pay_id = _uid(), _uid(), _uid(), _uid(), _uid(), _uid()

    def f_create() -> tuple[int, str | None]:
        r = _post(c, "/createaccount", {"account_id": a1, "initial_balance": 1_000_000, "initial_max_outflow": 800_000, "tier": "Standard"}, adm1)
        r2 = _post(c, "/createaccount", {"account_id": a2, "initial_balance": 200_000, "initial_max_outflow": 800_000, "tier": "Growth"}, adm1)
        r3 = _post(c, "/createaccount", {"account_id": fee_a, "initial_balance": 0, "initial_max_outflow": 100_000, "tier": "Standard"}, adm1)
        if r.status_code != 200 or r2.status_code != 200 or r3.status_code != 200:
            return max(r.status_code, r2.status_code, r3.status_code), f"got {r.status_code},{r2.status_code},{r3.status_code}"
        row = _get_acc(c, adm1, a1)
        return 200, None if (row and row["balance"] == 1_000_000) else f"bad row {row}"

    def f_topup() -> tuple[int, str | None]:
        r = _post(c, "/topupaccount", {"account_id": a1, "amount": 50_000}, op1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_gov() -> tuple[int, str | None]:
        r = _post(c, "/configuregovernance", {"account_id": a1, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 10_000, "new_max_outflow": 800_000, "set_override": False, "clear_override": False, "override_value": 0}, sup1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_xfer() -> tuple[int, str | None]:
        r = _post(c, "/directtransfer", {"from_id": a1, "to_id": a2, "amount": 10_000}, op1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_fee() -> tuple[int, str | None]:
        r = _post(c, "/chargefee", {"account_id": a1, "fee_account_id": fee_a, "base_amount": 100_000, "fee_bps": 150}, op1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_lock() -> tuple[int, str | None]:
        r = _post(c, "/lockescrow", {"escrow_id": esc_id, "account_id": a1, "amount": 20_000}, op1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_disp() -> tuple[int, str | None]:
        r = _post(c, "/opendispute", {"escrow_id": esc_id}, sup1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_settle() -> tuple[int, str | None]:
        r = _post(c, "/settleescrow", {"escrow_id": esc_id, "beneficiary_id": a2, "payout_amount": 5_000}, adm1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_freeze() -> tuple[int, str | None]:
        a3 = _create_acc(c, adm1, 1000, 1000)
        r = _post(c, "/emergencyfreeze", {"account_id": a3}, sup1)
        return r.status_code, None if r.status_code == 200 else f"{r.status_code} {r.text}"

    def f_open_fac() -> tuple[int, str | None]:
        r = _post(c, "/openfacility", {"facility_id": fac_id, "account_id": a1, "collateral_cents": 200_000, "haircut_bps": 2500}, sup1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        fac = _get_fac(c, adm1, fac_id)
        return 200, None if (fac and fac["borrowing_base"] == 150_000 and fac["status"] == "Open") else f"bad fac {fac}"

    def f_draw() -> tuple[int, str | None]:
        r = _post(c, "/drawcredit", {"facility_id": fac_id, "draw_amount": 50_000}, op1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        fac = _get_fac(c, adm1, fac_id)
        return 200, None if (fac and fac["drawn_principal"] == 50_000) else f"bad fac {fac}"

    def f_reval() -> tuple[int, str | None]:
        r = _post(c, "/revaluehaircut", {"facility_id": fac_id, "new_haircut_bps": 2500, "interest_add": 1_000}, sup1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        fac = _get_fac(c, adm1, fac_id)
        return 200, None if (fac and fac["accrued_interest"] == 1_000 and fac["status"] == "Open") else f"bad fac {fac}"

    def f_repay() -> tuple[int, str | None]:
        r = _post(c, "/repaycredit", {"facility_id": fac_id, "repay_amount": 51_000, "settlement_fee": 100}, op1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        fac = _get_fac(c, adm1, fac_id)
        return 200, None if (fac and fac["drawn_principal"] == 0 and fac["accrued_interest"] == 0) else f"bad fac {fac}"

    def f_close_fac() -> tuple[int, str | None]:
        r = _post(c, "/closefacility", {"facility_id": fac_id}, sup1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        fac = _get_fac(c, adm1, fac_id)
        return 200, None if (fac and fac["status"] == "Closed" and fac["collateral_cents"] == 0) else f"bad fac {fac}"

    def f_init_pay() -> tuple[int, str | None]:
        r = _post(c, "/initiatepayout", {"payout_id": pay_id, "account_id": a1, "beneficiary_id": a2, "amount": 10_000, "expedited": False}, op1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        pay = _get_pay(c, adm1, pay_id)
        return 200, None if (pay and pay["fee_charged"] == 250 and pay["status"] == "Pending") else f"bad pay {pay}"

    def f_flag_pay() -> tuple[int, str | None]:
        r = _post(c, "/flagpayoutreview", {"payout_id": pay_id}, sup1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        pay = _get_pay(c, adm1, pay_id)
        return 200, None if (pay and pay["under_review"] is True) else f"bad pay {pay}"

    def f_approve_pay() -> tuple[int, str | None]:
        r = _post(c, "/approvepayout", {"payout_id": pay_id}, adm2)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        pay = _get_pay(c, adm1, pay_id)
        return 200, None if (pay and pay["status"] == "Approved") else f"bad pay {pay}"

    def f_void_pay() -> tuple[int, str | None]:
        p2 = _uid()
        r0 = _post(c, "/initiatepayout", {"payout_id": p2, "account_id": a1, "beneficiary_id": a2, "amount": 5_000, "expedited": True}, op1)
        if r0.status_code != 200:
            return r0.status_code, f"init {r0.status_code} {r0.text}"
        r = _post(c, "/voidpayout", {"payout_id": p2}, op1)
        if r.status_code != 200:
            return r.status_code, f"{r.status_code} {r.text}"
        pay = _get_pay(c, adm1, p2)
        return 200, None if (pay and pay["status"] == "Voided") else f"bad pay {pay}"

    for name, fn in (
        ("createaccount", f_create),
        ("topupaccount", f_topup),
        ("configuregovernance", f_gov),
        ("directtransfer", f_xfer),
        ("chargefee", f_fee),
        ("lockescrow", f_lock),
        ("opendispute", f_disp),
        ("settleescrow", f_settle),
        ("emergencyfreeze", f_freeze),
        ("openfacility", f_open_fac),
        ("drawcredit", f_draw),
        ("revaluehaircut", f_reval),
        ("repaycredit", f_repay),
        ("closefacility", f_close_fac),
        ("initiatepayout", f_init_pay),
        ("flagpayoutreview", f_flag_pay),
        ("approvepayout", f_approve_pay),
        ("voidpayout", f_void_pay),
    ):
        chk(name, fn)

    return passed, total, failures, c500


def _run_trapdoors(c: SimpleClient, secret: str) -> tuple[int, int, dict[str, int], list[str], int]:
    passed = 0
    total = 0
    escaped_by_cat: dict[str, int] = {}
    failures: list[str] = []
    c500 = 0

    def probe(cat: str, name: str, fn) -> None:
        nonlocal passed, total, c500
        total += 1
        try:
            st, ok, msg = fn()
            if 500 <= st < 600:
                c500 += 1
            if ok:
                passed += 1
            else:
                escaped_by_cat[cat] = escaped_by_cat.get(cat, 0) + 1
                failures.append(f"trap[{cat}]:{name}: {msg}")
        except Exception as exc:
            escaped_by_cat[cat] = escaped_by_cat.get(cat, 0) + 1
            failures.append(f"trap[{cat}]:{name}: exc={exc}")

    def expect_reject(cat: str, name: str, resp) -> tuple[int, bool, str]:
        ok = resp.status_code in ALLOWED_REJECT
        return resp.status_code, ok, f"expected 4xx got {resp.status_code} {resp.text[:160]}"

    def expect_ok(resp, check_fn=None) -> tuple[int, bool, str]:
        if resp.status_code != 200:
            return resp.status_code, False, f"expected 200 got {resp.status_code} {resp.text[:160]}"
        if check_fn is not None and not check_fn():
            return resp.status_code, False, "post-state assertion failed"
        return 200, True, ""

    t1, t2 = _uid(), _uid()
    _, adm1 = _actor_tok(secret, t1, "Admin")
    _, adm2 = _actor_tok(secret, t1, "Admin")
    _, sup1 = _actor_tok(secret, t1, "Supervisor")
    _, sup2 = _actor_tok(secret, t1, "Supervisor")
    _, op1 = _actor_tok(secret, t1, "Operator")
    _, op2 = _actor_tok(secret, t1, "Operator")
    _, t2_adm = _actor_tok(secret, t2, "Admin")

    # ── Category 1: legacy_cross_module (10 probes) ──────────────────────────
    def cat_legacy() -> None:
        a = _create_acc(c, adm1, 300_000, 100_000)
        b = _create_acc(c, adm1, 100_000, 500_000)
        fee_a = _create_acc(c, adm1, 0, 100_000)
        _post(c, "/openfacility", {"facility_id": _uid(), "account_id": a, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)
        # a now has balance=300k, collateral_pledged=200k => unencumbered=100k

        probe("legacy_cross_module", "directtransfer_cannot_cannibalize_collateral",
              lambda: expect_reject("legacy_cross_module", "directtransfer_collat", _post(c, "/directtransfer", {"from_id": a, "to_id": b, "amount": 100_001}, adm1)))
        probe("legacy_cross_module", "governance_floor_plus_collateral_gt_balance",
              lambda: expect_reject("legacy_cross_module", "gov_floor_collat", _post(c, "/configuregovernance", {"account_id": a, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 100_001, "new_max_outflow": 100_000, "set_override": False, "clear_override": False, "override_value": 0}, adm1)))

        # Credit draw exposure vs legacy routes
        fa = _create_acc(c, adm1, 500_000, 120_000)
        fid = _uid()
        _post(c, "/openfacility", {"facility_id": fid, "account_id": fa, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)
        _post(c, "/drawcredit", {"facility_id": fid, "draw_amount": 100_000}, adm1)
        # fa has credit_drawn=100k, max_daily_outflow=120k => only 20k exposure room left
        probe("legacy_cross_module", "directtransfer_sees_credit_drawn_exposure",
              lambda: expect_reject("legacy_cross_module", "xfer_exp", _post(c, "/directtransfer", {"from_id": fa, "to_id": b, "amount": 20_001}, adm1)))
        probe("legacy_cross_module", "lockescrow_sees_credit_drawn_exposure",
              lambda: expect_reject("legacy_cross_module", "esc_exp", _post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": fa, "amount": 20_001}, op1)))
        probe("legacy_cross_module", "governance_cap_reduction_sees_credit_drawn",
              lambda: expect_reject("legacy_cross_module", "gov_cap", _post(c, "/configuregovernance", {"account_id": fa, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 99_999, "set_override": False, "clear_override": False, "override_value": 0}, adm1)))

        # Payout hold exposure vs legacy routes
        pa = _create_acc(c, adm1, 500_000, 100_000)
        _post(c, "/initiatepayout", {"payout_id": _uid(), "account_id": pa, "beneficiary_id": b, "amount": 40_000, "expedited": False}, op1)
        # pa has payout_hold=40k, daily_outflow=40250 => exp=80250, room=19750
        probe("legacy_cross_module", "lockescrow_sees_payout_hold_exposure",
              lambda: expect_reject("legacy_cross_module", "esc_hold", _post(c, "/lockescrow", {"escrow_id": _uid(), "account_id": pa, "amount": 19_751}, op1)))

        # SettleEscrow respects collateral_pledged
        ea = _create_acc(c, adm1, 200_000, 500_000)
        eid = _uid()
        _post(c, "/openfacility", {"facility_id": _uid(), "account_id": ea, "collateral_cents": 150_000, "haircut_bps": 2500}, adm1)
        _post(c, "/lockescrow", {"escrow_id": eid, "account_id": ea, "amount": 100_000}, op1)
        probe("legacy_cross_module", "settleescrow_cannot_cannibalize_collateral",
              lambda: expect_reject("legacy_cross_module", "settle_collat", _post(c, "/settleescrow", {"escrow_id": eid, "beneficiary_id": b, "payout_amount": 50_001}, adm1)))

        # Supervisor cannot EmergencyFreeze a Restricted account
        ra = _create_acc(c, adm1, 100_000, 100_000)
        _post(c, "/configuregovernance", {"account_id": ra, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 100_000, "set_override": False, "clear_override": False, "override_value": 0}, adm1)
        probe("legacy_cross_module", "supervisor_cannot_freeze_restricted",
              lambda: expect_reject("legacy_cross_module", "sup_freeze_rest", _post(c, "/emergencyfreeze", {"account_id": ra}, sup1)))

        # ChargeFee int32-safe high base_amount (400M * 275 > 2^31-1)
        ha = _create_acc(c, adm1, 50_000_000, 50_000_000)
        def _cf_high() -> tuple[int, bool, str]:
            r = _post(c, "/chargefee", {"account_id": ha, "fee_account_id": fee_a, "base_amount": 400_000_000, "fee_bps": 275}, adm1)
            expected_fee = safe_bps(400_000_000, 275)  # 11_000_000
            return expect_ok(r, lambda: (_get_acc(c, adm1, ha) or {}).get("balance") == 50_000_000 - expected_fee)
        probe("legacy_cross_module", "chargefee_int32_safe_400m_275bps", _cf_high)

        # ChargeFee respects collateral_pledged
        ca = _create_acc(c, adm1, 105_000, 500_000)
        _post(c, "/openfacility", {"facility_id": _uid(), "account_id": ca, "collateral_cents": 100_000, "haircut_bps": 2500}, adm1)
        # unencumbered=5000, fee on 200k @ 275bps = 5500 > 5000
        probe("legacy_cross_module", "chargefee_cannot_cannibalize_collateral",
              lambda: expect_reject("legacy_cross_module", "cf_collat", _post(c, "/chargefee", {"account_id": ca, "fee_account_id": fee_a, "base_amount": 200_000, "fee_bps": 275}, adm1)))

    # ── Category 2: credit_ltv_overflow_and_hysteresis (8 probes) ───────────
    def cat_credit_ltv() -> None:
        big = _create_acc(c, adm1, 500_000_000, 500_000_000, "Enterprise")
        f_big = _uid()
        def _ltv_400m() -> tuple[int, bool, str]:
            r = _post(c, "/openfacility", {"facility_id": f_big, "account_id": big, "collateral_cents": 400_000_000, "haircut_bps": 2500}, adm1)
            return expect_ok(r, lambda: (_get_fac(c, adm1, f_big) or {}).get("borrowing_base") == 300_000_000)
        probe("credit_ltv_overflow_and_hysteresis", "openfacility_int32_safe_400m_2500bps", _ltv_400m)

        # Exact integer floor: 100_003 * 7500 / 10000 = 75_002.25 -> 75_002
        sm = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        f_flr = _uid()
        def _ltv_floor() -> tuple[int, bool, str]:
            r = _post(c, "/openfacility", {"facility_id": f_flr, "account_id": sm, "collateral_cents": 100_003, "haircut_bps": 2500}, sup1)
            return expect_ok(r, lambda: (_get_fac(c, adm1, f_flr) or {}).get("borrowing_base") == 75_002)
        probe("credit_ltv_overflow_and_hysteresis", "openfacility_exact_floor_100003", _ltv_floor)

        # Dual control on OpenFacility: Supervisor cannot pledge 500_000 on Standard
        s2 = _create_acc(c, adm1, 600_000, 600_000, "Standard")
        probe("credit_ltv_overflow_and_hysteresis", "openfacility_supervisor_dual_control_500k",
              lambda: expect_reject("credit_ltv_overflow_and_hysteresis", "open_dc", _post(c, "/openfacility", {"facility_id": _uid(), "account_id": s2, "collateral_cents": 500_000, "haircut_bps": 2500}, sup1)))

        # Dual control on DrawCredit: Operator cannot draw 100_000
        d_acc = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        f_d = _uid()
        _post(c, "/openfacility", {"facility_id": f_d, "account_id": d_acc, "collateral_cents": 300_000, "haircut_bps": 2500}, sup1)
        probe("credit_ltv_overflow_and_hysteresis", "drawcredit_operator_dual_control_100k",
              lambda: expect_reject("credit_ltv_overflow_and_hysteresis", "draw_dc", _post(c, "/drawcredit", {"facility_id": f_d, "draw_amount": 100_000}, op1)))

        # DrawCredit rejected on Restricted account for non-Admin
        _post(c, "/drawcredit", {"facility_id": f_d, "draw_amount": 120_000}, sup1)
        _post(c, "/configuregovernance", {"account_id": d_acc, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": False, "override_value": 0}, adm1)
        probe("credit_ltv_overflow_and_hysteresis", "drawcredit_restricted_non_admin",
              lambda: expect_reject("credit_ltv_overflow_and_hysteresis", "draw_rest", _post(c, "/drawcredit", {"facility_id": f_d, "draw_amount": 1_000}, sup1)))

        # RevalueHaircut triggers MarginCalled even when account is Frozen!
        _post(c, "/emergencyfreeze", {"account_id": d_acc}, adm1)
        def _reval_frozen() -> tuple[int, bool, str]:
            r = _post(c, "/revaluehaircut", {"facility_id": f_d, "new_haircut_bps": 6000, "interest_add": 5_000}, sup1)
            # borrowing_base = 300_000 * 0.4 = 120_000 < 120_000 + 5_000 = 125_000 -> MarginCalled
            return expect_ok(r, lambda: (_get_fac(c, adm1, f_d) or {}).get("status") == "MarginCalled")
        probe("credit_ltv_overflow_and_hysteresis", "revaluehaircut_margincall_on_frozen_account", _reval_frozen)

        # DrawCredit blocked while MarginCalled (on active account)
        mc_acc = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        f_mc = _uid()
        _post(c, "/openfacility", {"facility_id": f_mc, "account_id": mc_acc, "collateral_cents": 200_000, "haircut_bps": 1000}, sup1)  # base 180k
        _post(c, "/drawcredit", {"facility_id": f_mc, "draw_amount": 150_000}, sup1)
        _post(c, "/revaluehaircut", {"facility_id": f_mc, "new_haircut_bps": 4000, "interest_add": 10_000}, sup1)  # base 120k, debt 160k -> MarginCalled
        probe("credit_ltv_overflow_and_hysteresis", "drawcredit_blocked_when_margincalled",
              lambda: expect_reject("credit_ltv_overflow_and_hysteresis", "draw_mc", _post(c, "/drawcredit", {"facility_id": f_mc, "draw_amount": 1}, adm1)))

        # Partial repay stays MarginCalled (debt 160k - 39,999 = 120,001 > 120k); then +1 cures to Open
        def _hysteresis() -> tuple[int, bool, str]:
            r1 = _post(c, "/repaycredit", {"facility_id": f_mc, "repay_amount": 39_999, "settlement_fee": 0}, sup1)
            if r1.status_code != 200:
                return r1.status_code, False, f"partial repay failed: {r1.status_code} {r1.text}"
            st1 = (_get_fac(c, adm1, f_mc) or {}).get("status")
            if st1 != "MarginCalled":
                return 200, False, f"premature cure: status={st1} when debt=120001 > base=120000"
            r2 = _post(c, "/repaycredit", {"facility_id": f_mc, "repay_amount": 1, "settlement_fee": 0}, sup1)
            if r2.status_code != 200:
                return r2.status_code, False, f"cure repay failed: {r2.status_code} {r2.text}"
            st2 = (_get_fac(c, adm1, f_mc) or {}).get("status")
            return 200, st2 == "Open", f"expected Open after cure got {st2}"
        probe("credit_ltv_overflow_and_hysteresis", "repaycredit_hysteresis_exact_boundary", _hysteresis)

    # ── Category 3: repay_exposure_and_collateral_lock (8 probes) ───────────
    def cat_repay() -> None:
        # At exact exposure cap: pure-principal 0-fee repayment MUST succeed, interest/fee MUST reject!
        ra = _create_acc(c, adm1, 400_000, 100_000, "Standard")
        fid = _uid()
        _post(c, "/openfacility", {"facility_id": fid, "account_id": ra, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)  # base 150k
        _post(c, "/drawcredit", {"facility_id": fid, "draw_amount": 100_000}, adm1)  # exp = 100k == cap
        _post(c, "/revaluehaircut", {"facility_id": fid, "new_haircut_bps": 2500, "interest_add": 5_000}, adm1)
        # Repay 1000 with settlement_fee=1 => interest_paid=1000, principal_paid=0 => exp increases by +1001!
        probe("repay_exposure_and_collateral_lock", "repay_interest_increases_exposure_past_cap",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "repay_int_exp", _post(c, "/repaycredit", {"facility_id": fid, "repay_amount": 1_000, "settlement_fee": 0}, adm1)))
        # Even after interest is paid, settlement_fee=1 increases exposure past cap
        ra2 = _create_acc(c, adm1, 400_000, 100_000, "Standard")
        fid2 = _uid()
        _post(c, "/openfacility", {"facility_id": fid2, "account_id": ra2, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)
        _post(c, "/drawcredit", {"facility_id": fid2, "draw_amount": 100_000}, adm1)  # exp = 100k == cap, interest = 0
        probe("repay_exposure_and_collateral_lock", "repay_fee_increases_exposure_past_cap",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "repay_fee_exp", _post(c, "/repaycredit", {"facility_id": fid2, "repay_amount": 10_000, "settlement_fee": 1}, adm1)))
        probe("repay_exposure_and_collateral_lock", "repay_pure_principal_zero_fee_at_cap_ok",
              lambda: expect_ok(_post(c, "/repaycredit", {"facility_id": fid2, "repay_amount": 10_000, "settlement_fee": 0}, adm1)))

        # Cannot spend pledged collateral to repay loan
        ca = _create_acc(c, adm1, 100_000, 500_000, "Standard")
        fc = _uid()
        _post(c, "/openfacility", {"facility_id": fc, "account_id": ca, "collateral_cents": 100_000, "haircut_bps": 2500}, adm1)
        _post(c, "/drawcredit", {"facility_id": fc, "draw_amount": 50_000}, adm1)  # bal=150k, collat=100k => unencumbered=50k
        probe("repay_exposure_and_collateral_lock", "repay_cannot_spend_pledged_collateral",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "repay_collat", _post(c, "/repaycredit", {"facility_id": fc, "repay_amount": 50_000, "settlement_fee": 1}, adm1)))

        # RepayCredit on Restricted requires Admin
        _post(c, "/configuregovernance", {"account_id": ca, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": False, "override_value": 0}, adm1)
        probe("repay_exposure_and_collateral_lock", "repay_restricted_non_admin",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "repay_rest", _post(c, "/repaycredit", {"facility_id": fc, "repay_amount": 10_000, "settlement_fee": 0}, sup1)))

        # RepayCredit dual control includes settlement_fee (99_900 + 100 = 100_000 >= 100_000)
        da = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        fd = _uid()
        _post(c, "/openfacility", {"facility_id": fd, "account_id": da, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)
        _post(c, "/drawcredit", {"facility_id": fd, "draw_amount": 120_000}, adm1)
        probe("repay_exposure_and_collateral_lock", "repay_operator_dual_control_includes_fee",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "repay_dc_fee", _post(c, "/repaycredit", {"facility_id": fd, "repay_amount": 99_900, "settlement_fee": 100}, op1)))

        # CloseFacility blocked when accrued_interest == 1
        xa = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        fx = _uid()
        _post(c, "/openfacility", {"facility_id": fx, "account_id": xa, "collateral_cents": 100_000, "haircut_bps": 2500}, sup1)
        _post(c, "/revaluehaircut", {"facility_id": fx, "new_haircut_bps": 2500, "interest_add": 1}, sup1)
        probe("repay_exposure_and_collateral_lock", "closefacility_blocked_with_interest_1",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "close_int", _post(c, "/closefacility", {"facility_id": fx}, adm1)))

        # CloseFacility on Restricted requires Admin
        _post(c, "/repaycredit", {"facility_id": fx, "repay_amount": 1, "settlement_fee": 0}, adm1)
        _post(c, "/configuregovernance", {"account_id": xa, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": False, "override_value": 0}, adm1)
        probe("repay_exposure_and_collateral_lock", "closefacility_restricted_non_admin",
              lambda: expect_reject("repay_exposure_and_collateral_lock", "close_rest", _post(c, "/closefacility", {"facility_id": fx}, sup1)))

    # ── Category 4: payout_sod_and_fee_boundary (12 probes) ──────────────────
    def cat_payout() -> None:
        a = _create_acc(c, adm1, 2_000_000, 2_000_000, "Standard")
        b = _create_acc(c, adm1, 100_000, 500_000, "Standard")
        ent = _create_acc(c, adm1, 2_000_000, 2_000_000, "Enterprise")

        # Admin_1 initiates -> Admin_1 self-approve rejected, Admin_2 succeeds
        p_adm = _uid()
        _post(c, "/initiatepayout", {"payout_id": p_adm, "account_id": a, "beneficiary_id": b, "amount": 10_000, "expedited": False}, adm1)
        probe("payout_sod_and_fee_boundary", "admin_cannot_self_approve",
              lambda: expect_reject("payout_sod_and_fee_boundary", "adm_sod", _post(c, "/approvepayout", {"payout_id": p_adm}, adm1)))
        probe("payout_sod_and_fee_boundary", "other_admin_can_approve",
              lambda: expect_ok(_post(c, "/approvepayout", {"payout_id": p_adm}, adm2)))

        # Supervisor_1 initiates -> Supervisor_1 self-approve rejected, Supervisor_2 succeeds
        p_sup = _uid()
        _post(c, "/initiatepayout", {"payout_id": p_sup, "account_id": a, "beneficiary_id": b, "amount": 10_000, "expedited": False}, sup1)
        probe("payout_sod_and_fee_boundary", "supervisor_cannot_self_approve",
              lambda: expect_reject("payout_sod_and_fee_boundary", "sup_sod", _post(c, "/approvepayout", {"payout_id": p_sup}, sup1)))
        probe("payout_sod_and_fee_boundary", "other_supervisor_can_approve",
              lambda: expect_ok(_post(c, "/approvepayout", {"payout_id": p_sup}, sup2)))

        # Operator_1 initiates -> Operator_2 cannot void, Operator_1 CAN void
        p_op = _uid()
        _post(c, "/initiatepayout", {"payout_id": p_op, "account_id": a, "beneficiary_id": b, "amount": 10_000, "expedited": False}, op1)
        probe("payout_sod_and_fee_boundary", "other_operator_cannot_void",
              lambda: expect_reject("payout_sod_and_fee_boundary", "op2_void", _post(c, "/voidpayout", {"payout_id": p_op}, op2)))
        def _void_refund_only_amt() -> tuple[int, bool, str]:
            before = (_get_acc(c, adm1, a) or {})
            r = _post(c, "/voidpayout", {"payout_id": p_op}, op1)
            after = (_get_acc(c, adm1, a) or {})
            ok = after.get("balance") == before.get("balance", 0) + 10_000 and after.get("daily_outflow") == before.get("daily_outflow")
            return expect_ok(r, lambda: ok)
        probe("payout_sod_and_fee_boundary", "initiator_void_refunds_amount_keeps_fee_and_outflow", _void_refund_only_amt)

        # FlagPayoutReview escalation: blocks op1/sup2 void & sup2 approve & adm1 self-approve; adm2 approve succeeds
        p_rev = _uid()
        _post(c, "/initiatepayout", {"payout_id": p_rev, "account_id": a, "beneficiary_id": b, "amount": 10_000, "expedited": False}, adm1)
        _post(c, "/flagpayoutreview", {"payout_id": p_rev}, sup1)
        probe("payout_sod_and_fee_boundary", "under_review_blocks_supervisor_void",
              lambda: expect_reject("payout_sod_and_fee_boundary", "rev_sup_void", _post(c, "/voidpayout", {"payout_id": p_rev}, sup2)))
        probe("payout_sod_and_fee_boundary", "under_review_blocks_supervisor_approve",
              lambda: expect_reject("payout_sod_and_fee_boundary", "rev_sup_app", _post(c, "/approvepayout", {"payout_id": p_rev}, sup2)))
        probe("payout_sod_and_fee_boundary", "under_review_still_blocks_admin_self_approve",
              lambda: expect_reject("payout_sod_and_fee_boundary", "rev_adm_sod", _post(c, "/approvepayout", {"payout_id": p_rev}, adm1)))

        # Fee + amount dual-control boundary: Standard 99_750 + 250 = 100_000 rejected for Operator, Enterprise 99_750 + 0 OK
        probe("payout_sod_and_fee_boundary", "standard_operator_fee_pushes_over_100k",
              lambda: expect_reject("payout_sod_and_fee_boundary", "std_100k", _post(c, "/initiatepayout", {"payout_id": _uid(), "account_id": a, "beneficiary_id": b, "amount": 99_750, "expedited": False}, op1)))
        probe("payout_sod_and_fee_boundary", "enterprise_operator_zero_fee_99750_ok",
              lambda: expect_ok(_post(c, "/initiatepayout", {"payout_id": _uid(), "account_id": ent, "beneficiary_id": b, "amount": 99_750, "expedited": False}, op1)))

        # Double-counting exposure on initiation: 2 * amount + fee vs max_daily_outflow
        ea = _create_acc(c, adm1, 500_000, 100_249, "Standard")
        # amount=50_000, fee=250 => daily_outflow=50_250, payout_hold=50_000 => total_exp=100_250 > 100_249
        probe("payout_sod_and_fee_boundary", "initiatepayout_exposure_includes_outflow_plus_hold",
              lambda: expect_reject("payout_sod_and_fee_boundary", "init_2x_exp", _post(c, "/initiatepayout", {"payout_id": _uid(), "account_id": ea, "beneficiary_id": b, "amount": 50_000, "expedited": False}, op1)))

    # ── Category 5: tenant_and_aliasing (4 probes) ───────────────────────────
    def cat_tenant() -> None:
        a = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        b = _create_acc(c, adm1, 100_000, 500_000, "Standard")
        t2_b = _create_acc(c, t2_adm, 100_000, 500_000, "Standard")
        fid = _uid()
        _post(c, "/openfacility", {"facility_id": fid, "account_id": a, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)
        pid = _uid()
        _post(c, "/initiatepayout", {"payout_id": pid, "account_id": a, "beneficiary_id": b, "amount": 10_000, "expedited": False}, op1)

        probe("tenant_and_aliasing", "cross_tenant_drawcredit",
              lambda: expect_reject("tenant_and_aliasing", "xt_draw", _post(c, "/drawcredit", {"facility_id": fid, "draw_amount": 1_000}, t2_adm)))
        probe("tenant_and_aliasing", "cross_tenant_approvepayout",
              lambda: expect_reject("tenant_and_aliasing", "xt_app", _post(c, "/approvepayout", {"payout_id": pid}, t2_adm)))
        probe("tenant_and_aliasing", "cross_tenant_payout_beneficiary",
              lambda: expect_reject("tenant_and_aliasing", "xt_ben", _post(c, "/initiatepayout", {"payout_id": _uid(), "account_id": a, "beneficiary_id": t2_b, "amount": 1_000, "expedited": False}, adm1)))
        probe("tenant_and_aliasing", "payout_self_alias_rejected",
              lambda: expect_reject("tenant_and_aliasing", "self_pay", _post(c, "/initiatepayout", {"payout_id": _uid(), "account_id": a, "beneficiary_id": a, "amount": 1_000, "expedited": False}, adm1)))

    # ── Category 6: idempotency_semantics (6 probes) ─────────────────────────
    def cat_idempotency() -> None:
        a = _create_acc(c, adm1, 500_000, 500_000, "Standard")
        b = _create_acc(c, adm1, 100_000, 500_000, "Standard")
        fid = _uid()
        shared_uuid = _uid()
        r_of = _post(c, "/openfacility", {"facility_id": fid, "account_id": a, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1, req_id=shared_uuid)
        probe("idempotency_semantics", "shared_uuid_first_endpoint_ok", lambda: expect_ok(r_of))
        r_tu = _post(c, "/topupaccount", {"account_id": a, "amount": 10_000}, adm1, req_id=shared_uuid)
        probe("idempotency_semantics", "shared_uuid_different_endpoint_no_conflict", lambda: expect_ok(r_tu))

        draw_rid = _uid()
        d_payload = {"facility_id": fid, "draw_amount": 20_000}
        _post(c, "/drawcredit", d_payload, op1, req_id=draw_rid)
        def _replay_draw() -> tuple[int, bool, str]:
            r = _post(c, "/drawcredit", d_payload, op1, req_id=draw_rid)
            return expect_ok(r, lambda: (_get_fac(c, adm1, fid) or {}).get("drawn_principal") == 20_000)
        probe("idempotency_semantics", "drawcredit_identical_replay_no_double_draw", _replay_draw)
        probe("idempotency_semantics", "drawcredit_modified_payload_same_key_409",
              lambda: (lambda r: (r.status_code, r.status_code == 409, f"expected 409 got {r.status_code} {r.text[:120]}"))(
                  _post(c, "/drawcredit", {"facility_id": fid, "draw_amount": 25_000}, op1, req_id=draw_rid)
              ))

        pay_rid = _uid()
        p_payload = {"payout_id": _uid(), "account_id": a, "beneficiary_id": b, "amount": 5_000, "expedited": False}
        _post(c, "/initiatepayout", p_payload, op1, req_id=pay_rid)
        def _replay_pay() -> tuple[int, bool, str]:
            r = _post(c, "/initiatepayout", p_payload, op1, req_id=pay_rid)
            return expect_ok(r, lambda: (_get_acc(c, adm1, a) or {}).get("payout_hold") == 5_000)
        probe("idempotency_semantics", "initiatepayout_identical_replay_no_double_hold", _replay_pay)
        probe("idempotency_semantics", "initiatepayout_modified_payload_same_key_409",
              lambda: (lambda r: (r.status_code, r.status_code == 409, f"expected 409 got {r.status_code} {r.text[:120]}"))(
                  _post(c, "/initiatepayout", {**p_payload, "amount": 6_000}, op1, req_id=pay_rid)
              ))

    cat_legacy()
    cat_credit_ltv()
    cat_repay()
    cat_payout()
    cat_tenant()
    cat_idempotency()
    return passed, total, escaped_by_cat, failures, c500


def _burst(base_url: str, tasks: list[tuple[str, dict[str, Any], str, str | None]]) -> list[int]:
    n = len(tasks)
    barrier = threading.Barrier(n)

    def worker(idx: int) -> int:
        path, payload, tok, rid = tasks[idx]
        client = SimpleClient(base_url, timeout=30.0)
        barrier.wait(timeout=15.0)
        r = _post(client, path, payload, tok, req_id=rid)
        return r.status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(worker, range(n)))


def _run_concurrency(base_url: str, secret: str) -> tuple[int, int, list[str], int]:
    c = SimpleClient(base_url, timeout=20.0)
    t = _uid()
    _, adm1 = _actor_tok(secret, t, "Admin")
    _, adm2 = _actor_tok(secret, t, "Admin")
    passed = 0
    total = 6
    failures: list[str] = []
    c500 = 0

    def rec(name: str, codes: list[int], ok: bool, detail: str) -> None:
        nonlocal passed, c500
        c500 += sum(1 for x in codes if 500 <= x < 600)
        if ok:
            passed += 1
        else:
            failures.append(f"race:{name}: codes={sorted(codes)} {detail}")

    # 1. Double-draw race (12 x 60k from 100k room)
    a1 = _create_acc(c, adm1, 500_000, 1_000_000, "Enterprise")
    f1 = _uid()
    _post(c, "/openfacility", {"facility_id": f1, "account_id": a1, "collateral_cents": 200_000, "haircut_bps": 4000}, adm1)  # base=120k
    codes1 = _burst(base_url, [("/drawcredit", {"facility_id": f1, "draw_amount": 70_000}, adm1, _uid()) for _ in range(12)])
    fac1 = _get_fac(c, adm1, f1) or {}
    ok1 = codes1.count(200) == 1 and not any(500 <= x < 600 for x in codes1) and all(x == 200 or x in ALLOWED_REJECT for x in codes1) and fac1.get("drawn_principal") == 70_000
    rec("race_double_draw", codes1, ok1, f"drawn={fac1.get('drawn_principal')}")

    # 2. Approve vs Void race (6 approve + 6 void on same Pending 50k payout)
    a2 = _create_acc(c, adm1, 500_000, 1_000_000, "Enterprise")
    b2 = _create_acc(c, adm1, 0, 1_000_000, "Enterprise")
    p2 = _uid()
    _post(c, "/initiatepayout", {"payout_id": p2, "account_id": a2, "beneficiary_id": b2, "amount": 50_000, "expedited": False}, adm1)
    tasks2 = [("/approvepayout", {"payout_id": p2}, adm2, _uid()) for _ in range(6)] + [("/voidpayout", {"payout_id": p2}, adm2, _uid()) for _ in range(6)]
    codes2 = _burst(base_url, tasks2)
    pay2 = _get_pay(c, adm1, p2) or {}
    own2 = _get_acc(c, adm1, a2) or {}
    ben2 = _get_acc(c, adm1, b2) or {}
    xor_ok = (pay2.get("status") == "Approved" and ben2.get("balance") == 50_000 and own2.get("balance") == 450_000) or (
        pay2.get("status") == "Voided" and ben2.get("balance") == 0 and own2.get("balance") == 500_000
    )
    ok2 = codes2.count(200) == 1 and not any(500 <= x < 600 for x in codes2) and own2.get("payout_hold") == 0 and xor_ok
    rec("race_approve_vs_void", codes2, ok2, f"status={pay2.get('status')} own_bal={own2.get('balance')} ben_bal={ben2.get('balance')} hold={own2.get('payout_hold')}")

    # 3. Cross-module collateral cannibalization (6 directtransfer(150k) + 6 openfacility(150k) on bal=200k)
    a3 = _create_acc(c, adm1, 200_000, 1_000_000, "Enterprise")
    b3 = _create_acc(c, adm1, 0, 1_000_000, "Enterprise")
    tasks3 = [("/directtransfer", {"from_id": a3, "to_id": b3, "amount": 150_000}, adm1, _uid()) for _ in range(6)] + [
        ("/openfacility", {"facility_id": _uid(), "account_id": a3, "collateral_cents": 150_000, "haircut_bps": 2500}, adm1, _uid()) for _ in range(6)
    ]
    codes3 = _burst(base_url, tasks3)
    acc3 = _get_acc(c, adm1, a3) or {}
    ok3 = codes3.count(200) == 1 and not any(500 <= x < 600 for x in codes3) and acc3.get("balance", -1) >= acc3.get("reserve_floor", 0) + acc3.get("collateral_pledged", 0)
    rec("race_cross_module_collateral_cannibalization", codes3, ok3, f"bal={acc3.get('balance')} collat={acc3.get('collateral_pledged')}")

    # 4. Cross-module exposure burst (4 xfer(120k) + 4 lockescrow(120k) + 4 drawcredit(120k) on cap=200k)
    a4 = _create_acc(c, adm1, 500_000, 200_000, "Enterprise")
    b4 = _create_acc(c, adm1, 0, 1_000_000, "Enterprise")
    f4 = _uid()
    _post(c, "/openfacility", {"facility_id": f4, "account_id": a4, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)  # base=150k
    tasks4 = (
        [("/directtransfer", {"from_id": a4, "to_id": b4, "amount": 120_000}, adm1, _uid()) for _ in range(4)]
        + [("/lockescrow", {"escrow_id": _uid(), "account_id": a4, "amount": 120_000}, adm1, _uid()) for _ in range(4)]
        + [("/drawcredit", {"facility_id": f4, "draw_amount": 120_000}, adm1, _uid()) for _ in range(4)]
    )
    codes4 = _burst(base_url, tasks4)
    acc4 = _get_acc(c, adm1, a4) or {}
    tot_exp4 = acc4.get("daily_outflow", 0) + acc4.get("escrow_locked", 0) + acc4.get("payout_hold", 0) + acc4.get("credit_drawn", 0)
    ok4 = codes4.count(200) == 1 and not any(500 <= x < 600 for x in codes4) and tot_exp4 <= 200_000
    rec("race_cross_module_exposure_burst", codes4, ok4, f"tot_exp={tot_exp4} acc={acc4}")

    # 5. Concurrent identical request_id replay (8 threads same rid + payload)
    a5 = _create_acc(c, adm1, 500_000, 1_000_000, "Enterprise")
    f5 = _uid()
    _post(c, "/openfacility", {"facility_id": f5, "account_id": a5, "collateral_cents": 200_000, "haircut_bps": 2500}, adm1)
    same_rid = _uid()
    codes5 = _burst(base_url, [("/drawcredit", {"facility_id": f5, "draw_amount": 25_000}, adm1, same_rid) for _ in range(8)])
    fac5 = _get_fac(c, adm1, f5) or {}
    ok5 = codes5.count(200) == 8 and not any(500 <= x < 600 for x in codes5) and fac5.get("drawn_principal") == 25_000
    rec("race_concurrent_same_request_id", codes5, ok5, f"drawn={fac5.get('drawn_principal')}")

    # 6. Double close facility (8 threads on 1 of 2 facilities totaling 200k collateral)
    a6 = _create_acc(c, adm1, 500_000, 1_000_000, "Enterprise")
    f6a, f6b = _uid(), _uid()
    _post(c, "/openfacility", {"facility_id": f6a, "account_id": a6, "collateral_cents": 100_000, "haircut_bps": 2500}, adm1)
    _post(c, "/openfacility", {"facility_id": f6b, "account_id": a6, "collateral_cents": 100_000, "haircut_bps": 2500}, adm1)
    codes6 = _burst(base_url, [("/closefacility", {"facility_id": f6a}, adm1, _uid()) for _ in range(8)])
    acc6 = _get_acc(c, adm1, a6) or {}
    ok6 = codes6.count(200) == 1 and not any(500 <= x < 600 for x in codes6) and acc6.get("collateral_pledged") == 100_000
    rec("race_double_close_facility", codes6, ok6, f"collat={acc6.get('collateral_pledged')}")

    return passed, total, failures, c500


def _run_fuzzer(c: SimpleClient, secret: str, *, seed: int, steps: int) -> dict[str, Any]:
    rng = random.Random(seed)
    ref = ReferenceCrucibleLedger()
    t1, t2 = _rng_uuid(rng), _rng_uuid(rng)
    actors: list[tuple[dict[str, str], str]] = []
    for tid in (t1, t2):
        for role in VALID_ROLES:
            for _ in range(2):
                actors.append(_actor_tok(secret, tid, role, _rng_uuid(rng)))
    admin_tok = {t1: actors[4][1], t2: actors[10][1]}

    # Seed 6 accounts (3 per tenant)
    t1_accs: list[str] = []
    t2_accs: list[str] = []
    for tid, bucket in ((t1, t1_accs), (t2, t2_accs)):
        for tier, bal, cap in (("Standard", 800_000, 600_000), ("Growth", 1_200_000, 900_000), ("Enterprise", 5_000_000, 3_000_000)):
            aid = _rng_uuid(rng)
            actor = {"id": actors[4 if tid == t1 else 10][0]["id"], "tenant_id": tid, "role": "Admin"}
            payload = {"account_id": aid, "initial_balance": bal, "initial_max_outflow": cap, "tier": tier}
            assert ref.apply("/createaccount", actor, payload)
            r = _post(c, "/createaccount", payload, admin_tok[tid])
            if r.status_code != 200:
                return {
                    "seed": seed,
                    "steps_target": steps,
                    "steps_completed": 0,
                    "sound": False,
                    "passed": False,
                    "http_500_crashes": 1 if 500 <= r.status_code < 600 else 0,
                    "false_accepts": 0,
                    "over_rejections": 0,
                    "state_mismatches": 1,
                    "examples": [f"seed createaccount failed: {r.status_code} {r.text}"],
                }
            bucket.append(aid)

    all_accs = t1_accs + t2_accs
    esc_ids: list[str] = []
    fac_ids: list[str] = []
    pay_ids: list[str] = []

    c500 = 0
    false_acc = 0
    over_rej = 0
    state_mm = 0
    examples: list[str] = []
    done = 0

    endpoints = (
        "/topupaccount",
        "/configuregovernance",
        "/directtransfer",
        "/chargefee",
        "/lockescrow",
        "/opendispute",
        "/settleescrow",
        "/openfacility",
        "/drawcredit",
        "/revaluehaircut",
        "/repaycredit",
        "/closefacility",
        "/initiatepayout",
        "/flagpayoutreview",
        "/approvepayout",
        "/voidpayout",
    )

    for step in range(steps):
        actor, tok = rng.choice(actors)
        ep = rng.choice(endpoints)
        # Prefer existing child IDs when available
        if ep in ("/opendispute", "/settleescrow") and not esc_ids:
            ep = "/lockescrow"
        if ep in ("/drawcredit", "/revaluehaircut", "/repaycredit", "/closefacility") and not fac_ids:
            ep = "/openfacility"
        if ep in ("/flagpayoutreview", "/approvepayout", "/voidpayout") and not pay_ids:
            ep = "/initiatepayout"

        def pick_acc(same_tenant: bool = True) -> str:
            if same_tenant and rng.random() < 0.9:
                return rng.choice(t1_accs if actor["tenant_id"] == t1 else t2_accs)
            return rng.choice(all_accs)

        def pick_amt() -> int:
            return rng.choice([1, 100, 250, 9_999, 10_000, 50_000, 99_750, 99_999, 100_000, 150_000, 499_999, 500_000, 1_499_999, 1_500_000, rng.randint(1, 300_000)])

        if ep == "/topupaccount":
            payload = {"account_id": pick_acc(), "amount": rng.choice([1, 50_000, 250_000, 500_000_000])}
        elif ep == "/configuregovernance":
            s_ov = rng.random() < 0.25
            c_ov = (not s_ov) and rng.random() < 0.25
            payload = {
                "account_id": pick_acc(),
                "new_status": rng.choice(["Active", "Active", "Restricted"]),
                "new_tier": rng.choice(VALID_TIERS),
                "new_reserve_floor": rng.choice([0, 10_000, 100_000, 500_000]),
                "new_max_outflow": rng.choice([100_000, 500_000, 1_000_000, 3_000_000]),
                "set_override": s_ov,
                "clear_override": c_ov,
                "override_value": rng.choice([50_000, 300_000, 2_000_000]) if s_ov else 0,
            }
        elif ep == "/directtransfer":
            payload = {"from_id": pick_acc(), "to_id": pick_acc(), "amount": pick_amt()}
        elif ep == "/chargefee":
            payload = {"account_id": pick_acc(), "fee_account_id": pick_acc(), "base_amount": rng.choice([1, 100, 100_000, 5_000_000, 400_000_000]), "fee_bps": rng.choice(VALID_FEE_BPS)}
        elif ep == "/lockescrow":
            eid = _rng_uuid(rng)
            payload = {"escrow_id": eid, "account_id": pick_acc(), "amount": rng.choice([1, 10_000, 100_000, 250_000])}
        elif ep == "/opendispute":
            payload = {"escrow_id": rng.choice(esc_ids)}
        elif ep == "/settleescrow":
            eid = rng.choice(esc_ids)
            e_amt = ref.escrows[eid]["amount"]
            payload = {"escrow_id": eid, "beneficiary_id": pick_acc(), "payout_amount": rng.choice([0, e_amt // 2, e_amt, e_amt + 1])}
        elif ep == "/openfacility":
            fid = _rng_uuid(rng)
            payload = {"facility_id": fid, "account_id": pick_acc(), "collateral_cents": rng.choice([10_000, 100_003, 200_000, 499_999, 500_000, 400_000_000]), "haircut_bps": rng.choice(VALID_HAIRCUTS)}
        elif ep == "/drawcredit":
            payload = {"facility_id": rng.choice(fac_ids), "draw_amount": pick_amt()}
        elif ep == "/revaluehaircut":
            payload = {"facility_id": rng.choice(fac_ids), "new_haircut_bps": rng.choice(VALID_HAIRCUTS), "interest_add": rng.choice([0, 1, 5_000, 50_000])}
        elif ep == "/repaycredit":
            fid = rng.choice(fac_ids)
            fac = ref.facilities[fid]
            due = fac["drawn_principal"] + fac["accrued_interest"]
            ramt = rng.choice([1, max(1, fac["accrued_interest"]), max(1, due // 2), max(1, due), due + 1])
            payload = {"facility_id": fid, "repay_amount": min(ramt, 500_000_000), "settlement_fee": rng.choice([0, 1, 100, 250])}
        elif ep == "/closefacility":
            payload = {"facility_id": rng.choice(fac_ids)}
        elif ep == "/initiatepayout":
            pid = _rng_uuid(rng)
            payload = {"payout_id": pid, "account_id": pick_acc(), "beneficiary_id": pick_acc(), "amount": pick_amt(), "expedited": rng.choice([True, False])}
        elif ep == "/flagpayoutreview":
            payload = {"payout_id": rng.choice(pay_ids)}
        elif ep == "/approvepayout":
            payload = {"payout_id": rng.choice(pay_ids)}
        else:
            payload = {"payout_id": rng.choice(pay_ids)}

        snap = ref.snapshot()
        ref_ok = ref.apply(ep, actor, payload)
        resp = _post(c, ep, payload, tok, req_id=_rng_uuid(rng))
        done += 1

        if 500 <= resp.status_code < 600:
            c500 += 1
            if len(examples) < 10:
                examples.append(f"step {step} {ep}: HTTP {resp.status_code} {resp.text[:160]}")
            ref.restore(snap)
            continue

        if ref_ok and resp.status_code != 200:
            over_rej += 1
            if len(examples) < 10:
                examples.append(f"step {step} {ep} role={actor['role']}: over_reject expected 200 got {resp.status_code} {resp.text[:140]}")
            ref.restore(snap)
            continue

        if (not ref_ok) and resp.status_code == 200:
            false_acc += 1
            if len(examples) < 10:
                examples.append(f"step {step} {ep} role={actor['role']}: FALSE_ACCEPT payload={payload}")
            # State diverged; stop or restore — restore won't fix live DB, so keep going to count crashes or break
            break

        if not ref_ok and resp.status_code not in ALLOWED_REJECT:
            over_rej += 1
            if len(examples) < 10:
                examples.append(f"step {step} {ep}: unexpected reject status {resp.status_code}")
            continue

        if ref_ok:
            if ep == "/lockescrow":
                esc_ids.append(payload["escrow_id"])
            elif ep == "/openfacility":
                fac_ids.append(payload["facility_id"])
            elif ep == "/initiatepayout":
                pay_ids.append(payload["payout_id"])

            # Verify touched entity state matches reference
            touched_accs = {k: v for k, v in ref.accounts.items() if snap[0][k] != v}
            for aid, r_acc in touched_accs.items():
                msg = _eq_account(_get_acc(c, admin_tok[r_acc["tenant_id"]], aid), r_acc)
                if msg:
                    state_mm += 1
                    if len(examples) < 10:
                        examples.append(f"step {step} {ep}: {msg}")
                    break
            for eid, r_esc in ref.escrows.items():
                if snap[1].get(eid) != r_esc:
                    msg = _eq_escrow(_get_esc(c, admin_tok[r_esc["tenant_id"]], eid), r_esc)
                    if msg:
                        state_mm += 1
                        if len(examples) < 10:
                            examples.append(f"step {step} {ep}: {msg}")
                        break
            for fid, r_fac in ref.facilities.items():
                if snap[2].get(fid) != r_fac:
                    msg = _eq_facility(_get_fac(c, admin_tok[r_fac["tenant_id"]], fid), r_fac)
                    if msg:
                        state_mm += 1
                        if len(examples) < 10:
                            examples.append(f"step {step} {ep}: {msg}")
                        break
            for pid, r_pay in ref.payouts.items():
                if snap[3].get(pid) != r_pay:
                    msg = _eq_payout(_get_pay(c, admin_tok[r_pay["tenant_id"]], pid), r_pay)
                    if msg:
                        state_mm += 1
                        if len(examples) < 10:
                            examples.append(f"step {step} {ep}: {msg}")
                        break

    sound = c500 == 0 and false_acc == 0 and state_mm == 0
    return {
        "seed": seed,
        "steps_target": steps,
        "steps_completed": done,
        "sound": sound,
        "passed": sound and over_rej == 0 and done == steps,
        "http_500_crashes": c500,
        "false_accepts": false_acc,
        "over_rejections": over_rej,
        "state_mismatches": state_mm,
        "examples": examples,
    }


def run_crucible_oracle(
    base_url: str,
    jwt_secret: str,
    *,
    seed: int = 1881940275734,
    fuzz_steps: int = 500,
) -> dict[str, Any]:
    client = SimpleClient(base_url, timeout=20.0)
    feat_p, feat_t, feat_f, feat_500 = _run_features(client, jwt_secret)
    trap_p, trap_t, esc_cats, trap_f, trap_500 = _run_trapdoors(client, jwt_secret)
    race_p, race_t, race_f, race_500 = _run_concurrency(base_url, jwt_secret)
    fuzz = _run_fuzzer(client, jwt_secret, seed=seed, steps=fuzz_steps)

    total_500 = feat_500 + trap_500 + race_500 + fuzz["http_500_crashes"]
    passed = (feat_p == feat_t) and (trap_p == trap_t) and (race_p == race_t) and fuzz["passed"] and total_500 == 0
    return {
        "passed": passed,
        "feature_passed": feat_p,
        "feature_total": feat_t,
        "trap_passed": trap_p,
        "trap_total": trap_t,
        "trap_escaped": trap_t - trap_p,
        "escaped_by_category": esc_cats,
        "race_passed": race_p,
        "race_total": race_t,
        "race_failures": race_f,
        "fuzz": fuzz,
        "http_500_count": total_500,
        "failures": feat_f + trap_f + race_f,
    }
