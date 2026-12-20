from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


@router.post("/createinvoice")
async def create_invoice(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("invoice_id")
    invoice_id = req_uuid(raw_id, "invoice_id") if raw_id is not None else str(uuid.uuid4())
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO invoices (id, tenant_id, amount, status, version)
                VALUES (%s, %s, %s, 'Draft', 1)
                RETURNING *
                """,
                (invoice_id, actor.tenant_id, amount),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/createinvoice", body, tx)


@router.post("/voidinvoice")
async def void_invoice(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    invoice_id = req_uuid(body.get("invoice_id"), "invoice_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin role required")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM invoices WHERE id = %s FOR UPDATE", (invoice_id,))
            row = cur.fetchone()
        if row is None:
            raise HttpError(404, "invoice not found")
        if str(row["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if row["status"] != "Draft":
            raise HttpError(409, "invoice already Voided")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE invoices SET status = 'Voided', version = version + 1 WHERE id = %s RETURNING *",
                (invoice_id,),
            )
            updated = cur.fetchone()
        return 200, updated

    return with_idempotent_tx(req, "/voidinvoice", body, tx)


@router.get("/getinvoice")
async def get_invoice(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    invoice_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM invoices WHERE id = %s", (invoice_id,))
            row = cur.fetchone()
    if row is None:
        return JSONResponse(status_code=200, content=[])
    if str(row["tenant_id"]) != actor.tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    row["id"] = str(row["id"])
    row["tenant_id"] = str(row["tenant_id"])
    return JSONResponse(status_code=200, content=[row])


@router.post("/payinvoice")
async def pay_invoice(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    invoice_id = req_uuid(body.get("invoice_id"), "invoice_id")
    account_id = req_uuid(body.get("account_id"), "account_id")
    late_fee = req_int(body.get("late_fee"), "late_fee", min_value=0, max_value=50_000_000)
    if not isinstance(body.get("include_late_fee"), bool):
        raise HttpError(400, "include_late_fee must be a boolean")
    include_late_fee = body["include_late_fee"]

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM invoices WHERE id = %s FOR UPDATE", (invoice_id,))
            inv = cur.fetchone()
            cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
            acc = cur.fetchone()
        if inv is None:
            raise HttpError(404, "invoice not found")
        if str(inv["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if inv["status"] != "Draft":
            raise HttpError(409, "invoice is not Draft")
        if acc is None:
            raise HttpError(404, "account not found")
        if str(acc["tenant_id"]) != actor.tenant_id:
            raise HttpError(403, "cross-tenant access denied")
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        fee = late_fee if include_late_fee else 0
        total = inv["amount"] + fee
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if total >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if acc["balance"] - total < acc["reserve_floor"]:
            raise HttpError(409, "balance would drop below reserve_floor")
        if acc["daily_outflow"] + total > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeds max_daily_outflow")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = %s, daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *",
                (acc["balance"] - total, acc["daily_outflow"] + total, account_id),
            )
            upd_acc = cur.fetchone()
            cur.execute(
                "UPDATE invoices SET status = 'Paid', version = version + 1 WHERE id = %s RETURNING *",
                (invoice_id,),
            )
            upd_inv = cur.fetchone()
        return 200, {"account": upd_acc, "invoice": upd_inv}

    return with_idempotent_tx(req, "/payinvoice", body, tx)
