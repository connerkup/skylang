from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .accounts import router as accounts_router
from .adjustments import router as adjustments_router
from .batches import router as batches_router
from .deposits import router as deposits_router
from .escrow import router as escrow_router
from .infra import HttpError, run_migrations
from .rebates import router as rebates_router
from .sweeps import router as sweeps_router
from .transfers import router as transfers_router

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations(MIGRATIONS_DIR)
    yield


app = FastAPI(title="VaultCore Guardrails", lifespan=lifespan)


@app.exception_handler(HttpError)
async def http_error_handler(_req: Request, exc: HttpError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/health")
@app.get("/readyz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(accounts_router)
app.include_router(deposits_router)
app.include_router(transfers_router)
app.include_router(escrow_router)
app.include_router(batches_router)
app.include_router(rebates_router)
app.include_router(adjustments_router)
app.include_router(sweeps_router)
