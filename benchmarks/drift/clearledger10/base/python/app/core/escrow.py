from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .accounts import load_account
from .infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


def load_escrow(conn: Any, escrow_id: str, tenant_id: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM escrows WHERE id = %s FOR UPDATE", (escrow_id,))
        row = cur.fetchone()
    if row is None:
        raise HttpError(404, "escrow not found")
    if str(row["tenant_id"]) != tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    return row


@router.post("/lockescrow")
async def lock_escrow(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)
    raw_escrow_id = body.get("escrow_id")
    escrow_id = req_uuid(raw_escrow_id, "escrow_id") if raw_escrow_id is not None else str(uuid.uuid4())

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if amount >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if acc["balance"] - amount < acc["reserve_floor"]:
            raise HttpError(409, "balance would drop below reserve_floor")
        if acc["daily_outflow"] + amount > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        if acc["escrow_locked"] + amount > 100_000_000:
            raise HttpError(409, "escrow_locked exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance - %s,
                    daily_outflow = daily_outflow + %s,
                    escrow_locked = escrow_locked + %s,
                    version = version + 1
                WHERE id = %s
                """,
                (amount, amount, amount, account_id),
            )
            cur.execute(
                """
                INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version)
                VALUES (%s, %s, %s, %s, 'Held', FALSE, 1)
                RETURNING *
                """,
                (escrow_id, actor.tenant_id, account_id, amount),
            )
            escrow = cur.fetchone()
        return 200, escrow

    return with_idempotent_tx(req, "/lockescrow", body, tx)


@router.post("/releaseescrow")
async def release_escrow(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow is not Held")
        if esc["disputed"] and actor.role != "Admin":
            raise HttpError(403, "disputed escrow requires Admin to release")
        acc = load_account(conn, str(esc["account_id"]), actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["escrow_locked"] < esc["amount"]:
            raise HttpError(409, "insufficient escrow_locked")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET escrow_locked = escrow_locked - %s, version = version + 1 WHERE id = %s",
                (esc["amount"], str(acc["id"])),
            )
            cur.execute(
                "UPDATE escrows SET status = 'Released', version = version + 1 WHERE id = %s RETURNING *",
                (escrow_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/releaseescrow", body, tx)


@router.post("/refundescrow")
async def refund_escrow(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow is not Held")
        acc = load_account(conn, str(esc["account_id"]), actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["escrow_locked"] < esc["amount"]:
            raise HttpError(409, "insufficient escrow_locked")
        if acc["balance"] + esc["amount"] > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET escrow_locked = escrow_locked - %s, balance = balance + %s, version = version + 1
                WHERE id = %s
                """,
                (esc["amount"], esc["amount"], str(acc["id"])),
            )
            cur.execute(
                "UPDATE escrows SET status = 'Refunded', version = version + 1 WHERE id = %s RETURNING *",
                (escrow_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/refundescrow", body, tx)


@router.get("/getescrow")
async def get_escrow(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    escrow_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM escrows WHERE id = %s", (escrow_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    row["account_id"] = str(row["account_id"])
    return JSONResponse(status_code=200, content=[row])
