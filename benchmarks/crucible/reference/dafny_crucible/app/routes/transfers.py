from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import domain, from_account, to_account, to_actor, unwrap_outcome
from app.core.infra import HttpError, get_actor, parse_json_object, req_int, req_uuid, serialize_row
from app.core.tx import lock_accounts, run_idempotent_tx

router = APIRouter()


@router.post("/directtransfer")
async def direct_transfer(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    from_id = req_uuid(body.get("from_id"), "from_id")
    to_id = req_uuid(body.get("to_id"), "to_id")
    amount = req_int(body.get("amount"), "amount")

    def _op(cur):
        locked = lock_accounts(cur, [from_id, to_id])
        src = locked.get(from_id)
        dst = locked.get(to_id)
        if src is None or dst is None:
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
        return serialize_row(src_out)

    return run_idempotent_tx("/directtransfer", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/chargefee")
async def charge_fee(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    fee_acc_id = req_uuid(body.get("fee_account_id"), "fee_account_id")
    base_amount = req_int(body.get("base_amount"), "base_amount")
    fee_bps = req_int(body.get("fee_bps"), "fee_bps")

    def _op(cur):
        locked = lock_accounts(cur, [acc_id, fee_acc_id])
        acc = locked.get(acc_id)
        fee_acc = locked.get(fee_acc_id)
        if acc is None or fee_acc is None:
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
        return serialize_row(acc_out)

    return run_idempotent_tx("/chargefee", request_id, {"actor": actor.__dict__, "body": body}, _op)
