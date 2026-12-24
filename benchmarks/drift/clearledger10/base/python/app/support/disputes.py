from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.escrow import load_escrow
from ..core.infra import HttpError, parse_json_object, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/opendispute")
async def open_dispute(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow is not Held")
        if esc["disputed"]:
            raise HttpError(409, "escrow already disputed")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE escrows SET disputed = TRUE, version = version + 1 WHERE id = %s RETURNING *",
                (escrow_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/opendispute", body, tx)


@router.post("/resolvedispute")
async def resolve_dispute(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin role required")
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow is not Held")
        if not esc["disputed"]:
            raise HttpError(409, "escrow is not disputed")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE escrows SET disputed = FALSE, version = version + 1 WHERE id = %s RETURNING *",
                (escrow_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/resolvedispute", body, tx)
