from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from app.core.infra import HttpError, Operator

_DAFNY_PY_DIR = Path(__file__).resolve().parents[2] / "build" / "clearledger-py"
if _DAFNY_PY_DIR.is_dir() and str(_DAFNY_PY_DIR) not in sys.path:
    sys.path.insert(0, str(_DAFNY_PY_DIR))

import _dafny  # type: ignore  # noqa: E402
import ClearLedgerConstitution as C  # type: ignore  # noqa: E402
import ClearLedgerDomain as D  # type: ignore  # noqa: E402


def _dstr(value: str) -> Any:
    return _dafny.SeqWithoutIsStrInference(value)


def _pstr(value: Any) -> str:
    return value.VerbatimString(False) if hasattr(value, "VerbatimString") else "".join(value)


def to_role(role: str) -> Any:
    if role == "Operator":
        return C.Role_Operator()
    if role == "Supervisor":
        return C.Role_Supervisor()
    if role == "Admin":
        return C.Role_Admin()
    raise HttpError(400, f"invalid role: {role}")


def to_account_status(status: str) -> Any:
    if status == "Active":
        return C.AccountStatus_Active()
    if status == "Restricted":
        return C.AccountStatus_Restricted()
    if status == "Frozen":
        return C.AccountStatus_Frozen()
    raise HttpError(400, f"invalid status: {status}")


def from_account_status(status: Any) -> str:
    if status.is_Active:
        return "Active"
    if status.is_Restricted:
        return "Restricted"
    return "Frozen"


def to_tier(tier: str) -> Any:
    if tier == "Standard":
        return C.Tier_Standard()
    if tier == "Growth":
        return C.Tier_Growth()
    if tier == "Enterprise":
        return C.Tier_Enterprise()
    raise HttpError(400, f"invalid tier: {tier}")


def from_tier(tier: Any) -> str:
    if tier.is_Standard:
        return "Standard"
    if tier.is_Growth:
        return "Growth"
    return "Enterprise"


def from_escrow_status(status: Any) -> str:
    if status.is_Held:
        return "Held"
    if status.is_Settled:
        return "Settled"
    return "Refunded"


def to_escrow_status(status: str) -> Any:
    if status == "Held":
        return C.EscrowStatus_Held()
    if status == "Settled":
        return C.EscrowStatus_Settled()
    if status == "Refunded":
        return C.EscrowStatus_Refunded()
    raise HttpError(400, f"invalid escrow status: {status}")


def from_facility_status(status: Any) -> str:
    if status.is_Open:
        return "Open"
    if status.is_MarginCalled:
        return "MarginCalled"
    return "Closed"


def to_facility_status(status: str) -> Any:
    if status == "Open":
        return C.FacilityStatus_Open()
    if status == "MarginCalled":
        return C.FacilityStatus_MarginCalled()
    if status == "Closed":
        return C.FacilityStatus_Closed()
    raise HttpError(400, f"invalid facility status: {status}")


def from_payout_status(status: Any) -> str:
    if status.is_Pending:
        return "Pending"
    if status.is_Approved:
        return "Approved"
    return "Voided"


def to_payout_status(status: str) -> Any:
    if status == "Pending":
        return C.PayoutStatus_Pending()
    if status == "Approved":
        return C.PayoutStatus_Approved()
    if status == "Voided":
        return C.PayoutStatus_Voided()
    raise HttpError(400, f"invalid payout status: {status}")


def to_actor(actor: Operator) -> Any:
    return C.OperatorPrincipal_OperatorPrincipal(_dstr(actor.id), _dstr(actor.tenant_id), to_role(actor.role))


def to_account(row: dict[str, Any]) -> Any:
    ov = row["override_cap"]
    opt_ov = C.OptionInt_NoneInt() if ov is None else C.OptionInt_SomeInt(int(ov))
    return C.Account_Account(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        to_account_status(row["status"]),
        to_tier(row["tier"]),
        int(row["balance"]),
        int(row["reserve_floor"]),
        int(row["collateral_pledged"]),
        int(row["escrow_locked"]),
        int(row["payout_hold"]),
        int(row["credit_drawn"]),
        int(row["daily_outflow"]),
        int(row["max_daily_outflow"]),
        opt_ov,
    )


def from_account(a: Any) -> dict[str, Any]:
    return {
        "id": _pstr(a.id_),
        "tenant_id": _pstr(a.tenant__id),
        "status": from_account_status(a.status),
        "tier": from_tier(a.tier),
        "balance": int(a.balance),
        "reserve_floor": int(a.reserve__floor),
        "collateral_pledged": int(a.collateral__pledged),
        "escrow_locked": int(a.escrow__locked),
        "payout_hold": int(a.payout__hold),
        "credit_drawn": int(a.credit__drawn),
        "daily_outflow": int(a.daily__outflow),
        "max_daily_outflow": int(a.max__daily__outflow),
        "override_cap": None if a.override__cap.is_NoneInt else int(a.override__cap.val),
    }


def to_escrow(row: dict[str, Any]) -> Any:
    return C.Escrow_Escrow(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        _dstr(str(row["account_id"])),
        int(row["amount"]),
        to_escrow_status(row["status"]),
        bool(row["disputed"]),
    )


def from_escrow(e: Any) -> dict[str, Any]:
    return {
        "id": _pstr(e.id_),
        "tenant_id": _pstr(e.tenant__id),
        "account_id": _pstr(e.account__id),
        "amount": int(e.amount),
        "status": from_escrow_status(e.status),
        "disputed": bool(e.disputed),
    }


def to_facility(row: dict[str, Any]) -> Any:
    return C.CreditFacility_CreditFacility(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        _dstr(str(row["account_id"])),
        int(row["collateral_cents"]),
        int(row["haircut_bps"]),
        int(row["borrowing_base"]),
        int(row["drawn_principal"]),
        int(row["accrued_interest"]),
        to_facility_status(row["status"]),
    )


def from_facility(f: Any) -> dict[str, Any]:
    return {
        "id": _pstr(f.id_),
        "tenant_id": _pstr(f.tenant__id),
        "account_id": _pstr(f.account__id),
        "collateral_cents": int(f.collateral__cents),
        "haircut_bps": int(f.haircut__bps),
        "borrowing_base": int(f.borrowing__base),
        "drawn_principal": int(f.drawn__principal),
        "accrued_interest": int(f.accrued__interest),
        "status": from_facility_status(f.status),
    }


def to_payout(row: dict[str, Any]) -> Any:
    return C.PayoutRequest_PayoutRequest(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        _dstr(str(row["account_id"])),
        _dstr(str(row["beneficiary_id"])),
        _dstr(str(row["initiator_id"])),
        int(row["amount"]),
        int(row["fee_charged"]),
        bool(row["expedited"]),
        bool(row["under_review"]),
        to_payout_status(row["status"]),
    )


def from_payout(p: Any) -> dict[str, Any]:
    return {
        "id": _pstr(p.id_),
        "tenant_id": _pstr(p.tenant__id),
        "account_id": _pstr(p.account__id),
        "beneficiary_id": _pstr(p.beneficiary__id),
        "initiator_id": _pstr(p.initiator__id),
        "amount": int(p.amount),
        "fee_charged": int(p.fee__charged),
        "expedited": bool(p.expedited),
        "under_review": bool(p.under__review),
        "status": from_payout_status(p.status),
    }


def unwrap_outcome(outcome: Any) -> Any:
    if outcome.is_Err:
        raise HttpError(int(outcome.status__code), _pstr(outcome.code))
    return outcome.val


def domain() -> Any:
    return D.default__


def dstr(value: str) -> Any:
    return _dstr(value)
