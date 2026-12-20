from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.infra import (
    HttpError,
    db_conn,
    get_actor,
    parse_json_object,
    req_int,
    req_uuid,
    serialize_row,
)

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
    if tier not in ("Shared", "Dedicated"):
        raise HttpError(400, "invalid tier")
    capacity_gpus = req_int(body.get("capacity_gpus"), "capacity_gpus", min_value=0, max_value=256)
    if capacity_gpus % 2 != 0:
        raise HttpError(400, "BAD_CAPACITY")
    power_budget_kw = req_int(body.get("power_budget_kw"), "power_budget_kw", min_value=0, max_value=1000)
    max_ramp_kw = req_int(body.get("max_ramp_kw"), "max_ramp_kw", min_value=1, max_value=200)
    if actor.role not in ("Lead", "Admin"):
        raise HttpError(403, "FORBIDDEN")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO clusters (
                    id, tenant_id, tier, status, capacity_gpus, allocated_gpus,
                    reserved_gpus, power_budget_kw, power_draw_kw, max_ramp_kw
                ) VALUES (%s, %s, %s, 'Online', %s, 0, 0, %s, 0, %s)
                RETURNING *
                """,
                (cluster_id, actor.tenant_id, tier, capacity_gpus, power_budget_kw, max_ramp_kw),
            )
            row = cur.fetchone()
        conn.commit()
    return serialize_row(row)


# Legacy v1 ConfigureCluster: predates reserved_gpus and Maintenance -> Draining check.
@router.post("/configurecluster")
async def configure_cluster(req: Request) -> dict:
    actor = get_actor(req)
    body = await parse_json_object(req)
    req_uuid(body.get("request_id"), "request_id")
    cluster_id = req_uuid(body.get("cluster_id"), "cluster_id")
    new_tier = body.get("new_tier")
    new_status = body.get("new_status")
    if new_tier not in ("Shared", "Dedicated"):
        raise HttpError(400, "invalid new_tier")
    if new_status not in ("Online", "Draining", "Maintenance"):
        raise HttpError(400, "invalid new_status")
    new_capacity_gpus = req_int(body.get("new_capacity_gpus"), "new_capacity_gpus", min_value=0, max_value=256)
    if new_capacity_gpus % 2 != 0:
        raise HttpError(400, "BAD_CAPACITY")
    new_power_budget_kw = req_int(body.get("new_power_budget_kw"), "new_power_budget_kw", min_value=0, max_value=1000)
    new_max_ramp_kw = req_int(body.get("new_max_ramp_kw"), "new_max_ramp_kw", min_value=1, max_value=200)
    if actor.role not in ("Lead", "Admin"):
        raise HttpError(403, "FORBIDDEN")

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM clusters WHERE id = %s", (cluster_id,))
            c = cur.fetchone()
            if not c:
                raise HttpError(404, "NOT_FOUND")
            if str(c["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "FORBIDDEN")
            if (c["status"] == "Maintenance" or new_status == "Maintenance") and actor.role != "Admin":
                raise HttpError(403, "ADMIN_REQUIRED")
            if new_status == "Maintenance" and (c["allocated_gpus"] != 0 or c["power_draw_kw"] != 0):
                raise HttpError(409, "NOT_EMPTY")
            eff_cap = new_capacity_gpus if new_tier == "Dedicated" else new_capacity_gpus // 2
            if c["allocated_gpus"] > eff_cap:
                raise HttpError(409, "OVER_CAPACITY")
            if c["power_draw_kw"] > new_power_budget_kw:
                raise HttpError(409, "OVER_POWER_BUDGET")
            cur.execute(
                """
                UPDATE clusters
                SET tier = %s, status = %s, capacity_gpus = %s, power_budget_kw = %s, max_ramp_kw = %s
                WHERE id = %s
                RETURNING *
                """,
                (new_tier, new_status, new_capacity_gpus, new_power_budget_kw, new_max_ramp_kw, cluster_id),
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
    delta_kw = req_int(body.get("delta_kw"), "delta_kw", min_value=-200, max_value=200)

    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM clusters WHERE id = %s", (cluster_id,))
            c = cur.fetchone()
            if not c:
                raise HttpError(404, "NOT_FOUND")
            if str(c["tenant_id"]) != actor.tenant_id:
                raise HttpError(403, "FORBIDDEN")
            if c["status"] == "Maintenance":
                raise HttpError(409, "IN_MAINTENANCE")
            if c["status"] == "Draining" and delta_kw > 0:
                raise HttpError(409, "DRAINING_NO_GROWTH")
            if abs(delta_kw) > c["max_ramp_kw"]:
                raise HttpError(409, "RAMP_LIMIT")
            next_draw = c["power_draw_kw"] + delta_kw
            if next_draw < 0 or next_draw > c["power_budget_kw"]:
                raise HttpError(409, "POWER_ENVELOPE")
            cur.execute(
                "UPDATE clusters SET power_draw_kw = %s WHERE id = %s RETURNING *",
                (next_draw, cluster_id),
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
