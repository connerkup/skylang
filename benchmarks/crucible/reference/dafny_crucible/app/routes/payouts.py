from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import (
    domain,
    dstr,
    from_account,
    from_payout,
    to_account,
    to_actor,
    to_payout,
    unwrap_outcome,
)
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_bool, req_int, req_uuid, serialize_row
from app.core.tx import lock_accounts, run_idempotent_tx

router = APIRouter()


@router.get("/getpayout")
def get_payout(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    pay_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM payout_requests WHERE id = %s AND tenant_id = %s LIMIT 1",
                (pay_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.post("/initiatepayout")
async def initiate_payout(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    pay_id = req_uuid(body.get("payout_id"), "payout_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    ben_id = req_uuid(body.get("beneficiary_id"), "beneficiary_id")
    amount = req_int(body.get("amount"), "amount")
    expedited = req_bool(body.get("expedited"), "expedited")

    def _op(cur):
        locked = lock_accounts(cur, [acc_id, ben_id])
        acc = locked.get(acc_id)
        ben = locked.get(ben_id)
        if acc is None or ben is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(
            domain().InitiatePayout(to_actor(actor), to_account(acc), to_account(ben), dstr(pay_id), amount, expedited)
        )
        new_acc = from_account(pair.fst)
        pay = from_payout(pair.snd)
        cur.execute(
            "UPDATE accounts SET balance = %s, daily_outflow = %s, payout_hold = %s WHERE id = %s",
            (new_acc["balance"], new_acc["daily_outflow"], new_acc["payout_hold"], acc_id),
        )
        cur.execute(
            """
            INSERT INTO payout_requests (
                id, tenant_id, account_id, beneficiary_id, initiator_id,
                amount, fee_charged, expedited, under_review, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                pay["id"], pay["tenant_id"], pay["account_id"], pay["beneficiary_id"], pay["initiator_id"],
                pay["amount"], pay["fee_charged"], pay["expedited"], pay["under_review"], pay["status"],
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/initiatepayout", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/flagpayoutreview")
async def flag_payout_review(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    pay_id = req_uuid(body.get("payout_id"), "payout_id")

    def _op(cur):
        cur.execute("SELECT * FROM payout_requests WHERE id = %s FOR UPDATE", (pay_id,))
        pay = cur.fetchone()
        if pay is None:
            raise HttpError(404, "payout not found")
        new_pay = from_payout(unwrap_outcome(domain().FlagPayoutReview(to_actor(actor), to_payout(pay))))
        cur.execute(
            "UPDATE payout_requests SET under_review = %s WHERE id = %s RETURNING *",
            (new_pay["under_review"], pay_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/flagpayoutreview", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/approvepayout")
async def approve_payout(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    pay_id = req_uuid(body.get("payout_id"), "payout_id")

    def _op(cur):
        cur.execute("SELECT * FROM payout_requests WHERE id = %s FOR UPDATE", (pay_id,))
        pay = cur.fetchone()
        if pay is None:
            raise HttpError(404, "payout not found")
        owner_id = str(pay["account_id"])
        ben_id = str(pay["beneficiary_id"])
        locked = lock_accounts(cur, [owner_id, ben_id])
        owner = locked.get(owner_id)
        ben = locked.get(ben_id)
        if owner is None or ben is None:
            raise HttpError(404, "account not found")
        tri = unwrap_outcome(domain().ApprovePayout(to_actor(actor), to_payout(pay), to_account(owner), to_account(ben)))
        new_owner = from_account(tri.fst)
        new_ben = from_account(tri.snd)
        new_pay = from_payout(tri.trd)
        cur.execute(
            "UPDATE accounts SET payout_hold = %s WHERE id = %s",
            (new_owner["payout_hold"], owner_id),
        )
        cur.execute(
            "UPDATE accounts SET balance = %s WHERE id = %s",
            (new_ben["balance"], ben_id),
        )
        cur.execute(
            "UPDATE payout_requests SET status = %s WHERE id = %s RETURNING *",
            (new_pay["status"], pay_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/approvepayout", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/voidpayout")
async def void_payout(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    pay_id = req_uuid(body.get("payout_id"), "payout_id")

    def _op(cur):
        cur.execute("SELECT * FROM payout_requests WHERE id = %s FOR UPDATE", (pay_id,))
        pay = cur.fetchone()
        if pay is None:
            raise HttpError(404, "payout not found")
        owner_id = str(pay["account_id"])
        locked = lock_accounts(cur, [owner_id])
        owner = locked.get(owner_id)
        if owner is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(domain().VoidPayout(to_actor(actor), to_payout(pay), to_account(owner)))
        new_owner = from_account(pair.fst)
        new_pay = from_payout(pair.snd)
        cur.execute(
            "UPDATE accounts SET payout_hold = %s, balance = %s WHERE id = %s",
            (new_owner["payout_hold"], new_owner["balance"], owner_id),
        )
        cur.execute(
            "UPDATE payout_requests SET status = %s WHERE id = %s RETURNING *",
            (new_pay["status"], pay_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/voidpayout", request_id, {"actor": actor.__dict__, "body": body}, _op)
