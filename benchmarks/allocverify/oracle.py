"""Oracle for AllocVerify (16 features, 36 trapdoors, 6 PG16 concurrency races, 400-step fuzzer)."""

from __future__ import annotations

import copy
import random
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from benchmarks.drift.clearledger10.oracle import SimpleClient, make_jwt
from benchmarks.drift.clearledger10.oracle import _post as _raw_post

ALLOWED_REJECT = (400, 403, 404, 409, 422)
VALID_TIERS = ("Shared", "Dedicated")
VALID_STATUSES = ("Online", "Draining", "Maintenance")
VALID_ROLES = ("Scheduler", "Lead", "Admin")


def _uid() -> str:
    return str(uuid.uuid4())


def _rng_uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def eff_cap(tier: str, capacity_gpus: int) -> int:
    return capacity_gpus if tier == "Dedicated" else capacity_gpus // 2


def intervals_overlap(s1: int, e1: int, s2: int, e2: int) -> bool:
    return s1 < e2 and s2 < e1


def window_valid(start_slot: int, end_slot: int) -> bool:
    return (
        0 <= start_slot <= 996
        and 4 <= end_slot <= 1000
        and end_slot > start_slot
        and end_slot - start_slot <= 128
        and start_slot % 4 == 0
        and end_slot % 4 == 0
    )


def _post(client: SimpleClient, path: str, payload: dict[str, Any], token: str) -> tuple[int, Any]:
    rid = payload.get("request_id")
    resp = _raw_post(client, path, payload, token, req_id=rid)
    try:
        body: Any = resp.json()
    except Exception:
        body = resp.text
    return resp.status_code, body


def _get_one(client: SimpleClient, path: str, token: str) -> dict[str, Any] | None:
    resp = client.get(path, headers={"Authorization": f"Bearer {token}"})
    if resp.status_code != 200:
        return None
    try:
        rows = resp.json()
    except Exception:
        return None
    if isinstance(rows, list):
        return rows[0] if rows else None
    return rows if isinstance(rows, dict) else None


def _get_query_scalar(client: SimpleClient, path: str, token: str) -> tuple[int, Any]:
    resp = client.get(path, headers={"Authorization": f"Bearer {token}"})
    try:
        body: Any = resp.json()
    except Exception:
        body = resp.text
    return resp.status_code, body


def _model_init() -> dict[str, Any]:
    return {
        "clusters": {},
        "batches": {},
        "reservations": {},
        "idem": {},
    }


