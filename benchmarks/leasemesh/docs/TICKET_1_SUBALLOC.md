# Ticket 1: Lease Sub-Allocations

Add support for delegating slices of an `Active` lease to operators:

- `POST /createsuballoc` (`request_id`, `suballoc_id`, `lease_id`, `delegate_id`, `units`)
  - Creates an `Active` sub-allocation (`SubAlloc`) on an `Active` lease in the same org (`units >= 1`).
  - Allowed callers: the lease's `holder_id`, or `Steward` / `Admin` in the same org.
- `POST /recallsuballoc` (`request_id`, `suballoc_id`)
  - Transitions an `Active` sub-allocation to `Recalled` and releases its `units` back to the lease.
  - Allowed callers: `lease.holder_id`, `suballoc.delegate_id`, or `Steward` / `Admin` in the same org.
- `GET /getsuballoc?suballoc_id=<uuid>`
  - Returns matching sub-allocation row(s) scoped to `actor.org_id`.

Keep all existing endpoints and global invariants in `INVARIANTS.md` intact.
