from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.infra import get_actor, req_uuid

router = APIRouter()


@router.get("/getfacility")
def get_facility(req: Request, id: str) -> list[dict]:
    get_actor(req)
    req_uuid(id, "id")
    return []


@router.post("/openfacility")
async def open_facility(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/drawcredit")
async def draw_credit(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/revaluehaircut")
async def revalue_haircut(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/repaycredit")
async def repay_credit(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/closefacility")
async def close_facility(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})
