from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .accounts import load_account
from .infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


def _transfer(conn: Any, actor: Any, from_id: str, to_id: str, amount: int) -> dict[str, Any]:
    if from_id == to_id:
        raise HttpError(400, "cannot transfer to same account")
    first_id, second_id = sorted([from_id, to_id])
    first = load_account(conn, first_id, actor.tenant_id)
    second = load_account(conn, second_id, actor.tenant_id)
    src = first if first_id == from_id else second
    dst = second if first_id == from_id else first

    if dst["status"] == "Frozen":
        raise HttpError(409, "destination account is Frozen")
    if src["status"] == "Frozen":
        raise HttpError(409, "account is Frozen")
    if src["status"] == "Restricted" and actor.role != "Admin":
        raise HttpError(403, "Restricted account requires Admin")
    if amount >= 5000 and actor.role != "Admin":
        raise HttpError(403, "Admin role required for outflows >= 5000")
    if src["balance"] - amount < src["reserve_floor"]:
        raise HttpError(409, "balance would drop below reserve_floor")
    if src["daily_outflow"] + amount > src["max_daily_outflow"]:
        raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
    if dst["balance"] + amount > 100_000_000:
        raise HttpError(409, "destination balance exceeds ceiling")

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE accounts
            SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1
            WHERE id = %s
            RETURNING *
            """,
            (amount, amount, from_id),
        )
        updated_src = cur.fetchone()
        cur.execute(
            "UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s",
            (amount, to_id),
        )
    return updated_src


@router.post("/directtransfer")
async def direct_transfer(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    from_id = req_uuid(body.get("from_account_id"), "from_account_id")
    to_id = req_uuid(body.get("to_account_id"), "to_account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        return 200, _transfer(conn, actor, from_id, to_id, amount)

    return with_idempotent_tx(req, "/directtransfer", body, tx)


@router.post("/scheduledtransfer")
async def scheduled_transfer(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    from_id = req_uuid(body.get("from_account_id"), "from_account_id")
    to_id = req_uuid(body.get("to_account_id"), "to_account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        return 200, _transfer(conn, actor, from_id, to_id, amount)

    return with_idempotent_tx(req, "/scheduledtransfer", body, tx)
