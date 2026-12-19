from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .accounts import load_account
from .infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/feeadjustment")
async def fee_adjustment(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    fee = req_int(body.get("fee"), "fee", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if fee >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if acc["balance"] - fee < acc["reserve_floor"]:
            raise HttpError(409, "balance would drop below reserve_floor")
        if acc["daily_outflow"] + fee > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (fee, fee, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/feeadjustment", body, tx)


@router.post("/manualcorrection")
async def manual_correction(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    is_credit = body.get("is_credit")
    if not isinstance(is_credit, bool):
        raise HttpError(400, "is_credit must be a boolean")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if is_credit:
            if acc["balance"] + amount > 100_000_000:
                raise HttpError(409, "balance exceeds ceiling")
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s RETURNING *",
                    (amount, account_id),
                )
                row = cur.fetchone()
            return 200, row
        if acc["balance"] - amount < acc["reserve_floor"]:
            raise HttpError(409, "balance would drop below reserve_floor")
        if acc["daily_outflow"] + amount > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (amount, amount, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/manualcorrection", body, tx)
