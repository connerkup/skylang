from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()

VALID_STATUSES = ("Active", "Restricted", "Frozen")
VALID_TIERS = ("Standard", "Growth", "Enterprise")


def _load_row(conn: Any, table: str, row_id: str, tenant_id: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (row_id,))
        row = cur.fetchone()
    if row is None:
        raise HttpError(404, f"{table} row not found")
    if str(row["tenant_id"]) != tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    return row


def _ser_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in r.items()} for r in rows]


@router.get("/getaccount")
async def get_account(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    aid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s AND tenant_id = %s", (aid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=_ser_rows(rows))


@router.get("/getescrow")
async def get_escrow(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    eid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM escrows WHERE id = %s AND tenant_id = %s", (eid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=_ser_rows(rows))


@router.get("/getbatch")
async def get_batch(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    bid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM settlement_batches WHERE id = %s AND tenant_id = %s", (bid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=_ser_rows(rows))


@router.get("/getinvoice")
async def get_invoice(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    iid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM batch_invoices WHERE id = %s AND tenant_id = %s", (iid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=_ser_rows(rows))


@router.post("/createaccount")
async def create_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("account_id")
    account_id = req_uuid(raw_id, "account_id") if raw_id is not None else str(uuid.uuid4())
    initial_balance = req_int(body.get("initial_balance"), "initial_balance", min_value=0, max_value=2_000_000_000)
    initial_max = req_int(body.get("initial_max_outflow"), "initial_max_outflow", min_value=0, max_value=1_000_000_000)
    tier = body.get("tier")
    if tier not in VALID_TIERS:
        raise HttpError(400, "invalid tier")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO accounts (id, tenant_id, status, tier, balance, escrow_locked, reserve_floor, daily_outflow, max_daily_outflow, override_cap, version)
                VALUES (%s, %s, 'Active', %s, %s, 0, 0, 0, %s, NULL, 1)
                RETURNING *
                """,
                (account_id, actor.tenant_id, tier, initial_balance, initial_max),
            )
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/createaccount", body, tx)


@router.post("/configuregovernance")
async def configure_governance(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    new_status = body.get("new_status")
    new_tier = body.get("new_tier")
    if new_status not in VALID_STATUSES or new_tier not in VALID_TIERS:
        raise HttpError(400, "invalid status or tier")
    new_floor = req_int(body.get("new_reserve_floor"), "new_reserve_floor", min_value=0, max_value=2_000_000_000)
    new_cap = req_int(body.get("new_max_outflow"), "new_max_outflow", min_value=0, max_value=1_000_000_000)
    set_override = bool(body.get("set_override", False))
    clear_override = bool(body.get("clear_override", False))
    override_val = req_int(body.get("override_value", 0), "override_value", min_value=0, max_value=1_000_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        if set_override and clear_override:
            raise HttpError(400, "conflicting override flags")
        acc = _load_row(conn, "accounts", account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["status"] == "Restricted" and new_status == "Active" and actor.role != "Admin":
            raise HttpError(403, "Admin required to unrestrict")
        if new_floor > acc["balance"]:
            raise HttpError(409, "reserve_floor above balance")
        # v1 naive: checks only max_daily_outflow, ignores override_cap interaction on Restricted
        if new_status != "Frozen" and acc["daily_outflow"] > new_cap:
            raise HttpError(409, "cap below daily_outflow")
        next_override = override_val if set_override else (None if clear_override else acc["override_cap"])
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET status = %s, tier = %s, reserve_floor = %s, max_daily_outflow = %s, override_cap = %s, version = version + 1
                WHERE id = %s RETURNING *
                """,
                (new_status, new_tier, new_floor, new_cap, next_override, account_id),
            )
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/configuregovernance", body, tx)


@router.post("/highvolumenetting")
async def high_volume_netting(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    gross_in = req_int(body.get("gross_in"), "gross_in", min_value=0, max_value=1_500_000_000)
    gross_out = req_int(body.get("gross_out"), "gross_out", min_value=0, max_value=1_500_000_000)
    apply_fx = bool(body.get("apply_fx_surcharge", False))
    apply_rebate = bool(body.get("apply_rebate", False))
    rebate_cents = req_int(body.get("rebate_cents", 0), "rebate_cents", min_value=0, max_value=50_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = _load_row(conn, "accounts", account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        # v1 naive: ignores Standard tier rebate block, uses raw SQL balance + gross_in - gross_out
        fx_fee = (gross_out * 150) // 10000 if apply_fx else 0
        eff_rebate = rebate_cents if apply_rebate else 0
        total_in = gross_in + eff_rebate
        total_out = gross_out + fx_fee
        net_delta = total_in - total_out
        if gross_in < gross_out:
            out_amt = gross_out - gross_in
            if acc["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Restricted account")
            if acc["balance"] - out_amt < acc["reserve_floor"]:
                raise HttpError(409, "below reserve floor")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = balance + %s - %s, version = version + 1 WHERE id = %s RETURNING *",
                (total_in, total_out, account_id),
            )
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/highvolumenetting", body, tx)


@router.post("/capturesplitsettlement")
async def capture_split_settlement(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    batch_id = req_uuid(body.get("batch_id"), "batch_id")
    payer_id = req_uuid(body.get("payer_id"), "payer_id")
    pri_id = req_uuid(body.get("primary_payee_id"), "primary_payee_id")
    sec_id = req_uuid(body.get("secondary_payee_id"), "secondary_payee_id")
    fee_id = req_uuid(body.get("fee_account_id"), "fee_account_id")
    gross_amount = req_int(body.get("gross_amount"), "gross_amount", min_value=1, max_value=500_000_000)
    waive_fee = bool(body.get("waive_fee", False))

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if payer_id == pri_id:
            raise HttpError(400, "payer and primary must be distinct")
        payer = _load_row(conn, "accounts", payer_id, actor.tenant_id)
        pri = _load_row(conn, "accounts", pri_id, actor.tenant_id)
        sec = _load_row(conn, "accounts", sec_id, actor.tenant_id)
        fee_acc = _load_row(conn, "accounts", fee_id, actor.tenant_id)
        if any(a["status"] == "Frozen" for a in (payer, pri, sec, fee_acc)):
            raise HttpError(409, "Frozen account")
        bps = 0 if waive_fee else (275 if payer["tier"] == "Standard" else (150 if payer["tier"] == "Growth" else 50))
        fee = (gross_amount * bps) // 10000
        net = gross_amount - fee
        pri_share = (net * 2) // 3
        sec_share = net - pri_share
        if payer["balance"] - gross_amount < payer["reserve_floor"]:
            raise HttpError(409, "below reserve floor")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1 WHERE id = %s", (gross_amount, gross_amount, payer_id))
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (pri_share, pri_id))
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (sec_share, sec_id))
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (fee, fee_id))
            cur.execute(
                """
                INSERT INTO settlement_batches
                (id, tenant_id, payer_id, primary_payee_id, secondary_payee_id, fee_account_id, tier_bps, gross_amount, fee_captured, primary_share, secondary_share, gross_refunded, fee_refunded, primary_refunded, secondary_refunded, status, version)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 0, 0, 0, 'Settled', 1)
                RETURNING *
                """,
                (batch_id, actor.tenant_id, payer_id, pri_id, sec_id, fee_id, bps, gross_amount, fee, pri_share, sec_share),
            )
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/capturesplitsettlement", body, tx)


@router.post("/refundsplitslice")
async def refund_split_slice(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    batch_id = req_uuid(body.get("batch_id"), "batch_id")
    refund_gross = req_int(body.get("refund_gross"), "refund_gross", min_value=1, max_value=500_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        batch = _load_row(conn, "settlement_batches", batch_id, actor.tenant_id)
        rem_gross = batch["gross_amount"] - batch["gross_refunded"]
        if refund_gross > rem_gross:
            raise HttpError(400, "refund exceeds remaining")
        payer = _load_row(conn, "accounts", str(batch["payer_id"]), actor.tenant_id)
        pri = _load_row(conn, "accounts", str(batch["primary_payee_id"]), actor.tenant_id)
        sec = _load_row(conn, "accounts", str(batch["secondary_payee_id"]), actor.tenant_id)
        fee_acc = _load_row(conn, "accounts", str(batch["fee_account_id"]), actor.tenant_id)
        # v1 naive: ignores priority-drain waterfall (drains fee only) and skips Restricted/outflow checks
        fee_slice = refund_gross
        pri_slice = 0
        sec_slice = 0
        next_status = "FullyRefunded" if batch["gross_refunded"] + refund_gross == batch["gross_amount"] else "PartiallyRefunded"
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (refund_gross, payer["id"]))
            cur.execute("UPDATE accounts SET balance = balance - %s, version = version + 1 WHERE id = %s", (fee_slice, fee_acc["id"]))
            cur.execute(
                """
                UPDATE settlement_batches
                SET gross_refunded = gross_refunded + %s, fee_refunded = fee_refunded + %s,
                    primary_refunded = primary_refunded + %s, secondary_refunded = secondary_refunded + %s,
                    status = %s, version = version + 1
                WHERE id = %s RETURNING *
                """,
                (refund_gross, fee_slice, pri_slice, sec_slice, next_status, batch_id),
            )
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/refundsplitslice", body, tx)


@router.post("/collateralizedhold")
async def collateralized_hold(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")
    account_id = req_uuid(body.get("account_id"), "account_id")
    deposit_offset = req_int(body.get("deposit_offset", 0), "deposit_offset", min_value=0, max_value=500_000_000)
    hold_amount = req_int(body.get("hold_amount"), "hold_amount", min_value=1, max_value=500_000_000)
    waive_orig = bool(body.get("waive_origination_fee", False))
    expedite = bool(body.get("expedite", False))

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = _load_row(conn, "accounts", account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        orig_fee = 0 if waive_orig else (hold_amount * 125) // 10000
        exp_fee = 25000 if expedite else 0
        total_charge = hold_amount + orig_fee + exp_fee
        net_delta = deposit_offset - total_charge
        # v1 naive: deposit offset masks lock_inc dual control and Restricted check!
        if net_delta < 0:
            net_debit = -net_delta
            if acc["status"] == "Restricted" and actor.role != "Admin":
                raise HttpError(403, "Restricted account")
            if acc["balance"] - net_debit < acc["reserve_floor"]:
                raise HttpError(409, "below reserve floor")
            if actor.role == "Supervisor" and acc["tier"] != "Enterprise" and net_debit >= 500000:
                raise HttpError(403, "dual control")
            bal_sql = (acc["balance"] - net_debit, acc["daily_outflow"] + net_debit, acc["escrow_locked"] + hold_amount, account_id)
        else:
            bal_sql = (acc["balance"] + net_delta, acc["daily_outflow"], acc["escrow_locked"] + hold_amount, account_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = %s, daily_outflow = %s, escrow_locked = %s, version = version + 1 WHERE id = %s", bal_sql)
            cur.execute("INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version) VALUES (%s, %s, %s, %s, 'Held', FALSE, 1) RETURNING *", (escrow_id, actor.tenant_id, account_id, hold_amount))
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/collateralizedhold", body, tx)


@router.post("/opendispute")
async def open_dispute(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        esc = _load_row(conn, "escrows", escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "not Held")
        with conn.cursor() as cur:
            cur.execute("UPDATE escrows SET disputed = TRUE, version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/opendispute", body, tx)


@router.post("/resolvedispute")
async def resolve_dispute(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin required")
        _load_row(conn, "escrows", escrow_id, actor.tenant_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE escrows SET disputed = FALSE, version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/resolvedispute", body, tx)


@router.post("/settleescrowwithfee")
async def settle_escrow_with_fee(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")
    ben_id = req_uuid(body.get("beneficiary_id"), "beneficiary_id")
    payout_amount = req_int(body.get("payout_amount"), "payout_amount", min_value=0, max_value=1_000_000_000)
    settlement_fee = req_int(body.get("settlement_fee", 0), "settlement_fee", min_value=0, max_value=200_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        esc = _load_row(conn, "escrows", escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "not Held")
        if payout_amount > esc["amount"]:
            raise HttpError(400, "payout exceeds escrow")
        owner = _load_row(conn, "accounts", str(esc["account_id"]), actor.tenant_id)
        ben = _load_row(conn, "accounts", ben_id, actor.tenant_id)
        refund_to_owner = esc["amount"] - payout_amount
        # v1 naive: adds gross settlement_fee to daily_outflow instead of net debit!
        next_bal = owner["balance"] + refund_to_owner - settlement_fee
        next_out = owner["daily_outflow"] + settlement_fee
        next_status = "Refunded" if payout_amount == 0 else "Settled"
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = %s, daily_outflow = %s, escrow_locked = escrow_locked - %s, version = version + 1 WHERE id = %s", (next_bal, next_out, esc["amount"], owner["id"]))
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (payout_amount, ben_id))
            cur.execute("UPDATE escrows SET status = %s, version = version + 1 WHERE id = %s RETURNING *", (next_status, escrow_id))
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/settleescrowwithfee", body, tx)


@router.post("/settlebatchinvoice")
async def settle_batch_invoice(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    invoice_id = req_uuid(body.get("invoice_id"), "invoice_id")
    payer_id = req_uuid(body.get("payer_id"), "payer_id")
    merchant_id = req_uuid(body.get("merchant_id"), "merchant_id")
    lines = body.get("lines")
    if not isinstance(lines, list) or not (1 <= len(lines) <= 2):
        raise HttpError(400, "lines must be array of length 1..2")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        payer = _load_row(conn, "accounts", payer_id, actor.tenant_id)
        _load_row(conn, "accounts", merchant_id, actor.tenant_id)
        if payer["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted payer")
        # v1 naive: ignores credit-memo sign flip, tax validation, fold ceiling, and aliasing!
        charge_total = 0
        credit_total = 0
        tax_total = 0
        for item in lines:
            amt = req_int(item.get("amount_cents"), "amount_cents", min_value=1, max_value=1_200_000_000)
            disc = req_int(item.get("discount_cents", 0), "discount_cents", min_value=0, max_value=amt)
            tax = req_int(item.get("tax_cents", 0), "tax_cents", min_value=0, max_value=100_000_000)
            net_line = amt - disc
            if item.get("is_credit_memo"):
                credit_total += net_line
            else:
                charge_total += net_line
                tax_total += tax
        grand_net = charge_total + tax_total - credit_total
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1 WHERE id = %s", (grand_net, grand_net, payer_id))
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (grand_net, merchant_id))
            cur.execute(
                """
                INSERT INTO batch_invoices (id, tenant_id, payer_id, merchant_id, lines, charge_total, credit_total, tax_total, grand_net, version)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, 1) RETURNING *
                """,
                (invoice_id, actor.tenant_id, payer_id, merchant_id, json.dumps(lines), charge_total, credit_total, tax_total, grand_net),
            )
            return 200, cur.fetchone()

    return with_idempotent_tx(req, "/settlebatchinvoice", body, tx)
