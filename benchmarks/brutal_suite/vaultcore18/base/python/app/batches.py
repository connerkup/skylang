from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .accounts import load_account
from .infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/batchcredit")
async def batch_credit(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    item_count = req_int(body.get("item_count"), "item_count", min_value=1, max_value=10)
    total_amount = req_int(body.get("total_amount"), "total_amount", min_value=item_count, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["balance"] + total_amount > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance + %s, version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (total_amount, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/batchcredit", body, tx)


@router.post("/batchdebit")
async def batch_debit(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    item_count = req_int(body.get("item_count"), "item_count", min_value=1, max_value=10)
    total_amount = req_int(body.get("total_amount"), "total_amount", min_value=item_count, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["balance"] < total_amount:
            raise HttpError(409, "insufficient balance")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance - %s, version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (total_amount, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/batchdebit", body, tx)
