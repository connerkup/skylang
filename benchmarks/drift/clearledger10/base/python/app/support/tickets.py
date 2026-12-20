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
