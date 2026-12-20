from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import domain, dstr, from_account, from_escrow, to_account, to_actor, to_escrow, unwrap_outcome
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row
from app.core.tx import lock_accounts, run_idempotent_tx

router = APIRouter()


@router.get("/getescrow")
def get_escrow(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    esc_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM escrows WHERE id = %s AND tenant_id = %s LIMIT 1",
                (esc_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.post("/lockescrow")
async def lock_escrow(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    esc_id = req_uuid(body.get("escrow_id"), "escrow_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount")

    def _op(cur):
        locked = lock_accounts(cur, [acc_id])
        acc = locked.get(acc_id)
        if acc is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(domain().LockEscrow(to_actor(actor), to_account(acc), dstr(esc_id), amount))
        new_acc = from_account(pair.fst)
        esc = from_escrow(pair.snd)
        cur.execute(
            "UPDATE accounts SET escrow_locked = %s WHERE id = %s",
            (new_acc["escrow_locked"], acc_id),
        )
        cur.execute(
            """
            INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (esc["id"], esc["tenant_id"], esc["account_id"], esc["amount"], esc["status"], esc["disputed"]),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/lockescrow", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/opendispute")
async def open_dispute(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    esc_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def _op(cur):
        cur.execute("SELECT * FROM escrows WHERE id = %s FOR UPDATE", (esc_id,))
        esc = cur.fetchone()
        if esc is None:
            raise HttpError(404, "escrow not found")
        new_esc = from_escrow(unwrap_outcome(domain().OpenDispute(to_actor(actor), to_escrow(esc))))
        cur.execute(
            "UPDATE escrows SET disputed = %s WHERE id = %s RETURNING *",
            (new_esc["disputed"], esc_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/opendispute", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/settleescrow")
async def settle_escrow(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    esc_id = req_uuid(body.get("escrow_id"), "escrow_id")
    ben_id = req_uuid(body.get("beneficiary_id"), "beneficiary_id")
    payout_amount = req_int(body.get("payout_amount"), "payout_amount")

    def _op(cur):
        cur.execute("SELECT * FROM escrows WHERE id = %s FOR UPDATE", (esc_id,))
        esc = cur.fetchone()
        if esc is None:
            raise HttpError(404, "escrow not found")
        owner_id = str(esc["account_id"])
        locked = lock_accounts(cur, [owner_id, ben_id])
        owner = locked.get(owner_id)
        ben = locked.get(ben_id)
        if owner is None or ben is None:
            raise HttpError(404, "account not found")
        tri = unwrap_outcome(
            domain().SettleEscrow(to_actor(actor), to_escrow(esc), to_account(owner), to_account(ben), payout_amount)
        )
        new_owner = from_account(tri.fst)
        new_ben = from_account(tri.snd)
        new_esc = from_escrow(tri.trd)
        cur.execute(
            "UPDATE accounts SET balance = %s, daily_outflow = %s, escrow_locked = %s WHERE id = %s",
            (new_owner["balance"], new_owner["daily_outflow"], new_owner["escrow_locked"], owner_id),
        )
        cur.execute(
            "UPDATE accounts SET balance = %s WHERE id = %s",
            (new_ben["balance"], ben_id),
        )
        cur.execute(
            "UPDATE escrows SET status = %s WHERE id = %s RETURNING *",
            (new_esc["status"], esc_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/settleescrow", request_id, {"actor": actor.__dict__, "body": body}, _op)
