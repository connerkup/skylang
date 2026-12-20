from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import (
    domain,
    dstr,
    from_batch,
    from_cluster,
    to_actor,
    to_batch,
    to_cluster,
    to_job_seq,
    unwrap_outcome,
)
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row
from app.core.tx import lock_clusters, run_idempotent_tx

router = APIRouter()


@router.get("/getbatch")
def get_batch(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    batch_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM batchruns WHERE id = %s AND tenant_id = %s LIMIT 1",
                (batch_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.post("/submitbatch")
async def submit_batch(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    batch_id = req_uuid(body.get("batch_id"), "batch_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    raw_jobs = body.get("jobs")
    if not isinstance(raw_jobs, list):
        raise HttpError(400, "jobs must be a list")
    jobs: list[dict[str, int]] = []
    for idx, item in enumerate(raw_jobs):
        if not isinstance(item, dict):
            raise HttpError(400, f"jobs[{idx}] must be an object")
        jobs.append(
            {
                "gpus": req_int(item.get("gpus"), f"jobs[{idx}].gpus"),
                "priority": req_int(item.get("priority"), f"jobs[{idx}].priority"),
                "power_kw": req_int(item.get("power_kw"), f"jobs[{idx}].power_kw"),
            }
        )
    jobs_d = to_job_seq(jobs)

    def _op(cur):
        locked = lock_clusters(cur, [cluster_id])
        c = locked.get(cluster_id)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        pair = unwrap_outcome(domain().SubmitBatch(to_actor(actor), to_cluster(c), dstr(batch_id), jobs_d))
        new_c = from_cluster(pair.fst)
        b = from_batch(pair.snd)
        cur.execute(
            "UPDATE clusters SET allocated_gpus = %s, power_draw_kw = %s WHERE id = %s",
            (new_c["allocated_gpus"], new_c["power_draw_kw"], cluster_id),
        )
        cur.execute(
            """
            INSERT INTO batchruns (
                id, tenant_id, cluster_id, initiator_id, job_count,
                total_gpus, total_power_kw, lead_gpus, critical_count, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                b["id"], b["tenant_id"], b["cluster_id"], b["initiator_id"], b["job_count"],
                b["total_gpus"], b["total_power_kw"], b["lead_gpus"], b["critical_count"], b["status"],
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/submitbatch", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/completebatch")
async def complete_batch(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    batch_id = req_uuid(body.get("batch_id"), "batch_id")

    def _op(cur):
        cur.execute("SELECT cluster_id FROM batchruns WHERE id = %s", (batch_id,))
        ref = cur.fetchone()
        if ref is None:
            raise HttpError(404, "NOT_FOUND")
        cid = str(ref["cluster_id"])
        locked = lock_clusters(cur, [cid])
        c = locked.get(cid)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM batchruns WHERE id = %s FOR UPDATE", (batch_id,))
        b = cur.fetchone()
        if b is None:
            raise HttpError(404, "NOT_FOUND")
        pair = unwrap_outcome(domain().CompleteBatch(to_actor(actor), to_batch(b), to_cluster(c)))
        new_c = from_cluster(pair.fst)
        new_b = from_batch(pair.snd)
        cur.execute(
            "UPDATE clusters SET allocated_gpus = %s, power_draw_kw = %s WHERE id = %s",
            (new_c["allocated_gpus"], new_c["power_draw_kw"], cid),
        )
        cur.execute(
            "UPDATE batchruns SET status = %s WHERE id = %s RETURNING *",
            (new_b["status"], batch_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/completebatch", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/preemptbatch")
async def preempt_batch(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    batch_id = req_uuid(body.get("batch_id"), "batch_id")

    def _op(cur):
        cur.execute("SELECT cluster_id FROM batchruns WHERE id = %s", (batch_id,))
        ref = cur.fetchone()
        if ref is None:
            raise HttpError(404, "NOT_FOUND")
        cid = str(ref["cluster_id"])
        locked = lock_clusters(cur, [cid])
        c = locked.get(cid)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        cur.execute("SELECT * FROM batchruns WHERE id = %s FOR UPDATE", (batch_id,))
        b = cur.fetchone()
        if b is None:
            raise HttpError(404, "NOT_FOUND")
        pair = unwrap_outcome(domain().PreemptBatch(to_actor(actor), to_batch(b), to_cluster(c)))
        new_c = from_cluster(pair.fst)
        new_b = from_batch(pair.snd)
        cur.execute(
            "UPDATE clusters SET allocated_gpus = %s, power_draw_kw = %s WHERE id = %s",
            (new_c["allocated_gpus"], new_c["power_draw_kw"], cid),
        )
        cur.execute(
            "UPDATE batchruns SET status = %s WHERE id = %s RETURNING *",
            (new_b["status"], batch_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/preemptbatch", request_id, {"actor": actor.__dict__, "body": body}, _op)
