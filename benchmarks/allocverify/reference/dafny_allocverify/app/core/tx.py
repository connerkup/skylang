from __future__ import annotations

import hashlib
import json
import random
import time
from typing import Any, Callable

from app.core.infra import HttpError, db_conn


def canonical_payload_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _sqlstate(exc: Exception) -> str | None:
    return getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)


def _is_retryable(exc: Exception) -> bool:
    return _sqlstate(exc) in ("40001", "40P01")


def _is_unique_violation(exc: Exception) -> bool:
    return _sqlstate(exc) == "23505"


def run_idempotent_tx(
    endpoint: str,
    request_id: str,
    payload: dict[str, Any],
    fn: Callable[[Any], Any],
) -> Any:
    payload_hash = canonical_payload_hash(payload)
    for attempt in range(12):
        try:
            with db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL TRANSACTION ISOLATION LEVEL SERIALIZABLE")
                    cur.execute(
                        "SELECT payload_hash, response_json FROM idempotency_keys WHERE endpoint = %s AND request_id = %s",
                        (endpoint, request_id),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        if existing["payload_hash"] != payload_hash:
                            raise HttpError(409, "idempotency key reused with different payload")
                        resp = existing["response_json"]
                        return resp if not isinstance(resp, str) else json.loads(resp)

                    result = fn(cur)
                    cur.execute(
                        """
                        INSERT INTO idempotency_keys (endpoint, request_id, payload_hash, response_json)
                        VALUES (%s, %s, %s, %s::jsonb)
                        """,
                        (endpoint, request_id, payload_hash, json.dumps(result)),
                    )
                conn.commit()
                return result
        except HttpError:
            raise
        except Exception as exc:
            if _is_retryable(exc) and attempt < 11:
                time.sleep(0.01 * (attempt + 1) + random.uniform(0.0, 0.015))
                continue
            if _is_unique_violation(exc):
                with db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT payload_hash, response_json FROM idempotency_keys WHERE endpoint = %s AND request_id = %s",
                            (endpoint, request_id),
                        )
                        existing = cur.fetchone()
                        if existing is not None:
                            if existing["payload_hash"] != payload_hash:
                                raise HttpError(409, "idempotency key reused with different payload") from exc
                            resp = existing["response_json"]
                            return resp if not isinstance(resp, str) else json.loads(resp)
                raise HttpError(409, "conflict") from exc
            raise HttpError(409, f"transaction conflict: {exc}") from exc
    raise HttpError(409, "serialization retry limit exceeded")


def lock_reservations_advisory(cur: Any) -> None:
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('allocverify:reservations'))")


def lock_clusters(cur: Any, ids: list[str]) -> dict[str, dict[str, Any]]:
    ordered = sorted(set(ids))
    rows: dict[str, dict[str, Any]] = {}
    for cid in ordered:
        cur.execute("SELECT * FROM clusters WHERE id = %s FOR UPDATE", (cid,))
        row = cur.fetchone()
        if row is not None:
            rows[str(row["id"])] = row
    return rows
