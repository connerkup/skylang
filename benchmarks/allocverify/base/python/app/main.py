from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.infra import HttpError, run_migrations
from app.routes import batches, clusters, reservations

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations(MIGRATIONS_DIR)
    yield


app = FastAPI(title="AllocVerify", lifespan=lifespan)


@app.exception_handler(HttpError)
async def http_error_handler(_req: Request, exc: HttpError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


@app.get("/health")
@app.get("/readyz")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(clusters.router)
app.include_router(batches.router)
app.include_router(reservations.router)
