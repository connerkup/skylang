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
from typing import Any

try:
    import psycopg
    from psycopg.rows import dict_row
    _HAS_PSYCOPG3 = True
except ImportError:
    import psycopg2
    import psycopg2.extras
    _HAS_PSYCOPG3 = False

from fastapi import Request


@dataclass(frozen=True)
class Operator:
    id: str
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


def req_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise HttpError(400, f"{field} must be a boolean")
    return value


def req_str(value: Any, field: str, *, min_len: int | None = None, max_len: int | None = None) -> str:
    if not isinstance(value, str):
        raise HttpError(400, f"{field} must be a string")
    if min_len is not None and len(value) < min_len:
        raise HttpError(400, f"{field} length must be >= {min_len}")
    if max_len is not None and len(value) > max_len:
        raise HttpError(400, f"{field} length must be <= {max_len}")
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
    actor_id = payload.get("id") or payload.get("sub")
    tenant_id = payload.get("tenant_id")
    role = payload.get("role")
    if not isinstance(actor_id, str) or not actor_id:
        raise HttpError(401, "missing id/sub")
    try:
        actor_uuid = str(uuid.UUID(actor_id))
    except ValueError as exc:
        raise HttpError(401, "invalid id/sub") from exc
    if not isinstance(tenant_id, str):
        raise HttpError(401, "missing tenant_id")
    try:
        tenant_uuid = str(uuid.UUID(tenant_id))
    except ValueError as exc:
        raise HttpError(401, "invalid tenant_id") from exc
    if role not in ("Scheduler", "Lead", "Admin"):
        raise HttpError(401, "invalid role")
    return Operator(id=actor_uuid, tenant_id=tenant_uuid, role=role)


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


def serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, uuid.UUID):
            out[k] = str(v)
        else:
            out[k] = v
    return out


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
