from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row, HttpError

router = APIRouter()


@router.get("/getaccount")
def get_account(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    acc_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM accounts WHERE id = %s AND tenant_id = %s LIMIT 1",
                (acc_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.post("/createaccount")
async def create_account(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    initial_balance = req_int(body.get("initial_balance"), "initial_balance", min_value=0, max_value=2_000_000_000)
    initial_max_outflow = req_int(body.get("initial_max_outflow"), "initial_max_outflow", min_value=0, max_value=1_000_000_000)
    tier = body.get("tier")
    if tier not in ("Standard", "Growth", "Enterprise"):
        raise HttpError(400, "invalid tier")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO accounts (
                    id, tenant_id, status, tier, balance, reserve_floor, collateral_pledged,
                    escrow_locked, payout_hold, credit_drawn, daily_outflow, max_daily_outflow, override_cap
                ) VALUES (%s, %s, 'Active', %s, %s, 0, 0, 0, 0, 0, 0, %s, NULL)
                RETURNING *
                """,
                (acc_id, actor.tenant_id, tier, initial_balance, initial_max_outflow),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/topupaccount")
async def topup_account(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=500_000_000)

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (acc_id,))
            acc = cur.fetchone()
            if not acc:
                raise HttpError(404, "account not found")
            if str(acc["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if acc["status"] == "Frozen":
                raise HttpError(409, "account is Frozen")
            if acc["balance"] + amount > 2_000_000_000:
                raise HttpError(400, "balance ceiling exceeded")
            cur.execute(
                "UPDATE accounts SET balance = %s WHERE id = %s RETURNING *",
                (acc["balance"] + amount, acc_id),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)
