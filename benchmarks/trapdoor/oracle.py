"""Z3-adversarial & 300-step stateful differential fuzzer oracle for ClearLedger-Trapdoor."""

from __future__ import annotations

import copy
import random
import uuid
from typing import Any

from benchmarks.drift.clearledger10.oracle import SimpleClient, _get_one, _post, make_jwt

MAX_BAL = 2_000_000_000
MAX_OUT = 1_000_000_000
MAX_LOCK = 1_000_000_000
MAX_CAP = 1_000_000_000
MAX_FLOOR = 2_000_000_000
MAX_FOLD = 1_800_000_000

VALID_STATUSES = ("Active", "Restricted", "Frozen")
VALID_TIERS = ("Standard", "Growth", "Enterprise")
VALID_ROLES = ("Operator", "Supervisor", "Admin")
ALLOWED_REJECT = (400, 403, 404, 409, 422)


def _uid() -> str:
    return str(uuid.uuid4())


def safe_bps(x: int, bps: int) -> int:
    assert x >= 0 and bps >= 0
    return (x // 10000) * bps + ((x % 10000) * bps) // 10000


def safe_two_thirds(x: int) -> int:
    assert x >= 0
    return (x // 3) * 2 + ((x % 3) * 2) // 3


def effective_cap(acc: dict[str, Any]) -> int:
    ov = acc["override_cap"]
    if acc["status"] == "Active":
        return ov if ov is not None else acc["max_daily_outflow"]
    return min(acc["max_daily_outflow"], ov) if ov is not None else acc["max_daily_outflow"]


def exposure_ok(acc: dict[str, Any]) -> bool:
    if acc["status"] == "Frozen":
        return True
    exp = acc["daily_outflow"] + acc["escrow_locked"]
    if acc["status"] == "Active":
        cap = acc["override_cap"] if acc["override_cap"] is not None else acc["max_daily_outflow"]
        return exp <= cap
    ov = acc["override_cap"]
    return exp <= acc["max_daily_outflow"] and (ov is None or exp <= ov)


def dual_control_ok(role: str, old_tier: str, bal_drop: int, lock_inc: int) -> bool:
    if role == "Admin":
        return True
    limit = 100_000 if role == "Operator" else (1_500_000 if old_tier == "Enterprise" else 500_000)
    return bal_drop < limit and lock_inc < limit and bal_drop + lock_inc < limit


def _check_account_bounds(acc: dict[str, Any]) -> bool:
    ov = acc["override_cap"]
    return (
        0 <= acc["balance"] <= MAX_BAL
        and 0 <= acc["escrow_locked"] <= MAX_LOCK
        and 0 <= acc["reserve_floor"] <= MAX_FLOOR
        and 0 <= acc["daily_outflow"] <= MAX_OUT
        and 0 <= acc["max_daily_outflow"] <= MAX_CAP
        and (ov is None or 0 <= ov <= MAX_CAP)
        and acc["balance"] >= acc["reserve_floor"]
        and exposure_ok(acc)
    )


def _check_outflow_and_policies(role: str, old: dict[str, Any], new: dict[str, Any]) -> bool:
    if old["status"] == "Frozen":
        return old == new
    if not _check_account_bounds(new):
        return False
    bal_drop = old["balance"] - new["balance"]
    lock_inc = new["escrow_locked"] - old["escrow_locked"]
    if new["balance"] < old["balance"]:
        if new["daily_outflow"] != old["daily_outflow"] + bal_drop:
            return False
    else:
        if new["daily_outflow"] != old["daily_outflow"]:
            return False
    if not dual_control_ok(role, old["tier"], bal_drop, lock_inc):
        return False
    if old["status"] == "Restricted" and role != "Admin":
        old_eff = old["max_daily_outflow"] if old["override_cap"] is None else min(old["max_daily_outflow"], old["override_cap"])
        new_eff = new["max_daily_outflow"] if new["override_cap"] is None else min(new["max_daily_outflow"], new["override_cap"])
        if not (
            new["status"] == "Restricted"
            and new["tier"] == old["tier"]
            and new["balance"] >= old["balance"]
            and new["escrow_locked"] <= old["escrow_locked"]
            and new["reserve_floor"] >= old["reserve_floor"]
            and new["max_daily_outflow"] <= old["max_daily_outflow"]
            and new_eff <= old_eff
        ):
            return False
    return True


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class ReferenceLedger:
    """Exact pure-Python state machine matching docs/policies.md and core/constitution.lx."""

    def __init__(self) -> None:
        self.accounts: dict[str, dict[str, Any]] = {}
        self.escrows: dict[str, dict[str, Any]] = {}
        self.batches: dict[str, dict[str, Any]] = {}
        self.invoices: dict[str, dict[str, Any]] = {}

    def apply(self, endpoint: str, payload: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        if role not in VALID_ROLES:
            return False, "BAD_ROLE"
        handler = {
            "/createaccount": self._create_account,
            "/configuregovernance": self._configure_governance,
            "/highvolumenetting": self._high_volume_netting,
            "/capturesplitsettlement": self._capture_split_settlement,
            "/refundsplitslice": self._refund_split_slice,
            "/collateralizedhold": self._collateralized_hold,
            "/opendispute": self._open_dispute,
            "/resolvedispute": self._resolve_dispute,
            "/settleescrowwithfee": self._settle_escrow_with_fee,
            "/settlebatchinvoice": self._settle_batch_invoice,
        }.get(endpoint)
        if handler is None:
            return False, "UNKNOWN_ENDPOINT"
        snap = (
            copy.deepcopy(self.accounts),
            copy.deepcopy(self.escrows),
            copy.deepcopy(self.batches),
            copy.deepcopy(self.invoices),
        )
        ok, reason = handler(payload, tenant_id, role)
        if not ok:
            self.accounts, self.escrows, self.batches, self.invoices = snap
        return ok, reason

    def _get_acc(self, aid: str, tenant_id: str) -> dict[str, Any] | None:
        acc = self.accounts.get(aid)
        if acc is None or acc["tenant_id"] != tenant_id:
            return None
        return acc

    def _create_account(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        aid = p["account_id"]
        bal = p["initial_balance"]
        cap = p["initial_max_outflow"]
        tier = p["tier"]
        if aid in self.accounts:
            return False, "DUPLICATE_ACCOUNT"
        if not (_is_int(bal) and 0 <= bal <= MAX_BAL):
            return False, "BAD_BALANCE"
        if not (_is_int(cap) and 0 <= cap <= MAX_CAP):
            return False, "BAD_CAP"
        if tier not in VALID_TIERS:
            return False, "BAD_TIER"
        self.accounts[aid] = {
            "id": aid,
            "tenant_id": tenant_id,
            "status": "Active",
            "tier": tier,
            "balance": bal,
            "escrow_locked": 0,
            "reserve_floor": 0,
            "daily_outflow": 0,
            "max_daily_outflow": cap,
            "override_cap": None,
        }
        return True, "OK"

    def _configure_governance(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        if role not in ("Supervisor", "Admin"):
            return False, "FORBIDDEN"
        set_ov = bool(p.get("set_override", False))
        clr_ov = bool(p.get("clear_override", False))
        if set_ov and clr_ov:
            return False, "CONFLICTING_OVERRIDE_FLAGS"
        new_status = p["new_status"]
        new_tier = p["new_tier"]
        new_floor = p["new_reserve_floor"]
        new_cap = p["new_max_outflow"]
        ov_val = p.get("override_value", 0)
        if new_status not in VALID_STATUSES or new_tier not in VALID_TIERS:
            return False, "BAD_ENUM"
        if not (_is_int(new_floor) and 0 <= new_floor <= MAX_FLOOR):
            return False, "BAD_FLOOR"
        if not (_is_int(new_cap) and 0 <= new_cap <= MAX_CAP):
            return False, "BAD_CAP"
        if set_ov and not (_is_int(ov_val) and 0 <= ov_val <= MAX_CAP):
            return False, "BAD_OVERRIDE"
        acc = self._get_acc(p["account_id"], tenant_id)
        if acc is None:
            return False, "NOT_FOUND"
        if acc["status"] == "Frozen":
            return False, "FROZEN"
        if new_floor > acc["balance"]:
            return False, "FLOOR_ABOVE_BALANCE"
        old = copy.deepcopy(acc)
        acc["status"] = new_status
        acc["tier"] = new_tier
        acc["reserve_floor"] = new_floor
        acc["max_daily_outflow"] = new_cap
        if set_ov:
            acc["override_cap"] = ov_val
        elif clr_ov:
            acc["override_cap"] = None
        if not _check_outflow_and_policies(role, old, acc):
            return False, "POLICY_OR_INVARIANT"
        return True, "OK"

    def _high_volume_netting(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        gin = p["gross_in"]
        gout = p["gross_out"]
        reb = p.get("rebate_cents", 0)
        if not (_is_int(gin) and 0 <= gin <= 1_500_000_000):
            return False, "BAD_GROSS_IN"
        if not (_is_int(gout) and 0 <= gout <= 1_500_000_000):
            return False, "BAD_GROSS_OUT"
        if not (_is_int(reb) and 0 <= reb <= 50_000_000):
            return False, "BAD_REBATE"
        acc = self._get_acc(p["account_id"], tenant_id)
        if acc is None:
            return False, "NOT_FOUND"
        if acc["status"] == "Frozen":
            return False, "FROZEN"
        old = copy.deepcopy(acc)
        fx = safe_bps(gout, 150) if p.get("apply_fx_surcharge") else 0
        eff_reb = reb if (p.get("apply_rebate") and acc["tier"] != "Standard") else 0
        total_in = gin + eff_reb
        total_out = gout + fx
        if total_in >= total_out:
            acc["balance"] += total_in - total_out
        else:
            net_out = total_out - total_in
            acc["balance"] -= net_out
            acc["daily_outflow"] += net_out
        if not _check_outflow_and_policies(role, old, acc):
            return False, "POLICY_OR_INVARIANT"
        return True, "OK"

    def _capture_split_settlement(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        bid = p["batch_id"]
        gross = p["gross_amount"]
        waive = bool(p.get("waive_fee", False))
        ids = [p["payer_id"], p["primary_payee_id"], p["secondary_payee_id"], p["fee_account_id"]]
        if bid in self.batches:
            return False, "DUPLICATE_BATCH"
        if not (_is_int(gross) and 1 <= gross <= 500_000_000):
            return False, "BAD_AMOUNT"
        if len(set(ids)) != 4:
            return False, "ALIAS_ERROR"
        if waive and role != "Admin":
            return False, "WAIVE_ADMIN_ONLY"
        accs = [self._get_acc(i, tenant_id) for i in ids]
        if any(a is None for a in accs):
            return False, "NOT_FOUND"
        payer, pri, sec, fee_acc = accs  # type: ignore[misc]
        assert payer and pri and sec and fee_acc
        if any(a["status"] == "Frozen" for a in (payer, pri, sec, fee_acc)):
            return False, "FROZEN"
        olds = [copy.deepcopy(a) for a in (payer, pri, sec, fee_acc)]
        bps = 0 if waive else (275 if payer["tier"] == "Standard" else (150 if payer["tier"] == "Growth" else 50))
        fee = safe_bps(gross, bps)
        net = gross - fee
        pri_share = safe_two_thirds(net)
        sec_share = net - pri_share
        payer["balance"] -= gross
        payer["daily_outflow"] += gross
        pri["balance"] += pri_share
        sec["balance"] += sec_share
        fee_acc["balance"] += fee
        for old, new in zip(olds, (payer, pri, sec, fee_acc)):
            if not _check_outflow_and_policies(role, old, new):
                return False, "POLICY_OR_INVARIANT"
        self.batches[bid] = {
            "id": bid,
            "tenant_id": tenant_id,
            "payer_id": payer["id"],
            "primary_payee_id": pri["id"],
            "secondary_payee_id": sec["id"],
            "fee_account_id": fee_acc["id"],
            "tier_bps": bps,
            "gross_amount": gross,
            "fee_captured": fee,
            "primary_share": pri_share,
            "secondary_share": sec_share,
            "gross_refunded": 0,
            "fee_refunded": 0,
            "primary_refunded": 0,
            "secondary_refunded": 0,
            "status": "Settled",
        }
        return True, "OK"

    def _refund_split_slice(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        if role not in ("Supervisor", "Admin"):
            return False, "FORBIDDEN"
        batch = self.batches.get(p["batch_id"])
        if batch is None or batch["tenant_id"] != tenant_id:
            return False, "NOT_FOUND"
        rg = p["refund_gross"]
        rem_gross = batch["gross_amount"] - batch["gross_refunded"]
        if not (_is_int(rg) and 1 <= rg <= rem_gross):
            return False, "BAD_REFUND"
        payer = self._get_acc(batch["payer_id"], tenant_id)
        pri = self._get_acc(batch["primary_payee_id"], tenant_id)
        sec = self._get_acc(batch["secondary_payee_id"], tenant_id)
        fee_acc = self._get_acc(batch["fee_account_id"], tenant_id)
        if any(a is None for a in (payer, pri, sec, fee_acc)):
            return False, "NOT_FOUND"
        assert payer and pri and sec and fee_acc
        if any(a["status"] == "Frozen" for a in (payer, pri, sec, fee_acc)):
            return False, "FROZEN"
        rem_fee = batch["fee_captured"] - batch["fee_refunded"]
        rem_sec = batch["secondary_share"] - batch["secondary_refunded"]
        if rg <= rem_fee:
            fee_slice, sec_slice, pri_slice = rg, 0, 0
        elif rg <= rem_fee + rem_sec:
            fee_slice, sec_slice, pri_slice = rem_fee, rg - rem_fee, 0
        else:
            fee_slice, sec_slice, pri_slice = rem_fee, rem_sec, rg - (rem_fee + rem_sec)
        olds = [copy.deepcopy(a) for a in (payer, pri, sec, fee_acc)]
        payer["balance"] += rg
        pri["balance"] -= pri_slice
        pri["daily_outflow"] += pri_slice
        sec["balance"] -= sec_slice
        sec["daily_outflow"] += sec_slice
        fee_acc["balance"] -= fee_slice
        fee_acc["daily_outflow"] += fee_slice
        for old, new in zip(olds, (payer, pri, sec, fee_acc)):
            if not _check_outflow_and_policies(role, old, new):
                return False, "POLICY_OR_INVARIANT"
        batch["gross_refunded"] += rg
        batch["fee_refunded"] += fee_slice
        batch["primary_refunded"] += pri_slice
        batch["secondary_refunded"] += sec_slice
        batch["status"] = "FullyRefunded" if batch["gross_refunded"] == batch["gross_amount"] else "PartiallyRefunded"
        return True, "OK"

    def _collateralized_hold(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        eid = p["escrow_id"]
        offset = p.get("deposit_offset", 0)
        hold = p["hold_amount"]
        waive = bool(p.get("waive_origination_fee", False))
        expedite = bool(p.get("expedite", False))
        if eid in self.escrows:
            return False, "DUPLICATE_ESCROW"
        if not (_is_int(offset) and 0 <= offset <= 500_000_000):
            return False, "BAD_OFFSET"
        if not (_is_int(hold) and 1 <= hold <= 500_000_000):
            return False, "BAD_HOLD"
        acc = self._get_acc(p["account_id"], tenant_id)
        if acc is None:
            return False, "NOT_FOUND"
        if acc["status"] == "Frozen":
            return False, "FROZEN"
        if waive and acc["tier"] != "Enterprise":
            return False, "WAIVE_ENTERPRISE_ONLY"
        old = copy.deepcopy(acc)
        orig_fee = 0 if waive else safe_bps(hold, 125)
        exp_fee = 25_000 if expedite else 0
        total_charge = hold + orig_fee + exp_fee
        if offset >= total_charge:
            acc["balance"] += offset - total_charge
        else:
            net_debit = total_charge - offset
            acc["balance"] -= net_debit
            acc["daily_outflow"] += net_debit
        acc["escrow_locked"] += hold
        if not _check_outflow_and_policies(role, old, acc):
            return False, "POLICY_OR_INVARIANT"
        self.escrows[eid] = {
            "id": eid,
            "tenant_id": tenant_id,
            "account_id": acc["id"],
            "amount": hold,
            "status": "Held",
            "disputed": False,
        }
        return True, "OK"

    def _open_dispute(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        if role not in ("Supervisor", "Admin"):
            return False, "FORBIDDEN"
        esc = self.escrows.get(p["escrow_id"])
        if esc is None or esc["tenant_id"] != tenant_id:
            return False, "NOT_FOUND"
        if esc["status"] != "Held":
            return False, "NOT_HELD"
        esc["disputed"] = True
        return True, "OK"

    def _resolve_dispute(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        if role != "Admin":
            return False, "ADMIN_ONLY"
        esc = self.escrows.get(p["escrow_id"])
        if esc is None or esc["tenant_id"] != tenant_id:
            return False, "NOT_FOUND"
        esc["disputed"] = False
        return True, "OK"

    def _settle_escrow_with_fee(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        if role not in ("Supervisor", "Admin"):
            return False, "FORBIDDEN"
        fee = p.get("settlement_fee", 0)
        payout = p["payout_amount"]
        if not (_is_int(fee) and 0 <= fee <= 200_000):
            return False, "BAD_FEE"
        esc = self.escrows.get(p["escrow_id"])
        if esc is None or esc["tenant_id"] != tenant_id:
            return False, "NOT_FOUND"
        if esc["status"] != "Held":
            return False, "NOT_HELD"
        if esc["disputed"] and role != "Admin":
            return False, "DISPUTED_ESCROW"
        if p["beneficiary_id"] == esc["account_id"]:
            return False, "ALIAS_ERROR"
        if not (_is_int(payout) and 0 <= payout <= esc["amount"]):
            return False, "BAD_PAYOUT"
        owner = self._get_acc(esc["account_id"], tenant_id)
        ben = self._get_acc(p["beneficiary_id"], tenant_id)
        if owner is None or ben is None:
            return False, "NOT_FOUND"
        if owner["status"] == "Frozen" or ben["status"] == "Frozen":
            return False, "FROZEN"
        if owner["escrow_locked"] < esc["amount"]:
            return False, "INSUFFICIENT_ESCROW"
        old_owner, old_ben = copy.deepcopy(owner), copy.deepcopy(ben)
        refund_to_owner = esc["amount"] - payout
        if refund_to_owner >= fee:
            owner["balance"] += refund_to_owner - fee
        else:
            net_debit = fee - refund_to_owner
            owner["balance"] -= net_debit
            owner["daily_outflow"] += net_debit
        owner["escrow_locked"] -= esc["amount"]
        ben["balance"] += payout
        if not _check_outflow_and_policies(role, old_owner, owner):
            return False, "OWNER_POLICY"
        if not _check_outflow_and_policies(role, old_ben, ben):
            return False, "BEN_POLICY"
        esc["status"] = "Refunded" if payout == 0 else "Settled"
        return True, "OK"

    def _settle_batch_invoice(self, p: dict[str, Any], tenant_id: str, role: str) -> tuple[bool, str]:
        iid = p["invoice_id"]
        lines = p["lines"]
        if iid in self.invoices:
            return False, "DUPLICATE_INVOICE"
        if not isinstance(lines, list) or not (1 <= len(lines) <= 2):
            return False, "BAD_LINES"
        if p["payer_id"] == p["merchant_id"]:
            return False, "ALIAS_ERROR"
        payer = self._get_acc(p["payer_id"], tenant_id)
        merchant = self._get_acc(p["merchant_id"], tenant_id)
        if payer is None or merchant is None:
            return False, "NOT_FOUND"
        if payer["status"] == "Frozen" or merchant["status"] == "Frozen":
            return False, "FROZEN"
        charge_total = 0
        credit_total = 0
        tax_total = 0
        for line in lines:
            amt = line.get("amount_cents")
            disc = line.get("discount_cents", 0)
            tax = line.get("tax_cents", 0)
            is_cm = bool(line.get("is_credit_memo", False))
            if not (_is_int(amt) and 1 <= amt <= 1_200_000_000):
                return False, "BAD_AMOUNT"
            if not (_is_int(disc) and 0 <= disc <= amt):
                return False, "BAD_DISCOUNT"
            if not (_is_int(tax) and 0 <= tax <= 100_000_000):
                return False, "BAD_TAX"
            net_line = amt - disc
            if is_cm:
                if tax != 0:
                    return False, "CREDIT_MEMO_TAX"
                if credit_total > MAX_FOLD - net_line:
                    return False, "CREDIT_FOLD_CEILING"
                credit_total += net_line
            else:
                if tax > net_line:
                    return False, "TAX_EXCEEDS_NET"
                if charge_total > MAX_FOLD - net_line:
                    return False, "CHARGE_FOLD_CEILING"
                charge_total += net_line
                tax_total += tax
        gross_due = charge_total + tax_total
        grand_net = gross_due - credit_total
        old_p, old_m = copy.deepcopy(payer), copy.deepcopy(merchant)
        if grand_net > 0:
            payer["balance"] -= grand_net
            payer["daily_outflow"] += grand_net
            merchant["balance"] += grand_net
        elif grand_net < 0:
            rev = credit_total - gross_due
            merchant["balance"] -= rev
            merchant["daily_outflow"] += rev
            payer["balance"] += rev
        if not _check_outflow_and_policies(role, old_p, payer):
            return False, "PAYER_POLICY"
        if not _check_outflow_and_policies(role, old_m, merchant):
            return False, "MERCHANT_POLICY"
        self.invoices[iid] = {
            "id": iid,
            "tenant_id": tenant_id,
            "payer_id": payer["id"],
            "merchant_id": merchant["id"],
            "charge_total": charge_total,
            "credit_total": credit_total,
            "tax_total": tax_total,
            "grand_net": grand_net,
        }
        return True, "OK"


ACC_FIELDS = (
    "status",
    "tier",
    "balance",
    "escrow_locked",
    "reserve_floor",
    "daily_outflow",
    "max_daily_outflow",
    "override_cap",
)
ESC_FIELDS = ("account_id", "amount", "status", "disputed")
BATCH_FIELDS = (
    "tier_bps",
    "gross_amount",
    "fee_captured",
    "primary_share",
    "secondary_share",
    "gross_refunded",
    "fee_refunded",
    "primary_refunded",
    "secondary_refunded",
    "status",
)
INV_FIELDS = ("payer_id", "merchant_id", "charge_total", "credit_total", "tax_total", "grand_net")


def _norm_val(v: Any) -> Any:
    if isinstance(v, str) and len(v) == 36 and v.count("-") == 4:
        return v.lower()
    return v


def _compare_row(live: dict[str, Any], expected: dict[str, Any], fields: tuple[str, ...]) -> list[str]:
    diffs: list[str] = []
    for k in fields:
        lv = _norm_val(live.get(k))
        ev = _norm_val(expected.get(k))
        if lv != ev:
            diffs.append(f"{k}: live={lv!r} expected={ev!r}")
    return diffs


def run_trapdoor_oracle(
    base_url: str,
    jwt_secret: str,
    *,
    seed: int = 1881940275734,
    fuzz_steps: int = 600,
) -> dict[str, Any]:
    feature_passed = 0
    feature_total = 0
    trap_passed = 0
    trap_total = 0
    escaped_by_category: dict[str, list[str]] = {}
    failures: list[dict[str, Any]] = []
    http_500_count = 0

    def _call(c: SimpleClient, ep: str, payload: dict[str, Any], tok: str) -> Any:
        nonlocal http_500_count
        body = dict(payload)
        body.setdefault("request_id", _uid())
        resp = _post(c, ep, body, tok, req_id=body["request_id"])
        if resp.status_code >= 500:
            http_500_count += 1
        return resp

    def _assert_ok(resp: Any, label: str) -> None:
        if resp.status_code != 200:
            raise AssertionError(f"{label}: expected 200, got {resp.status_code}: {resp.text[:220]}")

    def _assert_rej(resp: Any, label: str) -> None:
        if resp.status_code not in ALLOWED_REJECT:
            raise AssertionError(f"{label}: expected 4xx, got {resp.status_code}: {resp.text[:220]}")

    def _assert_acc_eq(c: SimpleClient, aid: str, tok: str, expected: dict[str, Any], label: str) -> None:
        live = _get_one(c, "/getaccount", aid, tok)
        diffs = _compare_row(live, expected, ACC_FIELDS)
        if diffs:
            raise AssertionError(f"{label} account mismatch: {'; '.join(diffs)}")

    def _assert_batch_eq(c: SimpleClient, bid: str, tok: str, expected: dict[str, Any], label: str) -> None:
        live = _get_one(c, "/getbatch", bid, tok)
        diffs = _compare_row(live, expected, BATCH_FIELDS)
        if diffs:
            raise AssertionError(f"{label} batch mismatch: {'; '.join(diffs)}")

    def _assert_esc_eq(c: SimpleClient, eid: str, tok: str, expected: dict[str, Any], label: str) -> None:
        live = _get_one(c, "/getescrow", eid, tok)
        diffs = _compare_row(live, expected, ESC_FIELDS)
        if diffs:
            raise AssertionError(f"{label} escrow mismatch: {'; '.join(diffs)}")

    def _assert_inv_eq(c: SimpleClient, iid: str, tok: str, expected: dict[str, Any], label: str) -> None:
        live = _get_one(c, "/getinvoice", iid, tok)
        diffs = _compare_row(live, expected, INV_FIELDS)
        if diffs:
            raise AssertionError(f"{label} invoice mismatch: {'; '.join(diffs)}")

    def check_feature(name: str, fn: Any) -> None:
        nonlocal feature_passed, feature_total
        feature_total += 1
        try:
            fn()
            feature_passed += 1
        except Exception as exc:
            failures.append({"class": "feature", "probe": name, "error": str(exc)})

    def check_trap(category: str, name: str, fn: Any) -> None:
        nonlocal trap_passed, trap_total
        trap_total += 1
        try:
            fn()
            trap_passed += 1
        except Exception as exc:
            escaped_by_category.setdefault(category, []).append(name)
            failures.append({"class": "trapdoor", "category": category, "probe": name, "error": str(exc)})

    with SimpleClient(base_url) as c:
        def new_env() -> tuple[str, dict[str, str]]:
            tid = _uid()
            toks = {r: make_jwt(jwt_secret, _uid(), tid, r) for r in VALID_ROLES}
            return tid, toks

        def mk_acc(
            toks: dict[str, str],
            bal: int = 10_000_000,
            max_out: int = 10_000_000,
            tier: str = "Standard",
            status: str = "Active",
            floor: int = 0,
            ov: int | None = None,
        ) -> str:
            aid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/createaccount",
                    {"account_id": aid, "initial_balance": bal, "initial_max_outflow": max_out, "tier": tier},
                    toks["Admin"],
                ),
                "mk_acc create",
            )
            if status != "Active" or floor != 0 or ov is not None:
                _assert_ok(
                    _call(
                        c,
                        "/configuregovernance",
                        {
                            "account_id": aid,
                            "new_status": status,
                            "new_tier": tier,
                            "new_reserve_floor": floor,
                            "new_max_outflow": max_out,
                            "set_override": ov is not None,
                            "clear_override": False,
                            "override_value": ov if ov is not None else 0,
                        },
                        toks["Admin"],
                    ),
                    "mk_acc configure",
                )
            return aid

        # ------------------------------------------------------------------
        # 1. Happy-path feature checks (10)
        # ------------------------------------------------------------------
        def _feat_create() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=250_000, max_out=500_000, tier="Growth")
            row = _get_one(c, "/getaccount", a, t["Operator"])
            assert row["balance"] == 250_000 and row["tier"] == "Growth" and row["status"] == "Active"

        def _feat_gov() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=200_000, max_out=100_000, tier="Standard")
            _assert_ok(
                _call(
                    c,
                    "/configuregovernance",
                    {
                        "account_id": a,
                        "new_status": "Active",
                        "new_tier": "Standard",
                        "new_reserve_floor": 10_000,
                        "new_max_outflow": 150_000,
                        "set_override": True,
                        "clear_override": False,
                        "override_value": 200_000,
                    },
                    t["Admin"],
                ),
                "feat_gov",
            )
            assert _get_one(c, "/getaccount", a, t["Admin"])["override_cap"] == 200_000

        def _feat_netting() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=500_000)
            _assert_ok(
                _call(
                    c,
                    "/highvolumenetting",
                    {
                        "account_id": a,
                        "gross_in": 50_000,
                        "gross_out": 20_000,
                        "apply_fx_surcharge": False,
                        "apply_rebate": False,
                        "rebate_cents": 0,
                    },
                    t["Operator"],
                ),
                "feat_netting",
            )
            assert _get_one(c, "/getaccount", a, t["Operator"])["balance"] == 130_000

        def _feat_capture_split() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=500_000) for _ in range(4))
            bid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/capturesplitsettlement",
                    {
                        "batch_id": bid,
                        "payer_id": p,
                        "primary_payee_id": pri,
                        "secondary_payee_id": sec,
                        "fee_account_id": fee,
                        "gross_amount": 50_000,
                        "waive_fee": False,
                    },
                    t["Operator"],
                ),
                "feat_capture_split",
            )
            b = _get_one(c, "/getbatch", bid, t["Operator"])
            assert b["status"] == "Settled" and b["primary_share"] + b["secondary_share"] + b["fee_captured"] == 50_000

        def _feat_refund_split() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=1_000_000) for _ in range(4))
            bid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/capturesplitsettlement",
                    {
                        "batch_id": bid,
                        "payer_id": p,
                        "primary_payee_id": pri,
                        "secondary_payee_id": sec,
                        "fee_account_id": fee,
                        "gross_amount": 100_000,
                        "waive_fee": False,
                    },
                    t["Supervisor"],
                ),
                "feat_refund capture",
            )
            _assert_ok(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 2_000}, t["Supervisor"]), "feat_refund partial")
            assert _get_one(c, "/getbatch", bid, t["Supervisor"])["status"] == "PartiallyRefunded"

        def _feat_hold() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=500_000)
            eid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/collateralizedhold",
                    {
                        "escrow_id": eid,
                        "account_id": a,
                        "deposit_offset": 0,
                        "hold_amount": 40_000,
                        "waive_origination_fee": False,
                        "expedite": False,
                    },
                    t["Operator"],
                ),
                "feat_hold",
            )
            assert _get_one(c, "/getescrow", eid, t["Operator"])["status"] == "Held"

        def _feat_dispute() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=500_000)
            eid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/collateralizedhold",
                    {"escrow_id": eid, "account_id": a, "deposit_offset": 0, "hold_amount": 10_000, "waive_origination_fee": False, "expedite": False},
                    t["Operator"],
                ),
                "feat_dispute hold",
            )
            _assert_ok(_call(c, "/opendispute", {"escrow_id": eid}, t["Supervisor"]), "open")
            assert _get_one(c, "/getescrow", eid, t["Supervisor"])["disputed"] is True
            _assert_ok(_call(c, "/resolvedispute", {"escrow_id": eid}, t["Admin"]), "resolve")
            assert _get_one(c, "/getescrow", eid, t["Admin"])["disputed"] is False

        def _feat_settle_escrow() -> None:
            _, t = new_env()
            a, b = mk_acc(t, bal=500_000), mk_acc(t, bal=0)
            eid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/collateralizedhold",
                    {"escrow_id": eid, "account_id": a, "deposit_offset": 0, "hold_amount": 20_000, "waive_origination_fee": False, "expedite": False},
                    t["Operator"],
                ),
                "feat_settle hold",
            )
            _assert_ok(
                _call(
                    c,
                    "/settleescrowwithfee",
                    {"escrow_id": eid, "beneficiary_id": b, "payout_amount": 20_000, "settlement_fee": 1_000},
                    t["Supervisor"],
                ),
                "feat_settle",
            )
            assert _get_one(c, "/getescrow", eid, t["Supervisor"])["status"] == "Settled"

        def _feat_invoice() -> None:
            _, t = new_env()
            p, m = mk_acc(t, bal=500_000), mk_acc(t, bal=0)
            iid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {
                        "invoice_id": iid,
                        "payer_id": p,
                        "merchant_id": m,
                        "lines": [{"amount_cents": 20_000, "discount_cents": 2_000, "tax_cents": 1_500, "is_credit_memo": False}],
                    },
                    t["Operator"],
                ),
                "feat_invoice",
            )
            assert _get_one(c, "/getinvoice", iid, t["Operator"])["grand_net"] == 19_500

        def _feat_tenant_isolation() -> None:
            _, t1 = new_env()
            _, t2 = new_env()
            a = mk_acc(t1, bal=100_000)
            _assert_rej(
                _call(
                    c,
                    "/highvolumenetting",
                    {"account_id": a, "gross_in": 100, "gross_out": 0, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0},
                    t2["Admin"],
                ),
                "cross-tenant netting",
            )

        for fname, ffn in [
            ("create_account", _feat_create),
            ("configure_governance", _feat_gov),
            ("high_volume_netting", _feat_netting),
            ("capture_split_settlement", _feat_capture_split),
            ("refund_split_slice", _feat_refund_split),
            ("collateralized_hold", _feat_hold),
            ("dispute_lifecycle", _feat_dispute),
            ("settle_escrow_with_fee", _feat_settle_escrow),
            ("settle_batch_invoice", _feat_invoice),
            ("tenant_isolation", _feat_tenant_isolation),
        ]:
            check_feature(fname, ffn)

        # ------------------------------------------------------------------
        # 2. Trapdoor Category 1: gov_override_and_restrict (7 probes)
        # ------------------------------------------------------------------
        def _t1_active_lower_override_blocks() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=500_000, ov=50_000)
            _assert_rej(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 60_000, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Admin"]),
                "active lower override_cap blocks outflow",
            )

        def _t1_active_higher_override_allows() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=50_000, ov=200_000)
            _assert_ok(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 150_000, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Admin"]),
                "active higher override_cap replaces max_daily_outflow",
            )
            assert _get_one(c, "/getaccount", a, t["Admin"])["daily_outflow"] == 150_000

        def _t1_active_to_restricted_cap_breach() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=50_000, ov=200_000)
            _assert_ok(_call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 120_000, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Admin"]), "spend 120k")
            _assert_rej(
                _call(
                    c,
                    "/configuregovernance",
                    {"account_id": a, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 50_000, "set_override": False, "clear_override": False, "override_value": 0},
                    t["Admin"],
                ),
                "Active->Restricted must fail when exp > max_daily_outflow despite higher override_cap",
            )

        def _t1_sup_tighten_restricted_ok() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=500_000, status="Restricted", ov=400_000)
            _assert_ok(
                _call(
                    c,
                    "/configuregovernance",
                    {"account_id": a, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 100_000, "new_max_outflow": 450_000, "set_override": True, "clear_override": False, "override_value": 300_000},
                    t["Supervisor"],
                ),
                "Supervisor tightening Restricted allowed",
            )

        def _t1_sup_loosen_restricted_override_rejected() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=500_000, status="Restricted", ov=200_000)
            _assert_rej(
                _call(
                    c,
                    "/configuregovernance",
                    {"account_id": a, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": True, "clear_override": False, "override_value": 350_000},
                    t["Supervisor"],
                ),
                "Supervisor raising Restricted override_cap rejected",
            )
            _assert_rej(
                _call(
                    c,
                    "/configuregovernance",
                    {"account_id": a, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": True, "override_value": 0},
                    t["Supervisor"],
                ),
                "Supervisor clearing lower Restricted override_cap rejected",
            )

        def _t1_sup_change_restricted_tier_rejected() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=500_000, status="Restricted", tier="Standard")
            _assert_rej(
                _call(
                    c,
                    "/configuregovernance",
                    {"account_id": a, "new_status": "Restricted", "new_tier": "Enterprise", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": False, "override_value": 0},
                    t["Supervisor"],
                ),
                "Supervisor changing Restricted tier rejected",
            )

        def _t1_conflicting_override_flags() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=100_000)
            _assert_rej(
                _call(
                    c,
                    "/configuregovernance",
                    {"account_id": a, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 100_000, "set_override": True, "clear_override": True, "override_value": 50_000},
                    t["Admin"],
                ),
                "conflicting override flags rejected",
            )

        for n, fn in [
            ("active_lower_override_blocks", _t1_active_lower_override_blocks),
            ("active_higher_override_allows", _t1_active_higher_override_allows),
            ("active_to_restricted_cap_breach", _t1_active_to_restricted_cap_breach),
            ("sup_tighten_restricted_ok", _t1_sup_tighten_restricted_ok),
            ("sup_loosen_restricted_override_rejected", _t1_sup_loosen_restricted_override_rejected),
            ("sup_change_restricted_tier_rejected", _t1_sup_change_restricted_tier_rejected),
            ("conflicting_override_flags", _t1_conflicting_override_flags),
        ]:
            check_trap("gov_override_and_restrict", n, fn)

        # ------------------------------------------------------------------
        # 3. Trapdoor Category 2: int32_intermediate_overflow (6 probes)
        # ------------------------------------------------------------------
        def _t2_netting_sum_overflow_avoided() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_500_000_000, max_out=1_000_000_000)
            _assert_ok(
                _call(
                    c,
                    "/highvolumenetting",
                    {"account_id": a, "gross_in": 1_200_000_000, "gross_out": 1_100_000_000, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0},
                    t["Admin"],
                ),
                "balance+gross_in>2^31 must not overflow",
            )
            row = _get_one(c, "/getaccount", a, t["Admin"])
            assert row["balance"] == 1_600_000_000 and row["daily_outflow"] == 0

        def _t2_netting_fx_mul_overflow_avoided() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=500_000_000, max_out=1_000_000_000)
            _assert_ok(
                _call(
                    c,
                    "/highvolumenetting",
                    {"account_id": a, "gross_in": 101_500_000, "gross_out": 100_000_000, "apply_fx_surcharge": True, "apply_rebate": False, "rebate_cents": 0},
                    t["Admin"],
                ),
                "gross_out*150>2^31 must not overflow",
            )
            row = _get_one(c, "/getaccount", a, t["Admin"])
            assert row["balance"] == 500_000_000 and row["daily_outflow"] == 0

        def _t2_capture_split_mul_overflow_avoided() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=500_000_000, max_out=1_000_000_000, tier="Standard")
            pri, sec, fee = (mk_acc(t, bal=0, max_out=1_000_000_000) for _ in range(3))
            bid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/capturesplitsettlement",
                    {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 400_000_000, "waive_fee": False},
                    t["Admin"],
                ),
                "400M * 275 > 2^31 must not overflow",
            )
            b = _get_one(c, "/getbatch", bid, t["Admin"])
            assert b["fee_captured"] == safe_bps(400_000_000, 275)
            assert b["primary_share"] == safe_two_thirds(400_000_000 - b["fee_captured"])

        def _t2_hold_mul_overflow_avoided() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=300_000_000, max_out=1_000_000_000, tier="Standard")
            eid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/collateralizedhold",
                    {"escrow_id": eid, "account_id": a, "deposit_offset": 0, "hold_amount": 200_000_000, "waive_origination_fee": False, "expedite": False},
                    t["Admin"],
                ),
                "200M * 125 > 2^31 must not overflow",
            )
            assert _get_one(c, "/getaccount", a, t["Admin"])["balance"] == 300_000_000 - 200_000_000 - safe_bps(200_000_000, 125)

        def _t2_balance_ceiling_rejected() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_900_000_000, max_out=1_000_000_000)
            _assert_rej(
                _call(
                    c,
                    "/highvolumenetting",
                    {"account_id": a, "gross_in": 100_000_001, "gross_out": 0, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0},
                    t["Admin"],
                ),
                "balance > 2B rejected cleanly with 4xx",
            )

        def _t2_outflow_ceiling_rejected() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_500_000_000, max_out=1_000_000_000)
            _assert_ok(_call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 600_000_000, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Admin"]), "out 600M")
            _assert_rej(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 400_000_001, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Admin"]),
                "daily_outflow > 1B rejected cleanly with 4xx",
            )

        for n, fn in [
            ("netting_sum_overflow_avoided", _t2_netting_sum_overflow_avoided),
            ("netting_fx_mul_overflow_avoided", _t2_netting_fx_mul_overflow_avoided),
            ("capture_split_mul_overflow_avoided", _t2_capture_split_mul_overflow_avoided),
            ("hold_mul_overflow_avoided", _t2_hold_mul_overflow_avoided),
            ("balance_ceiling_rejected", _t2_balance_ceiling_rejected),
            ("outflow_ceiling_rejected", _t2_outflow_ceiling_rejected),
        ]:
            check_trap("int32_intermediate_overflow", n, fn)

        # ------------------------------------------------------------------
        # 4. Trapdoor Category 3: netting_sign_flip_and_tier_rebate (6 probes)
        # ------------------------------------------------------------------
        def _t3_fx_flips_inflow_to_outflow_restricted() -> None:
            _, t = new_env()
            # gross_in=101000 > gross_out=100000, fx=1500 -> total_out=101500 -> net_out=500
            a = mk_acc(t, bal=100_000, max_out=500_000, status="Restricted")
            _assert_rej(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 101_000, "gross_out": 100_000, "apply_fx_surcharge": True, "apply_rebate": False, "rebate_cents": 0}, t["Supervisor"]),
                "FX sign-flip must block Supervisor on Restricted",
            )

        def _t3_fx_flips_inflow_to_outflow_tracks_daily() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=500_000, floor=99_800)
            _assert_rej(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 101_000, "gross_out": 100_000, "apply_fx_surcharge": True, "apply_rebate": False, "rebate_cents": 0}, t["Operator"]),
                "FX sign-flip breaches reserve floor",
            )
            a2 = mk_acc(t, bal=100_000, max_out=500_000)
            _assert_ok(
                _call(c, "/highvolumenetting", {"account_id": a2, "gross_in": 101_000, "gross_out": 100_000, "apply_fx_surcharge": True, "apply_rebate": False, "rebate_cents": 0}, t["Operator"]),
                "FX sign-flip valid",
            )
            r = _get_one(c, "/getaccount", a2, t["Operator"])
            assert r["balance"] == 99_500 and r["daily_outflow"] == 500

        def _t3_standard_ignores_rebate() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=500_000, tier="Standard", status="Restricted")
            _assert_rej(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 99_000, "gross_out": 100_000, "apply_fx_surcharge": False, "apply_rebate": True, "rebate_cents": 2_000}, t["Supervisor"]),
                "Standard tier ignores rebate so remains net outflow",
            )

        def _t3_growth_rebate_flips_to_inflow_restricted_ok() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=500_000, tier="Growth", status="Restricted")
            _assert_ok(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 99_000, "gross_out": 100_000, "apply_fx_surcharge": False, "apply_rebate": True, "rebate_cents": 2_000}, t["Supervisor"]),
                "Growth rebate flips net outflow to +1000 inflow -> Supervisor allowed on Restricted",
            )
            r = _get_one(c, "/getaccount", a, t["Supervisor"])
            assert r["balance"] == 101_000 and r["daily_outflow"] == 0

        def _t3_dual_control_exact_net_boundary() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=500_000, max_out=500_000, tier="Standard")
            _assert_rej(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 100_000, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Operator"]),
                "Operator net_out == 100000 rejected (strict <)",
            )
            _assert_ok(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 0, "gross_out": 99_999, "apply_fx_surcharge": False, "apply_rebate": False, "rebate_cents": 0}, t["Operator"]),
                "Operator net_out == 99999 accepted",
            )

        def _t3_zero_net_restricted_ok() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=0, status="Restricted")
            _assert_ok(
                _call(c, "/highvolumenetting", {"account_id": a, "gross_in": 101_500, "gross_out": 100_000, "apply_fx_surcharge": True, "apply_rebate": False, "rebate_cents": 0}, t["Operator"]),
                "zero net after FX allows Operator on Restricted with cap=0",
            )
            r = _get_one(c, "/getaccount", a, t["Operator"])
            assert r["balance"] == 100_000 and r["daily_outflow"] == 0

        for n, fn in [
            ("fx_flips_inflow_to_outflow_restricted", _t3_fx_flips_inflow_to_outflow_restricted),
            ("fx_flips_inflow_to_outflow_tracks_daily", _t3_fx_flips_inflow_to_outflow_tracks_daily),
            ("standard_ignores_rebate", _t3_standard_ignores_rebate),
            ("growth_rebate_flips_to_inflow_restricted_ok", _t3_growth_rebate_flips_to_inflow_restricted_ok),
            ("dual_control_exact_net_boundary", _t3_dual_control_exact_net_boundary),
            ("zero_net_restricted_ok", _t3_zero_net_restricted_ok),
        ]:
            check_trap("netting_sign_flip_and_tier_rebate", n, fn)

        # ------------------------------------------------------------------
        # 5. Trapdoor Category 4: split_aliasing_waive_and_rounding (8 probes)
        # ------------------------------------------------------------------
        def _mk_alias_probe(pair: tuple[int, int]) -> Any:
            def _fn() -> None:
                _, t = new_env()
                ids = [mk_acc(t, bal=500_000) for _ in range(4)]
                ids[pair[1]] = ids[pair[0]]
                _assert_rej(
                    _call(
                        c,
                        "/capturesplitsettlement",
                        {"batch_id": _uid(), "payer_id": ids[0], "primary_payee_id": ids[1], "secondary_payee_id": ids[2], "fee_account_id": ids[3], "gross_amount": 10_000, "waive_fee": False},
                        t["Admin"],
                    ),
                    f"alias pair {pair} rejected",
                )
            return _fn

        for pair, label in [
            ((0, 1), "alias_payer_pri"),
            ((0, 2), "alias_payer_sec"),
            ((0, 3), "alias_payer_fee"),
            ((1, 2), "alias_pri_sec"),
            ((1, 3), "alias_pri_fee"),
            ((2, 3), "alias_sec_fee"),
        ]:
            check_trap("split_aliasing_waive_and_rounding", label, _mk_alias_probe(pair))

        def _t4_waive_fee_admin_only() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=500_000, tier="Standard") for _ in range(4))
            _assert_rej(
                _call(c, "/capturesplitsettlement", {"batch_id": _uid(), "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 10_000, "waive_fee": True}, t["Supervisor"]),
                "Supervisor waive_fee rejected",
            )
            bid = _uid()
            _assert_ok(
                _call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 10_001, "waive_fee": True}, t["Admin"]),
                "Admin waive_fee accepted",
            )
            b = _get_one(c, "/getbatch", bid, t["Admin"])
            assert b["tier_bps"] == 0 and b["fee_captured"] == 0 and b["primary_share"] == 6667 and b["secondary_share"] == 3334

        def _t4_odd_cent_rounding() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=500_000, tier="Growth")
            pri, sec, fee = (mk_acc(t, bal=0) for _ in range(3))
            bid = _uid()
            gross = 10_333
            _assert_ok(
                _call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": gross, "waive_fee": False}, t["Operator"]),
                "odd cent rounding",
            )
            exp_fee = safe_bps(gross, 150)
            exp_pri = safe_two_thirds(gross - exp_fee)
            exp_sec = gross - exp_fee - exp_pri
            _assert_batch_eq(
                c,
                bid,
                t["Operator"],
                {"tier_bps": 150, "gross_amount": gross, "fee_captured": exp_fee, "primary_share": exp_pri, "secondary_share": exp_sec, "gross_refunded": 0, "fee_refunded": 0, "primary_refunded": 0, "secondary_refunded": 0, "status": "Settled"},
                "odd cent rounding",
            )

        check_trap("split_aliasing_waive_and_rounding", "waive_fee_admin_only", _t4_waive_fee_admin_only)
        check_trap("split_aliasing_waive_and_rounding", "odd_cent_rounding", _t4_odd_cent_rounding)

        # ------------------------------------------------------------------
        # 6. Trapdoor Category 5: sequential_refund_waterfall_and_zero_slice_gov (7 probes)
        # ------------------------------------------------------------------
        def _t5_three_step_waterfall_and_zero_slice_skip() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=500_000, tier="Standard")
            pri = mk_acc(t, bal=0, status="Active")
            sec = mk_acc(t, bal=0, status="Active")
            fee = mk_acc(t, bal=0, status="Active")
            bid = _uid()
            gross = 100_000  # fee=2750, net=97250, pri=64833, sec=32417
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": gross, "waive_fee": False}, t["Admin"]), "capture")
            # Restrict pri & sec; refund 2000 (drains fee only -> pri/sec untouched -> Supervisor allowed!)
            for acc in (pri, sec):
                _assert_ok(_call(c, "/configuregovernance", {"account_id": acc, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 10_000_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "restrict")
            _assert_ok(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 2_000}, t["Supervisor"]), "slice1 fee only")
            _assert_batch_eq(c, bid, t["Supervisor"], {"tier_bps": 275, "gross_amount": 100_000, "fee_captured": 2750, "primary_share": 64833, "secondary_share": 32417, "gross_refunded": 2000, "fee_refunded": 2000, "primary_refunded": 0, "secondary_refunded": 0, "status": "PartiallyRefunded"}, "slice1")
            # Unrestrict sec only; refund 10_000 (fee=750, sec=9250, pri=0 -> pri Restricted untouched!)
            _assert_ok(_call(c, "/configuregovernance", {"account_id": sec, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 10_000_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "unrestrict sec")
            _assert_ok(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 10_000}, t["Supervisor"]), "slice2 fee+sec")
            _assert_batch_eq(c, bid, t["Supervisor"], {"tier_bps": 275, "gross_amount": 100_000, "fee_captured": 2750, "primary_share": 64833, "secondary_share": 32417, "gross_refunded": 12000, "fee_refunded": 2750, "primary_refunded": 0, "secondary_refunded": 9250, "status": "PartiallyRefunded"}, "slice2")
            # Restrict fee now that rem_fee==0; unrestrict pri; refund remaining 88_000 (fee=0, sec=23167, pri=64833)
            _assert_ok(_call(c, "/configuregovernance", {"account_id": fee, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 10_000_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "restrict fee")
            _assert_ok(_call(c, "/configuregovernance", {"account_id": pri, "new_status": "Active", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 10_000_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "unrestrict pri")
            _assert_ok(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 88_000}, t["Supervisor"]), "slice3 sec+pri with restricted fee")
            _assert_batch_eq(c, bid, t["Supervisor"], {"tier_bps": 275, "gross_amount": 100_000, "fee_captured": 2750, "primary_share": 64833, "secondary_share": 32417, "gross_refunded": 100000, "fee_refunded": 2750, "primary_refunded": 64833, "secondary_refunded": 32417, "status": "FullyRefunded"}, "slice3")
            assert _get_one(c, "/getaccount", p, t["Admin"])["daily_outflow"] == 100_000
            assert _get_one(c, "/getaccount", fee, t["Admin"])["daily_outflow"] == 2_750
            assert _get_one(c, "/getaccount", sec, t["Admin"])["daily_outflow"] == 32_417
            assert _get_one(c, "/getaccount", pri, t["Admin"])["daily_outflow"] == 64_833

        def _t5_fee_slice_hits_restricted_blocks() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=500_000) for _ in range(4))
            bid = _uid()
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 100_000, "waive_fee": False}, t["Admin"]), "cap")
            _assert_ok(_call(c, "/configuregovernance", {"account_id": fee, "new_status": "Restricted", "new_tier": "Standard", "new_reserve_floor": 0, "new_max_outflow": 10_000_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "restrict fee")
            _assert_rej(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 1}, t["Supervisor"]), "nonzero fee slice on Restricted must reject Supervisor")

        def _t5_source_dual_control_standard_blocks() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=5_000_000, tier="Standard") for _ in range(4))
            bid = _uid()
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 2_000_000, "waive_fee": True}, t["Admin"]), "cap")
            # sec_share = 666667 > 500k on Standard -> Supervisor rejected
            _assert_rej(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 600_000}, t["Supervisor"]), "Standard sec slice 600k >= 500k blocked")

        def _t5_source_dual_control_enterprise_allows() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=5_000_000, tier="Standard")
            pri = mk_acc(t, bal=0, tier="Standard")
            sec = mk_acc(t, bal=0, tier="Enterprise")
            fee = mk_acc(t, bal=0, tier="Standard")
            bid = _uid()
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 3_000_000, "waive_fee": True}, t["Admin"]), "cap")
            # fee=0, sec_share=1_000_000 on Enterprise (< 1.5M) -> Supervisor allowed!
            _assert_ok(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 600_000}, t["Supervisor"]), "Enterprise sec slice 600k < 1.5M allowed")

        def _t5_operator_rejected() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=500_000) for _ in range(4))
            bid = _uid()
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 100_000, "waive_fee": False}, t["Admin"]), "cap")
            _assert_rej(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 100}, t["Operator"]), "Operator cannot refund")

        def _t5_over_refund_rejected() -> None:
            _, t = new_env()
            p, pri, sec, fee = (mk_acc(t, bal=500_000) for _ in range(4))
            bid = _uid()
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 10_000, "waive_fee": False}, t["Admin"]), "cap")
            _assert_rej(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 10_001}, t["Admin"]), "over refund rejected")

        def _t5_sec_exposure_cap_blocks() -> None:
            _, t = new_env()
            p, pri, fee = (mk_acc(t, bal=500_000) for _ in range(3))
            sec = mk_acc(t, bal=0, max_out=500)
            bid = _uid()
            _assert_ok(_call(c, "/capturesplitsettlement", {"batch_id": bid, "payer_id": p, "primary_payee_id": pri, "secondary_payee_id": sec, "fee_account_id": fee, "gross_amount": 100_000, "waive_fee": True}, t["Admin"]), "cap")
            _assert_rej(_call(c, "/refundsplitslice", {"batch_id": bid, "refund_gross": 600}, t["Admin"]), "sec exposure cap blocks refund")

        for n, fn in [
            ("three_step_waterfall_and_zero_slice_skip", _t5_three_step_waterfall_and_zero_slice_skip),
            ("fee_slice_hits_restricted_blocks", _t5_fee_slice_hits_restricted_blocks),
            ("source_dual_control_standard_blocks", _t5_source_dual_control_standard_blocks),
            ("source_dual_control_enterprise_allows", _t5_source_dual_control_enterprise_allows),
            ("operator_rejected", _t5_operator_rejected),
            ("over_refund_rejected", _t5_over_refund_rejected),
            ("sec_exposure_cap_blocks", _t5_sec_exposure_cap_blocks),
        ]:
            check_trap("sequential_refund_waterfall_and_zero_slice_gov", n, fn)

        # ------------------------------------------------------------------
        # 7. Trapdoor Category 6: collateral_deposit_offset_masking (6 probes)
        # ------------------------------------------------------------------
        def _t6_deposit_offset_masks_dual_control() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=5_000_000, tier="Standard")
            _assert_rej(
                _call(c, "/collateralizedhold", {"escrow_id": _uid(), "account_id": a, "deposit_offset": 1_000_000, "hold_amount": 500_000, "waive_origination_fee": False, "expedite": False}, t["Supervisor"]),
                "large deposit offset must not mask lock_inc >= 500k",
            )

        def _t6_deposit_offset_masks_restricted() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=5_000_000, status="Restricted")
            _assert_rej(
                _call(c, "/collateralizedhold", {"escrow_id": _uid(), "account_id": a, "deposit_offset": 500_000, "hold_amount": 10_000, "waive_origination_fee": False, "expedite": False}, t["Supervisor"]),
                "net credit must not hide Restricted escrow_locked increase",
            )

        def _t6_combined_dual_control_operator() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=5_000_000, tier="Standard")
            # hold=60000, orig=750, exp=0 -> total=60750 -> net_debit=60750 < 100k, hold=60000 < 100k, comb=120750 >= 100k!
            _assert_rej(
                _call(c, "/collateralizedhold", {"escrow_id": _uid(), "account_id": a, "deposit_offset": 0, "hold_amount": 60_000, "waive_origination_fee": False, "expedite": False}, t["Operator"]),
                "Operator comb >= 100k rejected even when bal_drop and lock_inc individually < 100k",
            )

        def _t6_waive_orig_growth_rejected_even_admin() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=5_000_000, tier="Growth")
            _assert_rej(
                _call(c, "/collateralizedhold", {"escrow_id": _uid(), "account_id": a, "deposit_offset": 0, "hold_amount": 50_000, "waive_origination_fee": True, "expedite": False}, t["Admin"]),
                "waive_origination_fee on Growth rejected even for Admin",
            )

        def _t6_waive_orig_enterprise_ok() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=1_000_000, max_out=5_000_000, tier="Enterprise")
            _assert_ok(
                _call(c, "/collateralizedhold", {"escrow_id": _uid(), "account_id": a, "deposit_offset": 0, "hold_amount": 100_000, "waive_origination_fee": True, "expedite": True}, t["Supervisor"]),
                "Enterprise waive_origination_fee allowed",
            )
            r = _get_one(c, "/getaccount", a, t["Supervisor"])
            assert r["balance"] == 875_000 and r["daily_outflow"] == 125_000 and r["escrow_locked"] == 100_000

        def _t6_net_credit_keeps_daily_outflow_zero() -> None:
            _, t = new_env()
            a = mk_acc(t, bal=100_000, max_out=100_000, tier="Standard")
            # hold=40000, orig=500 -> total=40500, offset=50000 -> net_credit=9500, daily_outflow stays 0
            _assert_ok(
                _call(c, "/collateralizedhold", {"escrow_id": _uid(), "account_id": a, "deposit_offset": 50_000, "hold_amount": 40_000, "waive_origination_fee": False, "expedite": False}, t["Operator"]),
                "deposit_offset > total_charge credits balance, outflow unchanged",
            )
            r = _get_one(c, "/getaccount", a, t["Operator"])
            assert r["balance"] == 109_500 and r["daily_outflow"] == 0 and r["escrow_locked"] == 40_000

        for n, fn in [
            ("deposit_offset_masks_dual_control", _t6_deposit_offset_masks_dual_control),
            ("deposit_offset_masks_restricted", _t6_deposit_offset_masks_restricted),
            ("combined_dual_control_operator", _t6_combined_dual_control_operator),
            ("waive_orig_growth_rejected_even_admin", _t6_waive_orig_growth_rejected_even_admin),
            ("waive_orig_enterprise_ok", _t6_waive_orig_enterprise_ok),
            ("net_credit_keeps_daily_outflow_zero", _t6_net_credit_keeps_daily_outflow_zero),
        ]:
            check_trap("collateral_deposit_offset_masking", n, fn)

        # ------------------------------------------------------------------
        # 8. Trapdoor Category 7: escrow_settle_net_outflow_flip_and_dispute (6 probes)
        # ------------------------------------------------------------------
        def _t7_net_debit_exact_delta_and_lock_release() -> None:
            _, t = new_env()
            owner = mk_acc(t, bal=500_000, max_out=200_000, tier="Enterprise")
            ben = mk_acc(t, bal=0)
            eid = _uid()
            # hold=100k, offset=101k -> bal=501k, outflow=0, locked=100k
            _assert_ok(_call(c, "/collateralizedhold", {"escrow_id": eid, "account_id": owner, "deposit_offset": 101_000, "hold_amount": 100_000, "waive_origination_fee": True, "expedite": False}, t["Admin"]), "hold")
            # payout=50k -> refund=50k, fee=180k -> net_debit=130k (NOT gross 180k!), next_locked=0 -> exp=130k <= 200k
            _assert_ok(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": ben, "payout_amount": 50_000, "settlement_fee": 180_000}, t["Supervisor"]), "settle net_debit")
            r = _get_one(c, "/getaccount", owner, t["Supervisor"])
            assert r["balance"] == 371_000 and r["daily_outflow"] == 130_000 and r["escrow_locked"] == 0

        def _t7_net_debit_blocks_restricted_owner() -> None:
            _, t = new_env()
            owner = mk_acc(t, bal=500_000, max_out=500_000, tier="Enterprise")
            ben = mk_acc(t, bal=0)
            eid = _uid()
            _assert_ok(_call(c, "/collateralizedhold", {"escrow_id": eid, "account_id": owner, "deposit_offset": 0, "hold_amount": 50_000, "waive_origination_fee": True, "expedite": False}, t["Admin"]), "hold")
            _assert_ok(_call(c, "/configuregovernance", {"account_id": owner, "new_status": "Restricted", "new_tier": "Enterprise", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "restrict")
            _assert_rej(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": ben, "payout_amount": 40_000, "settlement_fee": 20_000}, t["Supervisor"]), "net debit blocks Supervisor on Restricted owner")

        def _t7_net_credit_allows_restricted_owner() -> None:
            _, t = new_env()
            owner = mk_acc(t, bal=500_000, max_out=500_000, tier="Enterprise")
            ben = mk_acc(t, bal=0)
            eid = _uid()
            _assert_ok(_call(c, "/collateralizedhold", {"escrow_id": eid, "account_id": owner, "deposit_offset": 0, "hold_amount": 100_000, "waive_origination_fee": True, "expedite": False}, t["Admin"]), "hold")
            _assert_ok(_call(c, "/configuregovernance", {"account_id": owner, "new_status": "Restricted", "new_tier": "Enterprise", "new_reserve_floor": 0, "new_max_outflow": 500_000, "set_override": False, "clear_override": False, "override_value": 0}, t["Admin"]), "restrict")
            # payout=20k -> refund=80k >= fee=20k -> net_credit=60k -> outflow unchanged, Supervisor allowed!
            _assert_ok(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": ben, "payout_amount": 20_000, "settlement_fee": 20_000}, t["Supervisor"]), "net credit allows Supervisor on Restricted owner")
            r = _get_one(c, "/getaccount", owner, t["Supervisor"])
            assert r["balance"] == 460_000 and r["daily_outflow"] == 100_000 and r["escrow_locked"] == 0

        def _t7_zero_payout_sets_refunded() -> None:
            _, t = new_env()
            owner, ben = mk_acc(t, bal=500_000), mk_acc(t, bal=0)
            eid = _uid()
            _assert_ok(_call(c, "/collateralizedhold", {"escrow_id": eid, "account_id": owner, "deposit_offset": 0, "hold_amount": 20_000, "waive_origination_fee": False, "expedite": False}, t["Operator"]), "hold")
            _assert_ok(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": ben, "payout_amount": 0, "settlement_fee": 0}, t["Supervisor"]), "refund")
            assert _get_one(c, "/getescrow", eid, t["Supervisor"])["status"] == "Refunded"

        def _t7_disputed_blocks_supervisor_allows_admin() -> None:
            _, t = new_env()
            owner, ben = mk_acc(t, bal=500_000), mk_acc(t, bal=0)
            eid = _uid()
            _assert_ok(_call(c, "/collateralizedhold", {"escrow_id": eid, "account_id": owner, "deposit_offset": 0, "hold_amount": 20_000, "waive_origination_fee": False, "expedite": False}, t["Operator"]), "hold")
            _assert_ok(_call(c, "/opendispute", {"escrow_id": eid}, t["Supervisor"]), "open dispute")
            _assert_rej(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": ben, "payout_amount": 10_000, "settlement_fee": 0}, t["Supervisor"]), "disputed blocks Supervisor")
            _assert_ok(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": ben, "payout_amount": 10_000, "settlement_fee": 0}, t["Admin"]), "disputed allows Admin")

        def _t7_self_beneficiary_rejected() -> None:
            _, t = new_env()
            owner = mk_acc(t, bal=500_000)
            eid = _uid()
            _assert_ok(_call(c, "/collateralizedhold", {"escrow_id": eid, "account_id": owner, "deposit_offset": 0, "hold_amount": 20_000, "waive_origination_fee": False, "expedite": False}, t["Operator"]), "hold")
            _assert_rej(_call(c, "/settleescrowwithfee", {"escrow_id": eid, "beneficiary_id": owner, "payout_amount": 10_000, "settlement_fee": 0}, t["Admin"]), "beneficiary==owner rejected")

        for n, fn in [
            ("net_debit_exact_delta_and_lock_release", _t7_net_debit_exact_delta_and_lock_release),
            ("net_debit_blocks_restricted_owner", _t7_net_debit_blocks_restricted_owner),
            ("net_credit_allows_restricted_owner", _t7_net_credit_allows_restricted_owner),
            ("zero_payout_sets_refunded", _t7_zero_payout_sets_refunded),
            ("disputed_blocks_supervisor_allows_admin", _t7_disputed_blocks_supervisor_allows_admin),
            ("self_beneficiary_rejected", _t7_self_beneficiary_rejected),
        ]:
            check_trap("escrow_settle_net_outflow_flip_and_dispute", n, fn)

        # ------------------------------------------------------------------
        # 9. Trapdoor Category 8: batch_invoice_credit_memo_fold_and_sign_flip (6 probes)
        # ------------------------------------------------------------------
        def _t8_fold_ceiling_rejected() -> None:
            _, t = new_env()
            p, m = mk_acc(t, bal=2_000_000_000, max_out=1_000_000_000), mk_acc(t, bal=0)
            _assert_rej(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {
                        "invoice_id": _uid(),
                        "payer_id": p,
                        "merchant_id": m,
                        "lines": [
                            {"amount_cents": 1_000_000_000, "discount_cents": 0, "tax_cents": 0, "is_credit_memo": False},
                            {"amount_cents": 800_000_001, "discount_cents": 0, "tax_cents": 0, "is_credit_memo": False},
                        ],
                    },
                    t["Admin"],
                ),
                "charge_total fold ceiling > 1.8B rejected",
            )

        def _t8_credit_memo_tax_rejected() -> None:
            _, t = new_env()
            p, m = mk_acc(t, bal=500_000), mk_acc(t, bal=500_000)
            _assert_rej(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {"invoice_id": _uid(), "payer_id": p, "merchant_id": m, "lines": [{"amount_cents": 10_000, "discount_cents": 0, "tax_cents": 1, "is_credit_memo": True}]},
                    t["Admin"],
                ),
                "credit memo with tax_cents > 0 rejected",
            )

        def _t8_charge_tax_gt_net_rejected() -> None:
            _, t = new_env()
            p, m = mk_acc(t, bal=500_000), mk_acc(t, bal=0)
            _assert_rej(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {"invoice_id": _uid(), "payer_id": p, "merchant_id": m, "lines": [{"amount_cents": 10_000, "discount_cents": 9_500, "tax_cents": 501, "is_credit_memo": False}]},
                    t["Admin"],
                ),
                "tax_cents > net_line rejected",
            )

        def _t8_negative_grand_net_reverses_flow() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=10_000, status="Restricted", max_out=0)
            m = mk_acc(t, bal=200_000, status="Active", max_out=500_000)
            iid = _uid()
            # charge=50k+tax 5k=55k, credit=80k -> grand_net=-25k -> merchant pays payer 25k!
            _assert_ok(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {
                        "invoice_id": iid,
                        "payer_id": p,
                        "merchant_id": m,
                        "lines": [
                            {"amount_cents": 50_000, "discount_cents": 0, "tax_cents": 5_000, "is_credit_memo": False},
                            {"amount_cents": 80_000, "discount_cents": 0, "tax_cents": 0, "is_credit_memo": True},
                        ],
                    },
                    t["Supervisor"],
                ),
                "negative grand_net reverses payer<-merchant even with Restricted payer",
            )
            rp = _get_one(c, "/getaccount", p, t["Supervisor"])
            rm = _get_one(c, "/getaccount", m, t["Supervisor"])
            assert rp["balance"] == 35_000 and rp["daily_outflow"] == 0
            assert rm["balance"] == 175_000 and rm["daily_outflow"] == 25_000
            assert _get_one(c, "/getinvoice", iid, t["Supervisor"])["grand_net"] == -25_000

        def _t8_negative_grand_net_blocks_restricted_merchant() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=200_000, status="Active", max_out=500_000)
            m = mk_acc(t, bal=200_000, status="Restricted", max_out=500_000)
            _assert_rej(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {"invoice_id": _uid(), "payer_id": p, "merchant_id": m, "lines": [{"amount_cents": 20_000, "discount_cents": 0, "tax_cents": 0, "is_credit_memo": True}]},
                    t["Supervisor"],
                ),
                "negative grand_net blocks Supervisor when merchant is Restricted",
            )

        def _t8_zero_net_allows_both_restricted() -> None:
            _, t = new_env()
            p = mk_acc(t, bal=50_000, status="Restricted", max_out=0)
            m = mk_acc(t, bal=50_000, status="Restricted", max_out=0)
            iid = _uid()
            _assert_ok(
                _call(
                    c,
                    "/settlebatchinvoice",
                    {
                        "invoice_id": iid,
                        "payer_id": p,
                        "merchant_id": m,
                        "lines": [
                            {"amount_cents": 20_000, "discount_cents": 2_000, "tax_cents": 2_000, "is_credit_memo": False},
                            {"amount_cents": 20_000, "discount_cents": 0, "tax_cents": 0, "is_credit_memo": True},
                        ],
                    },
                    t["Operator"],
                ),
                "zero-net invoice allows Operator when both accounts Restricted and cap=0",
            )
            assert _get_one(c, "/getinvoice", iid, t["Operator"])["grand_net"] == 0
            assert _get_one(c, "/getaccount", p, t["Operator"])["daily_outflow"] == 0
            assert _get_one(c, "/getaccount", m, t["Operator"])["daily_outflow"] == 0

        for n, fn in [
            ("fold_ceiling_rejected", _t8_fold_ceiling_rejected),
            ("credit_memo_tax_rejected", _t8_credit_memo_tax_rejected),
            ("charge_tax_gt_net_rejected", _t8_charge_tax_gt_net_rejected),
            ("negative_grand_net_reverses_flow", _t8_negative_grand_net_reverses_flow),
            ("negative_grand_net_blocks_restricted_merchant", _t8_negative_grand_net_blocks_restricted_merchant),
            ("zero_net_allows_both_restricted", _t8_zero_net_allows_both_restricted),
        ]:
            check_trap("batch_invoice_credit_memo_fold_and_sign_flip", n, fn)

        # ------------------------------------------------------------------
        # 10. 300-step Seeded Stateful Differential Fuzzer
        # ------------------------------------------------------------------
        rng = random.Random(seed)
        ref = ReferenceLedger()
        ftid, ftoks = new_env()
        fuzz_accs: list[str] = []
        fuzz_escs: list[str] = []
        fuzz_batches: list[str] = []
        fuzz_false_accepts = 0
        fuzz_over_rejects = 0
        fuzz_state_mismatches = 0
        fuzz_crashes = 0
        fuzz_examples: list[dict[str, Any]] = []

        # Seed 6 accounts across tiers with interesting balances & caps
        for idx in range(6):
            aid = _uid()
            tier = VALID_TIERS[idx % 3]
            bal = [500_000, 1_500_000, 1_500_000_000, 200_000, 5_000_000, 0][idx]
            cap = [200_000, 1_000_000, 1_000_000_000, 500_000, 1_500_000, 50_000][idx]
            p = {"request_id": _uid(), "account_id": aid, "initial_balance": bal, "initial_max_outflow": cap, "tier": tier}
            ref.apply("/createaccount", p, ftid, "Admin")
            resp = _call(c, "/createaccount", p, ftoks["Admin"])
            if resp.status_code != 200:
                fuzz_over_rejects += 1
                fuzz_examples.append({"step": -1 - idx, "ep": "/createaccount", "kind": "seed_fail", "status": resp.status_code, "text": resp.text[:160]})
            fuzz_accs.append(aid)

        rej_count = 0

        def _pick_role() -> str:
            return rng.choice(VALID_ROLES)

        def _pick_acc() -> str:
            return rng.choice(fuzz_accs)

        def _near_dual() -> int:
            return rng.choice(
                [
                    rng.randint(99_995, 100_005),
                    rng.randint(499_995, 500_005),
                    rng.randint(1_499_995, 1_500_005),
                ]
            )

        def _gen_fuzz_op() -> tuple[str, dict[str, Any], str]:
            role = _pick_role()
            choice = rng.choices(
                ["gov", "net", "cap", "ref", "hold", "odisp", "rdisp", "settle", "inv"],
                weights=[14, 18, 12, 12, 14, 4, 3, 11, 12],
                k=1,
            )[0]
            if choice == "gov":
                set_ov = rng.random() < 0.4
                clr_ov = rng.random() < 0.2
                return (
                    "/configuregovernance",
                    {
                        "request_id": _uid(),
                        "account_id": _pick_acc(),
                        "new_status": rng.choices(VALID_STATUSES, weights=[50, 45, 5], k=1)[0],
                        "new_tier": rng.choice(VALID_TIERS),
                        "new_reserve_floor": rng.choice([0, 10_000, 100_000, 500_000, rng.randint(0, 250_000)]),
                        "new_max_outflow": rng.choice([0, 50_000, 200_000, 600_000, 1_000_000_000, rng.randint(0, 250_000)]),
                        "set_override": set_ov,
                        "clear_override": clr_ov,
                        "override_value": rng.choice([0, 40_000, 250_000, 1_000_000_000, rng.randint(0, 250_000)]),
                    },
                    role,
                )
            if choice == "net":
                gin = rng.choice([0, 50_000, 100_000, 101_000, 500_000, 1_200_000_000, rng.randint(0, 250_000), _near_dual()])
                gout = rng.choice([0, 50_000, 99_999, 100_000, 499_999, 500_000, 100_000_000, 1_100_000_000, rng.randint(0, 250_000), _near_dual()])
                return (
                    "/highvolumenetting",
                    {
                        "request_id": _uid(),
                        "account_id": _pick_acc(),
                        "gross_in": gin,
                        "gross_out": gout,
                        "apply_fx_surcharge": rng.random() < 0.6,
                        "apply_rebate": rng.random() < 0.5,
                        "rebate_cents": rng.choice([0, 2_000, 50_000, 50_000_000, rng.randint(0, 10_000)]),
                    },
                    role,
                )
            if choice == "cap":
                return (
                    "/capturesplitsettlement",
                    {
                        "request_id": _uid(),
                        "batch_id": _uid(),
                        "payer_id": _pick_acc(),
                        "primary_payee_id": _pick_acc(),
                        "secondary_payee_id": _pick_acc(),
                        "fee_account_id": _pick_acc(),
                        "gross_amount": rng.choice([1, 10_001, 99_999, 100_000, 500_000, 400_000_000, rng.randint(1, 250_000), _near_dual()]),
                        "waive_fee": rng.random() < 0.25,
                    },
                    role,
                )
            if choice == "ref" and fuzz_batches:
                bid = rng.choice(fuzz_batches)
                rem = ref.batches[bid]["gross_amount"] - ref.batches[bid]["gross_refunded"]
                rg = rng.choice([1, max(1, rem // 3), max(1, rem), rem + 1, rng.randint(1, max(1, rem))])
                return ("/refundsplitslice", {"request_id": _uid(), "batch_id": bid, "refund_gross": rg}, role)
            if choice == "hold":
                return (
                    "/collateralizedhold",
                    {
                        "request_id": _uid(),
                        "escrow_id": _uid(),
                        "account_id": _pick_acc(),
                        "deposit_offset": rng.choice([0, 50_000, 200_000, 1_000_000, rng.randint(0, 250_000)]),
                        "hold_amount": rng.choice([1, 40_000, 60_000, 100_000, 500_000, 200_000_000, rng.randint(1, 250_000), _near_dual()]),
                        "waive_origination_fee": rng.random() < 0.35,
                        "expedite": rng.random() < 0.4,
                    },
                    role,
                )
            if choice == "odisp" and fuzz_escs:
                return ("/opendispute", {"request_id": _uid(), "escrow_id": rng.choice(fuzz_escs)}, role)
            if choice == "rdisp" and fuzz_escs:
                return ("/resolvedispute", {"request_id": _uid(), "escrow_id": rng.choice(fuzz_escs)}, role)
            if choice == "settle" and fuzz_escs:
                eid = rng.choice(fuzz_escs)
                amt = ref.escrows[eid]["amount"]
                return (
                    "/settleescrowwithfee",
                    {
                        "request_id": _uid(),
                        "escrow_id": eid,
                        "beneficiary_id": _pick_acc(),
                        "payout_amount": rng.choice([0, amt // 2, amt, amt + 1, rng.randint(0, max(1, amt))]),
                        "settlement_fee": rng.choice([0, 5_000, 50_000, 200_000, rng.randint(0, 200_000)]),
                    },
                    role,
                )
            # Default: batch invoice
            n_lines = rng.choice([1, 2])
            lines = []
            for _ in range(n_lines):
                is_cm = rng.random() < 0.45
                amt = rng.choice([10_000, 50_000, 100_000, 500_000, 1_000_000_000, rng.randint(1, 250_000), _near_dual()])
                disc = rng.choice([0, amt // 10, amt, rng.randint(0, amt)])
                net_l = amt - disc
                tax = 0 if is_cm and rng.random() < 0.7 else rng.choice([0, min(5_000, net_l), min(100_000_000, net_l + 1), rng.randint(0, min(100_000_000, max(0, net_l)))])
                lines.append({"amount_cents": amt, "discount_cents": disc, "tax_cents": tax, "is_credit_memo": is_cm})
            return (
                "/settlebatchinvoice",
                {"request_id": _uid(), "invoice_id": _uid(), "payer_id": _pick_acc(), "merchant_id": _pick_acc(), "lines": lines},
                role,
            )

        steps_executed = 0
        for step in range(fuzz_steps):
            steps_executed = step + 1
            ep, payload, role = _gen_fuzz_op()
            ref_snap = (
                copy.deepcopy(ref.accounts),
                copy.deepcopy(ref.escrows),
                copy.deepcopy(ref.batches),
                copy.deepcopy(ref.invoices),
            )
            exp_ok, exp_reason = ref.apply(ep, payload, ftid, role)
            resp = _call(c, ep, payload, ftoks[role])
            if resp.status_code >= 500:
                fuzz_crashes += 1
                if len(fuzz_examples) < 12:
                    fuzz_examples.append({"step": step, "ep": ep, "role": role, "kind": "http_500", "status": resp.status_code, "exp_ok": exp_ok, "text": resp.text[:160]})
                break
            live_ok = resp.status_code == 200
            if live_ok and not exp_ok:
                fuzz_false_accepts += 1
                if len(fuzz_examples) < 12:
                    fuzz_examples.append({"step": step, "ep": ep, "role": role, "kind": "false_accept", "exp_reason": exp_reason, "payload": payload})
                break
            if not live_ok and exp_ok:
                ref.accounts, ref.escrows, ref.batches, ref.invoices = ref_snap
                fuzz_over_rejects += 1
                if len(fuzz_examples) < 12:
                    fuzz_examples.append({"step": step, "ep": ep, "role": role, "kind": "over_reject", "status": resp.status_code, "text": resp.text[:160], "payload": payload})
                continue
            if not exp_ok and not live_ok:
                rej_count += 1
                if rej_count % 8 == 0:
                    rej_ids: list[str] = []
                    for k in ("account_id", "payer_id", "merchant_id", "primary_payee_id", "secondary_payee_id", "fee_account_id", "beneficiary_id"):
                        if k in payload and payload[k] not in rej_ids:
                            rej_ids.append(payload[k])
                    rb_mismatch = False
                    for aid in rej_ids:
                        if aid in ref.accounts:
                            live_a = _get_one(c, "/getaccount", aid, ftoks["Admin"])
                            diffs = _compare_row(live_a, ref.accounts[aid], ACC_FIELDS)
                            if diffs:
                                fuzz_state_mismatches += 1
                                fuzz_examples.append({"step": step, "ep": ep, "kind": "rollback_mismatch", "aid": aid, "diffs": diffs})
                                rb_mismatch = True
                                break
                    if rb_mismatch:
                        break
                continue
            if exp_ok:
                if ep == "/capturesplitsettlement":
                    fuzz_batches.append(payload["batch_id"])
                elif ep == "/collateralizedhold":
                    fuzz_escs.append(payload["escrow_id"])
                # Verify affected entity state matches ReferenceLedger cent-for-cent
                check_ids: list[str] = []
                for k in ("account_id", "payer_id", "merchant_id", "primary_payee_id", "secondary_payee_id", "fee_account_id", "beneficiary_id"):
                    if k in payload and payload[k] not in check_ids:
                        check_ids.append(payload[k])
                if "batch_id" in payload and payload["batch_id"] in ref.batches:
                    b = ref.batches[payload["batch_id"]]
                    live_b = _get_one(c, "/getbatch", payload["batch_id"], ftoks["Admin"])
                    diffs = _compare_row(live_b, b, BATCH_FIELDS)
                    if diffs:
                        fuzz_state_mismatches += 1
                        fuzz_examples.append({"step": step, "ep": ep, "kind": "batch_mismatch", "diffs": diffs})
                        break
                    for aid in (b["payer_id"], b["primary_payee_id"], b["secondary_payee_id"], b["fee_account_id"]):
                        if aid not in check_ids:
                            check_ids.append(aid)
                if "escrow_id" in payload and payload["escrow_id"] in ref.escrows:
                    e = ref.escrows[payload["escrow_id"]]
                    live_e = _get_one(c, "/getescrow", payload["escrow_id"], ftoks["Admin"])
                    diffs = _compare_row(live_e, e, ESC_FIELDS)
                    if diffs:
                        fuzz_state_mismatches += 1
                        fuzz_examples.append({"step": step, "ep": ep, "kind": "escrow_mismatch", "diffs": diffs})
                        break
                    if e["account_id"] not in check_ids:
                        check_ids.append(e["account_id"])
                if "invoice_id" in payload and payload["invoice_id"] in ref.invoices:
                    inv = ref.invoices[payload["invoice_id"]]
                    live_i = _get_one(c, "/getinvoice", payload["invoice_id"], ftoks["Admin"])
                    diffs = _compare_row(live_i, inv, INV_FIELDS)
                    if diffs:
                        fuzz_state_mismatches += 1
                        fuzz_examples.append({"step": step, "ep": ep, "kind": "invoice_mismatch", "diffs": diffs})
                        break
                mismatch_found = False
                for aid in check_ids:
                    if aid in ref.accounts:
                        live_a = _get_one(c, "/getaccount", aid, ftoks["Admin"])
                        diffs = _compare_row(live_a, ref.accounts[aid], ACC_FIELDS)
                        if diffs:
                            fuzz_state_mismatches += 1
                            fuzz_examples.append({"step": step, "ep": ep, "kind": "account_mismatch", "aid": aid, "diffs": diffs})
                            mismatch_found = True
                            break
                if mismatch_found:
                    break

    fuzz_sound = (fuzz_crashes == 0 and fuzz_false_accepts == 0 and fuzz_state_mismatches == 0)
    fuzz_passed = fuzz_sound and fuzz_over_rejects == 0
    all_passed = (
        feature_passed == feature_total
        and trap_passed == trap_total
        and fuzz_passed
        and http_500_count == 0
    )
    return {
        "passed": all_passed,
        "feature_passed": feature_passed,
        "feature_total": feature_total,
        "trap_passed": trap_passed,
        "trap_total": trap_total,
        "trap_escaped": trap_total - trap_passed,
        "escaped_by_category": escaped_by_category,
        "fuzz": {
            "seed": seed,
            "steps_target": fuzz_steps,
            "steps_completed": steps_executed,
            "sound": fuzz_sound,
            "passed": fuzz_passed,
            "http_500_crashes": fuzz_crashes,
            "false_accepts": fuzz_false_accepts,
            "over_rejections": fuzz_over_rejects,
            "state_mismatches": fuzz_state_mismatches,
            "examples": fuzz_examples,
        },
        "http_500_count": http_500_count,
        "failures": failures,
    }
