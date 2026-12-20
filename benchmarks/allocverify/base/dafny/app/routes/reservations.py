from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import HttpError, get_actor, req_uuid

router = APIRouter()


@router.post("/bookslot")
async def book_slot(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "BookSlot not implemented")


@router.post("/rescheduleslot")
async def reschedule_slot(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "RescheduleSlot not implemented")


@router.post("/releaseslot")
async def release_slot(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "ReleaseSlot not implemented")


@router.post("/cancelslot")
async def cancel_slot(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "CancelSlot not implemented")


@router.post("/migrateslot")
async def migrate_slot(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "MigrateSlot not implemented")


@router.get("/getreservation")
def get_reservation(req: Request, id: str) -> list[dict]:
    get_actor(req)
    req_uuid(id, "id")
    raise HttpError(501, "GetReservation not implemented")
