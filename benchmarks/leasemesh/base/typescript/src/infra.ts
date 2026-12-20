import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import express, { NextFunction, Request, Response, Router } from "express";
import { Pool, PoolClient } from "pg";

export type Role = "Member" | "Steward" | "Admin";

export interface Operator {
  id: string;
  org_id: string;
  role: Role;
}

export type AuthedRequest = Request & { actor?: Operator };

export class HttpError extends Error {
  constructor(
    public status: number,
    public code: string
  ) {
    super(code);
  }
}

export const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function isUuid(val: unknown): val is string {
  return typeof val === "string" && UUID_RE.test(val);
}

export function reqUuid(val: unknown, code: string): string {
  if (!isUuid(val)) throw new HttpError(400, code);
  return val;
}

export function isStrictInt(val: unknown, lo?: number, hi?: number): val is number {
  if (typeof val !== "number" || !Number.isInteger(val)) return false;
  if (lo !== undefined && val < lo) return false;
  if (hi !== undefined && val > hi) return false;
  return true;
}

export function reqInt(val: unknown, lo: number, hi: number, code: string): number {
  if (!isStrictInt(val, lo, hi)) throw new HttpError(400, code);
  return val;
}

export function reqBodyObject(req: Request): Record<string, unknown> {
  if (!req.body || typeof req.body !== "object" || Array.isArray(req.body)) {
    throw new HttpError(400, "INVALID_JSON");
  }
  return req.body as Record<string, unknown>;
}

function b64UrlDecode(seg: string): Buffer {
  let s = seg.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4 !== 0) s += "=";
  return Buffer.from(s, "base64");
}

export function verifyJwtHs256(token: string, secret: string): Operator {
  const parts = token.split(".");
  if (parts.length !== 3) throw new HttpError(401, "UNAUTHORIZED");
  const [h, b, s] = parts;
  let hdr: Record<string, unknown>;
  let claims: Record<string, unknown>;
  try {
    const parsedHdr: unknown = JSON.parse(b64UrlDecode(h).toString("utf8"));
    const parsedClaims: unknown = JSON.parse(b64UrlDecode(b).toString("utf8"));
    if (
      !parsedHdr ||
      typeof parsedHdr !== "object" ||
      Array.isArray(parsedHdr) ||
      !parsedClaims ||
      typeof parsedClaims !== "object" ||
      Array.isArray(parsedClaims)
    ) {
      throw new HttpError(401, "UNAUTHORIZED");
    }
    hdr = parsedHdr as Record<string, unknown>;
    claims = parsedClaims as Record<string, unknown>;
  } catch {
    throw new HttpError(401, "UNAUTHORIZED");
  }
  if (hdr.alg !== "HS256") throw new HttpError(401, "UNAUTHORIZED");
  const expected = createHmac("sha256", secret).update(`${h}.${b}`).digest();
  const actual = b64UrlDecode(s);
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) {
    throw new HttpError(401, "UNAUTHORIZED");
  }
  const nowSec = Math.floor(Date.now() / 1000);
  if (claims.exp !== undefined) {
    if (typeof claims.exp !== "number" || !Number.isFinite(claims.exp) || claims.exp < nowSec) {
      throw new HttpError(401, "UNAUTHORIZED");
    }
  }
  if (claims.nbf !== undefined) {
    if (typeof claims.nbf !== "number" || !Number.isFinite(claims.nbf) || claims.nbf > nowSec) {
      throw new HttpError(401, "UNAUTHORIZED");
    }
  }
  if (
    !isUuid(claims.id) ||
    !isUuid(claims.org_id) ||
    (claims.role !== "Member" && claims.role !== "Steward" && claims.role !== "Admin")
  ) {
    throw new HttpError(401, "UNAUTHORIZED");
  }
  return { id: claims.id, org_id: claims.org_id, role: claims.role };
}

