from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/createcampaign")
async def create_campaign(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("campaign_id")
    campaign_id = req_uuid(raw_id, "campaign_id") if raw_id is not None else str(uuid.uuid4())
    budget = req_int(body.get("budget"), "budget", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO promo_campaigns (id, tenant_id, budget, status, version)
                VALUES (%s, %s, %s, 'Active', 1)
                RETURNING *
                """,
                (campaign_id, actor.tenant_id, budget),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/createcampaign", body, tx)


@router.post("/pausecampaign")
async def pause_campaign(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    campaign_id = req_uuid(body.get("campaign_id"), "campaign_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM promo_campaigns WHERE id = %s FOR UPDATE", (campaign_id,))
            row = cur.fetchone()
        if row is None:
            raise HttpError(404, "campaign not found")
        if str(row["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if row["status"] != "Active":
            raise HttpError(409, "campaign already Paused")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE promo_campaigns SET status = 'Paused', version = version + 1 WHERE id = %s RETURNING *",
                (campaign_id,),
            )
            updated = cur.fetchone()
        return 200, updated

    return with_idempotent_tx(req, "/pausecampaign", body, tx)


@router.get("/getcampaign")
async def get_campaign(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    campaign_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM promo_campaigns WHERE id = %s", (campaign_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])
