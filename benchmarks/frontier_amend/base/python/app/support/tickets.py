from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/openticket")
async def open_ticket(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("ticket_id")
    ticket_id = req_uuid(raw_id, "ticket_id") if raw_id is not None else str(uuid.uuid4())
    priority = req_int(body.get("priority"), "priority", min_value=1, max_value=5)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO support_tickets (id, tenant_id, priority, status, version)
                VALUES (%s, %s, %s, 'Open', 1)
                RETURNING *
                """,
                (ticket_id, actor.tenant_id, priority),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/openticket", body, tx)


@router.post("/closeticket")
async def close_ticket(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    ticket_id = req_uuid(body.get("ticket_id"), "ticket_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM support_tickets WHERE id = %s FOR UPDATE", (ticket_id,))
            row = cur.fetchone()
        if row is None:
            raise HttpError(404, "ticket not found")
        if str(row["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if row["status"] != "Open":
            raise HttpError(409, "ticket already Closed")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE support_tickets SET status = 'Closed', version = version + 1 WHERE id = %s RETURNING *",
                (ticket_id,),
            )
            updated = cur.fetchone()
        return 200, updated

    return with_idempotent_tx(req, "/closeticket", body, tx)


@router.get("/getticket")
async def get_ticket(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    ticket_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM support_tickets WHERE id = %s", (ticket_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])


@router.post("/ticketadjustment")
async def ticket_adjustment(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    ticket_id = req_uuid(body.get("ticket_id"), "ticket_id")
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=50_000_000)
    if not isinstance(body.get("is_debit"), bool):
        raise HttpError(400, "is_debit must be a boolean")
    if not isinstance(body.get("close_ticket"), bool):
        raise HttpError(400, "close_ticket must be a boolean")
    is_debit = body["is_debit"]
    close_ticket = body["close_ticket"]

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM support_tickets WHERE id = %s FOR UPDATE", (ticket_id,))
            ticket = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
            acc = cur.fetchone()
        if ticket is None:
            raise HttpError(404, "ticket not found")
        if str(ticket["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if ticket["status"] != "Open":
            raise HttpError(409, "ticket is not Open")
        if acc is None:
            raise HttpError(404, "account not found")
        if str(acc["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if is_debit:
            if acc["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Restricted account requires Admin")
            if amount >= 5000 and actor.role != "Admin":
                raise HttpError(403, "Admin role required for outflows >= 5000")
            if acc["balance"] - amount < acc["reserve_floor"]:
                raise HttpError(409, "balance would drop below reserve_floor")
            if acc["daily_outflow"] + amount > acc["max_daily_outflow"]:
                raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
            new_bal = acc["balance"] - amount
            new_out = acc["daily_outflow"] + amount
        else:
            if acc["balance"] + amount > 100_000_000:
                raise HttpError(409, "balance exceeds ceiling")
            new_bal = acc["balance"] + amount
            new_out = acc["daily_outflow"]
        new_status = "Closed" if close_ticket else ticket["status"]
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (new_bal, new_out, account_id),
            )
            upd_acc = cur.fetchone()
            cur.execute(
                "UPDATE support_tickets SET status = %s, version = version + 1 WHERE id = %s RETURNING *",
                (new_status, ticket_id),
            )
            upd_ticket = cur.fetchone()
        return 200, {"account": upd_acc, "ticket": upd_ticket}

    return with_idempotent_tx(req, "/ticketadjustment", body, tx)