export function requireAuth(jwtSecret: string) {
  return (req: AuthedRequest, res: Response, next: NextFunction) => {
    const auth = req.headers.authorization;
    if (typeof auth !== "string" || !auth.startsWith("Bearer ")) {
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
    try {
      req.actor = verifyJwtHs256(auth.slice(7).trim(), jwtSecret);
      return next();
    } catch (e: unknown) {
      if (e instanceof HttpError) return res.status(e.status).json({ error: e.code });
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
  };
}

export function canonicalJson(val: unknown): string {
  const norm = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(norm);
    if (v && typeof v === "object") {
      return Object.keys(v as Record<string, unknown>)
        .sort()
        .reduce((acc: Record<string, unknown>, k) => {
          acc[k] = norm((v as Record<string, unknown>)[k]);
          return acc;
        }, {});
    }
    return v;
  };
  return JSON.stringify(norm(val));
}

export async function runMigrations(pool: Pool, migrationsDir: string): Promise<string[]> {
  const applied: string[] = [];
  await pool.query(`
    CREATE TABLE IF NOT EXISTS _migrations (
      name TEXT PRIMARY KEY,
      applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
  `);
  const existing = await pool.query<{ name: string }>("SELECT name FROM _migrations");
  const seen = new Set(existing.rows.map((r) => r.name));
  const files = fs
    .readdirSync(migrationsDir)
    .filter((f) => f.endsWith(".sql"))
    .sort();
  for (const fname of files) {
    if (seen.has(fname)) continue;
    const sql = fs.readFileSync(path.join(migrationsDir, fname), "utf8");
    const client = await pool.connect();
    try {
      await client.query("BEGIN");
      await client.query(sql);
      await client.query("INSERT INTO _migrations (name) VALUES ($1) ON CONFLICT DO NOTHING", [fname]);
      await client.query("COMMIT");
      applied.push(fname);
    } catch (err) {
      await client.query("ROLLBACK");
      throw err;
    } finally {
      client.release();
    }
  }
  return applied;
}

export async function withIdempotentTx<T>(
  pool: Pool,
  endpoint: string,
  requestId: string,
  actor: Operator,
  payload: unknown,
  fn: (client: PoolClient) => Promise<T>
): Promise<{ status: number; body: unknown }> {
  const hash = createHash("sha256")
    .update(
      canonicalJson({
        actor: { id: actor.id, org_id: actor.org_id, role: actor.role },
        body: payload,
      })
    )
    .digest("hex");
  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    const ins = await client.query(
      `INSERT INTO idempotency_keys (endpoint, request_id, request_hash)
       VALUES ($1, $2, $3)
       ON CONFLICT (endpoint, request_id) DO NOTHING
       RETURNING request_hash`,
      [endpoint, requestId, hash]
    );
    if (ins.rowCount === 0) {
      const prior = await client.query(
        `SELECT request_hash, http_status, response FROM idempotency_keys
         WHERE endpoint = $1 AND request_id = $2 FOR UPDATE`,
        [endpoint, requestId]
      );
      if (prior.rowCount === 0) throw new HttpError(409, "IDEMPOTENCY_LOST");
      if (prior.rows[0].request_hash !== hash) {
        throw new HttpError(409, "IDEMPOTENCY_KEY_REUSED");
      }
      if (prior.rows[0].http_status !== null) {
        await client.query("COMMIT");
        return { status: prior.rows[0].http_status, body: prior.rows[0].response };
      }
    }
    const out = await fn(client);
    await client.query(
      `UPDATE idempotency_keys SET http_status = 200, response = $3::jsonb
       WHERE endpoint = $1 AND request_id = $2`,
      [endpoint, requestId, JSON.stringify(out ?? null)]
    );
    await client.query("COMMIT");
    return { status: 200, body: out ?? null };
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  } finally {
    client.release();
  }
}

export function handleRouteError(res: Response, e: unknown): Response {
  if (e instanceof HttpError) return res.status(e.status).json({ error: e.code });
  const pgCode = (e as { code?: unknown } | null)?.code;
  if (pgCode === "23505") return res.status(409).json({ error: "DUPLICATE_RESOURCE" });
  if (pgCode === "40001" || pgCode === "40P01") return res.status(409).json({ error: "CONFLICT" });
  return res.status(500).json({ error: "INTERNAL_ERROR" });
}

export function registerPost(
  router: Router,
  route: string,
  authMiddleware: express.RequestHandler,
  handler: (req: AuthedRequest, actor: Operator) => Promise<{ status: number; body: unknown }>
): void {
  router.post(route, authMiddleware, async (req: AuthedRequest, res: Response) => {
    try {
      const actor = req.actor;
      if (!actor) throw new HttpError(401, "UNAUTHORIZED");
      const out = await handler(req, actor);
      return res.status(out.status).json(out.body);
    } catch (e: unknown) {
      return handleRouteError(res, e);
    }
  });
}

export function registerGet(
  router: Router,
  route: string,
  authMiddleware: express.RequestHandler,
  handler: (req: AuthedRequest, actor: Operator) => Promise<unknown>
): void {
  router.get(route, authMiddleware, async (req: AuthedRequest, res: Response) => {
    try {
      const actor = req.actor;
      if (!actor) throw new HttpError(401, "UNAUTHORIZED");
      const out = await handler(req, actor);
      return res.status(200).json(out);
    } catch (e: unknown) {
      return handleRouteError(res, e);
    }
  });
}
