from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/registerwebhook")
async def register_webhook(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("webhook_id")
    webhook_id = req_uuid(raw_id, "webhook_id") if raw_id is not None else str(uuid.uuid4())
    retries = req_int(body.get("retries"), "retries", min_value=0, max_value=10)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO webhooks (id, tenant_id, retries, status, version)
                VALUES (%s, %s, %s, 'Enabled', 1)
                RETURNING *
                """,
                (webhook_id, actor.tenant_id, retries),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/registerwebhook", body, tx)


@router.post("/disablewebhook")
async def disable_webhook(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    webhook_id = req_uuid(body.get("webhook_id"), "webhook_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM webhooks WHERE id = %s FOR UPDATE", (webhook_id,))
            row = cur.fetchone()
        if row is None:
            raise HttpError(404, "webhook not found")
        if str(row["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if row["status"] != "Enabled":
            raise HttpError(409, "webhook already Disabled")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE webhooks SET status = 'Disabled', version = version + 1 WHERE id = %s RETURNING *",
                (webhook_id,),
            )
            updated = cur.fetchone()
        return 200, updated

    return with_idempotent_tx(req, "/disablewebhook", body, tx)


@router.get("/getwebhook")
async def get_webhook(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    webhook_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM webhooks WHERE id = %s", (webhook_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])
