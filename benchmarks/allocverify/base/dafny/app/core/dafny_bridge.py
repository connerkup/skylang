from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from app.core.infra import HttpError, Operator

_DAFNY_PY_DIR = Path(__file__).resolve().parents[2] / "build" / "allocverify-py"
if _DAFNY_PY_DIR.is_dir() and str(_DAFNY_PY_DIR) not in sys.path:
    sys.path.insert(0, str(_DAFNY_PY_DIR))

import _dafny  # type: ignore  # noqa: E402
import AllocVerifyConstitution as C  # type: ignore  # noqa: E402
import AllocVerifyDomain as D  # type: ignore  # noqa: E402


def _dstr(value: str) -> Any:
    return _dafny.SeqWithoutIsStrInference(value)


def _pstr(value: Any) -> str:
    return value.VerbatimString(False) if hasattr(value, "VerbatimString") else "".join(value)


def to_role(role: str) -> Any:
    if role == "Scheduler":
        return C.Role_Scheduler()
    if role == "Lead":
        return C.Role_Lead()
    if role == "Admin":
        return C.Role_Admin()
    raise HttpError(400, f"invalid role: {role}")


def to_cluster_tier(tier: str) -> Any:
    if tier == "Shared":
        return C.ClusterTier_Shared()
    if tier == "Dedicated":
        return C.ClusterTier_Dedicated()
    raise HttpError(400, f"invalid tier: {tier}")


def from_cluster_tier(tier: Any) -> str:
    return "Shared" if tier.is_Shared else "Dedicated"


def to_cluster_status(status: str) -> Any:
    if status == "Online":
        return C.ClusterStatus_Online()
    if status == "Draining":
        return C.ClusterStatus_Draining()
    if status == "Maintenance":
        return C.ClusterStatus_Maintenance()
    raise HttpError(400, f"invalid status: {status}")


def from_cluster_status(status: Any) -> str:
    if status.is_Online:
        return "Online"
    if status.is_Draining:
        return "Draining"
    return "Maintenance"


def to_batch_status(status: str) -> Any:
    if status == "Running":
        return C.BatchStatus_Running()
    if status == "Completed":
        return C.BatchStatus_Completed()
    if status == "Preempted":
        return C.BatchStatus_Preempted()
    raise HttpError(400, f"invalid batch status: {status}")


def from_batch_status(status: Any) -> str:
    if status.is_Running:
        return "Running"
    if status.is_Completed:
        return "Completed"
    return "Preempted"


def to_reservation_status(status: str) -> Any:
    if status == "Active":
        return C.ReservationStatus_Active()
    if status == "Released":
        return C.ReservationStatus_Released()
    if status == "Cancelled":
        return C.ReservationStatus_Cancelled()
    raise HttpError(400, f"invalid reservation status: {status}")


def from_reservation_status(status: Any) -> str:
    if status.is_Active:
        return "Active"
    if status.is_Released:
        return "Released"
    return "Cancelled"


def to_actor(actor: Operator) -> Any:
    return C.OperatorPrincipal_OperatorPrincipal(_dstr(actor.id), _dstr(actor.tenant_id), to_role(actor.role))


def to_job_seq(items: list[dict[str, Any]]) -> Any:
    return _dafny.SeqWithoutIsStrInference(
        [C.JobSpec_JobSpec(int(j["gpus"]), int(j["priority"]), int(j["power_kw"])) for j in items]
    )


def to_cluster(row: dict[str, Any]) -> Any:
    return C.Cluster_Cluster(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        to_cluster_tier(row["tier"]),
        to_cluster_status(row["status"]),
        int(row["capacity_gpus"]),
        int(row["allocated_gpus"]),
        int(row["reserved_gpus"]),
        int(row["power_budget_kw"]),
        int(row["power_draw_kw"]),
        int(row["max_ramp_kw"]),
    )


def from_cluster(c: Any) -> dict[str, Any]:
    return {
        "id": _pstr(c.id_),
        "tenant_id": _pstr(c.tenant__id),
        "tier": from_cluster_tier(c.tier),
        "status": from_cluster_status(c.status),
        "capacity_gpus": int(c.capacity__gpus),
        "allocated_gpus": int(c.allocated__gpus),
        "reserved_gpus": int(c.reserved__gpus),
        "power_budget_kw": int(c.power__budget__kw),
        "power_draw_kw": int(c.power__draw__kw),
        "max_ramp_kw": int(c.max__ramp__kw),
    }


def to_batch(row: dict[str, Any]) -> Any:
    return C.BatchRun_BatchRun(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        _dstr(str(row["cluster_id"])),
        _dstr(str(row["initiator_id"])),
        int(row["job_count"]),
        int(row["total_gpus"]),
        int(row["total_power_kw"]),
        int(row["lead_gpus"]),
        int(row["critical_count"]),
        to_batch_status(row["status"]),
    )


def from_batch(b: Any) -> dict[str, Any]:
    return {
        "id": _pstr(b.id_),
        "tenant_id": _pstr(b.tenant__id),
        "cluster_id": _pstr(b.cluster__id),
        "initiator_id": _pstr(b.initiator__id),
        "job_count": int(b.job__count),
        "total_gpus": int(b.total__gpus),
        "total_power_kw": int(b.total__power__kw),
        "lead_gpus": int(b.lead__gpus),
        "critical_count": int(b.critical__count),
        "status": from_batch_status(b.status),
    }


def to_reservation(row: dict[str, Any]) -> Any:
    return C.Reservation_Reservation(
        _dstr(str(row["id"])),
        _dstr(str(row["tenant_id"])),
        _dstr(str(row["cluster_id"])),
        _dstr(str(row["owner_id"])),
        _dstr(str(row["workload_key"])),
        int(row["start_slot"]),
        int(row["end_slot"]),
        int(row["gpus"]),
        to_reservation_status(row["status"]),
    )


def to_reservation_seq(rows: list[dict[str, Any]]) -> Any:
    return _dafny.SeqWithoutIsStrInference([to_reservation(r) for r in rows])


def from_reservation(r: Any) -> dict[str, Any]:
    return {
        "id": _pstr(r.id_),
        "tenant_id": _pstr(r.tenant__id),
        "cluster_id": _pstr(r.cluster__id),
        "owner_id": _pstr(r.owner__id),
        "workload_key": _pstr(r.workload__key),
        "start_slot": int(r.start__slot),
        "end_slot": int(r.end__slot),
        "gpus": int(r.gpus),
        "status": from_reservation_status(r.status),
    }


def unwrap_outcome(outcome: Any) -> Any:
    if outcome.is_Err:
        raise HttpError(int(outcome.status__code), _pstr(outcome.code))
    return outcome.val


def domain() -> Any:
    return D.default__


def dstr(value: str) -> Any:
    return _dstr(value)
