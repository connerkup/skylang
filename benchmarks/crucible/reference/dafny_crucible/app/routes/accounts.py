from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import domain, dstr, from_account, to_account, to_actor, to_tier, unwrap_outcome
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row
from app.core.tx import lock_accounts, run_idempotent_tx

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
    request_id = req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    initial_balance = req_int(body.get("initial_balance"), "initial_balance")
    initial_max_outflow = req_int(body.get("initial_max_outflow"), "initial_max_outflow")
    tier = body.get("tier")
    if not isinstance(tier, str):
        raise HttpError(400, "invalid tier")
    tier_d = to_tier(tier)

    def _op(cur):
        a = from_account(
            unwrap_outcome(domain().CreateAccount(to_actor(actor), dstr(acc_id), initial_balance, initial_max_outflow, tier_d))
        )
        cur.execute(
            """
            INSERT INTO accounts (
                id, tenant_id, status, tier, balance, reserve_floor, collateral_pledged,
                escrow_locked, payout_hold, credit_drawn, daily_outflow, max_daily_outflow, override_cap
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                a["id"], a["tenant_id"], a["status"], a["tier"], a["balance"],
                a["reserve_floor"], a["collateral_pledged"], a["escrow_locked"],
                a["payout_hold"], a["credit_drawn"], a["daily_outflow"],
                a["max_daily_outflow"], a["override_cap"],
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/createaccount", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/topupaccount")
async def topup_account(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount")

    def _op(cur):
        locked = lock_accounts(cur, [acc_id])
        acc = locked.get(acc_id)
        if acc is None:
            raise HttpError(404, "account not found")
        new_acc = from_account(unwrap_outcome(domain().TopUpAccount(to_actor(actor), to_account(acc), amount)))
        cur.execute(
            "UPDATE accounts SET balance = %s WHERE id = %s RETURNING *",
            (new_acc["balance"], acc_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/topupaccount", request_id, {"actor": actor.__dict__, "body": body}, _op)
