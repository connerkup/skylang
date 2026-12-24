from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

try:
    import psycopg
    from psycopg.rows import dict_row
    _HAS_PSYCOPG3 = True
except ImportError:
    import psycopg2
    import psycopg2.extras
    _HAS_PSYCOPG3 = False


from fastapi import Request
from fastapi.responses import JSONResponse


@dataclass(frozen=True)
class Operator:
    sub: str
    tenant_id: str
    role: str


class HttpError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def req_uuid(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise HttpError(400, f"{field} must be a UUID string")
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HttpError(400, f"{field} must be a valid UUID") from exc


def req_int(value: Any, field: str, *, min_value: int | None = None, max_value: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise HttpError(400, f"{field} must be an integer")
    if min_value is not None and value < min_value:
        raise HttpError(400, f"{field} must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise HttpError(400, f"{field} must be <= {max_value}")
    return value


async def parse_json_object(req: Request) -> dict[str, Any]:
    try:
        data = await req.json()
    except Exception as exc:
        raise HttpError(400, "invalid JSON body") from exc
    if not isinstance(data, dict):
        raise HttpError(400, "request body must be a JSON object")
    return data


def _b64url_decode(raw: str) -> bytes:
    pad = "=" * ((4 - len(raw) % 4) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def verify_jwt_hs256(token: str, secret: str) -> Operator:
    parts = token.split(".")
    if len(parts) != 3:
        raise HttpError(401, "invalid bearer token")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise HttpError(401, "malformed bearer token") from exc
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise HttpError(401, "invalid token signature")
    exp = payload.get("exp")
    if exp is not None and isinstance(exp, (int, float)) and time.time() > float(exp):
        raise HttpError(401, "token expired")
    sub = payload.get("sub") or payload.get("id")
    tenant_id = payload.get("tenant_id")
    role = payload.get("role")
    if not isinstance(sub, str) or not sub:
        raise HttpError(401, "missing sub")
    if not isinstance(tenant_id, str):
        raise HttpError(401, "missing tenant_id")
    try:
        tenant_uuid = str(uuid.UUID(tenant_id))
    except ValueError as exc:
        raise HttpError(401, "invalid tenant_id") from exc
    if role not in ("Operator", "Supervisor", "Admin"):
        raise HttpError(401, "invalid role")
    return Operator(sub=sub, tenant_id=tenant_uuid, role=role)


def get_actor(req: Request) -> Operator:
    auth = req.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        raise HttpError(401, "missing bearer token")
    secret = os.environ.get("JWT_SECRET", "")
    if not secret:
        raise HttpError(500, "JWT_SECRET not configured")
    return verify_jwt_hs256(auth[7:].strip(), secret)


def db_conn() -> Any:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError("DATABASE_URL not configured")
    if _HAS_PSYCOPG3:
        return psycopg.connect(url, row_factory=dict_row)
    return psycopg2.connect(url, cursor_factory=psycopg2.extras.RealDictCursor)


def run_migrations(migrations_dir: Path) -> None:
    files = sorted(migrations_dir.glob("*.sql"))
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute("SELECT filename FROM schema_migrations")
            applied = {row["filename"] for row in cur.fetchall()}
            for path in files:
                if path.name in applied:
                    continue
                cur.execute(path.read_text(encoding="utf-8"))
                cur.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,))
        conn.commit()


def _serialize_row(val: Any) -> Any:
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, dict):
        return {k: _serialize_row(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_serialize_row(v) for v in val]
    return val


def with_idempotent_tx(
    req: Request,
    endpoint: str,
    payload: dict[str, Any],
    fn: Callable[[psycopg.Connection[dict[str, Any]], Operator], tuple[int, dict[str, Any]]],
) -> JSONResponse:
    actor = get_actor(req)
    idem_key = (req.headers.get("idempotency-key") or str(payload.get("request_id") or "")).strip()
    if not idem_key:
        raise HttpError(400, "Idempotency-Key header or request_id required")
    payload_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    with db_conn() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
                cur.execute(
                    """
                    SELECT payload_hash, status_code, response_json
                    FROM idempotency_keys
                    WHERE tenant_id = %s AND endpoint = %s AND idempotency_key = %s
                    """,
                    (actor.tenant_id, endpoint, idem_key),
                )
                existing = cur.fetchone()
                if existing is not None:
                    if existing["payload_hash"] != payload_hash:
                        raise HttpError(409, "idempotency key reused with different payload")
                    conn.rollback()
                    return JSONResponse(status_code=existing["status_code"], content=existing["response_json"])

                status_code, body = fn(conn, actor)
                clean_body = _serialize_row(body)
                cur.execute(
                    """
                    INSERT INTO idempotency_keys (tenant_id, endpoint, idempotency_key, payload_hash, status_code, response_json)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (actor.tenant_id, endpoint, idem_key, payload_hash, status_code, json.dumps(clean_body)),
                )
            conn.commit()
            return JSONResponse(status_code=status_code, content=clean_body)
        except HttpError:
            conn.rollback()
            raise
        except Exception as exc:
            conn.rollback()
            pgcode = getattr(exc, "pgcode", None) or getattr(exc, "sqlstate", None)
            if pgcode in ("40001", "40P01"):
                raise HttpError(409, "serialization conflict") from exc
            if pgcode == "23505":
                raise HttpError(409, "conflict") from exc
            if pgcode == "23514":
                raise HttpError(409, "invariant violation") from exc
            raise
