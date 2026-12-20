from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/sweepidle")
async def sweep_idle(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    from_id = req_uuid(body.get("from_account_id"), "from_account_id")
    to_id = req_uuid(body.get("to_account_id"), "to_account_id")
    target_balance = req_int(body.get("target_balance"), "target_balance", min_value=0, max_value=100_000_000)
    sweep_fee = req_int(body.get("sweep_fee"), "sweep_fee", min_value=0, max_value=50_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        if from_id == to_id:
            raise HttpError(400, "accounts must be distinct")
        rows: dict[str, dict[str, Any]] = {}
        with conn.cursor() as cur:
            for aid in sorted([from_id, to_id]):
                cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (aid,))
                row = cur.fetchone()
                if row is None:
                    raise HttpError(404, "account not found")
                if str(row["tenant_id"]) != actor.tenant_id:
                    raise HttpError(403, "cross-tenant access denied")
                if row["status"] == "Frozen":
                    raise HttpError(409, "account is Frozen")
                rows[aid] = row
        src, dst = rows[from_id], rows[to_id]
        if src["balance"] <= target_balance:
            raise HttpError(409, "nothing to sweep")
        swept = src["balance"] - target_balance
        if swept < sweep_fee:
            raise HttpError(409, "sweep_fee exceeds swept amount")
        credited = swept - sweep_fee
        if src["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if swept >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if target_balance < src["reserve_floor"]:
            raise HttpError(409, "target_balance below reserve_floor")
        if src["daily_outflow"] + swept > src["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        if dst["balance"] + credited > 100_000_000:
            raise HttpError(409, "destination balance exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (target_balance, src["daily_outflow"] + swept, from_id),
            )
            u_src = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s, version = version + 1 WHERE id = %s RETURNING *",
                (dst["balance"] + credited, to_id),
            )
            u_dst = cur.fetchone()
        return 200, {"from_account": u_src, "to_account": u_dst}

    return with_idempotent_tx(req, "/sweepidle", body, tx)
