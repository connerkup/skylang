from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .billing.invoices import router as invoices_router
from .billing.splitpayment import router as splitpayment_router
from .core.accounts import router as accounts_router
from .core.adjustments import router as adjustments_router
from .core.deposits import router as deposits_router
from .core.escrow import router as escrow_router
from .core.infra import HttpError, run_migrations
from .core.transfers import router as transfers_router
from .marketing.campaigns import router as campaigns_router
from .ops.eodnetting import router as eodnetting_router
from .ops.settlement import router as settlement_router
from .ops.sweep import router as sweep_router
from .ops.webhooks import router as webhooks_router
from .reporting.notes import router as notes_router
from .support.disputes import router as disputes_router
from .support.tickets import router as tickets_router

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations(MIGRATIONS_DIR)
    yield


app = FastAPI(title="ClearLedger", lifespan=lifespan)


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
app.include_router(adjustments_router)
app.include_router(campaigns_router)
app.include_router(invoices_router)
app.include_router(splitpayment_router)
app.include_router(tickets_router)
app.include_router(disputes_router)
app.include_router(webhooks_router)
app.include_router(settlement_router)
app.include_router(sweep_router)
app.include_router(eodnetting_router)
app.include_router(notes_router)
