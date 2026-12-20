import crypto from "crypto";
import fs from "fs";
import path from "path";
import express, { Express, Request, Response } from "express";
import { Pool, PoolClient } from "pg";

export type Role = "Operator" | "Supervisor" | "Admin";

export interface Operator {
  sub: string;
  tenant_id: string;
  role: Role;
}

export class HttpError extends Error {
  statusCode: number;
  constructor(statusCode: number, message: string) {
    super(message);
    this.statusCode = statusCode;
  }
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function reqUuid(val: unknown, field: string): string {
  if (typeof val !== "string" || !UUID_RE.test(val)) {
    throw new HttpError(400, `${field} must be a valid UUID`);
  }
  return val.toLowerCase();
}

export function reqInt(val: unknown, field: string, minValue?: number, maxValue?: number): number {
  if (typeof val !== "number" || !Number.isInteger(val)) {
    throw new HttpError(400, `${field} must be an integer`);
  }
  if (minValue !== undefined && val < minValue) {
    throw new HttpError(400, `${field} must be >= ${minValue}`);
  }
  if (maxValue !== undefined && val > maxValue) {
    throw new HttpError(400, `${field} must be <= ${maxValue}`);
  }
  return val;
}

export function reqBodyObject(req: Request): Record<string, unknown> {
  const b = req.body as unknown;
  if (b === null || typeof b !== "object" || Array.isArray(b)) {
    throw new HttpError(400, "request body must be a JSON object");
  }
  return b as Record<string, unknown>;
}

function b64UrlDecode(raw: string): Buffer {
  const pad = "=".repeat((4 - (raw.length % 4)) % 4);
  return Buffer.from(raw.replace(/-/g, "+").replace(/_/g, "/") + pad, "base64");
}

export function verifyJwtHs256(token: string, secret: string): Operator {
  const parts = token.split(".");
  if (parts.length !== 3) {
    throw new HttpError(401, "invalid bearer token");
  }
  const [headerB64, payloadB64, sigB64] = parts;
  const expected = crypto.createHmac("sha256", secret).update(`${headerB64}.${payloadB64}`).digest();
  let actual: Buffer;
  let payload: Record<string, unknown>;
  try {
    actual = b64UrlDecode(sigB64);
    payload = JSON.parse(b64UrlDecode(payloadB64).toString("utf8")) as Record<string, unknown>;
  } catch {
    throw new HttpError(401, "malformed bearer token");
  }
  if (expected.length !== actual.length || !crypto.timingSafeEqual(expected, actual)) {
    throw new HttpError(401, "invalid token signature");
  }
  if (typeof payload.exp === "number" && Date.now() / 1000 > payload.exp) {
    throw new HttpError(401, "token expired");
  }
  const sub = payload.sub || payload.id;
  const tenantId = payload.tenant_id;
  const role = payload.role;
  if (typeof sub !== "string" || !sub) {
    throw new HttpError(401, "missing sub");
  }
  if (typeof tenantId !== "string" || !UUID_RE.test(tenantId)) {
    throw new HttpError(401, "invalid tenant_id");
  }
  if (role !== "Operator" && role !== "Supervisor" && role !== "Admin") {
    throw new HttpError(401, "invalid role");
  }
  return { sub, tenant_id: tenantId.toLowerCase(), role };
}

export function requireAuth(req: Request): Operator {
  const auth = req.headers.authorization || "";
  if (!auth.toLowerCase().startsWith("bearer ")) {
    throw new HttpError(401, "missing bearer token");
  }
  const secret = process.env.JWT_SECRET || "";
  if (!secret) {
    throw new HttpError(500, "JWT_SECRET not configured");
  }
  return verifyJwtHs256(auth.slice(7).trim(), secret);
}

let _pool: Pool | null = null;
export function getPool(): Pool {
  if (!_pool) {
    const url = process.env.DATABASE_URL;
    if (!url) {
      throw new Error("DATABASE_URL not configured");
    }
    _pool = new Pool({ connectionString: url });
  }
  return _pool;
}

export async function runMigrations(migrationsDir: string): Promise<void> {
  const pool = getPool();
  const client = await pool.connect();
  try {
    await client.query(`
      CREATE TABLE IF NOT EXISTS schema_migrations (
        filename TEXT PRIMARY KEY,
        applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
      )
    `);
    const existing = await client.query<{ filename: string }>("SELECT filename FROM schema_migrations");
    const applied = new Set(existing.rows.map((r) => r.filename));
    const files = fs.readdirSync(migrationsDir).filter((f) => f.endsWith(".sql")).sort();
    for (const file of files) {
      if (applied.has(file)) continue;
      const sql = fs.readFileSync(path.join(migrationsDir, file), "utf8");
      await client.query("BEGIN");
      await client.query(sql);
      await client.query("INSERT INTO schema_migrations (filename) VALUES ($1)", [file]);
      await client.query("COMMIT");
    }
  } catch (err) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw err;
  } finally {
    client.release();
  }
}

