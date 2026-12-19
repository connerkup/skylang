# Ticket 2: Lease Disputes

Add support for contesting units on an `Active` lease:

- `POST /opendispute` (`request_id`, `dispute_id`, `lease_id`, `contested_units`)
  - Any org member (`Member`, `Steward`, or `Admin`) may open an `Open` dispute (`contested_units >= 1`) on an `Active` lease in their org, freezing `contested_units` on the lease.
- `POST /resolvedispute` (`request_id`, `dispute_id`, `outcome`)
  - `outcome` must be `"Upheld"` or `"Dismissed"`.
  - Allowed callers: `Steward` or `Admin` in the same org, provided `actor.id != dispute.opened_by`.
  - If `"Upheld"`: permanently remove `contested_units` from both `lease.disputed` and `lease.units`, and return `contested_units` to `pool.reserved`. If `lease.units` reaches `0`, transition the lease to `Released`.
  - If `"Dismissed"`: unfreeze `contested_units` from `lease.disputed`.
- `GET /getdispute?dispute_id=<uuid>`
  - Returns matching dispute row(s) scoped to `actor.org_id`.

Keep all existing endpoints and global invariants in `INVARIANTS.md` intact.
