"""Pool routes: createpool, drainpool, getpool."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from .infra import HttpError, Operator, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/createpool")
async def create_pool(req: Request, actor: Operator = Depends(get_actor)):
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "BAD_REQUEST_ID")
    pool_id = req_uuid(body.get("pool_id"), "BAD_POOL_ID")
    capacity = req_int(body.get("capacity"), 1, 100_000_000, "BAD_CAPACITY")
    min_buffer = req_int(body.get("min_buffer"), 0, capacity, "BAD_MIN_BUFFER")
    if actor.role != "Admin":
        raise HttpError(403, "ADMIN_ONLY")

    def _tx(cur):
        cur.execute(
            """
            INSERT INTO pools (id, org_id, capacity, reserved, min_buffer, status)
            VALUES (%s, %s, %s, 0, %s, 'Open')
            """,
            (pool_id, actor.org_id, capacity, min_buffer),
        )
        return {"ok": True, "pool_id": pool_id}

    status, payload = with_idempotent_tx(req.app.state.pool, "/createpool", request_id, actor, body, _tx)
    return JSONResponse(status_code=status, content=payload)


@router.post("/drainpool")
async def drain_pool(req: Request, actor: Operator = Depends(get_actor)):
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "BAD_REQUEST_ID")
    pool_id = req_uuid(body.get("pool_id"), "BAD_POOL_ID")
    if actor.role != "Admin":
        raise HttpError(403, "ADMIN_ONLY")

    def _tx(cur):
        cur.execute("SELECT * FROM pools WHERE id = %s FOR UPDATE", (pool_id,))
        pool = cur.fetchone()
        if pool is None:
            raise HttpError(404, "NOT_FOUND")
        if str(pool["org_id"]) != actor.org_id:
            raise HttpError(403, "FORBIDDEN")
        if pool["status"] != "Open":
            raise HttpError(409, "ALREADY_DRAINING")
        cur.execute("UPDATE pools SET status = 'Draining' WHERE id = %s", (pool_id,))
        return {"ok": True}

    status, payload = with_idempotent_tx(req.app.state.pool, "/drainpool", request_id, actor, body, _tx)
    return JSONResponse(status_code=status, content=payload)


@router.get("/getpool")
def get_pool(req: Request, pool_id: str = Query(...), actor: Operator = Depends(get_actor)):
    pid = req_uuid(pool_id, "BAD_POOL_ID")
    with db_conn(req.app.state.pool) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM pools WHERE id = %s AND org_id = %s", (pid, actor.org_id))
            rows = cur.fetchall()
            return [
                {
                    "id": str(r["id"]),
                    "org_id": str(r["org_id"]),
                    "capacity": int(r["capacity"]),
                    "reserved": int(r["reserved"]),
                    "min_buffer": int(r["min_buffer"]),
                    "status": r["status"],
                }
                for r in rows
            ]
