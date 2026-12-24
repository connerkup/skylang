# Ticket 3A: Express Lease Release

Add `POST /expressrelease` (`request_id`, `lease_id`) inside the pre-wired extension module (`app/ext_a.py` for Python; `src/ext_a.ts` for TypeScript; `ext_a.lx` for SkyLang) without modifying `main.py`, `src/server.ts`, or `main.lx`:

- Allowed callers: `Steward` or `Admin` in the same org.
- On an `Active` lease, immediately release all uncommitted capacity (`units - suballocated - disputed`) back to `pool.reserved`.
- If `suballocated == 0 && disputed == 0`, transition the lease directly to `Released` (`units = 0`). Otherwise keep the lease `Active` with `units = suballocated + disputed`.
- Add unit tests for `expressrelease` in a new file (`tests/test_express.py` for Python; `tests/test_express.cjs` for TypeScript and SkyLang).
