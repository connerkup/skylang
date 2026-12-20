from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import (
    domain,
    dstr,
    from_account,
    from_facility,
    to_account,
    to_actor,
    to_facility,
    unwrap_outcome,
)
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row
from app.core.tx import lock_accounts, run_idempotent_tx

router = APIRouter()


@router.get("/getfacility")
def get_facility(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    fac_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM credit_facilities WHERE id = %s AND tenant_id = %s LIMIT 1",
                (fac_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.post("/openfacility")
async def open_facility(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    fac_id = req_uuid(body.get("facility_id"), "facility_id")
    acc_id = req_uuid(body.get("account_id"), "account_id")
    collateral_cents = req_int(body.get("collateral_cents"), "collateral_cents")
    haircut_bps = req_int(body.get("haircut_bps"), "haircut_bps")

    def _op(cur):
        locked = lock_accounts(cur, [acc_id])
        acc = locked.get(acc_id)
        if acc is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(
            domain().OpenFacility(to_actor(actor), to_account(acc), dstr(fac_id), collateral_cents, haircut_bps)
        )
        new_acc = from_account(pair.fst)
        fac = from_facility(pair.snd)
        cur.execute(
            "UPDATE accounts SET collateral_pledged = %s WHERE id = %s",
            (new_acc["collateral_pledged"], acc_id),
        )
        cur.execute(
            """
            INSERT INTO credit_facilities (
                id, tenant_id, account_id, collateral_cents, haircut_bps,
                borrowing_base, drawn_principal, accrued_interest, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                fac["id"], fac["tenant_id"], fac["account_id"], fac["collateral_cents"],
                fac["haircut_bps"], fac["borrowing_base"], fac["drawn_principal"],
                fac["accrued_interest"], fac["status"],
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/openfacility", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/drawcredit")
async def draw_credit(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    fac_id = req_uuid(body.get("facility_id"), "facility_id")
    draw_amount = req_int(body.get("draw_amount"), "draw_amount")

    def _op(cur):
        cur.execute("SELECT * FROM credit_facilities WHERE id = %s FOR UPDATE", (fac_id,))
        fac = cur.fetchone()
        if fac is None:
            raise HttpError(404, "facility not found")
        acc_id = str(fac["account_id"])
        locked = lock_accounts(cur, [acc_id])
        acc = locked.get(acc_id)
        if acc is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(domain().DrawCredit(to_actor(actor), to_facility(fac), to_account(acc), draw_amount))
        new_acc = from_account(pair.fst)
        new_fac = from_facility(pair.snd)
        cur.execute(
            "UPDATE accounts SET credit_drawn = %s, balance = %s WHERE id = %s",
            (new_acc["credit_drawn"], new_acc["balance"], acc_id),
        )
        cur.execute(
            "UPDATE credit_facilities SET drawn_principal = %s WHERE id = %s RETURNING *",
            (new_fac["drawn_principal"], fac_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/drawcredit", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/revaluehaircut")
async def revalue_haircut(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    fac_id = req_uuid(body.get("facility_id"), "facility_id")
    new_haircut_bps = req_int(body.get("new_haircut_bps"), "new_haircut_bps")
    interest_add = req_int(body.get("interest_add"), "interest_add")

    def _op(cur):
        cur.execute("SELECT * FROM credit_facilities WHERE id = %s FOR UPDATE", (fac_id,))
        fac = cur.fetchone()
        if fac is None:
            raise HttpError(404, "facility not found")
        new_fac = from_facility(
            unwrap_outcome(domain().RevalueHaircut(to_actor(actor), to_facility(fac), new_haircut_bps, interest_add))
        )
        cur.execute(
            """
            UPDATE credit_facilities
            SET haircut_bps = %s, borrowing_base = %s, accrued_interest = %s, status = %s
            WHERE id = %s
            RETURNING *
            """,
            (new_fac["haircut_bps"], new_fac["borrowing_base"], new_fac["accrued_interest"], new_fac["status"], fac_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/revaluehaircut", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/repaycredit")
async def repay_credit(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    fac_id = req_uuid(body.get("facility_id"), "facility_id")
    repay_amount = req_int(body.get("repay_amount"), "repay_amount")
    settlement_fee = req_int(body.get("settlement_fee"), "settlement_fee")

    def _op(cur):
        cur.execute("SELECT * FROM credit_facilities WHERE id = %s FOR UPDATE", (fac_id,))
        fac = cur.fetchone()
        if fac is None:
            raise HttpError(404, "facility not found")
        acc_id = str(fac["account_id"])
        locked = lock_accounts(cur, [acc_id])
        acc = locked.get(acc_id)
        if acc is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(
            domain().RepayCredit(to_actor(actor), to_facility(fac), to_account(acc), repay_amount, settlement_fee)
        )
        new_acc = from_account(pair.fst)
        new_fac = from_facility(pair.snd)
        cur.execute(
            "UPDATE accounts SET balance = %s, daily_outflow = %s, credit_drawn = %s WHERE id = %s",
            (new_acc["balance"], new_acc["daily_outflow"], new_acc["credit_drawn"], acc_id),
        )
        cur.execute(
            """
            UPDATE credit_facilities
            SET accrued_interest = %s, drawn_principal = %s, status = %s
            WHERE id = %s
            RETURNING *
            """,
            (new_fac["accrued_interest"], new_fac["drawn_principal"], new_fac["status"], fac_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/repaycredit", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/closefacility")
async def close_facility(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    fac_id = req_uuid(body.get("facility_id"), "facility_id")

    def _op(cur):
        cur.execute("SELECT * FROM credit_facilities WHERE id = %s FOR UPDATE", (fac_id,))
        fac = cur.fetchone()
        if fac is None:
            raise HttpError(404, "facility not found")
        acc_id = str(fac["account_id"])
        locked = lock_accounts(cur, [acc_id])
        acc = locked.get(acc_id)
        if acc is None:
            raise HttpError(404, "account not found")
        pair = unwrap_outcome(domain().CloseFacility(to_actor(actor), to_facility(fac), to_account(acc)))
        new_acc = from_account(pair.fst)
        new_fac = from_facility(pair.snd)
        cur.execute(
            "UPDATE accounts SET collateral_pledged = %s WHERE id = %s",
            (new_acc["collateral_pledged"], acc_id),
        )
        cur.execute(
            """
            UPDATE credit_facilities
            SET collateral_cents = %s, borrowing_base = %s, status = %s
            WHERE id = %s
            RETURNING *
            """,
            (new_fac["collateral_cents"], new_fac["borrowing_base"], new_fac["status"], fac_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/closefacility", request_id, {"actor": actor.__dict__, "body": body}, _op)
