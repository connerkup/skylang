from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import HttpError, get_actor, req_uuid

router = APIRouter()


@router.post("/submitbatch")
async def submit_batch(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "SubmitBatch not implemented")


@router.post("/completebatch")
async def complete_batch(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "CompleteBatch not implemented")


@router.post("/preemptbatch")
async def preempt_batch(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "PreemptBatch not implemented")


@router.get("/getbatch")
def get_batch(req: Request, id: str) -> list[dict]:
    get_actor(req)
    req_uuid(id, "id")
    raise HttpError(501, "GetBatch not implemented")
