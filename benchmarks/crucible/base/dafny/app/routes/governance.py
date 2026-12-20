from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import (
    domain,
    from_account,
    to_account,
    to_account_status,
    to_actor,
    to_tier,
    unwrap_outcome,
)
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_bool, req_int, req_uuid, serialize_row

router = APIRouter()


@router.post("/configuregovernance")
async def configure_governance(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    new_status = body.get("new_status")
    new_tier = body.get("new_tier")
    if not isinstance(new_status, str) or not isinstance(new_tier, str):
        raise HttpError(400, "invalid status/tier")
    new_reserve_floor = req_int(body.get("new_reserve_floor"), "new_reserve_floor")
    new_max_outflow = req_int(body.get("new_max_outflow"), "new_max_outflow")
    set_override = req_bool(body.get("set_override"), "set_override")
    clear_override = req_bool(body.get("clear_override"), "clear_override")
    override_value = req_int(body.get("override_value"), "override_value")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (acc_id,))
            acc = cur.fetchone()
            if not acc:
                raise HttpError(404, "account not found")
            new_acc = from_account(
                unwrap_outcome(
                    domain().ConfigureGovernance(
                        to_actor(actor),
                        to_account(acc),
                        to_account_status(new_status),
                        to_tier(new_tier),
                        new_reserve_floor,
                        new_max_outflow,
                        set_override,
                        clear_override,
                        override_value,
                    )
                )
            )
            cur.execute(
                """
                UPDATE accounts
                SET status = %s, tier = %s, reserve_floor = %s, max_daily_outflow = %s, override_cap = %s
                WHERE id = %s
                RETURNING *
                """,
                (
                    new_acc["status"],
                    new_acc["tier"],
                    new_acc["reserve_floor"],
                    new_acc["max_daily_outflow"],
                    new_acc["override_cap"],
                    acc_id,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/emergencyfreeze")
async def emergency_freeze(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (acc_id,))
            acc = cur.fetchone()
            if not acc:
                raise HttpError(404, "account not found")
            new_acc = from_account(unwrap_outcome(domain().EmergencyFreeze(to_actor(actor), to_account(acc))))
            cur.execute(
                "UPDATE accounts SET status = %s WHERE id = %s RETURNING *",
                (new_acc["status"], acc_id),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)
