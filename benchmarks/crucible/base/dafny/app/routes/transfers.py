from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import domain, from_account, to_account, to_actor, unwrap_outcome
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row

router = APIRouter()


@router.post("/directtransfer")
async def direct_transfer(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    from_id = req_uuid(body.get("from_id"), "from_id")
    to_id = req_uuid(body.get("to_id"), "to_id")
    amount = req_int(body.get("amount"), "amount")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (from_id,))
            src = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s", (to_id,))
            dst = cur.fetchone()
            if not src or not dst:
                raise HttpError(404, "account not found")
            pair = unwrap_outcome(domain().DirectTransfer(to_actor(actor), to_account(src), to_account(dst), amount))
            new_src = from_account(pair.fst)
            new_dst = from_account(pair.snd)
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s WHERE id = %s RETURNING *",
                (new_src["balance"], new_src["daily_outflow"], from_id),
            )
            src_out = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s WHERE id = %s",
                (new_dst["balance"], to_id),
            )
        conn.commit()
    return serialize_row(src_out)


@router.post("/chargefee")
async def charge_fee(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    fee_acc_id = req_uuid(body.get("fee_account_id"), "fee_account_id")
    base_amount = req_int(body.get("base_amount"), "base_amount")
    fee_bps = req_int(body.get("fee_bps"), "fee_bps")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (acc_id,))
            acc = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s", (fee_acc_id,))
            fee_acc = cur.fetchone()
            if not acc or not fee_acc:
                raise HttpError(404, "account not found")
            pair = unwrap_outcome(
                domain().ChargeFee(to_actor(actor), to_account(acc), to_account(fee_acc), base_amount, fee_bps)
            )
            new_acc = from_account(pair.fst)
            new_fee_acc = from_account(pair.snd)
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s WHERE id = %s RETURNING *",
                (new_acc["balance"], new_acc["daily_outflow"], acc_id),
            )
            acc_out = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s WHERE id = %s",
                (new_fee_acc["balance"], fee_acc_id),
            )
        conn.commit()
    return serialize_row(acc_out)
