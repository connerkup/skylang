"""Lease routes: allocatelease, resizelease, releaselease, getlease."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from .infra import HttpError, Operator, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/allocatelease")
async def allocate_lease(req: Request, actor: Operator = Depends(get_actor)):
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "BAD_REQUEST_ID")
    lease_id = req_uuid(body.get("lease_id"), "BAD_LEASE_ID")
    pool_id = req_uuid(body.get("pool_id"), "BAD_POOL_ID")
    holder_id = req_uuid(body.get("holder_id"), "BAD_HOLDER_ID")
    units = req_int(body.get("units"), 1, 100_000_000, "BAD_UNITS")

    def _tx(cur):
        cur.execute("SELECT * FROM pools WHERE id = %s FOR UPDATE", (pool_id,))
        pool = cur.fetchone()
        if pool is None:
            raise HttpError(404, "POOL_NOT_FOUND")
        if str(pool["org_id"]) != actor.org_id:
            raise HttpError(403, "FORBIDDEN")
        if pool["status"] != "Open":
            raise HttpError(409, "POOL_DRAINING")
        if pool["reserved"] + units > pool["capacity"] - pool["min_buffer"]:
            raise HttpError(409, "CAPACITY_EXCEEDED")
        cur.execute("UPDATE pools SET reserved = reserved + %s WHERE id = %s", (units, pool_id))
        cur.execute(
            """
            INSERT INTO leases (id, org_id, pool_id, holder_id, units, status)
            VALUES (%s, %s, %s, %s, %s, 'Active')
            """,
            (lease_id, actor.org_id, pool_id, holder_id, units),
        )
        return {"ok": True, "lease_id": lease_id}

    status, payload = with_idempotent_tx(req.app.state.pool, "/allocatelease", request_id, actor, body, _tx)
    return JSONResponse(status_code=status, content=payload)


@router.post("/resizelease")
async def resize_lease(req: Request, actor: Operator = Depends(get_actor)):
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "BAD_REQUEST_ID")
    lease_id = req_uuid(body.get("lease_id"), "BAD_LEASE_ID")
    new_units = req_int(body.get("new_units"), 1, 100_000_000, "BAD_UNITS")

    def _tx(cur):
        cur.execute("SELECT * FROM leases WHERE id = %s FOR UPDATE", (lease_id,))
        lease = cur.fetchone()
        if lease is None:
            raise HttpError(404, "LEASE_NOT_FOUND")
        if str(lease["org_id"]) != actor.org_id:
            raise HttpError(403, "FORBIDDEN")
        if actor.id != str(lease["holder_id"]) and actor.role not in ("Steward", "Admin"):
            raise HttpError(403, "FORBIDDEN")
        if lease["status"] != "Active":
            raise HttpError(409, "LEASE_RELEASED")
        cur.execute("SELECT * FROM pools WHERE id = %s FOR UPDATE", (lease["pool_id"],))
        pool = cur.fetchone()
        delta = new_units - int(lease["units"])
        if delta > 0:
            if pool["status"] != "Open":
                raise HttpError(409, "POOL_DRAINING")
            if pool["reserved"] + delta > pool["capacity"] - pool["min_buffer"]:
                raise HttpError(409, "CAPACITY_EXCEEDED")
        cur.execute("UPDATE pools SET reserved = reserved + %s WHERE id = %s", (delta, pool["id"]))
        cur.execute("UPDATE leases SET units = %s WHERE id = %s", (new_units, lease_id))
        return {"ok": True}

    status, payload = with_idempotent_tx(req.app.state.pool, "/resizelease", request_id, actor, body, _tx)
    return JSONResponse(status_code=status, content=payload)


@router.post("/releaselease")
async def release_lease(req: Request, actor: Operator = Depends(get_actor)):
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "BAD_REQUEST_ID")
    lease_id = req_uuid(body.get("lease_id"), "BAD_LEASE_ID")

    def _tx(cur):
        cur.execute("SELECT * FROM leases WHERE id = %s FOR UPDATE", (lease_id,))
        lease = cur.fetchone()
        if lease is None:
            raise HttpError(404, "LEASE_NOT_FOUND")
        if str(lease["org_id"]) != actor.org_id:
            raise HttpError(403, "FORBIDDEN")
        if actor.id != str(lease["holder_id"]) and actor.role not in ("Steward", "Admin"):
            raise HttpError(403, "FORBIDDEN")
        if lease["status"] != "Active":
            raise HttpError(409, "ALREADY_RELEASED")
        cur.execute("SELECT * FROM pools WHERE id = %s FOR UPDATE", (lease["pool_id"],))
        pool = cur.fetchone()
        cur.execute("UPDATE pools SET reserved = reserved - %s WHERE id = %s", (int(lease["units"]), pool["id"]))
        cur.execute("UPDATE leases SET units = 0, status = 'Released' WHERE id = %s", (lease_id,))
        return {"ok": True}

    status, payload = with_idempotent_tx(req.app.state.pool, "/releaselease", request_id, actor, body, _tx)
    return JSONResponse(status_code=status, content=payload)


@router.get("/getlease")
def get_lease(req: Request, lease_id: str = Query(...), actor: Operator = Depends(get_actor)):
    lid = req_uuid(lease_id, "BAD_LEASE_ID")
    with db_conn(req.app.state.pool) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM leases WHERE id = %s AND org_id = %s", (lid, actor.org_id))
            rows = cur.fetchall()
            return [
                {
                    "id": str(r["id"]),
                    "org_id": str(r["org_id"]),
                    "pool_id": str(r["pool_id"]),
                    "holder_id": str(r["holder_id"]),
                    "units": int(r["units"]),
                    "status": r["status"],
                }
                for r in rows
            ]