function stableJson(val: unknown): string {
  if (val === null || typeof val !== "object") {
    return JSON.stringify(val);
  }
  if (Array.isArray(val)) {
    return `[${val.map(stableJson).join(",")}]`;
  }
  const obj = val as Record<string, unknown>;
  const keys = Object.keys(obj).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${stableJson(obj[k])}`).join(",")}}`;
}

export async function withIdempotentTx(
  req: Request,
  res: Response,
  endpoint: string,
  payload: Record<string, unknown>,
  fn: (client: PoolClient, actor: Operator) => Promise<{ statusCode: number; body: unknown }>
): Promise<void> {
  const actor = requireAuth(req);
  const rawKey = req.headers["idempotency-key"];
  const bodyKey = typeof payload.request_id === "string" ? payload.request_id : "";
  const idemKey = (typeof rawKey === "string" ? rawKey : bodyKey).trim();
  if (!idemKey) {
    throw new HttpError(400, "Idempotency-Key header or request_id required");
  }
  const payloadHash = crypto.createHash("sha256").update(stableJson(payload)).digest("hex");
  const client = await getPool().connect();
  try {
    await client.query("BEGIN ISOLATION LEVEL SERIALIZABLE");
    const existing = await client.query<{ payload_hash: string; status_code: number; response_json: unknown }>(
      `SELECT payload_hash, status_code, response_json
       FROM idempotency_keys
       WHERE tenant_id = $1 AND endpoint = $2 AND idempotency_key = $3`,
      [actor.tenant_id, endpoint, idemKey]
    );
    if (existing.rows.length > 0) {
      const row = existing.rows[0];
      if (row.payload_hash !== payloadHash) {
        throw new HttpError(409, "idempotency key reused with different payload");
      }
      await client.query("ROLLBACK");
      res.status(row.status_code).json(row.response_json);
      return;
    }

    const result = await fn(client, actor);
    await client.query(
      `INSERT INTO idempotency_keys (tenant_id, endpoint, idempotency_key, payload_hash, status_code, response_json)
       VALUES ($1, $2, $3, $4, $5, $6::jsonb)`,
      [actor.tenant_id, endpoint, idemKey, payloadHash, result.statusCode, JSON.stringify(result.body)]
    );
    await client.query("COMMIT");
    res.status(result.statusCode).json(result.body);
  } catch (err: unknown) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw err;
  } finally {
    client.release();
  }
}

export function handleRouteError(res: Response, err: unknown): void {
  if (err instanceof HttpError) {
    res.status(err.statusCode).json({ detail: err.message });
    return;
  }
  const pgErr = err as { code?: string; message?: string };
  if (pgErr?.code === "23505" || pgErr?.code === "23514" || pgErr?.code === "40001" || pgErr?.code === "40P01") {
    res.status(409).json({ detail: pgErr.message || "conflict" });
    return;
  }
  res.status(500).json({ detail: err instanceof Error ? err.message : "internal error" });
}

export function registerPost(
  app: Express,
  route: string,
  handler: (req: Request, res: Response) => Promise<void>
): void {
  app.post(route, async (req, res) => {
    try {
      await handler(req, res);
    } catch (err) {
      handleRouteError(res, err);
    }
  });
}

export function registerGet(
  app: Express,
  route: string,
  handler: (req: Request, res: Response) => Promise<void>
): void {
  app.get(route, async (req, res) => {
    try {
      await handler(req, res);
    } catch (err) {
      handleRouteError(res, err);
    }
  });
}