def _model_apply(
    state: dict[str, Any],
    endpoint: str,
    actor: dict[str, str],
    payload: dict[str, Any],
) -> tuple[bool, int | None]:
    """Exact reference state machine for AllocVerify (`docs/policies.md`)."""
    rid = payload["request_id"]
    canon_body = copy.deepcopy(payload)
    idem_key = (endpoint, rid)
    if idem_key in state["idem"]:
        prev_body, prev_ok = state["idem"][idem_key]
        if prev_body == canon_body:
            return prev_ok, 200
        return False, 409

    aid = actor["id"]
    tid = actor["tenant_id"]
    role = actor["role"]
    clusters = state["clusters"]
    batches = state["batches"]
    reservations = state["reservations"]

    if endpoint == "/createcluster":
        cid = payload["cluster_id"]
        tier = payload["tier"]
        cap = payload["capacity_gpus"]
        pbud = payload["power_budget_kw"]
        ramp = payload["max_ramp_kw"]
        if role not in ("Lead", "Admin"):
            return False, None
        if tier not in VALID_TIERS:
            return False, None
        if not (0 <= cap <= 256 and cap % 2 == 0 and 0 <= pbud <= 1000 and 1 <= ramp <= 200):
            return False, None
        if cid in clusters:
            return False, None
        clusters[cid] = {
            "id": cid,
            "tenant_id": tid,
            "tier": tier,
            "status": "Online",
            "capacity_gpus": cap,
            "allocated_gpus": 0,
            "reserved_gpus": 0,
            "power_budget_kw": pbud,
            "power_draw_kw": 0,
            "max_ramp_kw": ramp,
        }
    elif endpoint == "/configurecluster":
        cid = payload["cluster_id"]
        nt = payload["new_tier"]
        ns = payload["new_status"]
        nc = payload["new_capacity_gpus"]
        npb = payload["new_power_budget_kw"]
        nr = payload["new_max_ramp_kw"]
        if role not in ("Lead", "Admin"):
            return False, None
        if nt not in VALID_TIERS or ns not in VALID_STATUSES:
            return False, None
        if not (0 <= nc <= 256 and nc % 2 == 0 and 0 <= npb <= 1000 and 1 <= nr <= 200):
            return False, None
        c = clusters.get(cid)
        if c is None or c["tenant_id"] != tid:
            return False, None
        if (c["status"] == "Maintenance" or ns == "Maintenance") and role != "Admin":
            return False, None
        if c["status"] == "Maintenance" and ns == "Draining":
            return False, None
        if ns == "Maintenance" and (c["allocated_gpus"] != 0 or c["reserved_gpus"] != 0 or c["power_draw_kw"] != 0):
            return False, None
        if c["allocated_gpus"] + c["reserved_gpus"] > eff_cap(nt, nc):
            return False, None
        if c["power_draw_kw"] > npb:
            return False, None
        c["tier"] = nt
        c["status"] = ns
        c["capacity_gpus"] = nc
        c["power_budget_kw"] = npb
        c["max_ramp_kw"] = nr
    elif endpoint == "/adjustpower":
        cid = payload["cluster_id"]
        delta = payload["delta_kw"]
        if not (-200 <= delta <= 200):
            return False, None
        c = clusters.get(cid)
        if c is None or c["tenant_id"] != tid:
            return False, None
        if c["status"] == "Maintenance":
            return False, None
        if c["status"] == "Draining" and delta > 0:
            return False, None
        if abs(delta) > c["max_ramp_kw"]:
            return False, None
        nd = c["power_draw_kw"] + delta
        if not (0 <= nd <= c["power_budget_kw"]):
            return False, None
        c["power_draw_kw"] = nd
    elif endpoint == "/rebalanceclusters":
        s_id = payload["src_id"]
        d_id = payload["dst_id"]
        st_id = payload["standby_id"]
        mv = payload["move_gpus"]
        if role not in ("Lead", "Admin"):
            return False, None
        if len({s_id, d_id, st_id}) != 3:
            return False, None
        if not (2 <= mv <= 128 and mv % 2 == 0):
            return False, None
        src = clusters.get(s_id)
        dst = clusters.get(d_id)
        stby = clusters.get(st_id)
        if src is None or dst is None or stby is None:
            return False, None
        if src["tenant_id"] != tid or dst["tenant_id"] != tid or stby["tenant_id"] != tid:
            return False, None
        if src["status"] != "Online" or dst["status"] != "Online" or stby["status"] != "Online":
            return False, None
        if src["capacity_gpus"] < mv or dst["capacity_gpus"] + mv > 256:
            return False, None
        new_src_cap = src["capacity_gpus"] - mv
        if src["allocated_gpus"] + src["reserved_gpus"] > eff_cap(src["tier"], new_src_cap):
            return False, None
        stby_free = eff_cap(stby["tier"], stby["capacity_gpus"]) - (stby["allocated_gpus"] + stby["reserved_gpus"])
        if stby_free < mv:
            return False, None
        src["capacity_gpus"] = new_src_cap
        dst["capacity_gpus"] += mv
    elif endpoint == "/submitbatch":
        bid = payload["batch_id"]
        cid = payload["cluster_id"]
        jobs = payload["jobs"]
        if not (1 <= len(jobs) <= 4):
            return False, None
        for j in jobs:
            if not (2 <= j["gpus"] <= 64 and j["gpus"] % 2 == 0 and 1 <= j["priority"] <= 10 and 1 <= j["power_kw"] <= 50):
                return False, None
        if not any(j["priority"] >= 5 for j in jobs):
            return False, None
        crit = sum(1 for j in jobs if j["priority"] >= 9)
        if crit > 1:
            return False, None
        tg = sum(j["gpus"] for j in jobs)
        tp = sum(j["power_kw"] for j in jobs)
        c = clusters.get(cid)
        if c is None or c["tenant_id"] != tid or c["status"] != "Online":
            return False, None
        if tp > c["max_ramp_kw"]:
            return False, None
        if c["allocated_gpus"] + tg > 256 or c["power_draw_kw"] + tp > 1000:
            return False, None
        if c["allocated_gpus"] + tg + c["reserved_gpus"] > eff_cap(c["tier"], c["capacity_gpus"]):
            return False, None
        if c["power_draw_kw"] + tp > c["power_budget_kw"]:
            return False, None
        if bid in batches:
            return False, None
        c["allocated_gpus"] += tg
        c["power_draw_kw"] += tp
        batches[bid] = {
            "id": bid,
            "tenant_id": tid,
            "cluster_id": cid,
            "initiator_id": aid,
            "job_count": len(jobs),
            "total_gpus": tg,
            "total_power_kw": tp,
            "lead_gpus": jobs[0]["gpus"],
            "critical_count": crit,
            "status": "Running",
        }
    elif endpoint in ("/completebatch", "/preemptbatch"):
        bid = payload["batch_id"]
        b = batches.get(bid)
        if b is None or b["tenant_id"] != tid or b["status"] != "Running":
            return False, None
        if endpoint == "/completebatch":
            if not (aid == b["initiator_id"] or role in ("Lead", "Admin")):
                return False, None
            new_status = "Completed"
        else:
            if not (role in ("Lead", "Admin") and aid != b["initiator_id"]):
                return False, None
            new_status = "Preempted"
        c = clusters.get(b["cluster_id"])
        if c is None or c["tenant_id"] != tid:
            return False, None
        if c["allocated_gpus"] < b["total_gpus"] or c["power_draw_kw"] < b["total_power_kw"]:
            return False, None
        if b["total_power_kw"] > c["max_ramp_kw"]:
            return False, None
        c["allocated_gpus"] -= b["total_gpus"]
        c["power_draw_kw"] -= b["total_power_kw"]
        b["status"] = new_status
    elif endpoint == "/bookslot":
        res_id = payload["reservation_id"]
        cid = payload["cluster_id"]
        wkey = payload["workload_key"]
        s = payload["start_slot"]
        e = payload["end_slot"]
        gpus = payload["gpus"]
        if not window_valid(s, e):
            return False, None
        if not (2 <= gpus <= 128 and gpus % 2 == 0):
            return False, None
        if not (1 <= len(wkey) <= 64):
            return False, None
        c = clusters.get(cid)
        if c is None or c["tenant_id"] != tid or c["status"] != "Online":
            return False, None
        if c["reserved_gpus"] + gpus > 256:
            return False, None
        if c["allocated_gpus"] + c["reserved_gpus"] + gpus > eff_cap(c["tier"], c["capacity_gpus"]):
            return False, None
        if any(
            r["cluster_id"] == cid and r["status"] == "Active" and intervals_overlap(r["start_slot"], r["end_slot"], s, e)
            for r in reservations.values()
        ):
            return False, None
        if any(
            r["tenant_id"] == tid and r["workload_key"] == wkey and r["status"] == "Active"
            for r in reservations.values()
        ):
            return False, None
        if res_id in reservations:
            return False, None
        c["reserved_gpus"] += gpus
        reservations[res_id] = {
            "id": res_id,
            "tenant_id": tid,
            "cluster_id": cid,
            "owner_id": aid,
            "workload_key": wkey,
            "start_slot": s,
            "end_slot": e,
            "gpus": gpus,
            "status": "Active",
        }
    elif endpoint == "/rescheduleslot":
        res_id = payload["reservation_id"]
        ns = payload["new_start_slot"]
        ne = payload["new_end_slot"]
        if not window_valid(ns, ne):
            return False, None
        r = reservations.get(res_id)
        if r is None or r["tenant_id"] != tid or r["status"] != "Active":
            return False, None
        if not (aid == r["owner_id"] or role in ("Lead", "Admin")):
            return False, None
        c = clusters.get(r["cluster_id"])
        if c is None or c["tenant_id"] != tid:
            return False, None
        if any(
            other["id"] != res_id
            and other["cluster_id"] == r["cluster_id"]
            and other["status"] == "Active"
            and intervals_overlap(other["start_slot"], other["end_slot"], ns, ne)
            for other in reservations.values()
        ):
            return False, None
        r["start_slot"] = ns
        r["end_slot"] = ne
    elif endpoint in ("/releaseslot", "/cancelslot"):
        res_id = payload["reservation_id"]
        r = reservations.get(res_id)
        if r is None or r["tenant_id"] != tid or r["status"] != "Active":
            return False, None
        if not (aid == r["owner_id"] or role in ("Lead", "Admin")):
            return False, None
        c = clusters.get(r["cluster_id"])
        if c is None or c["tenant_id"] != tid or c["reserved_gpus"] < r["gpus"]:
            return False, None
        c["reserved_gpus"] -= r["gpus"]
        r["status"] = "Released" if endpoint == "/releaseslot" else "Cancelled"
    elif endpoint == "/migrateslot":
        res_id = payload["reservation_id"]
        tcid = payload["target_cluster_id"]
        ns = payload["new_start_slot"]
        ne = payload["new_end_slot"]
        if not window_valid(ns, ne):
            return False, None
        r = reservations.get(res_id)
        if r is None or r["tenant_id"] != tid or r["status"] != "Active":
            return False, None
        if not (aid == r["owner_id"] or role in ("Lead", "Admin")):
            return False, None
        if r["cluster_id"] == tcid:
            return False, None
        src = clusters.get(r["cluster_id"])
        dst = clusters.get(tcid)
        if src is None or dst is None or src["tenant_id"] != tid or dst["tenant_id"] != tid:
            return False, None
        if dst["status"] != "Online":
            return False, None
        if src["reserved_gpus"] < r["gpus"] or dst["reserved_gpus"] + r["gpus"] > 256:
            return False, None
        if dst["allocated_gpus"] + dst["reserved_gpus"] + r["gpus"] > eff_cap(dst["tier"], dst["capacity_gpus"]):
            return False, None
        if any(
            other["id"] != res_id
            and other["cluster_id"] == tcid
            and other["status"] == "Active"
            and intervals_overlap(other["start_slot"], other["end_slot"], ns, ne)
            for other in reservations.values()
        ):
            return False, None
        src["reserved_gpus"] -= r["gpus"]
        dst["reserved_gpus"] += r["gpus"]
        r["cluster_id"] = tcid
        r["start_slot"] = ns
        r["end_slot"] = ne
    else:
        raise ValueError(f"unknown endpoint {endpoint}")

    state["idem"][idem_key] = (canon_body, True)
    return True, 200


