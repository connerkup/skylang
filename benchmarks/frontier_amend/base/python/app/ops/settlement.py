from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/expresssettle")
async def express_settle(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")
    ben_id = req_uuid(body.get("beneficiary_account_id"), "beneficiary_account_id")
    fee = req_int(body.get("fee"), "fee", min_value=0, max_value=50_000_000)
    if not isinstance(body.get("waive_fee"), bool):
        raise HttpError(400, "waive_fee must be a boolean")
    waive_fee = body["waive_fee"]
    if not waive_fee and fee < 1:
        raise HttpError(400, "fee must be >= 1 when waive_fee is false")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM escrows WHERE id = %s FOR UPDATE", (escrow_id,))
            esc = cur.fetchone()
        if esc is None:
            raise HttpError(404, "escrow not found")
        if str(esc["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if esc["status"] != "Held":
            raise HttpError(409, "escrow is not Held")
        if esc["disputed"] and actor.role != "Admin":
            raise HttpError(403, "disputed escrow requires Admin")
        src_id = str(esc["account_id"])
        if src_id == ben_id:
            raise HttpError(400, "beneficiary_account_id must differ from escrow account_id")
        rows: dict[str, dict[str, Any]] = {}
        with conn.cursor() as cur:
            for aid in sorted([src_id, ben_id]):
                cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (aid,))
                row = cur.fetchone()
                if row is None:
                    raise HttpError(404, "account not found")
                if str(row["tenant_id"]) != actor.tenant_id:
                    raise HttpError(403, "cross-tenant access denied")
                if row["status"] == "Frozen":
                    raise HttpError(409, "account is Frozen")
                rows[aid] = row
        src, ben = rows[src_id], rows[ben_id]
        if src["escrow_locked"] < esc["amount"]:
            raise HttpError(409, "insufficient escrow_locked")
        if ben["balance"] + esc["amount"] > 100_000_000:
            raise HttpError(409, "beneficiary balance exceeds ceiling")
        eff_fee = 0 if waive_fee else fee
        if eff_fee > 0:
            if src["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Restricted account requires Admin")
            if eff_fee >= 5000 and actor.role != "Admin":
                raise HttpError(403, "Admin role required for outflows >= 5000")
            if src["balance"] - eff_fee < src["reserve_floor"]:
                raise HttpError(409, "balance would drop below reserve_floor")
            if src["daily_outflow"] + eff_fee > src["max_daily_outflow"]:
                raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET escrow_locked = %s, balance = %s, daily_outflow = %s, version = version + 1
                WHERE id = %s RETURNING *
                """,
                (src["escrow_locked"] - esc["amount"], src["balance"] - eff_fee, src["daily_outflow"] + eff_fee, src_id),
            )
            u_src = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s, version = version + 1 WHERE id = %s RETURNING *",
                (ben["balance"] + esc["amount"], ben_id),
            )
            u_ben = cur.fetchone()
            cur.execute(
                "UPDATE escrows SET status = 'Released', version = version + 1 WHERE id = %s RETURNING *",
                (escrow_id,),
            )
            u_esc = cur.fetchone()
        return 200, {"escrow": u_esc, "source_account": u_src, "beneficiary_account": u_ben}

    return with_idempotent_tx(req, "/expresssettle", body, tx)
