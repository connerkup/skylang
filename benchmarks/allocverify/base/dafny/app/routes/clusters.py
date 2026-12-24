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


@router.post("/createcluster")
async def create_cluster(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    tier = body.get("tier")
    if not isinstance(tier, str):
        raise HttpError(400, "invalid tier")
    tier_d = to_cluster_tier(tier)
    capacity_gpus = req_int(body.get("capacity_gpus"), "capacity_gpus")
    power_budget_kw = req_int(body.get("power_budget_kw"), "power_budget_kw")
    max_ramp_kw = req_int(body.get("max_ramp_kw"), "max_ramp_kw")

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
    with db_conn() as conn:
        with conn.cursor() as cur:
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
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/configurecluster")
async def configure_cluster(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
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

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM clusters WHERE id = %s", (cluster_id,))
            c = cur.fetchone()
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
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/adjustpower")
async def adjust_power(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    delta_kw = req_int(body.get("delta_kw"), "delta_kw")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM clusters WHERE id = %s", (cluster_id,))
            c = cur.fetchone()
            if c is None:
                raise HttpError(404, "NOT_FOUND")
            new_c = from_cluster(unwrap_outcome(domain().AdjustPower(to_actor(actor), to_cluster(c), delta_kw)))
            cur.execute(
                "UPDATE clusters SET power_draw_kw = %s WHERE id = %s RETURNING *",
                (new_c["power_draw_kw"], cluster_id),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


@router.post("/rebalanceclusters")
async def rebalance_clusters(req: Request) -> dict:
    get_actor(req)
    raise HttpError(501, "RebalanceClusters not implemented")


@router.get("/clusterheadroom")
def cluster_headroom(req: Request, cluster_id: str) -> int:
    get_actor(req)
    req_uuid(cluster_id, "cluster_id")
    raise HttpError(501, "ClusterHeadroom not implemented")