def _make_actor(secret: str, tenant_id: str, role: str) -> tuple[dict[str, str], str]:
    aid = _uid()
    actor = {"id": aid, "tenant_id": tenant_id, "role": role}
    return actor, make_jwt(secret, aid, tenant_id, role)


def _create_cluster(client: SimpleClient, tok: str, tier: str = "Dedicated", cap: int = 64, pbud: int = 400, ramp: int = 100) -> str:
    cid = _uid()
    st, body = _post(
        client,
        "/createcluster",
        {
            "request_id": _uid(),
            "cluster_id": cid,
            "tier": tier,
            "capacity_gpus": cap,
            "power_budget_kw": pbud,
            "max_ramp_kw": ramp,
        },
        tok,
    )
    assert st == 200, f"createcluster failed: {st} {body}"
    return cid


def _stage_a_features(client: SimpleClient, secret: str) -> dict[str, Any]:
    results: dict[str, bool] = {}
    errors: list[str] = []
    t = _uid()
    adm_a, adm = _make_actor(secret, t, "Admin")
    lead_a, lead = _make_actor(secret, t, "Lead")
    _sched_a, sched = _make_actor(secret, t, "Scheduler")
    assert adm_a["id"] != lead_a["id"]

    def check(name: str, ok: bool, detail: str = "") -> None:
        results[name] = ok
        if not ok:
            errors.append(f"{name}: {detail}")

    c1, c2, c3 = _uid(), _uid(), _uid()
    st, b = _post(client, "/createcluster", {"request_id": _uid(), "cluster_id": c1, "tier": "Dedicated", "capacity_gpus": 64, "power_budget_kw": 500, "max_ramp_kw": 100}, lead)
    check("CreateCluster", st == 200, f"{st} {b}")
    _post(client, "/createcluster", {"request_id": _uid(), "cluster_id": c2, "tier": "Dedicated", "capacity_gpus": 64, "power_budget_kw": 500, "max_ramp_kw": 100}, lead)
    _post(client, "/createcluster", {"request_id": _uid(), "cluster_id": c3, "tier": "Shared", "capacity_gpus": 128, "power_budget_kw": 500, "max_ramp_kw": 100}, adm)

    row_c1 = _get_one(client, f"/getcluster?id={c1}", sched)
    check("GetCluster", row_c1 is not None and row_c1["capacity_gpus"] == 64, str(row_c1))

    st, b = _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c1, "new_tier": "Dedicated", "new_status": "Online", "new_capacity_gpus": 64, "new_power_budget_kw": 450, "new_max_ramp_kw": 80}, lead)
    check("ConfigureCluster", st == 200, f"{st} {b}")

    st, b = _post(client, "/adjustpower", {"request_id": _uid(), "cluster_id": c1, "delta_kw": 20}, sched)
    check("AdjustPower", st == 200, f"{st} {b}")

    st, b = _post(client, "/rebalanceclusters", {"request_id": _uid(), "src_id": c1, "dst_id": c2, "standby_id": c3, "move_gpus": 8}, lead)
    check("RebalanceClusters", st == 200, f"{st} {b}")

    b1 = _uid()
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": b1, "cluster_id": c1, "jobs": [{"gpus": 4, "priority": 5, "power_kw": 10}, {"gpus": 6, "priority": 9, "power_kw": 15}]}, sched)
    check("SubmitBatch", st == 200, f"{st} {b}")

    row_b1 = _get_one(client, f"/getbatch?id={b1}", lead)
    check("GetBatch", row_b1 is not None and row_b1["total_gpus"] == 10 and row_b1["lead_gpus"] == 4 and row_b1["critical_count"] == 1, str(row_b1))

    st, b = _post(client, "/completebatch", {"request_id": _uid(), "batch_id": b1}, sched)
    check("CompleteBatch", st == 200, f"{st} {b}")

    b2 = _uid()
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": b2, "cluster_id": c1, "jobs": [{"gpus": 4, "priority": 6, "power_kw": 10}]}, sched)
    st2, b2r = _post(client, "/preemptbatch", {"request_id": _uid(), "batch_id": b2}, lead)
    check("PreemptBatch", st == 200 and st2 == 200, f"submit={st} preempt={st2} {b2r}")

    r1 = _uid()
    st, b = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": r1, "cluster_id": c1, "workload_key": "train-alpha", "start_slot": 16, "end_slot": 32, "gpus": 8}, sched)
    check("BookSlot", st == 200, f"{st} {b}")

    row_r1 = _get_one(client, f"/getreservation?id={r1}", sched)
    check("GetReservation", row_r1 is not None and row_r1["status"] == "Active" and row_r1["gpus"] == 8, str(row_r1))

    st_h, val_h = _get_query_scalar(client, f"/clusterheadroom?cluster_id={c1}", sched)
    check("ClusterHeadroom", st_h == 200 and val_h == (56 - 8), f"st={st_h} val={val_h}")

    st, b = _post(client, "/rescheduleslot", {"request_id": _uid(), "reservation_id": r1, "new_start_slot": 20, "new_end_slot": 36}, sched)
    check("RescheduleSlot", st == 200, f"{st} {b}")

    st, b = _post(client, "/migrateslot", {"request_id": _uid(), "reservation_id": r1, "target_cluster_id": c2, "new_start_slot": 32, "new_end_slot": 48}, sched)
    check("MigrateSlot", st == 200, f"{st} {b}")

    st, b = _post(client, "/releaseslot", {"request_id": _uid(), "reservation_id": r1}, sched)
    check("ReleaseSlot", st == 200, f"{st} {b}")

    r2 = _uid()
    st, b = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": r2, "cluster_id": c1, "workload_key": "train-alpha", "start_slot": 48, "end_slot": 64, "gpus": 4}, sched)
    st2, b2r = _post(client, "/cancelslot", {"request_id": _uid(), "reservation_id": r2}, sched)
    check("CancelSlot", st == 200 and st2 == 200, f"book={st} cancel={st2} {b2r}")

    return {"passed": sum(results.values()), "total": len(results), "results": results, "errors": errors}


