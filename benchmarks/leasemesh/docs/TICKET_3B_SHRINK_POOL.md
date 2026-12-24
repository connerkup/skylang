# Ticket 3B: Pool Shrink, Wind-Down Lifecycle & Governance Tightening

Add `POST /shrinkpool` (`request_id`, `pool_id`, `new_capacity`, `new_min_buffer`) and `POST /startwinddown` (`request_id`, `lease_id`) inside the pre-wired extension module (`app/ext_b.py` for Python; `src/ext_b.ts` for TypeScript; `ext_b.lx` for SkyLang) without modifying `main.py`, `src/server.ts`, or `main.lx`, and update the existing lease/suballoc/dispute modules to enforce three new global governance laws:

1. **Two-stage release lifecycle (`Active -> WindingDown -> Released`):**
   - Direct `Active -> Released` transitions are now forbidden everywhere.
   - `Lease.status` transitions strictly `Active -> WindingDown` and `WindingDown -> Released`.
   - `Active` leases have `units >= 1`; `WindingDown` leases have `units >= 0 && suballocated == 0 && disputed == 0`; `Released` leases have `units == 0 && suballocated == 0 && disputed == 0`.
   - `POST /startwinddown` (`request_id`, `lease_id`) allows the lease `holder_id`, `Steward`, or `Admin` in the same org to transition an `Active` lease with `suballocated == 0 && disputed == 0` to `WindingDown` (locking it against new sub-allocations, disputes, or upward resizes). `POST /startwinddown` keeps `lease.units` and `pool.reserved` unchanged; those units are returned to `pool.reserved` only when `Admin` finalizes `WindingDown -> Released` via `POST /releaselease`.
   - If `POST /resolvedispute` (`Upheld`) reduces an `Active` lease's `units` to `0`, it transitions the lease to `WindingDown` (not directly to `Released`).
2. **Admin-only final release:** Transitioning any lease to `Released` now requires `actor.role == Admin` (revoking `Member` and `Steward` direct final release).
3. **Draining freeze:** When a pool's status is `Draining`, no new sub-allocations (`createsuballoc`) or disputes (`opendispute`) may be created against leases in that pool.

Add unit tests for these governance rules in a new file (`tests/test_governance.py` for Python; `tests/test_governance.cjs` for TypeScript and SkyLang).
