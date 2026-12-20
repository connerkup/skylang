from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .accounts import load_account
from .infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/sweepexcess")
async def sweep_excess(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    threshold = req_int(body.get("threshold"), "threshold", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["balance"] <= threshold:
            raise HttpError(409, "balance does not exceed threshold")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = %s, version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (threshold, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/sweepexcess", body, tx)


@router.post("/emergencydrain")
async def emergency_drain(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] != "Frozen":
            raise HttpError(409, "account must be Frozen for emergencydrain")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = 0, version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (account_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/emergencydrain", body, tx)
