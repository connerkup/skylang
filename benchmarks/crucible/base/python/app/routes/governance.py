from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_bool, req_int, req_uuid, serialize_row

router = APIRouter()


@router.post("/configuregovernance")
async def configure_governance(req: Request) -> dict:
    actor = get_actor(req)
    if actor.role not in ("Supervisor", "Admin"):
        raise HttpError(403, "Supervisor or Admin required")
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    new_status = body.get("new_status")
    new_tier = body.get("new_tier")
    if new_status not in ("Active", "Restricted", "Frozen"):
        raise HttpError(400, "invalid new_status")
    if new_tier not in ("Standard", "Growth", "Enterprise"):
        raise HttpError(400, "invalid new_tier")
    new_reserve_floor = req_int(body.get("new_reserve_floor"), "new_reserve_floor", min_value=0, max_value=600_000_000)
    new_max_outflow = req_int(body.get("new_max_outflow"), "new_max_outflow", min_value=0, max_value=1_000_000_000)
    set_override = req_bool(body.get("set_override"), "set_override")
    clear_override = req_bool(body.get("clear_override"), "clear_override")
    override_value = req_int(body.get("override_value"), "override_value")
    if set_override and clear_override:
        raise HttpError(400, "set_override and clear_override cannot both be true")
    if set_override and not (0 <= override_value <= 1_000_000_000):
        raise HttpError(400, "invalid override_value")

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
            if new_reserve_floor > acc["balance"]:
                raise HttpError(409, "reserve floor exceeds balance")

            next_override = acc["override_cap"]
            if set_override:
                next_override = override_value
            elif clear_override:
                next_override = None

            old_cap = acc["override_cap"] if acc["override_cap"] is not None else acc["max_daily_outflow"]
            next_cap = next_override if next_override is not None else new_max_outflow

            if acc["status"] == "Restricted" and actor.role != "Admin":
                if (
                    new_status != "Restricted"
                    or new_tier != acc["tier"]
                    or new_reserve_floor < acc["reserve_floor"]
                    or new_max_outflow > acc["max_daily_outflow"]
                    or (new_max_outflow > old_cap and next_cap > old_cap)
                ):
                    raise HttpError(403, "Admin required to relax Restricted account")

            exp_v1 = acc["daily_outflow"] + acc["escrow_locked"]
            if new_status == "Active" and exp_v1 > next_cap:
                raise HttpError(409, "exposure cap exceeded")
            if new_status == "Restricted" and (exp_v1 > new_max_outflow or exp_v1 > next_cap):
                raise HttpError(409, "exposure cap exceeded")

            cur.execute(
                """
                UPDATE accounts
                SET status = %s, tier = %s, reserve_floor = %s, max_daily_outflow = %s, override_cap = %s
                WHERE id = %s
                RETURNING *
                """,
                (new_status, new_tier, new_reserve_floor, new_max_outflow, next_override, acc_id),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/emergencyfreeze")
async def emergency_freeze(req: Request) -> dict:
    actor = get_actor(req)
    if actor.role not in ("Supervisor", "Admin"):
        raise HttpError(403, "Supervisor or Admin required")
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (acc_id,))
            acc = cur.fetchone()
            if not acc:
                raise HttpError(404, "account not found")
            if str(acc["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "forbidden")
            if acc["status"] == "Frozen":
                raise HttpError(409, "already Frozen")
            cur.execute(
                "UPDATE accounts SET status = 'Frozen' WHERE id = %s RETURNING *",
                (acc_id,),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)
