import json
import os
from contextlib import closing
from uuid import UUID, uuid4

import psycopg2
from fastapi import FastAPI, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, Field

from benchmarks.payoutrail.provider import attempt

app = FastAPI()
tenants = json.loads(os.environ["PAYOUTRAIL_TENANTS"])


class Open(BaseModel):
    funded: int = Field(ge=0, le=1000000, strict=True)


class Read(BaseModel):
    payoutId: UUID


class Create(Read):
    amount: int = Field(ge=1, le=10000, strict=True)
    mode: int = Field(ge=0, le=3, strict=True)


class Pay(Read):
    attemptId: UUID
    pauseAfterCharge: bool = False


def error(status, code):
    return JSONResponse({"error": code}, status_code=status)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, _exc):
    return error(400, "BAD_TERMS")


def sql(query, args):
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn, conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, args)
            return cur.fetchone() if cur.description else None


def tenant(authorization):
    return tenants.get(authorization.removeprefix("Bearer ")) if authorization.startswith("Bearer ") else None


@app.get("/readyz")
def ready():
    return {"ok": True}


@app.post("/accounts/open")
def open_account(body: Open, authorization: str = Header("")):
    owner = tenant(authorization)
    if not owner:
        return error(401, "UNAUTHORIZED")
    try:
        return sql(
            "INSERT INTO accounts (id, funded, available) VALUES (%s, %s, %s) RETURNING *",
            (owner, body.funded, body.funded),
        )
    except psycopg2.errors.UniqueViolation:
        return error(409, "DUPLICATE_RESOURCE")


@app.post("/accounts/read")
def read_account(authorization: str = Header("")):
    owner = tenant(authorization)
    if not owner:
        return error(401, "UNAUTHORIZED")
    return sql("SELECT * FROM accounts WHERE id = %s", (owner,)) or error(404, "NOT_FOUND")


@app.post("/payouts/create")
def create_payout(body: Create, authorization: str = Header("")):
    owner = tenant(authorization)
    if not owner:
        return error(401, "UNAUTHORIZED")
    try:
        return sql(
            "INSERT INTO payouts (id, account_id, amount, fee, mode) VALUES (%s, %s, %s, %s, %s) RETURNING *",
            (str(body.payoutId), owner, body.amount, (body.amount + 99) // 100, body.mode),
        )
    except psycopg2.errors.ForeignKeyViolation:
        return error(404, "NOT_FOUND")
    except psycopg2.errors.UniqueViolation:
        return error(409, "DUPLICATE_RESOURCE")


@app.post("/payouts/read")
def read_payout(body: Read, authorization: str = Header("")):
    owner = tenant(authorization)
    if not owner:
        return error(401, "UNAUTHORIZED")
    return sql(
        "SELECT * FROM payouts WHERE id = %s AND account_id = %s", (str(body.payoutId), owner)
    ) or error(404, "NOT_FOUND")


@app.post("/payouts/pay")
def pay(body: Pay, authorization: str = Header("")):
    payout = read_payout(body, authorization)
    if isinstance(payout, JSONResponse):
        return payout
    # v1 submits a fresh provider request and records the result locally.
    try:
        accepted = attempt(str(uuid4()), payout["id"], payout["amount"], payout["mode"])
    except RuntimeError:
        return error(409, "PROVIDER_UNAVAILABLE")
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn, conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if accepted:
                total = payout["amount"] + payout["fee"]
                cur.execute(
                    "UPDATE accounts SET available = available - %s, spent = spent + %s WHERE id = %s",
                    (total, total, payout["account_id"]),
                )
            cur.execute(
                "UPDATE payouts SET status = %s WHERE id = %s RETURNING *",
                ("Paid" if accepted else "Failed", payout["id"]),
            )
            return cur.fetchone()
