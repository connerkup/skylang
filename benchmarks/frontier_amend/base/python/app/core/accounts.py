from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


def load_account(conn: Any, account_id: str, tenant_id: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
        row = cur.fetchone()
    if row is None:
        raise HttpError(404, "account not found")
    if str(row["tenant_id"]) != tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    return row


@router.post("/createaccount")
async def create_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    initial_balance = req_int(body.get("initial_balance"), "initial_balance", min_value=0, max_value=100_000_000)
    raw_id = body.get("account_id")
    account_id = req_uuid(raw_id, "account_id") if raw_id is not None else str(uuid.uuid4())

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO accounts (id, tenant_id, status, balance, escrow_locked, reserve_floor, daily_outflow, max_daily_outflow, version)
                VALUES (%s, %s, 'Active', %s, 0, 0, 0, 100000000, 1)
                RETURNING *
                """,
                (account_id, actor.tenant_id, initial_balance),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/createaccount", body, tx)


@router.post("/freezeaccount")
async def freeze_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account already Frozen")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET status = 'Frozen', version = version + 1 WHERE id = %s RETURNING *",
                (account_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/freezeaccount", body, tx)


@router.post("/restrictaccount")
async def restrict_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] != "Active":
            raise HttpError(409, "account must be Active to restrict")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET status = 'Restricted', version = version + 1 WHERE id = %s RETURNING *",
                (account_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/restrictaccount", body, tx)


@router.post("/unrestrictaccount")
async def unrestrict_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] != "Restricted":
            raise HttpError(409, "account must be Restricted to unrestrict")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET status = 'Active', version = version + 1 WHERE id = %s RETURNING *",
                (account_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/unrestrictaccount", body, tx)


@router.post("/setreservefloor")
async def set_reserve_floor(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    reserve_floor = req_int(body.get("reserve_floor"), "reserve_floor", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if reserve_floor > acc["balance"]:
            raise HttpError(409, "reserve_floor exceeds balance")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET reserve_floor = %s, version = version + 1 WHERE id = %s RETURNING *",
                (reserve_floor, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/setreservefloor", body, tx)


@router.post("/setoutflowcap")
async def set_outflow_cap(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    max_daily_outflow = req_int(body.get("max_daily_outflow"), "max_daily_outflow", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if max_daily_outflow < acc["daily_outflow"]:
            raise HttpError(409, "max_daily_outflow below current daily_outflow")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET max_daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (max_daily_outflow, account_id),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/setoutflowcap", body, tx)


@router.get("/getaccount")
async def get_account(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    account_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s", (account_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])


@router.post("/emergencydrain")
async def emergency_drain(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin role required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] != "Frozen":
            raise HttpError(409, "account must be Frozen for emergencydrain")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = 0, reserve_floor = 0, version = version + 1 WHERE id = %s RETURNING *",
                (account_id,),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/emergencydrain", body, tx)
