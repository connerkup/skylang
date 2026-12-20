from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/eodnetting")
async def eod_netting(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    gross_credit = req_int(body.get("gross_credit"), "gross_credit", min_value=0, max_value=50_000_000)
    gross_debit = req_int(body.get("gross_debit"), "gross_debit", min_value=0, max_value=50_000_000)
    clearing_fee = req_int(body.get("clearing_fee"), "clearing_fee", min_value=0, max_value=25_000_000)
    if gross_credit + gross_debit + clearing_fee < 1:
        raise HttpError(400, "netting must be non-empty")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
            acc = cur.fetchone()
        if acc is None:
            raise HttpError(404, "account not found")
        if str(acc["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        total_debit = gross_debit + clearing_fee
        if gross_credit >= total_debit:
            net_credit = gross_credit - total_debit
            if acc["balance"] + net_credit > 100_000_000:
                raise HttpError(409, "balance exceeds ceiling")
            new_bal = acc["balance"] + net_credit
            new_out = acc["daily_outflow"]
        else:
            net_debit = total_debit - gross_credit
            if acc["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Restricted account requires Admin")
            if net_debit >= 5000 and actor.role != "Admin":
                raise HttpError(403, "Admin role required for outflows >= 5000")
            if acc["balance"] - net_debit < acc["reserve_floor"]:
                raise HttpError(409, "balance would drop below reserve_floor")
            if acc["daily_outflow"] + net_debit > acc["max_daily_outflow"]:
                raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
            new_bal = acc["balance"] - net_debit
            new_out = acc["daily_outflow"] + net_debit
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (new_bal, new_out, account_id),
            )
            upd = cur.fetchone()
        return 200, upd

    return with_idempotent_tx(req, "/eodnetting", body, tx)
