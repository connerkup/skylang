from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/splitpayment")
async def split_payment(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    from_id = req_uuid(body.get("from_account_id"), "from_account_id")
    mer_id = req_uuid(body.get("merchant_account_id"), "merchant_account_id")
    tre_id = req_uuid(body.get("treasury_account_id"), "treasury_account_id")
    merchant_amount = req_int(body.get("merchant_amount"), "merchant_amount", min_value=1, max_value=50_000_000)
    platform_fee = req_int(body.get("platform_fee"), "platform_fee", min_value=1, max_value=50_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if len({from_id, mer_id, tre_id}) != 3:
            raise HttpError(400, "accounts must be distinct")
        ordered = sorted([from_id, mer_id, tre_id])
        rows: dict[str, dict[str, Any]] = {}
        with conn.cursor() as cur:
            for aid in ordered:
                cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (aid,))
                row = cur.fetchone()
                if row is None:
                    raise HttpError(404, "account not found")
                if str(row["tenant_id"]) != actor.tenant_id:
                    raise HttpError(403, "cross-tenant access denied")
                if row["status"] == "Frozen":
                    raise HttpError(409, "account is Frozen")
                rows[aid] = row
        src, mer, tre = rows[from_id], rows[mer_id], rows[tre_id]
        total = merchant_amount + platform_fee
        if src["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if total >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if src["balance"] - total < src["reserve_floor"]:
            raise HttpError(409, "balance would drop below reserve_floor")
        if src["daily_outflow"] + total > src["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        if mer["balance"] + merchant_amount > 100_000_000 or tre["balance"] + platform_fee > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (src["balance"] - total, src["daily_outflow"] + total, from_id),
            )
            u_src = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s, version = version + 1 WHERE id = %s RETURNING *",
                (mer["balance"] + merchant_amount, mer_id),
            )
            u_mer = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s, version = version + 1 WHERE id = %s RETURNING *",
                (tre["balance"] + platform_fee, tre_id),
            )
            u_tre = cur.fetchone()
        return 200, {"from_account": u_src, "merchant_account": u_mer, "treasury_account": u_tre}

    return with_idempotent_tx(req, "/splitpayment", body, tx)
