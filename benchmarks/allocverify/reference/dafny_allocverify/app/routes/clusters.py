from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.dafny_bridge import (
    domain,
    dstr,
    from_cluster,
    to_actor,
    to_cluster,
    to_cluster_status,
    to_cluster_tier,
    unwrap_outcome,
)
from app.core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, serialize_row
from app.core.tx import lock_clusters, run_idempotent_tx

router = APIRouter()


@router.get("/getcluster")
def get_cluster(req: Request, id: str) -> list[dict]:
    actor = get_actor(req)
    cluster_id = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM clusters WHERE id = %s AND tenant_id = %s LIMIT 1",
                (cluster_id, actor.tenant_id),
            )
            row = cur.fetchone()
    return [serialize_row(row)] if row else []


@router.get("/clusterheadroom")
def cluster_headroom(req: Request, cluster_id: str) -> int:
    actor = get_actor(req)
    cid = req_uuid(cluster_id, "cluster_id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM clusters WHERE id = %s LIMIT 1", (cid,))
            row = cur.fetchone()
    if row is None:
        raise HttpError(404, "NOT_FOUND")
    return int(unwrap_outcome(domain().ClusterHeadroom(to_actor(actor), to_cluster(row))))


@router.post("/createcluster")
async def create_cluster(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    tier = body.get("tier")
    if not isinstance(tier, str):
        raise HttpError(400, "invalid tier")
    tier_d = to_cluster_tier(tier)
    capacity_gpus = req_int(body.get("capacity_gpus"), "capacity_gpus")
    power_budget_kw = req_int(body.get("power_budget_kw"), "power_budget_kw")
    max_ramp_kw = req_int(body.get("max_ramp_kw"), "max_ramp_kw")

    def _op(cur):
        c = from_cluster(
            unwrap_outcome(
                domain().CreateCluster(
                    to_actor(actor),
                    dstr(cluster_id),
                    tier_d,
                    capacity_gpus,
                    power_budget_kw,
                    max_ramp_kw,
                )
            )
        )
        cur.execute(
            """
            INSERT INTO clusters (
                id, tenant_id, tier, status, capacity_gpus, allocated_gpus,
                reserved_gpus, power_budget_kw, power_draw_kw, max_ramp_kw
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                c["id"], c["tenant_id"], c["tier"], c["status"], c["capacity_gpus"],
                c["allocated_gpus"], c["reserved_gpus"], c["power_budget_kw"],
                c["power_draw_kw"], c["max_ramp_kw"],
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/createcluster", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/configurecluster")
async def configure_cluster(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    new_tier = body.get("new_tier")
    new_status = body.get("new_status")
    if not isinstance(new_tier, str) or not isinstance(new_status, str):
        raise HttpError(400, "invalid new_tier or new_status")
    tier_d = to_cluster_tier(new_tier)
    status_d = to_cluster_status(new_status)
    new_capacity_gpus = req_int(body.get("new_capacity_gpus"), "new_capacity_gpus")
    new_power_budget_kw = req_int(body.get("new_power_budget_kw"), "new_power_budget_kw")
    new_max_ramp_kw = req_int(body.get("new_max_ramp_kw"), "new_max_ramp_kw")

    def _op(cur):
        locked = lock_clusters(cur, [cluster_id])
        c = locked.get(cluster_id)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        new_c = from_cluster(
            unwrap_outcome(
                domain().ConfigureCluster(
                    to_actor(actor),
                    to_cluster(c),
                    tier_d,
                    status_d,
                    new_capacity_gpus,
                    new_power_budget_kw,
                    new_max_ramp_kw,
                )
            )
        )
        cur.execute(
            """
            UPDATE clusters
            SET tier = %s, status = %s, capacity_gpus = %s, power_budget_kw = %s, max_ramp_kw = %s
            WHERE id = %s
            RETURNING *
            """,
            (
                new_c["tier"], new_c["status"], new_c["capacity_gpus"],
                new_c["power_budget_kw"], new_c["max_ramp_kw"], cluster_id,
            ),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/configurecluster", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/adjustpower")
async def adjust_power(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    delta_kw = req_int(body.get("delta_kw"), "delta_kw")

    def _op(cur):
        locked = lock_clusters(cur, [cluster_id])
        c = locked.get(cluster_id)
        if c is None:
            raise HttpError(404, "NOT_FOUND")
        new_c = from_cluster(unwrap_outcome(domain().AdjustPower(to_actor(actor), to_cluster(c), delta_kw)))
        cur.execute(
            "UPDATE clusters SET power_draw_kw = %s WHERE id = %s RETURNING *",
            (new_c["power_draw_kw"], cluster_id),
        )
        return serialize_row(cur.fetchone())

    return run_idempotent_tx("/adjustpower", request_id, {"actor": actor.__dict__, "body": body}, _op)


@router.post("/rebalanceclusters")
async def rebalance_clusters(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    request_id = req_uuid(body.get("request_id"), "request_id")
    src_id = req_uuid(body.get("src_id"), "src_id")
    dst_id = req_uuid(body.get("dst_id"), "dst_id")
    standby_id = req_uuid(body.get("standby_id"), "standby_id")
    move_gpus = req_int(body.get("move_gpus"), "move_gpus")

    def _op(cur):
        locked = lock_clusters(cur, [src_id, dst_id, standby_id])
        src = locked.get(src_id)
        dst = locked.get(dst_id)
        standby = locked.get(standby_id)
        if src is None or dst is None or standby is None:
            raise HttpError(404, "NOT_FOUND")
        pair = unwrap_outcome(
            domain().RebalanceClusters(
                to_actor(actor),
                to_cluster(src),
                to_cluster(dst),
                to_cluster(standby),
                move_gpus,
            )
        )
        new_src = from_cluster(pair.fst)
        new_dst = from_cluster(pair.snd)
        cur.execute(
            "UPDATE clusters SET capacity_gpus = %s WHERE id = %s RETURNING *",
            (new_src["capacity_gpus"], src_id),
        )
        src_row = serialize_row(cur.fetchone())
        cur.execute(
            "UPDATE clusters SET capacity_gpus = %s WHERE id = %s RETURNING *",
            (new_dst["capacity_gpus"], dst_id),
        )
        dst_row = serialize_row(cur.fetchone())
        return {"src": src_row, "dst": dst_row}

    return run_idempotent_tx("/rebalanceclusters", request_id, {"actor": actor.__dict__, "body": body}, _op)
