"""Domain-free FastAPI starter entrypoint with automatic startup migrations and health checks."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from .infra import HttpError, db_conn, run_migrations

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db_url = os.environ["DATABASE_URL"]
    run_migrations(db_url, MIGRATIONS_DIR)
    pool = ThreadedConnectionPool(1, 16, db_url, cursor_factory=RealDictCursor)
    app.state.pool = pool
    try:
        yield
    finally:
        pool.closeall()


app = FastAPI(lifespan=lifespan)


@app.exception_handler(HttpError)
async def _handle_http_error(_req: Request, exc: HttpError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.code})


@app.exception_handler(psycopg2.Error)
async def _handle_pg_error(_req: Request, exc: psycopg2.Error) -> JSONResponse:
    if getattr(exc, "pgcode", None) == "23505":
        return JSONResponse(status_code=409, content={"error": "DUPLICATE_RESOURCE"})
    return JSONResponse(status_code=500, content={"error": "INTERNAL_ERROR"})


@app.get("/livez")
def livez():
    return {"ok": True}


@app.get("/readyz")
def readyz(req: Request):
    try:
        with db_conn(req.app.state.pool) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return {"ok": True}
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False})
