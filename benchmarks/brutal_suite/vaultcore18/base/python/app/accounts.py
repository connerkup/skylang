from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


def load_account(conn: Any, account_id: str, tenant_id: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
        row = cur.fetchone()
    if row is None:
        raise HttpError(404, "account not found")
    if str(row["tenant_id"]) != tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    return row


@router.post("/createaccount")
async def create_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    initial_balance = req_int(body.get("initial_balance"), "initial_balance", min_value=0, max_value=100_000_000)
    raw_id = body.get("account_id")
    account_id = req_uuid(raw_id, "account_id") if raw_id is not None else str(uuid.uuid4())

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO accounts (id, tenant_id, status, balance, escrow_locked, version)
                VALUES (%s, %s, 'Active', %s, 0, 1)
                RETURNING *
                """,
                (account_id, actor.tenant_id, initial_balance),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/createaccount", body, tx)


@router.post("/freezeaccount")
async def freeze_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account already Frozen")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET status = 'Frozen', version = version + 1
                WHERE id = %s
                RETURNING *
                """,
                (account_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/freezeaccount", body, tx)


@router.get("/getaccount")
async def get_account(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    account_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (account_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])
