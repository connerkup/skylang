"""Domain-free FastAPI starter entrypoint with automatic startup migrations and health checks."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg2

from .infra import HttpError, db_conn, run_migrations

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db_url = os.environ["DATABASE_URL"]
    run_migrations(db_url, MIGRATIONS_DIR)
    yield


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
def readyz():
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        return JSONResponse(status_code=503, content={"ok": False})
    try:
        with db_conn(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return {"ok": True}
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False})
