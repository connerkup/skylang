from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/addauditnote")
async def add_audit_note(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("note_id")
    note_id = req_uuid(raw_id, "note_id") if raw_id is not None else str(uuid.uuid4())
    severity = req_int(body.get("severity"), "severity", min_value=1, max_value=5)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_notes (id, tenant_id, severity, version)
                VALUES (%s, %s, %s, 1)
                RETURNING *
                """,
                (note_id, actor.tenant_id, severity),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/addauditnote", body, tx)


@router.get("/getauditnote")
async def get_audit_note(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    note_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM audit_notes WHERE id = %s", (note_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])
