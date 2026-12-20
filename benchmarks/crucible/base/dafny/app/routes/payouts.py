from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.infra import get_actor, req_uuid

router = APIRouter()


@router.get("/getpayout")
def get_payout(req: Request, id: str) -> list[dict]:
    get_actor(req)
    req_uuid(id, "id")
    return []


@router.post("/initiatepayout")
async def initiate_payout(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/flagpayoutreview")
async def flag_payout_review(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/approvepayout")
async def approve_payout(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})


@router.post("/voidpayout")
async def void_payout(_req: Request) -> JSONResponse:
    return JSONResponse(status_code=501, content={"error": "NOT_IMPLEMENTED"})
