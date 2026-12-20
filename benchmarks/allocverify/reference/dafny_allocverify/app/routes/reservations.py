from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import (
    domain,
    dstr,
    from_cluster,
    from_reservation,
    to_actor,
    to_cluster,
    to_reservation,
    to_reservation_seq,
    unwrap_outcome,
)
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_str, req_uuid, serialize_row
from app.core.tx import lock_clusters, lock_reservations_advisory, run_idempotent_tx

router = APIRouter()


@router.get("/getreservation")
def get_reservation(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    res_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM reservations WHERE id = %s AND tenant_id = %s LIMIT 1",
                (res_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.post("/bookslot")
async def book_slot(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    reservation_id = req_uuid(body.get("reservation_id"), "reservation_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    workload_key = req_str(body.get("workload_key"), "workload_key")
    start_slot = req_int(body.get("start_slot"), "start_slot")
    end_slot = req_int(body.get("end_slot"), "end_slot")
    gpus = req_int(body.get("gpus"), "gpus")

    def _op(cur):
        lock_reservations_advisory(cur)
        locked = lock_clusters(cur, [cluster_id])
        c = locked.get(cluster_id)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE status = 'Active'")
        active_rows = list(cur.fetchall())
        pair = unwrap_outcome(
            domain().BookSlot(
                to_actor(actor),
                to_cluster(c),
                to_reservation_seq(active_rows),
                dstr(reservation_id),
                dstr(workload_key),
                start_slot,
                end_slot,
                gpus,
            )
        )
        new_c = from_cluster(pair.fst)
        res = from_reservation(pair.snd)
        cur.execute(
            "UPDATE clusters SET reserved_gpus = %s WHERE id = %s",
            (new_c["reserved_gpus"], cluster_id),
        )
        cur.execute(
            """
            INSERT INTO reservations (
                id, tenant_id, cluster_id, owner_id, workload_key,
                start_slot, end_slot, gpus, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                res["id"], res["tenant_id"], res["cluster_id"], res["owner_id"], res["workload_key"],
                res["start_slot"], res["end_slot"], res["gpus"], res["status"],
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/bookslot", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/rescheduleslot")
async def reschedule_slot(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    reservation_id = req_uuid(body.get("reservation_id"), "reservation_id")
    new_start_slot = req_int(body.get("new_start_slot"), "new_start_slot")
    new_end_slot = req_int(body.get("new_end_slot"), "new_end_slot")

    def _op(cur):
        lock_reservations_advisory(cur)
        cur.execute("SELECT * FROM reservations WHERE id = %s", (reservation_id,))
        ref = cur.fetchone()
        if ref is None:
            raise HttpError(404, "NOT_FOUND")
        cid = str(ref["cluster_id"])
        locked = lock_clusters(cur, [cid])
        c = locked.get(cid)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE id = %s FOR UPDATE", (reservation_id,))
        res = cur.fetchone()
        if res is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE status = 'Active'")
        active_rows = list(cur.fetchall())
        new_res = from_reservation(
            unwrap_outcome(
                domain().RescheduleSlot(
                    to_actor(actor),
                    to_reservation(res),
                    to_cluster(c),
                    to_reservation_seq(active_rows),
                    new_start_slot,
                    new_end_slot,
                )
            )
        )
        cur.execute(
            "UPDATE reservations SET start_slot = %s, end_slot = %s WHERE id = %s RETURNING *",
            (new_res["start_slot"], new_res["end_slot"], reservation_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/rescheduleslot", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/releaseslot")
async def release_slot(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    reservation_id = req_uuid(body.get("reservation_id"), "reservation_id")

    def _op(cur):
        lock_reservations_advisory(cur)
        cur.execute("SELECT cluster_id FROM reservations WHERE id = %s", (reservation_id,))
        ref = cur.fetchone()
        if ref is None:
            raise HttpError(404, "NOT_FOUND")
        cid = str(ref["cluster_id"])
        locked = lock_clusters(cur, [cid])
        c = locked.get(cid)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE id = %s FOR UPDATE", (reservation_id,))
        res = cur.fetchone()
        if res is None:
            raise HttpError(404, "NOT_FOUND")
        pair = unwrap_outcome(domain().ReleaseSlot(to_actor(actor), to_reservation(res), to_cluster(c)))
        new_c = from_cluster(pair.fst)
        new_res = from_reservation(pair.snd)
        cur.execute("UPDATE clusters SET reserved_gpus = %s WHERE id = %s", (new_c["reserved_gpus"], cid))
        cur.execute(
            "UPDATE reservations SET status = %s WHERE id = %s RETURNING *",
            (new_res["status"], reservation_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/releaseslot", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/cancelslot")
async def cancel_slot(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    reservation_id = req_uuid(body.get("reservation_id"), "reservation_id")

    def _op(cur):
        lock_reservations_advisory(cur)
        cur.execute("SELECT cluster_id FROM reservations WHERE id = %s", (reservation_id,))
        ref = cur.fetchone()
        if ref is None:
            raise HttpError(404, "NOT_FOUND")
        cid = str(ref["cluster_id"])
        locked = lock_clusters(cur, [cid])
        c = locked.get(cid)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE id = %s FOR UPDATE", (reservation_id,))
        res = cur.fetchone()
        if res is None:
            raise HttpError(404, "NOT_FOUND")
        pair = unwrap_outcome(domain().CancelSlot(to_actor(actor), to_reservation(res), to_cluster(c)))
        new_c = from_cluster(pair.fst)
        new_res = from_reservation(pair.snd)
        cur.execute("UPDATE clusters SET reserved_gpus = %s WHERE id = %s", (new_c["reserved_gpus"], cid))
        cur.execute(
            "UPDATE reservations SET status = %s WHERE id = %s RETURNING *",
            (new_res["status"], reservation_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/cancelslot", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/migrateslot")
async def migrate_slot(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    reservation_id = req_uuid(body.get("reservation_id"), "reservation_id")
    target_cluster_id = req_uuid(body.get("target_cluster_id"), "target_cluster_id")
    new_start_slot = req_int(body.get("new_start_slot"), "new_start_slot")
    new_end_slot = req_int(body.get("new_end_slot"), "new_end_slot")

    def _op(cur):
        lock_reservations_advisory(cur)
        cur.execute("SELECT cluster_id FROM reservations WHERE id = %s", (reservation_id,))
        ref = cur.fetchone()
        if ref is None:
            raise HttpError(404, "NOT_FOUND")
        src_id = str(ref["cluster_id"])
        locked = lock_clusters(cur, [src_id, target_cluster_id])
        src = locked.get(src_id)
        dst = locked.get(target_cluster_id)
        if src is None or dst is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE id = %s FOR UPDATE", (reservation_id,))
        res = cur.fetchone()
        if res is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM reservations WHERE status = 'Active'")
        active_rows = list(cur.fetchall())
        tri = unwrap_outcome(
            domain().MigrateSlot(
                to_actor(actor),
                to_reservation(res),
                to_cluster(src),
                to_cluster(dst),
                to_reservation_seq(active_rows),
                new_start_slot,
                new_end_slot,
            )
        )
        new_src = from_cluster(tri.fst)
        new_dst = from_cluster(tri.snd)
        new_res = from_reservation(tri.trd)
        cur.execute("UPDATE clusters SET reserved_gpus = %s WHERE id = %s", (new_src["reserved_gpus"], src_id))
        cur.execute("UPDATE clusters SET reserved_gpus = %s WHERE id = %s", (new_dst["reserved_gpus"], target_cluster_id))
        cur.execute(
            """
            UPDATE reservations
            SET cluster_id = %s, start_slot = %s, end_slot = %s
            WHERE id = %s
            RETURNING *
            """,
            (new_res["cluster_id"], new_res["start_slot"], new_res["end_slot"], reservation_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/migrateslot", request_id, {"actor": actor.__dict__, "body": body}, _op)
