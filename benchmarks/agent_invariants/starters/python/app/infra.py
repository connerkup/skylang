"""Domain-free infrastructure helpers: startup migrations, HS256 JWT auth, and PG16 idempotency."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, Iterator, Optional

from fastapi import Depends, Header, HTTPException
import psycopg2
from psycopg2.extensions import connection as PgConn
from psycopg2.extras import RealDictCursor

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)
VALID_ROLES = frozenset({"Agent", "Approver", "Admin"})


@dataclass(frozen=True)
class Operator:
    id: str
    org_id: str
    role: str


class HttpError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def is_uuid(val: Any) -> bool:
    return isinstance(val, str) and bool(UUID_RE.fullmatch(val))


def req_uuid(val: Any, code: str) -> str:
    if not is_uuid(val):
        raise HttpError(400, code)
    return val


def is_strict_int(val: Any, lo: Optional[int] = None, hi: Optional[int] = None) -> bool:
    if isinstance(val, bool) or not isinstance(val, int):
        return False
    if lo is not None and val < lo:
        return False
    if hi is not None and val > hi:
        return False
    return True


def req_int(val: Any, lo: int, hi: int, code: str) -> int:
    if not is_strict_int(val, lo, hi):
        raise HttpError(400, code)
    return int(val)


def _b64u_decode(seg: str) -> bytes:
    pad = "=" * ((4 - len(seg) % 4) % 4)
    return base64.urlsafe_b64decode(seg + pad)


def verify_jwt_hs256(token: str, secret: str) -> Operator:
    parts = token.split(".")
    if len(parts) != 3:
        raise HttpError(401, "UNAUTHORIZED")
    h, b, s = parts
    try:
        hdr = json.loads(_b64u_decode(h).decode("utf-8"))
        claims = json.loads(_b64u_decode(b).decode("utf-8"))
    except Exception as exc:
        raise HttpError(401, "UNAUTHORIZED") from exc
    if not isinstance(hdr, dict) or hdr.get("alg") != "HS256" or not isinstance(claims, dict):
        raise HttpError(401, "UNAUTHORIZED")
    expected = hmac.new(secret.encode("utf-8"), f"{h}.{b}".encode("ascii"), hashlib.sha256).digest()
    try:
        actual = _b64u_decode(s)
    except Exception as exc:
        raise HttpError(401, "UNAUTHORIZED") from exc
    if len(actual) != len(expected) or not hmac.compare_digest(actual, expected):
        raise HttpError(401, "UNAUTHORIZED")
    now_sec = int(time.time())
    if "exp" in claims:
        exp = claims["exp"]
        if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp) or exp < now_sec:
            raise HttpError(401, "UNAUTHORIZED")
    if "nbf" in claims:
        nbf = claims["nbf"]
        if isinstance(nbf, bool) or not isinstance(nbf, (int, float)) or not math.isfinite(nbf) or nbf > now_sec:
            raise HttpError(401, "UNAUTHORIZED")
    uid, org_id, role = claims.get("id"), claims.get("org_id"), claims.get("role")
    if not is_uuid(uid) or not is_uuid(org_id) or not isinstance(role, str) or role not in VALID_ROLES:
        raise HttpError(401, "UNAUTHORIZED")
    return Operator(id=uid, org_id=org_id, role=role)


def get_actor(authorization: Optional[str] = Header(default=None)) -> Operator:
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail={"error": "UNAUTHORIZED"})
    secret = os.environ.get("JWT_SECRET", "dev-secret")
    try:
        return verify_jwt_hs256(authorization[7:].strip(), secret)
    except HttpError as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code}) from exc


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def run_migrations(database_url: str, migrations_dir: Path) -> list[str]:
    applied: list[str] = []
    conn = psycopg2.connect(database_url)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS _migrations (
                  name TEXT PRIMARY KEY,
                  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            cur.execute("SELECT name FROM _migrations")
            seen = {r[0] for r in cur.fetchall()}
        conn.autocommit = False
        if not migrations_dir.is_dir():
            return applied
        for path in sorted(migrations_dir.glob("*.sql")):
            if path.name in seen:
                continue
            sql = path.read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql)
                cur.execute("INSERT INTO _migrations (name) VALUES (%s) ON CONFLICT DO NOTHING", (path.name,))
            conn.commit()
            applied.append(path.name)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return applied


@contextmanager
def db_conn(database_url: str) -> Iterator[PgConn]:
    conn = psycopg2.connect(database_url, cursor_factory=RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()


def with_idempotent_tx(
    database_url: str,
    endpoint: str,
    request_id: str,
    actor: Operator,
    raw_body: Any,
    fn: Callable[[Any], Any],
) -> tuple[int, Any]:
    req_hash = hashlib.sha256(
        canonical_json(
            {"actor": {"id": actor.id, "org_id": actor.org_id, "role": actor.role}, "body": raw_body}
        ).encode("utf-8")
    ).hexdigest()
    conn = psycopg2.connect(database_url, cursor_factory=RealDictCursor)
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO idempotency_keys (endpoint, request_id, request_hash)
                VALUES (%s, %s, %s)
                ON CONFLICT (endpoint, request_id) DO NOTHING
                RETURNING request_hash
                """,
                (endpoint, request_id, req_hash),
            )
            inserted = cur.fetchone()
            if inserted is None:
                cur.execute(
                    """
                    SELECT request_hash, http_status, response FROM idempotency_keys
                    WHERE endpoint = %s AND request_id = %s FOR UPDATE
                    """,
                    (endpoint, request_id),
                )
                prior = cur.fetchone()
                if prior is None:
                    raise HttpError(409, "IDEMPOTENCY_LOST")
                if prior["request_hash"] != req_hash:
                    raise HttpError(409, "IDEMPOTENCY_KEY_REUSED")
                if prior["http_status"] is not None:
                    conn.commit()
                    return int(prior["http_status"]), prior["response"]
            out = fn(cur)
            cur.execute(
                """
                UPDATE idempotency_keys SET http_status = 200, response = %s::jsonb
                WHERE endpoint = %s AND request_id = %s
                """,
                (json.dumps(out), endpoint, request_id),
            )
        conn.commit()
        return 200, out
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
