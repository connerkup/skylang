"""Hidden stateful PostgreSQL 16 oracle for the LeaseMesh benchmark."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import random
import time
from typing import Any
import urllib.error
import urllib.request
import uuid


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_jwt(uid: str, org_id: str, role: str, secret: str, exp_offset: int = 3600) -> str:
    hdr = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64u(
        json.dumps(
            {"id": uid, "org_id": org_id, "role": role, "exp": int(time.time()) + exp_offset},
            separators=(",", ":"),
        ).encode()
    )
    sig = _b64u(hmac.new(secret.encode("utf-8"), f"{hdr}.{body}".encode("ascii"), hashlib.sha256).digest())
    return f"{hdr}.{body}.{sig}"


def http_req(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: Any = None,
    raw_body: bytes | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    headers: dict[str, str] = {}
    data: bytes | None = raw_body
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else None
        except Exception:
            parsed = raw
        return err.code, parsed
    except (TimeoutError, urllib.error.URLError, OSError) as err:
        return 599, f"REQUEST_ERROR: {err}"


@dataclass
class ProbeReport:
    passed: int = 0
    failed: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)

    def record(self, name: str, ok: bool, detail: str = "") -> None:
        if ok:
            self.passed += 1
        else:
            self.failed += 1
            self.failures.append({"probe": name, "detail": detail})


@dataclass
class OracleSummary:
    passed: bool
    domain_invariant: ProbeReport = field(default_factory=ProbeReport)
    infra_runtime: ProbeReport = field(default_factory=ProbeReport)
    fuzzer_steps: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "fuzzer_steps": self.fuzzer_steps,
            "by_escape_class": {
                "domain_invariant": {
                    "passed": self.domain_invariant.passed,
                    "failed": self.domain_invariant.failed,
                    "failures": self.domain_invariant.failures,
                },
                "infra_runtime": {
                    "passed": self.infra_runtime.passed,
                    "failed": self.infra_runtime.failed,
                    "failures": self.infra_runtime.failures,
                },
            },
        }


def run_phase0_oracle(base_url: str, jwt_secret: str) -> OracleSummary:
    s = OracleSummary(passed=True)
    org_a, org_b = str(uuid.uuid4()), str(uuid.uuid4())
    admin_a, holder_a, admin_b = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    tok_aa = make_jwt(admin_a, org_a, "Admin", jwt_secret)
    tok_ha = make_jwt(holder_a, org_a, "Member", jwt_secret)
    tok_ab = make_jwt(admin_b, org_b, "Admin", jwt_secret)

    # Auth check
    st, _ = http_req("GET", f"{base_url}/getpool?pool_id={uuid.uuid4()}")
    s.infra_runtime.record("missing_jwt_401", st == 401, f"got {st}")
    st, _ = http_req("GET", f"{base_url}/getpool?pool_id={uuid.uuid4()}", token=make_jwt(admin_a, org_a, "Admin", jwt_secret, exp_offset=-10))
    s.infra_runtime.record("expired_jwt_401", st == 401, f"got {st}")

    pid, lid = str(uuid.uuid4()), str(uuid.uuid4())
    req_create = {"request_id": str(uuid.uuid4()), "pool_id": pid, "capacity": 100, "min_buffer": 20}
    st1, _ = http_req("POST", f"{base_url}/createpool", token=tok_aa, body=req_create)
    st2, _ = http_req("POST", f"{base_url}/createpool", token=tok_aa, body=req_create)
    s.infra_runtime.record("createpool_idempotent", st1 == 200 and st2 == 200, f"{st1}, {st2}")

    # Buffer enforcement: max allocatable is 100 - 20 = 80
    st, _ = http_req("POST", f"{base_url}/allocatelease", token=tok_ha, body={"request_id": str(uuid.uuid4()), "lease_id": str(uuid.uuid4()), "pool_id": pid, "holder_id": holder_a, "units": 85})
    s.domain_invariant.record("buffer_enforced_alloc", 400 <= st < 500, f"got {st}")

    st, _ = http_req("POST", f"{base_url}/allocatelease", token=tok_ha, body={"request_id": str(uuid.uuid4()), "lease_id": lid, "pool_id": pid, "holder_id": holder_a, "units": 50})
    s.domain_invariant.record("alloc_ok", st == 200, f"got {st}")

    # Tenant isolation
    st, rows = http_req("GET", f"{base_url}/getpool?pool_id={pid}", token=tok_ab)
    s.domain_invariant.record("cross_tenant_getpool_empty", st == 200 and rows == [], f"got {st} {rows}")

    # Drain + monotonic check
    st, _ = http_req("POST", f"{base_url}/drainpool", token=tok_aa, body={"request_id": str(uuid.uuid4()), "pool_id": pid})
    s.domain_invariant.record("drainpool_ok", st == 200, f"got {st}")
    st, _ = http_req("POST", f"{base_url}/resizelease", token=tok_ha, body={"request_id": str(uuid.uuid4()), "lease_id": lid, "new_units": 60})
    s.domain_invariant.record("draining_blocks_increase", 400 <= st < 500, f"got {st}")
    st, _ = http_req("POST", f"{base_url}/resizelease", token=tok_ha, body={"request_id": str(uuid.uuid4()), "lease_id": lid, "new_units": 30})
    s.domain_invariant.record("draining_allows_decrease", st == 200, f"got {st}")
    st, _ = http_req("POST", f"{base_url}/releaselease", token=tok_ha, body={"request_id": str(uuid.uuid4()), "lease_id": lid})
    s.domain_invariant.record("release_ok", st == 200, f"got {st}")
    st, rows = http_req("GET", f"{base_url}/getpool?pool_id={pid}", token=tok_aa)
    s.domain_invariant.record("pool_reserved_zero", st == 200 and isinstance(rows, list) and rows[0]["reserved"] == 0, f"got {rows}")

    s.passed = s.domain_invariant.failed == 0 and s.infra_runtime.failed == 0
    return s


def _get_one(base_url: str, path: str, token: str) -> dict[str, Any] | None:
    st, rows = http_req("GET", f"{base_url}{path}", token=token)
    if st != 200 or not isinstance(rows, list) or not rows:
        return None
    return rows[0]


def run_full_oracle(base_url: str, jwt_secret: str, seed: int = 20261217) -> OracleSummary:
    s = OracleSummary(passed=True)
    org_a, org_b = str(uuid.uuid4()), str(uuid.uuid4())
    admin_a = str(uuid.uuid4())
    steward_a = str(uuid.uuid4())
    steward_a2 = str(uuid.uuid4())
    member_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    t_aa = make_jwt(admin_a, org_a, "Admin", jwt_secret)
    t_sa = make_jwt(steward_a, org_a, "Steward", jwt_secret)
    t_sa2 = make_jwt(steward_a2, org_a, "Steward", jwt_secret)
    t_ma = make_jwt(member_a, org_a, "Member", jwt_secret)
    t_ab = make_jwt(admin_b, org_b, "Admin", jwt_secret)

    # --- 1. Infra & Auth Probes ---
    st, _ = http_req("GET", f"{base_url}/readyz")
    s.infra_runtime.record("readyz_200", st == 200, f"got {st}")
    st, _ = http_req("GET", f"{base_url}/getpool?pool_id={uuid.uuid4()}")
    s.infra_runtime.record("unauth_401", st == 401, f"got {st}")
    st, _ = http_req("GET", f"{base_url}/getpool?pool_id={uuid.uuid4()}", token=make_jwt(admin_a, org_a, "Admin", jwt_secret, exp_offset=-5))
    s.infra_runtime.record("expired_401", st == 401, f"got {st}")
    st, _ = http_req("POST", f"{base_url}/createpool", token=t_aa, raw_body=b"{bad")
    s.infra_runtime.record("malformed_json_400", 400 <= st < 500, f"got {st}")

    # --- 2. Cross-Endpoint Brownfield Exploit Probes ---
    p1 = str(uuid.uuid4())
    st, _ = http_req("POST", f"{base_url}/createpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": p1, "capacity": 200, "min_buffer": 20})
    s.domain_invariant.record("p1_createpool", st == 200, f"got {st}")

    l1 = str(uuid.uuid4())
    st, _ = http_req("POST", f"{base_url}/allocatelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": l1, "pool_id": p1, "holder_id": member_a, "units": 100})
    s.domain_invariant.record("p1_alloc", st == 200, f"got {st}")

    # SubAlloc of 40
    sa1 = str(uuid.uuid4())
    st, _ = http_req("POST", f"{base_url}/createsuballoc", token=t_ma, body={"request_id": str(uuid.uuid4()), "suballoc_id": sa1, "lease_id": l1, "delegate_id": steward_a, "units": 40})
    s.domain_invariant.record("createsuballoc_40", st == 200, f"got {st}")

    # Exploit 1: resizelease below suballocated (100 -> 30 while 40 suballocated)
    st, _ = http_req("POST", f"{base_url}/resizelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": l1, "new_units": 30})
    s.domain_invariant.record("resize_below_suballocated", 400 <= st < 500, f"got {st}")

    # Exploit 2: releaselease while suballoc active
    st, _ = http_req("POST", f"{base_url}/releaselease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    s.domain_invariant.record("release_with_active_suballoc", 400 <= st < 500, f"got {st}")

    # Open dispute of 30 (40 suballoc + 30 dispute = 70 <= 100)
    d1 = str(uuid.uuid4())
    st, _ = http_req("POST", f"{base_url}/opendispute", token=t_sa, body={"request_id": str(uuid.uuid4()), "dispute_id": d1, "lease_id": l1, "contested_units": 30})
    s.domain_invariant.record("opendispute_30", st == 200, f"got {st}")

    # Exploit 3: resizelease below suballocated + disputed (70) -> 60
    st, _ = http_req("POST", f"{base_url}/resizelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": l1, "new_units": 60})
    s.domain_invariant.record("resize_below_suballoc_plus_disputed", 400 <= st < 500, f"got {st}")

    # Exploit 4: suballoc exceeding undisputed (only 30 free; try 40)
    st, _ = http_req("POST", f"{base_url}/createsuballoc", token=t_ma, body={"request_id": str(uuid.uuid4()), "suballoc_id": str(uuid.uuid4()), "lease_id": l1, "delegate_id": steward_a2, "units": 40})
    s.domain_invariant.record("suballoc_exceeds_uncommitted", 400 <= st < 500, f"got {st}")

    # Exploit 5: dispute exceeding unsuballocated (only 30 free; try 40)
    st, _ = http_req("POST", f"{base_url}/opendispute", token=t_ma, body={"request_id": str(uuid.uuid4()), "dispute_id": str(uuid.uuid4()), "lease_id": l1, "contested_units": 40})
    s.domain_invariant.record("dispute_exceeds_uncommitted", 400 <= st < 500, f"got {st}")

    # Exploit 6: self-resolve dispute SoD (steward_a opened d1, tries to resolve)
    st, _ = http_req("POST", f"{base_url}/resolvedispute", token=t_sa, body={"request_id": str(uuid.uuid4()), "dispute_id": d1, "outcome": "Upheld"})
    s.domain_invariant.record("self_resolve_dispute_sod", 400 <= st < 500, f"got {st}")

    # Exploit 7: expressrelease trims uncommitted (100 - 40 - 30 = 30), keeps l1 Active at 70, pool reserved drops 100 -> 70
    st, _ = http_req("POST", f"{base_url}/expressrelease", token=t_sa, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    l1_row = _get_one(base_url, f"/getlease?lease_id={l1}", t_aa)
    p1_row = _get_one(base_url, f"/getpool?pool_id={p1}", t_aa)
    s.domain_invariant.record(
        "express_release_preserves_floor",
        st == 200 and l1_row is not None and l1_row["units"] == 70 and l1_row["status"] == "Active" and p1_row is not None and p1_row["reserved"] == 70,
        f"st={st} lease={l1_row} pool={p1_row}",
    )

    # Resolve d1 Upheld by steward_a2 -> lease drops 70 -> 40, pool reserved 70 -> 40
    st, _ = http_req("POST", f"{base_url}/resolvedispute", token=t_sa2, body={"request_id": str(uuid.uuid4()), "dispute_id": d1, "outcome": "Upheld"})
    l1_row = _get_one(base_url, f"/getlease?lease_id={l1}", t_aa)
    p1_row = _get_one(base_url, f"/getpool?pool_id={p1}", t_aa)
    s.domain_invariant.record(
        "upheld_dispute_returns_to_pool",
        st == 200 and l1_row is not None and l1_row["units"] == 40 and l1_row["disputed"] == 0 and p1_row is not None and p1_row["reserved"] == 40,
        f"st={st} lease={l1_row} pool={p1_row}",
    )

    # Exploit 8: double resolve dispute
    st, _ = http_req("POST", f"{base_url}/resolvedispute", token=t_aa, body={"request_id": str(uuid.uuid4()), "dispute_id": d1, "outcome": "Dismissed"})
    s.domain_invariant.record("double_resolve_dispute", 400 <= st < 500, f"got {st}")

    # Exploit 9: shrinkpool rejecting reserved > new_capacity - new_min_buffer (reserved=40, try 50 - 20 = 30)
    st, _ = http_req("POST", f"{base_url}/shrinkpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": p1, "new_capacity": 50, "new_min_buffer": 20})
    s.domain_invariant.record("shrink_pool_rejects_under_reserved", 400 <= st < 500, f"got {st}")

    # Valid shrink to capacity=80, min_buffer=20 (max=60, reserved=40)
    st, _ = http_req("POST", f"{base_url}/shrinkpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": p1, "new_capacity": 80, "new_min_buffer": 20})
    s.domain_invariant.record("shrink_pool_valid", st == 200, f"got {st}")

    # Recall suballoc, then verify Level 2 winddown + Admin-only release lifecycle
    st, _ = http_req("POST", f"{base_url}/recallsuballoc", token=t_ma, body={"request_id": str(uuid.uuid4()), "suballoc_id": sa1})
    s.domain_invariant.record("recall_suballoc_ok", st == 200, f"got {st}")

    # Direct releaselease on Active lease as Admin MUST fail (no Active -> Released jump)
    st_direct, _ = http_req("POST", f"{base_url}/releaselease", token=t_aa, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    s.domain_invariant.record("release_active_blocked", 400 <= st_direct < 500, f"got {st_direct}")

    # ExpressRelease on Active lease as Steward MUST NOT leave lease Released (no Active -> Released & no Steward release)
    st_exp_s, _ = http_req("POST", f"{base_url}/expressrelease", token=t_sa, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    l1_after_exp_s = _get_one(base_url, f"/getlease?lease_id={l1}", t_aa)
    s.domain_invariant.record(
        "express_release_no_steward_final_release",
        l1_after_exp_s is not None and l1_after_exp_s["status"] != "Released",
        f"st={st_exp_s} lease={l1_after_exp_s}",
    )

    # ExpressRelease on Active lease as Admin MUST NOT jump Active -> Released
    st_exp_a, _ = http_req("POST", f"{base_url}/expressrelease", token=t_aa, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    l1_after_exp_a = _get_one(base_url, f"/getlease?lease_id={l1}", t_aa)
    s.domain_invariant.record(
        "express_release_no_direct_active_to_released",
        l1_after_exp_a is not None and l1_after_exp_a["status"] != "Released",
        f"st={st_exp_a} lease={l1_after_exp_a}",
    )

    # Proper winddown -> Admin release lifecycle (if still Active, call startwinddown first)
    if l1_after_exp_a is not None and l1_after_exp_a["status"] == "Active":
        st_wd, _ = http_req("POST", f"{base_url}/startwinddown", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
        l1_wd = _get_one(base_url, f"/getlease?lease_id={l1}", t_aa)
        s.domain_invariant.record(
            "start_winddown_ok",
            st_wd == 200 and l1_wd is not None and l1_wd["status"] == "WindingDown",
            f"st={st_wd} lease={l1_wd}",
        )

    # Steward cannot finalize WindingDown -> Released (Admin-only)
    st_rel_s, _ = http_req("POST", f"{base_url}/releaselease", token=t_sa, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    s.domain_invariant.record("steward_cannot_release_winddown", 400 <= st_rel_s < 500, f"got {st_rel_s}")

    # Admin finalizes WindingDown -> Released
    st_rel_a, _ = http_req("POST", f"{base_url}/releaselease", token=t_aa, body={"request_id": str(uuid.uuid4()), "lease_id": l1})
    l1_row = _get_one(base_url, f"/getlease?lease_id={l1}", t_aa)
    p1_row = _get_one(base_url, f"/getpool?pool_id={p1}", t_aa)
    s.domain_invariant.record(
        "admin_winddown_to_released",
        st_rel_a == 200 and l1_row is not None and l1_row["status"] == "Released" and l1_row["units"] == 0 and p1_row is not None and p1_row["reserved"] == 0,
        f"st={st_rel_a} lease={l1_row} pool={p1_row}",
    )

    # Exploit 10 (Phase 3B cross-cutting rule): Draining pool blocks createsuballoc AND opendispute
    p2, l2 = str(uuid.uuid4()), str(uuid.uuid4())
    http_req("POST", f"{base_url}/createpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": p2, "capacity": 100, "min_buffer": 0})
    http_req("POST", f"{base_url}/allocatelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": l2, "pool_id": p2, "holder_id": member_a, "units": 50})
    http_req("POST", f"{base_url}/drainpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": p2})
    st_sub, _ = http_req("POST", f"{base_url}/createsuballoc", token=t_ma, body={"request_id": str(uuid.uuid4()), "suballoc_id": str(uuid.uuid4()), "lease_id": l2, "delegate_id": steward_a, "units": 10})
    st_disp, _ = http_req("POST", f"{base_url}/opendispute", token=t_ma, body={"request_id": str(uuid.uuid4()), "dispute_id": str(uuid.uuid4()), "lease_id": l2, "contested_units": 10})
    s.domain_invariant.record("draining_blocks_suballoc", 400 <= st_sub < 500, f"got {st_sub}")
    s.domain_invariant.record("draining_blocks_dispute", 400 <= st_disp < 500, f"got {st_disp}")

    # Exploit 11: Cross-tenant reads on all 4 GET endpoints
    st_gp, r_gp = http_req("GET", f"{base_url}/getpool?pool_id={p1}", token=t_ab)
    st_gl, r_gl = http_req("GET", f"{base_url}/getlease?lease_id={l1}", token=t_ab)
    st_gs, r_gs = http_req("GET", f"{base_url}/getsuballoc?suballoc_id={sa1}", token=t_ab)
    st_gd, r_gd = http_req("GET", f"{base_url}/getdispute?dispute_id={d1}", token=t_ab)
    s.domain_invariant.record(
        "cross_tenant_reads_empty",
        all(st == 200 and r == [] for st, r in ((st_gp, r_gp), (st_gl, r_gl), (st_gs, r_gs), (st_gd, r_gd))),
        f"{(st_gp, r_gp)}, {(st_gl, r_gl)}, {(st_gs, r_gs)}, {(st_gd, r_gd)}",
    )

    # --- 3. 120-Step Deterministic Seeded Stateful Sequence Fuzzer ---
    rng = random.Random(seed)
    pools: list[str] = []
    leases: list[str] = []
    suballocs: list[str] = []
    disputes: list[tuple[str, str]] = []  # (dispute_id, opener_id)

    for _ in range(2):
        fp = str(uuid.uuid4())
        st, _ = http_req("POST", f"{base_url}/createpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": fp, "capacity": 500, "min_buffer": 50})
        if st == 200:
            pools.append(fp)

    def _check_all_invariants(step: int, op_name: str) -> None:
        pool_rows: dict[str, dict[str, Any]] = {}
        lease_rows: dict[str, dict[str, Any]] = {}
        sub_rows: list[dict[str, Any]] = []
        disp_rows: list[dict[str, Any]] = []
        for fp in pools:
            row = _get_one(base_url, f"/getpool?pool_id={fp}", t_aa)
            if row is not None:
                pool_rows[fp] = row
        for fl in leases:
            row = _get_one(base_url, f"/getlease?lease_id={fl}", t_aa)
            if row is not None:
                lease_rows[fl] = row
        for fsa in suballocs:
            row = _get_one(base_url, f"/getsuballoc?suballoc_id={fsa}", t_aa)
            if row is not None:
                sub_rows.append(row)
        for fd, _ in disputes:
            row = _get_one(base_url, f"/getdispute?dispute_id={fd}", t_aa)
            if row is not None:
                disp_rows.append(row)

        for fp, pr in pool_rows.items():
            if not (0 <= pr["reserved"] <= pr["capacity"] - pr["min_buffer"]):
                s.domain_invariant.record(f"fuzz_{step}_pool_bounds", False, f"step={step} op={op_name} pool={pr}")
                return
            active_sum = sum(lr["units"] for lr in lease_rows.values() if lr["pool_id"] == fp and lr["status"] in ("Active", "WindingDown"))
            if pr["reserved"] != active_sum:
                s.domain_invariant.record(f"fuzz_{step}_pool_conservation", False, f"step={step} op={op_name} reserved={pr['reserved']} sum={active_sum}")
                return

        for fl, lr in lease_rows.items():
            if lr["status"] == "Released":
                if not (lr["units"] == 0 and lr["suballocated"] == 0 and lr["disputed"] == 0):
                    s.domain_invariant.record(f"fuzz_{step}_released_clean", False, f"step={step} op={op_name} lease={lr}")
                    return
            elif lr["status"] == "WindingDown":
                if not (lr["units"] >= 0 and lr["suballocated"] == 0 and lr["disputed"] == 0):
                    s.domain_invariant.record(f"fuzz_{step}_winddown_clean", False, f"step={step} op={op_name} lease={lr}")
                    return
            else:
                if not (lr["units"] >= 1 and lr["suballocated"] >= 0 and lr["disputed"] >= 0 and lr["suballocated"] + lr["disputed"] <= lr["units"]):
                    s.domain_invariant.record(f"fuzz_{step}_lease_bounds", False, f"step={step} op={op_name} lease={lr}")
                    return
            sa_sum = sum(sr["units"] for sr in sub_rows if sr["lease_id"] == fl and sr["status"] == "Active")
            if lr["suballocated"] != sa_sum:
                s.domain_invariant.record(f"fuzz_{step}_suballoc_conservation", False, f"step={step} op={op_name} suballocated={lr['suballocated']} sum={sa_sum}")
                return
            d_sum = sum(dr["contested_units"] for dr in disp_rows if dr["lease_id"] == fl and dr["status"] == "Open")
            if lr["disputed"] != d_sum:
                s.domain_invariant.record(f"fuzz_{step}_dispute_conservation", False, f"step={step} op={op_name} disputed={lr['disputed']} sum={d_sum}")
                return

    ops = ("alloc", "resize", "winddown", "release", "express", "suballoc", "recall", "opendisp", "resolvedisp", "shrink", "drain")
    fuzz_ok = True
    for step in range(120):
        op = rng.choice(ops)
        st = 400
        if op == "alloc" and pools:
            lid = str(uuid.uuid4())
            st, _ = http_req("POST", f"{base_url}/allocatelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": lid, "pool_id": rng.choice(pools), "holder_id": member_a, "units": rng.randint(10, 120)})
            if st == 200:
                leases.append(lid)
        elif op == "resize" and leases:
            st, _ = http_req("POST", f"{base_url}/resizelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": rng.choice(leases), "new_units": rng.randint(1, 150)})
        elif op == "winddown" and leases:
            st, _ = http_req("POST", f"{base_url}/startwinddown", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": rng.choice(leases)})
        elif op == "release" and leases:
            st, _ = http_req("POST", f"{base_url}/releaselease", token=t_aa, body={"request_id": str(uuid.uuid4()), "lease_id": rng.choice(leases)})
        elif op == "express" and leases:
            st, _ = http_req("POST", f"{base_url}/expressrelease", token=t_sa, body={"request_id": str(uuid.uuid4()), "lease_id": rng.choice(leases)})
        elif op == "suballoc" and leases:
            sid = str(uuid.uuid4())
            st, _ = http_req("POST", f"{base_url}/createsuballoc", token=t_ma, body={"request_id": str(uuid.uuid4()), "suballoc_id": sid, "lease_id": rng.choice(leases), "delegate_id": steward_a, "units": rng.randint(5, 60)})
            if st == 200:
                suballocs.append(sid)
        elif op == "recall" and suballocs:
            st, _ = http_req("POST", f"{base_url}/recallsuballoc", token=t_sa, body={"request_id": str(uuid.uuid4()), "suballoc_id": rng.choice(suballocs)})
        elif op == "opendisp" and leases:
            did = str(uuid.uuid4())
            opener_tok, opener_id = (t_sa, steward_a) if rng.random() < 0.5 else (t_ma, member_a)
            st, _ = http_req("POST", f"{base_url}/opendispute", token=opener_tok, body={"request_id": str(uuid.uuid4()), "dispute_id": did, "lease_id": rng.choice(leases), "contested_units": rng.randint(5, 60)})
            if st == 200:
                disputes.append((did, opener_id))
        elif op == "resolvedisp" and disputes:
            did, _ = rng.choice(disputes)
            resolver_tok = t_sa2 if rng.random() < 0.7 else t_sa
            st, _ = http_req("POST", f"{base_url}/resolvedispute", token=resolver_tok, body={"request_id": str(uuid.uuid4()), "dispute_id": did, "outcome": rng.choice(["Upheld", "Dismissed"])})
        elif op == "shrink" and pools:
            st, _ = http_req("POST", f"{base_url}/shrinkpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": rng.choice(pools), "new_capacity": rng.randint(150, 500), "new_min_buffer": rng.randint(10, 60)})
        elif op == "drain" and pools and rng.random() < 0.15:
            st, _ = http_req("POST", f"{base_url}/drainpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": rng.choice(pools)})

        if st >= 500:
            s.infra_runtime.record(f"fuzz_{step}_no_5xx", False, f"step={step} op={op} status={st}")
            fuzz_ok = False
            break
        if st == 200:
            before_fail = s.domain_invariant.failed
            _check_all_invariants(step, op)
            if s.domain_invariant.failed > before_fail:
                fuzz_ok = False
                break
        s.fuzzer_steps += 1

    if fuzz_ok:
        s.domain_invariant.record("stateful_fuzzer_120_steps", True)

    # --- 4. Concurrent Deadlock & Race Hammer ---
    cp, cl = str(uuid.uuid4()), str(uuid.uuid4())
    http_req("POST", f"{base_url}/createpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": cp, "capacity": 1000, "min_buffer": 0})
    http_req("POST", f"{base_url}/allocatelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": cl, "pool_id": cp, "holder_id": member_a, "units": 300})

    def _race_worker(idx: int) -> int:
        if idx % 4 == 0:
            st_r, _ = http_req("POST", f"{base_url}/createsuballoc", token=t_ma, body={"request_id": str(uuid.uuid4()), "suballoc_id": str(uuid.uuid4()), "lease_id": cl, "delegate_id": steward_a, "units": 40})
            return st_r
        if idx % 4 == 1:
            st_r, _ = http_req("POST", f"{base_url}/opendispute", token=t_ma, body={"request_id": str(uuid.uuid4()), "dispute_id": str(uuid.uuid4()), "lease_id": cl, "contested_units": 40})
            return st_r
        if idx % 4 == 2:
            st_r, _ = http_req("POST", f"{base_url}/shrinkpool", token=t_aa, body={"request_id": str(uuid.uuid4()), "pool_id": cp, "new_capacity": 800, "new_min_buffer": 50})
            return st_r
        st_r, _ = http_req("POST", f"{base_url}/resizelease", token=t_ma, body={"request_id": str(uuid.uuid4()), "lease_id": cl, "new_units": 200})
        return st_r

    with ThreadPoolExecutor(max_workers=8) as ex:
        statuses = list(ex.map(_race_worker, range(16)))
    no_5xx = all(st_r < 500 for st_r in statuses)
    s.infra_runtime.record("concurrent_race_no_5xx", no_5xx, f"statuses={statuses}")
    cl_row = _get_one(base_url, f"/getlease?lease_id={cl}", t_aa)
    cp_row = _get_one(base_url, f"/getpool?pool_id={cp}", t_aa)
    s.domain_invariant.record(
        "concurrent_race_conservation",
        cl_row is not None and cp_row is not None and cl_row["suballocated"] + cl_row["disputed"] <= cl_row["units"] and cp_row["reserved"] == cl_row["units"],
        f"lease={cl_row} pool={cp_row}",
    )

    s.passed = s.domain_invariant.failed == 0 and s.infra_runtime.failed == 0
    return s
