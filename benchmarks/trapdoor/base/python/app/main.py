from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .core.infra import HttpError, run_migrations
from .core.ledger import router as ledger_router

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations(MIGRATIONS_DIR)
    yield


app = FastAPI(title="ClearLedger-Trapdoor", lifespan=lifespan)


@app.exception_handler(HttpError)
async def http_error_handler(_req: Request, exc: HttpError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/health")
@app.get("/readyz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(ledger_router)
