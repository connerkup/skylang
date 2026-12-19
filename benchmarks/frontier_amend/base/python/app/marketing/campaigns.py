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


@router.post("/fundcampaign")
async def fund_campaign(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    campaign_id = req_uuid(body.get("campaign_id"), "campaign_id")
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=50_000_000)
    if not isinstance(body.get("apply_ops_fee"), bool):
        raise HttpError(400, "apply_ops_fee must be a boolean")
    apply_ops_fee = body["apply_ops_fee"]

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM promo_campaigns WHERE id = %s FOR UPDATE", (campaign_id,))
            camp = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
            acc = cur.fetchone()
        if camp is None:
            raise HttpError(404, "campaign not found")
        if str(camp["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if camp["status"] != "Active":
            raise HttpError(409, "campaign is not Active")
        if acc is None:
            raise HttpError(404, "account not found")
        if str(acc["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        fee = 250 if apply_ops_fee else 0
        total = amount + fee
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if total >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if acc["balance"] - total < acc["reserve_floor"]:
            raise HttpError(409, "balance would drop below reserve_floor")
        if acc["daily_outflow"] + total > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        if camp["budget"] + amount > 100_000_000:
            raise HttpError(409, "campaign budget exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (acc["balance"] - total, acc["daily_outflow"] + total, account_id),
            )
            upd_acc = cur.fetchone()
            cur.execute(
                "UPDATE promo_campaigns SET budget = %s, version = version + 1 WHERE id = %s RETURNING *",
                (camp["budget"] + amount, campaign_id),
            )
            upd_camp = cur.fetchone()
        return 200, {"account": upd_acc, "campaign": upd_camp}

    return with_idempotent_tx(req, "/fundcampaign", body, tx)
