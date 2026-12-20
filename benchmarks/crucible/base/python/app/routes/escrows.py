from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row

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
    req_uuid(body.get("request_id"), "request_id")
    esc_id = req_uuid(body.get("escrow_id"), "escrow_id")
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
            if acc["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Admin required")
            next_locked = acc["escrow_locked"] + amount
            if next_locked > 500_000_000:
                raise HttpError(409, "escrow ceiling exceeded")
            cap = acc["override_cap"] if acc["override_cap"] is not None else acc["max_daily_outflow"]
            exp_v1 = acc["daily_outflow"] + next_locked
            if exp_v1 > cap or (acc["status"] == "Restricted" and exp_v1 > acc["max_daily_outflow"]):
                raise HttpError(409, "exposure cap exceeded")

            cur.execute("UPDATE accounts SET escrow_locked = %s WHERE id = %s", (next_locked, acc_id))
            cur.execute(
                """
                INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed)
                VALUES (%s, %s, %s, %s, 'Held', FALSE)
                RETURNING *
                """,
                (esc_id, actor.tenant_id, acc_id, amount),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/opendispute")
async def open_dispute(req: Request) -> dict:
    actor = get_actor(req)
    if actor.role not in ("Supervisor", "Admin"):
        raise HttpError(403, "Supervisor or Admin required")
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    esc_id = req_uuid(body.get("escrow_id"), "escrow_id")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM escrows WHERE id = %s", (esc_id,))
            esc = cur.fetchone()
            if not esc:
                raise HttpError(404, "escrow not found")
            if str(esc["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if esc["status"] != "Held":
                raise HttpError(409, "escrow not Held")
            cur.execute("UPDATE escrows SET disputed = TRUE WHERE id = %s RETURNING *", (esc_id,))
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/settleescrow")
async def settle_escrow(req: Request) -> dict:
    actor = get_actor(req)
    if actor.role not in ("Supervisor", "Admin"):
        raise HttpError(403, "Supervisor or Admin required")
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    esc_id = req_uuid(body.get("escrow_id"), "escrow_id")
    ben_id = req_uuid(body.get("beneficiary_id"), "beneficiary_id")
    payout_amount = req_int(body.get("payout_amount"), "payout_amount", min_value=0)

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM escrows WHERE id = %s", (esc_id,))
            esc = cur.fetchone()
            if not esc:
                raise HttpError(404, "escrow not found")
            if str(esc["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if esc["status"] != "Held":
                raise HttpError(409, "escrow not Held")
            if esc["disputed"] and actor.role != "Admin":
                raise HttpError(403, "Admin required for disputed escrow")
            if payout_amount > esc["amount"]:
                raise HttpError(400, "payout exceeds escrow amount")
            if ben_id == str(esc["account_id"]):
                raise HttpError(400, "alias error")

            cur.execute("SELECT * FROM accounts WHERE id = %s", (esc["account_id"],))
            owner = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s", (ben_id,))
            ben = cur.fetchone()
            if not owner or not ben:
                raise HttpError(404, "account not found")
            if str(owner["tenant_id"]) != actor.tenant_id or str(ben["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if owner["status"] == "Frozen" or ben["status"] == "Frozen":
                raise HttpError(409, "account is Frozen")
            if owner["escrow_locked"] < esc["amount"]:
                raise HttpError(409, "insufficient escrow_locked")
            if ben["balance"] + payout_amount > 2_000_000_000:
                raise HttpError(409, "balance ceiling exceeded")

            new_status = "Refunded" if payout_amount == 0 else "Settled"
            next_locked = owner["escrow_locked"] - esc["amount"]
            next_bal = owner["balance"] - payout_amount
            next_out = owner["daily_outflow"] + payout_amount

            if payout_amount > 0:
                if owner["status"] == "Restricted" and actor.role != "Admin":
                    raise HttpError(403, "Admin required for Restricted debit")
                lim = 1_500_000 if owner["tier"] == "Enterprise" else 500_000
                if actor.role != "Admin" and payout_amount >= lim:
                    raise HttpError(403, "dual control limit exceeded")
                if payout_amount > owner["balance"] - owner["reserve_floor"]:
                    raise HttpError(409, "insufficient funds above reserve floor")
                cap = owner["override_cap"] if owner["override_cap"] is not None else owner["max_daily_outflow"]
                exp_v1 = next_out + next_locked
                if exp_v1 > cap or (owner["status"] == "Restricted" and exp_v1 > owner["max_daily_outflow"]):
                    raise HttpError(409, "exposure cap exceeded")

            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, escrow_locked = %s WHERE id = %s",
                (next_bal, next_out, next_locked, owner["id"]),
            )
            cur.execute(
                "UPDATE accounts SET balance = %s WHERE id = %s",
                (ben["balance"] + payout_amount, ben["id"]),
            )
            cur.execute(
                "UPDATE escrows SET status = %s WHERE id = %s RETURNING *",
                (new_status, esc_id),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)
