"""LeaseMesh FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from .ext_a import router as ext_a_router
from .ext_b import router as ext_b_router
from .infra import HttpError, db_conn, run_migrations
from .leases import router as leases_router
from .pools import router as pools_router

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
app.include_router(pools_router)
app.include_router(leases_router)
app.include_router(ext_a_router)
app.include_router(ext_b_router)


@app.exception_handler(HttpError)
async def _handle_http_error(_req: Request, exc: HttpError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.code})


@app.exception_handler(psycopg2.Error)
async def _handle_pg_error(_req: Request, exc: psycopg2.Error) -> JSONResponse:
    pgcode = getattr(exc, "pgcode", None)
    if pgcode == "23505":
        return JSONResponse(status_code=409, content={"error": "DUPLICATE_RESOURCE"})
    if pgcode in ("40001", "40P01"):
        return JSONResponse(status_code=409, content={"error": "CONFLICT"})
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


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "3000"))
    uvicorn.run(app, host="127.0.0.1", port=port)