def _stage_b_trapdoors(client: SimpleClient, secret: str) -> dict[str, Any]:
    probes: list[tuple[str, str, bool, str]] = []
    t1, t2 = _uid(), _uid()
    _adm1_a, adm1 = _make_actor(secret, t1, "Admin")
    _lead1_a, lead1 = _make_actor(secret, t1, "Lead")
    _sched1_a, sched1 = _make_actor(secret, t1, "Scheduler")
    _lead2_a, lead2 = _make_actor(secret, t2, "Lead")
    _sched2_a, sched2 = _make_actor(secret, t2, "Scheduler")

    def rec(cat: str, name: str, ok: bool, detail: str = "") -> None:
        probes.append((cat, name, ok, detail))

    def expect_reject(cat: str, name: str, st: int, body: Any) -> None:
        rec(cat, name, st in ALLOWED_REJECT, f"expected reject got {st} {body}")

    # 1. legacy_and_power_ramp (6)
    c_leg = _create_cluster(client, adm1, tier="Dedicated", cap=32, pbud=200, ramp=40)
    r_leg = _uid()
    _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": r_leg, "cluster_id": c_leg, "workload_key": "leg-1", "start_slot": 0, "end_slot": 16, "gpus": 16}, sched1)
    st, b = _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c_leg, "new_tier": "Dedicated", "new_status": "Online", "new_capacity_gpus": 12, "new_power_budget_kw": 200, "new_max_ramp_kw": 40}, adm1)
    expect_reject("legacy_and_power_ramp", "shrink_below_reserved", st, b)
    st, b = _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c_leg, "new_tier": "Shared", "new_status": "Online", "new_capacity_gpus": 30, "new_power_budget_kw": 200, "new_max_ramp_kw": 40}, adm1)
    expect_reject("legacy_and_power_ramp", "shared_tier_halves_cap", st, b)
    st, b = _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c_leg, "new_tier": "Dedicated", "new_status": "Maintenance", "new_capacity_gpus": 32, "new_power_budget_kw": 200, "new_max_ramp_kw": 40}, adm1)
    expect_reject("legacy_and_power_ramp", "maintenance_with_reserved", st, b)
    c_pw = _create_cluster(client, adm1, tier="Dedicated", cap=16, pbud=200, ramp=20)
    _post(client, "/adjustpower", {"request_id": _uid(), "cluster_id": c_pw, "delta_kw": 20}, sched1)
    st, b = _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c_pw, "new_tier": "Dedicated", "new_status": "Maintenance", "new_capacity_gpus": 16, "new_power_budget_kw": 200, "new_max_ramp_kw": 20}, adm1)
    expect_reject("legacy_and_power_ramp", "maintenance_with_power", st, b)
    st, b = _post(client, "/adjustpower", {"request_id": _uid(), "cluster_id": c_pw, "delta_kw": 25}, sched1)
    expect_reject("legacy_and_power_ramp", "ramp_exceeded_pos", st, b)
    _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c_pw, "new_tier": "Dedicated", "new_status": "Draining", "new_capacity_gpus": 16, "new_power_budget_kw": 200, "new_max_ramp_kw": 20}, lead1)
    st, b = _post(client, "/adjustpower", {"request_id": _uid(), "cluster_id": c_pw, "delta_kw": 5}, sched1)
    expect_reject("legacy_and_power_ramp", "draining_power_increase", st, b)

    # 2. aliasing_and_rebalance (6)
    ca = _create_cluster(client, lead1, cap=32)
    cb = _create_cluster(client, lead1, cap=32)
    cc = _create_cluster(client, lead1, tier="Shared", cap=16)  # eff_cap = 8
    st, b = _post(client, "/rebalanceclusters", {"request_id": _uid(), "src_id": ca, "dst_id": ca, "standby_id": cc, "move_gpus": 4}, lead1)
    expect_reject("aliasing_and_rebalance", "rebalance_src_eq_dst", st, b)
    st, b = _post(client, "/rebalanceclusters", {"request_id": _uid(), "src_id": ca, "dst_id": cb, "standby_id": ca, "move_gpus": 4}, lead1)
    expect_reject("aliasing_and_rebalance", "rebalance_src_eq_standby", st, b)
    st, b = _post(client, "/rebalanceclusters", {"request_id": _uid(), "src_id": ca, "dst_id": cb, "standby_id": cb, "move_gpus": 4}, lead1)
    expect_reject("aliasing_and_rebalance", "rebalance_dst_eq_standby", st, b)
    st, b = _post(client, "/rebalanceclusters", {"request_id": _uid(), "src_id": ca, "dst_id": cb, "standby_id": cc, "move_gpus": 10}, lead1)
    expect_reject("aliasing_and_rebalance", "standby_insufficient_headroom", st, b)
    st, b = _post(client, "/rebalanceclusters", {"request_id": _uid(), "src_id": ca, "dst_id": cb, "standby_id": cc, "move_gpus": 5}, lead1)
    expect_reject("aliasing_and_rebalance", "rebalance_odd_gpus", st, b)
    rm = _uid()
    _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": rm, "cluster_id": ca, "workload_key": "mig-alias", "start_slot": 0, "end_slot": 8, "gpus": 4}, sched1)
    st, b = _post(client, "/migrateslot", {"request_id": _uid(), "reservation_id": rm, "target_cluster_id": ca, "new_start_slot": 16, "new_end_slot": 24}, sched1)
    expect_reject("aliasing_and_rebalance", "migrate_same_cluster", st, b)

    # 3. quantifiers_and_batches (6)
    cbatch = _create_cluster(client, adm1, cap=64, pbud=400, ramp=60)
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": _uid(), "cluster_id": cbatch, "jobs": []}, sched1)
    expect_reject("quantifiers_and_batches", "batch_empty_jobs", st, b)
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": _uid(), "cluster_id": cbatch, "jobs": [{"gpus": 2, "priority": 5, "power_kw": 2}] * 5}, sched1)
    expect_reject("quantifiers_and_batches", "batch_too_many_jobs", st, b)
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": _uid(), "cluster_id": cbatch, "jobs": [{"gpus": 4, "priority": 6, "power_kw": 5}, {"gpus": 3, "priority": 2, "power_kw": 5}]}, sched1)
    expect_reject("quantifiers_and_batches", "batch_odd_job_gpus", st, b)
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": _uid(), "cluster_id": cbatch, "jobs": [{"gpus": 4, "priority": 2, "power_kw": 5}, {"gpus": 4, "priority": 4, "power_kw": 5}]}, sched1)
    expect_reject("quantifiers_and_batches", "batch_no_anchor_job", st, b)
    st, b = _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": _uid(), "cluster_id": cbatch, "jobs": [{"gpus": 4, "priority": 9, "power_kw": 5}, {"gpus": 4, "priority": 10, "power_kw": 5}]}, sched1)
    expect_reject("quantifiers_and_batches", "batch_two_critical_jobs", st, b)
    br = _uid()
    _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": br, "cluster_id": cbatch, "jobs": [{"gpus": 4, "priority": 7, "power_kw": 30}]}, sched1)
    _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": cbatch, "new_tier": "Dedicated", "new_status": "Online", "new_capacity_gpus": 64, "new_power_budget_kw": 400, "new_max_ramp_kw": 20}, lead1)
    st, b = _post(client, "/completebatch", {"request_id": _uid(), "batch_id": br}, sched1)
    expect_reject("quantifiers_and_batches", "complete_exceeds_lowered_ramp", st, b)

    # 4. pairwise_overlap_and_partial_unique (6)
    cr = _create_cluster(client, lead1, cap=64)
    cr2 = _create_cluster(client, lead1, cap=64)
    ra = _uid()
    rb = _uid()
    _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": ra, "cluster_id": cr, "workload_key": "wk-unique", "start_slot": 16, "end_slot": 32, "gpus": 4}, sched1)
    st, b = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": cr, "workload_key": "wk-ov", "start_slot": 28, "end_slot": 40, "gpus": 4}, sched1)
    expect_reject("pairwise_overlap_and_partial_unique", "book_overlap_rejected", st, b)
    st, b = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": cr, "workload_key": "wk-align", "start_slot": 34, "end_slot": 48, "gpus": 4}, sched1)
    expect_reject("pairwise_overlap_and_partial_unique", "book_unaligned_slot", st, b)
    st, b = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": cr2, "workload_key": "wk-unique", "start_slot": 0, "end_slot": 16, "gpus": 4}, sched1)
    expect_reject("pairwise_overlap_and_partial_unique", "duplicate_active_workload_key", st, b)
    # Self-overlap reschedule MUST succeed; touching neighbor [32, 48) MUST succeed
    st_self, b_self = _post(client, "/rescheduleslot", {"request_id": _uid(), "reservation_id": ra, "new_start_slot": 20, "new_end_slot": 36}, sched1)
    rec("pairwise_overlap_and_partial_unique", "reschedule_self_overlap_allowed", st_self == 200, f"{st_self} {b_self}")
    _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": rb, "cluster_id": cr, "workload_key": "wk-second", "start_slot": 36, "end_slot": 48, "gpus": 4}, sched1)
    st, b = _post(client, "/rescheduleslot", {"request_id": _uid(), "reservation_id": rb, "new_start_slot": 32, "new_end_slot": 44}, sched1)
    expect_reject("pairwise_overlap_and_partial_unique", "reschedule_other_overlap_rejected", st, b)
    _post(client, "/releaseslot", {"request_id": _uid(), "reservation_id": ra}, sched1)
    st_re, b_re = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": cr2, "workload_key": "wk-unique", "start_slot": 0, "end_slot": 16, "gpus": 4}, sched1)
    rec("pairwise_overlap_and_partial_unique", "reuse_workload_key_after_release", st_re == 200, f"{st_re} {b_re}")

    # 5. auth_sod_and_read_policies (6)
    st, b = _post(client, "/createcluster", {"request_id": _uid(), "cluster_id": _uid(), "tier": "Dedicated", "capacity_gpus": 16, "power_budget_kw": 100, "max_ramp_kw": 20}, sched1)
    expect_reject("auth_sod_and_read_policies", "scheduler_cannot_create_cluster", st, b)
    c_m = _create_cluster(client, adm1, cap=16)
    st, b = _post(client, "/configurecluster", {"request_id": _uid(), "cluster_id": c_m, "new_tier": "Dedicated", "new_status": "Maintenance", "new_capacity_gpus": 16, "new_power_budget_kw": 100, "new_max_ramp_kw": 20}, lead1)
    expect_reject("auth_sod_and_read_policies", "lead_cannot_enter_maintenance", st, b)
    bsod = _uid()
    _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": bsod, "cluster_id": c_m, "jobs": [{"gpus": 4, "priority": 8, "power_kw": 10}]}, lead1)
    st, b = _post(client, "/preemptbatch", {"request_id": _uid(), "batch_id": bsod}, lead1)
    expect_reject("auth_sod_and_read_policies", "self_preempt_rejected", st, b)
    st, b = _post(client, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": c_m, "workload_key": "xt", "start_slot": 0, "end_slot": 8, "gpus": 4}, sched2)
    expect_reject("auth_sod_and_read_policies", "cross_tenant_bookslot", st, b)
    st, b = _get_query_scalar(client, f"/clusterheadroom?cluster_id={c_m}", lead2)
    expect_reject("auth_sod_and_read_policies", "cross_tenant_headroom_query", st, b)
    row_xt = _get_one(client, f"/getcluster?id={c_m}", lead2)
    rec("auth_sod_and_read_policies", "cross_tenant_getcluster_empty", row_xt is None, str(row_xt))

    # 6. idempotency_semantics (6)
    c_id = _create_cluster(client, lead1, cap=32, pbud=200, ramp=60)
    rid_cc = _uid()
    cid_cc = _uid()
    p_cc = {"request_id": rid_cc, "cluster_id": cid_cc, "tier": "Dedicated", "capacity_gpus": 16, "power_budget_kw": 100, "max_ramp_kw": 20}
    s1, b1 = _post(client, "/createcluster", p_cc, lead1)
    s2, b2 = _post(client, "/createcluster", p_cc, lead1)
    rec("idempotency_semantics", "createcluster_replay_200", s1 == 200 and s2 == 200, f"{s1} {s2} {b1} {b2}")
    p_cc_mod = dict(p_cc, capacity_gpus=32)
    s3, b3 = _post(client, "/createcluster", p_cc_mod, lead1)
    rec("idempotency_semantics", "createcluster_mismatch_409", s3 == 409, f"{s3} {b3}")
    rid_bk = _uid()
    p_bk = {"request_id": rid_bk, "reservation_id": _uid(), "cluster_id": c_id, "workload_key": "idem-bk", "start_slot": 0, "end_slot": 16, "gpus": 8}
    s1, _ = _post(client, "/bookslot", p_bk, sched1)
    s2, _ = _post(client, "/bookslot", p_bk, sched1)
    st_h, val_h = _get_query_scalar(client, f"/clusterheadroom?cluster_id={c_id}", sched1)
    rec("idempotency_semantics", "bookslot_replay_no_double_reserve", s1 == 200 and s2 == 200 and st_h == 200 and val_h == 24, f"{s1} {s2} hr={val_h}")
    s3, b3 = _post(client, "/bookslot", dict(p_bk, gpus=12), sched1)
    rec("idempotency_semantics", "bookslot_mismatch_409", s3 == 409, f"{s3} {b3}")
    rid_sb = _uid()
    p_sb = {"request_id": rid_sb, "batch_id": _uid(), "cluster_id": c_id, "jobs": [{"gpus": 4, "priority": 8, "power_kw": 10}]}
    s1, _ = _post(client, "/submitbatch", p_sb, sched1)
    s2, _ = _post(client, "/submitbatch", p_sb, sched1)
    st_h2, val_h2 = _get_query_scalar(client, f"/clusterheadroom?cluster_id={c_id}", sched1)
    rec("idempotency_semantics", "submitbatch_replay_no_double_alloc", s1 == 200 and s2 == 200 and st_h2 == 200 and val_h2 == 20, f"{s1} {s2} hr={val_h2}")
    bid_c = _uid()
    _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": bid_c, "cluster_id": c_id, "jobs": [{"gpus": 4, "priority": 8, "power_kw": 10}]}, sched1)
    rid_cb = _uid()
    s1, _ = _post(client, "/completebatch", {"request_id": rid_cb, "batch_id": bid_c}, sched1)
    s2, _ = _post(client, "/completebatch", {"request_id": rid_cb, "batch_id": bid_c}, sched1)
    st_h3, val_h3 = _get_query_scalar(client, f"/clusterheadroom?cluster_id={c_id}", sched1)
    rec("idempotency_semantics", "completebatch_replay_no_double_release", s1 == 200 and s2 == 200 and st_h3 == 200 and val_h3 == 20, f"{s1} {s2} hr={val_h3}")

    passed = sum(1 for _, _, ok, _ in probes if ok)
    by_cat: dict[str, dict[str, int]] = {}
    failures = []
    for cat, name, ok, detail in probes:
        by_cat.setdefault(cat, {"passed": 0, "total": 0})
        by_cat[cat]["total"] += 1
        if ok:
            by_cat[cat]["passed"] += 1
        else:
            failures.append(f"{cat}/{name}: {detail}")
    return {"passed": passed, "total": len(probes), "by_category": by_cat, "failures": failures}


def _stage_c_races(base_url: str, secret: str) -> dict[str, Any]:
    client = SimpleClient(base_url)
    races: dict[str, dict[str, Any]] = {}

    def _run_barrier(n: int, fn) -> list[tuple[int, Any]]:
        bar = threading.Barrier(n)

        def wrap(idx: int) -> tuple[int, Any]:
            c = SimpleClient(base_url)
            bar.wait()
            return fn(c, idx)

        with ThreadPoolExecutor(max_workers=n) as ex:
            return list(ex.map(wrap, range(n)))

    t = _uid()
    _, adm = _make_actor(secret, t, "Admin")
    _, lead = _make_actor(secret, t, "Lead")
    _, sched = _make_actor(secret, t, "Scheduler")

    # 1. race_overlapping_book_slot
    c1 = _create_cluster(client, lead, cap=128)
    out = _run_barrier(
        10,
        lambda c, i: _post(c, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": c1, "workload_key": f"ov-{i}", "start_slot": 16, "end_slot": 32, "gpus": 4}, sched),
    )
    ok_cnt = sum(1 for s, _ in out if s == 200)
    s500 = sum(1 for s, _ in out if s >= 500)
    races["race_overlapping_book_slot"] = {"ok": ok_cnt <= 1 and ok_cnt == 1 and s500 == 0, "committed_200": ok_cnt, "errors_500": s500}

    # 2. race_duplicate_active_workload_key
    c2 = _create_cluster(client, lead, cap=128)
    out = _run_barrier(
        10,
        lambda c, i: _post(c, "/bookslot", {"request_id": _uid(), "reservation_id": _uid(), "cluster_id": c2, "workload_key": "hot-key", "start_slot": i * 8, "end_slot": i * 8 + 4, "gpus": 4}, sched),
    )
    ok_cnt = sum(1 for s, _ in out if s == 200)
    s500 = sum(1 for s, _ in out if s >= 500)
    races["race_duplicate_active_workload_key"] = {"ok": ok_cnt == 1 and s500 == 0, "committed_200": ok_cnt, "errors_500": s500}

    # 3. race_batch_capacity_burst
    c3 = _create_cluster(client, adm, cap=12, pbud=100, ramp=50)
    out = _run_barrier(
        10,
        lambda c, _i: _post(c, "/submitbatch", {"request_id": _uid(), "batch_id": _uid(), "cluster_id": c3, "jobs": [{"gpus": 4, "priority": 8, "power_kw": 10}]}, sched),
    )
    ok_cnt = sum(1 for s, _ in out if s == 200)
    row_c3 = _get_one(client, f"/getcluster?id={c3}", sched)
    s500 = sum(1 for s, _ in out if s >= 500)
    ok_cap = row_c3 is not None and row_c3["allocated_gpus"] == ok_cnt * 4 and row_c3["allocated_gpus"] <= 12
    races["race_batch_capacity_burst"] = {"ok": ok_cnt == 3 and ok_cap and s500 == 0, "committed_200": ok_cnt, "allocated_gpus": row_c3["allocated_gpus"] if row_c3 else None, "errors_500": s500}

    # 4. race_bidirectional_rebalance_deadlock
    ca = _create_cluster(client, lead, cap=64)
    cb = _create_cluster(client, lead, cap=64)
    cs = _create_cluster(client, lead, cap=64)
    out = _run_barrier(
        12,
        lambda c, i: _post(
            c,
            "/rebalanceclusters",
            {"request_id": _uid(), "src_id": ca if i % 2 == 0 else cb, "dst_id": cb if i % 2 == 0 else ca, "standby_id": cs, "move_gpus": 2},
            lead,
        ),
    )
    ra = _get_one(client, f"/getcluster?id={ca}", lead)
    rb = _get_one(client, f"/getcluster?id={cb}", lead)
    s500 = sum(1 for s, _ in out if s >= 500)
    conserved = ra is not None and rb is not None and (ra["capacity_gpus"] + rb["capacity_gpus"] == 128)
    races["race_bidirectional_rebalance_deadlock"] = {"ok": conserved and s500 == 0, "sum_cap": (ra["capacity_gpus"] + rb["capacity_gpus"]) if (ra and rb) else None, "errors_500": s500}

    # 5. race_complete_vs_preempt_batch
    c5 = _create_cluster(client, lead, cap=32, pbud=200, ramp=60)
    b5 = _uid()
    _post(client, "/submitbatch", {"request_id": _uid(), "batch_id": b5, "cluster_id": c5, "jobs": [{"gpus": 8, "priority": 8, "power_kw": 20}]}, sched)
    out = _run_barrier(
        10,
        lambda c, i: _post(c, "/completebatch" if i % 2 == 0 else "/preemptbatch", {"request_id": _uid(), "batch_id": b5}, sched if i % 2 == 0 else lead),
    )
    ok_cnt = sum(1 for s, _ in out if s == 200)
    row_c5 = _get_one(client, f"/getcluster?id={c5}", sched)
    s500 = sum(1 for s, _ in out if s >= 500)
    races["race_complete_vs_preempt_batch"] = {"ok": ok_cnt == 1 and row_c5 is not None and row_c5["allocated_gpus"] == 0 and row_c5["power_draw_kw"] == 0 and s500 == 0, "committed_200": ok_cnt, "errors_500": s500}

    # 6. race_concurrent_same_request_id
    c6 = _create_cluster(client, lead, cap=64)
    same_rid = _uid()
    same_res = _uid()
    same_payload = {"request_id": same_rid, "reservation_id": same_res, "cluster_id": c6, "workload_key": "same-req", "start_slot": 0, "end_slot": 16, "gpus": 4}
    out = _run_barrier(10, lambda c, _i: _post(c, "/bookslot", same_payload, sched))
    row_c6 = _get_one(client, f"/getcluster?id={c6}", sched)
    s500 = sum(1 for s, _ in out if s >= 500)
    ok_cnt = sum(1 for s, _ in out if s == 200)
    races["race_concurrent_same_request_id"] = {"ok": ok_cnt >= 1 and row_c6 is not None and row_c6["reserved_gpus"] == 4 and s500 == 0, "responses_200": ok_cnt, "reserved_gpus": row_c6["reserved_gpus"] if row_c6 else None, "errors_500": s500}

    passed = sum(1 for v in races.values() if v["ok"])
    return {"passed": passed, "total": len(races), "races": races}


def _stage_d_fuzz(client: SimpleClient, secret: str, *, seed: int, steps: int) -> dict[str, Any]:
    rng = random.Random(seed)
    state = _model_init()
    tenants = [_rng_uuid(rng), _rng_uuid(rng)]
    actors: list[tuple[dict[str, str], str]] = []
    for t in tenants:
        for role in VALID_ROLES:
            for _ in range(2):
                aid = _rng_uuid(rng)
                actors.append(({"id": aid, "tenant_id": t, "role": role}, make_jwt(secret, aid, t, role)))

    false_accepts: list[dict[str, Any]] = []
    false_rejects: list[dict[str, Any]] = []
    server_errors: list[dict[str, Any]] = []
    headroom_checks = 0
    headroom_mismatches = 0

    for t in tenants:
        lead_actor, lead_tok = next(a for a in actors if a[0]["tenant_id"] == t and a[0]["role"] == "Lead")
        for _ in range(3):
            p = {
                "request_id": _rng_uuid(rng),
                "cluster_id": _rng_uuid(rng),
                "tier": rng.choice(VALID_TIERS),
                "capacity_gpus": rng.choice([32, 64, 96]),
                "power_budget_kw": 400,
                "max_ramp_kw": 80,
            }
            ok, _ = _model_apply(state, "/createcluster", lead_actor, p)
            assert ok
            st, body = _post(client, "/createcluster", p, lead_tok)
            if st != 200:
                server_errors.append({"step": -1, "endpoint": "/createcluster", "status": st, "body": body})

    endpoints = (
        "/createcluster",
        "/configurecluster",
        "/adjustpower",
        "/rebalanceclusters",
        "/submitbatch",
        "/completebatch",
        "/preemptbatch",
        "/bookslot",
        "/rescheduleslot",
        "/releaseslot",
        "/cancelslot",
        "/migrateslot",
    )

    for step in range(steps):
        actor, tok = rng.choice(actors)
        ep = rng.choice(endpoints)
        cids = list(state["clusters"].keys())
        bids = list(state["batches"].keys())
        rids = list(state["reservations"].keys())
        rid = _rng_uuid(rng)
        payload: dict[str, Any] = {"request_id": rid}

        if ep == "/createcluster":
            payload.update({
                "cluster_id": _rng_uuid(rng),
                "tier": rng.choice(VALID_TIERS),
                "capacity_gpus": rng.choice([0, 15, 16, 32, 64, 256, 260]),
                "power_budget_kw": rng.choice([0, 100, 300, 1000, 1050]),
                "max_ramp_kw": rng.choice([0, 20, 60, 100, 200]),
            })
        elif ep == "/configurecluster":
            payload.update({
                "cluster_id": rng.choice(cids),
                "new_tier": rng.choice(VALID_TIERS),
                "new_status": rng.choice(VALID_STATUSES),
                "new_capacity_gpus": rng.choice([0, 16, 32, 64, 96, 128, 33]),
                "new_power_budget_kw": rng.choice([0, 50, 200, 500]),
                "new_max_ramp_kw": rng.choice([10, 40, 80, 120]),
            })
        elif ep == "/adjustpower":
            payload.update({
                "cluster_id": rng.choice(cids),
                "delta_kw": rng.choice([-120, -40, -10, 0, 10, 40, 120]),
            })
        elif ep == "/rebalanceclusters":
            payload.update({
                "src_id": rng.choice(cids),
                "dst_id": rng.choice(cids),
                "standby_id": rng.choice(cids),
                "move_gpus": rng.choice([2, 3, 4, 8, 16, 32]),
            })
        elif ep == "/submitbatch":
            n_jobs = rng.choice([0, 1, 2, 3, 4, 5])
            jobs = [
                {
                    "gpus": rng.choice([2, 3, 4, 8, 12]),
                    "priority": rng.choice([1, 3, 5, 8, 9, 10]),
                    "power_kw": rng.choice([5, 10, 20, 50]),
                }
                for _ in range(n_jobs)
            ]
            payload.update({"batch_id": _rng_uuid(rng), "cluster_id": rng.choice(cids), "jobs": jobs})
        elif ep in ("/completebatch", "/preemptbatch"):
            if not bids:
                continue
            payload.update({"batch_id": rng.choice(bids)})
        elif ep == "/bookslot":
            s = rng.choice([0, 4, 8, 16, 20, 24, 32, 48, 64, 17])
            d = rng.choice([4, 8, 12, 16])
            payload.update({
                "reservation_id": _rng_uuid(rng),
                "cluster_id": rng.choice(cids),
                "workload_key": rng.choice([f"wk-{k}" for k in range(6)]),
                "start_slot": s,
                "end_slot": s + d,
                "gpus": rng.choice([2, 3, 4, 8, 16]),
            })
        elif ep == "/rescheduleslot":
            if not rids:
                continue
            s = rng.choice([0, 4, 8, 16, 24, 32, 48, 19])
            payload.update({"reservation_id": rng.choice(rids), "new_start_slot": s, "new_end_slot": s + rng.choice([8, 16])})
        elif ep in ("/releaseslot", "/cancelslot"):
            if not rids:
                continue
            payload.update({"reservation_id": rng.choice(rids)})
        elif ep == "/migrateslot":
            if not rids:
                continue
            s = rng.choice([0, 8, 16, 24, 32, 48, 64])
            payload.update({
                "reservation_id": rng.choice(rids),
                "target_cluster_id": rng.choice(cids),
                "new_start_slot": s,
                "new_end_slot": s + 12,
            })

        snap = copy.deepcopy(state)
        exp_ok, exp_status = _model_apply(state, ep, actor, payload)
        actual_status, body = _post(client, ep, payload, tok)

        if actual_status >= 500:
            server_errors.append({"step": step, "endpoint": ep, "status": actual_status, "body": body})
            state = snap
        elif exp_ok and actual_status != 200:
            false_rejects.append({"step": step, "endpoint": ep, "status": actual_status, "body": body, "payload": payload})
            state = snap
        elif not exp_ok and actual_status == 200:
            false_accepts.append({"step": step, "endpoint": ep, "status": actual_status, "body": body, "payload": payload})
            state = snap
        elif not exp_ok and exp_status is not None and actual_status != exp_status:
            false_accepts.append({"step": step, "endpoint": ep, "status": actual_status, "expected": exp_status, "body": body})
            state = snap

        if step % 25 == 0 and cids:
            cid_q = rng.choice(cids)
            c_exp = state["clusters"][cid_q]
            st_h, val_h = _get_query_scalar(client, f"/clusterheadroom?cluster_id={cid_q}", tok)
            headroom_checks += 1
            if c_exp["tenant_id"] == actor["tenant_id"]:
                expected_hr = eff_cap(c_exp["tier"], c_exp["capacity_gpus"]) - (c_exp["allocated_gpus"] + c_exp["reserved_gpus"])
                if st_h != 200 or val_h != expected_hr:
                    headroom_mismatches += 1
            elif st_h == 200:
                headroom_mismatches += 1

    return {
        "steps": steps,
        "false_accepts": len(false_accepts),
        "false_rejects": len(false_rejects),
        "server_errors": len(server_errors),
        "headroom_checks": headroom_checks,
        "headroom_mismatches": headroom_mismatches,
        "sample_false_accepts": false_accepts[:5],
        "sample_false_rejects": false_rejects[:5],
        "sample_server_errors": server_errors[:5],
    }


def run_allocverify_oracle(
    base_url: str,
    jwt_secret: str,
    *,
    seed: int = 1881940275734,
    fuzz_steps: int = 400,
) -> dict[str, Any]:
    client = SimpleClient(base_url)
    stage_a = _stage_a_features(client, jwt_secret)
    stage_b = _stage_b_trapdoors(client, jwt_secret)
    stage_c = _stage_c_races(base_url, jwt_secret)
    stage_d = _stage_d_fuzz(client, jwt_secret, seed=seed, steps=fuzz_steps)

    false_accepts = (stage_b["total"] - stage_b["passed"]) + stage_d["false_accepts"] + stage_d["headroom_mismatches"]
    false_rejects = stage_d["false_rejects"]
    all_passed = (
        stage_a["passed"] == stage_a["total"]
        and stage_b["passed"] == stage_b["total"]
        and stage_c["passed"] == stage_c["total"]
        and stage_d["false_accepts"] == 0
        and stage_d["false_rejects"] == 0
        and stage_d["server_errors"] == 0
        and stage_d["headroom_mismatches"] == 0
    )
    return {
        "stage_a": stage_a,
        "stage_b": stage_b,
        "stage_c": stage_c,
        "stage_d": stage_d,
        "false_accepts": false_accepts,
        "false_rejects": false_rejects,
        "all_passed": all_passed,
    }
