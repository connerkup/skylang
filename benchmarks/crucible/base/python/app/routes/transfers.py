from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row

router = APIRouter()


def _dual_control_limit(role: str, tier: str) -> int | None:
    if role == "Admin":
        return None
    if role == "Operator":
        return 100_000
    return 1_500_000 if tier == "Enterprise" else 500_000


@router.post("/directtransfer")
async def direct_transfer(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    from_id = req_uuid(body.get("from_id"), "from_id")
    to_id = req_uuid(body.get("to_id"), "to_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=500_000_000)
    if from_id == to_id:
        raise HttpError(400, "cannot transfer to self")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (from_id,))
            src = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s", (to_id,))
            dst = cur.fetchone()
            if not src or not dst:
                raise HttpError(404, "account not found")
            if str(src["tenant_id"]) != actor.tenant_id or str(dst["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if src["status"] == "Frozen" or dst["status"] == "Frozen":
                raise HttpError(409, "account is Frozen")
            if src["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Admin required for Restricted debit")
            lim = _dual_control_limit(actor.role, src["tier"])
            if lim is not None and amount >= lim:
                raise HttpError(403, "dual control limit exceeded")
            if amount > src["balance"] - src["reserve_floor"]:
                raise HttpError(409, "insufficient funds above reserve floor")
            next_out = src["daily_outflow"] + amount
            if next_out > 500_000_000:
                raise HttpError(409, "outflow ceiling exceeded")
            cap = src["override_cap"] if src["override_cap"] is not None else src["max_daily_outflow"]
            exp_v1 = next_out + src["escrow_locked"]
            if exp_v1 > cap or (src["status"] == "Restricted" and exp_v1 > src["max_daily_outflow"]):
                raise HttpError(409, "exposure cap exceeded")
            if dst["balance"] + amount > 2_000_000_000:
                raise HttpError(409, "balance ceiling exceeded")

            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s WHERE id = %s RETURNING *",
                (src["balance"] - amount, next_out, from_id),
            )
            src_out = cur.fetchone()
            cur.execute(
                "UPDATE accounts SET balance = %s WHERE id = %s RETURNING *",
                (dst["balance"] + amount, to_id),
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
    base_amount = req_int(body.get("base_amount"), "base_amount", min_value=1, max_value=500_000_000)
    fee_bps = req_int(body.get("fee_bps"), "fee_bps")
    if fee_bps not in (50, 150, 275):
        raise HttpError(400, "invalid fee_bps")
    if acc_id == fee_acc_id:
        raise HttpError(400, "alias error")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (acc_id,))
            acc = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s", (fee_acc_id,))
            fee_acc = cur.fetchone()
            if not acc or not fee_acc:
                raise HttpError(404, "account not found")
            if str(acc["tenant_id"]) != actor.tenant_id or str(fee_acc["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if acc["status"] == "Frozen" or fee_acc["status"] == "Frozen":
                raise HttpError(409, "account is Frozen")

            fee = (base_amount * fee_bps) // 10000
            if fee > 0:
                if acc["status"] == "Restricted" and actor.role != "Admin":
                    raise HttpError(403, "Admin required for Restricted debit")
                lim = _dual_control_limit(actor.role, acc["tier"])
                if lim is not None and fee >= lim:
                    raise HttpError(403, "dual control limit exceeded")
                if fee > acc["balance"] - acc["reserve_floor"]:
                    raise HttpError(409, "insufficient funds above reserve floor")
                next_out = acc["daily_outflow"] + fee
                cap = acc["override_cap"] if acc["override_cap"] is not None else acc["max_daily_outflow"]
                exp_v1 = next_out + acc["escrow_locked"]
                if exp_v1 > cap or (acc["status"] == "Restricted" and exp_v1 > acc["max_daily_outflow"]):
                    raise HttpError(409, "exposure cap exceeded")
                if fee_acc["balance"] + fee > 2_000_000_000:
                    raise HttpError(409, "balance ceiling exceeded")
                cur.execute(
                    "UPDATE accounts SET balance = %s, daily_outflow = %s WHERE id = %s RETURNING *",
                    (acc["balance"] - fee, next_out, acc_id),
                )
                acc = cur.fetchone()
                cur.execute(
                    "UPDATE accounts SET balance = %s WHERE id = %s",
                    (fee_acc["balance"] + fee, fee_acc_id),
                )
        conn.commit()
    return serialize_row(acc)
