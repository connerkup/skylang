import { createHmac, timingSafeEqual } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import type { Request } from "express";
import { Pool } from "pg";

export type Role = "Scheduler" | "Lead" | "Admin";

export interface Operator {
  id: string;
  tenant_id: string;
  role: Role;
}

export class HttpError extends Error {
  constructor(public readonly statusCode: number, message: string) {
    super(message);
  }
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function reqUuid(val: unknown, field: string): string {
  if (typeof val !== "string" || !UUID_RE.test(val)) {
    throw new HttpError(400, `${field} must be a valid UUID`);
  }
  return val.toLowerCase();
}

export function reqInt(val: unknown, field: string, min?: number, max?: number): number {
  if (typeof val !== "number" || !Number.isInteger(val) || !Number.isFinite(val)) {
    throw new HttpError(400, `${field} must be an integer`);
  }
  if (min !== undefined && val < min) throw new HttpError(400, `${field} must be >= ${min}`);
  if (max !== undefined && val > max) throw new HttpError(400, `${field} must be <= ${max}`);
  return val;
}

export function reqBool(val: unknown, field: string): boolean {
  if (typeof val !== "boolean") throw new HttpError(400, `${field} must be a boolean`);
  return val;
}

export function reqStr(val: unknown, field: string, minLen?: number, maxLen?: number): string {
  if (typeof val !== "string") throw new HttpError(400, `${field} must be a string`);
  if (minLen !== undefined && val.length < minLen) throw new HttpError(400, `${field} length must be >= ${minLen}`);
  if (maxLen !== undefined && val.length > maxLen) throw new HttpError(400, `${field} length must be <= ${maxLen}`);
  return val;
}

export function reqObject(val: unknown): Record<string, unknown> {
  if (!val || typeof val !== "object" || Array.isArray(val)) {
    throw new HttpError(400, "request body must be a JSON object");
  }
  return val as Record<string, unknown>;
}

function b64UrlDecode(seg: string): Buffer {
  let s = seg.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4 !== 0) s += "=";
  return Buffer.from(s, "base64");
}

export function verifyJwtHs256(token: string, secret: string): Operator {
  const parts = token.split(".");
  if (parts.length !== 3) throw new HttpError(401, "invalid bearer token");
  const [hdrB64, payloadB64, sigB64] = parts;
  const expected = createHmac("sha256", secret).update(`${hdrB64}.${payloadB64}`).digest();
  let actual: Buffer;
  let payload: Record<string, unknown>;
  try {
    actual = b64UrlDecode(sigB64);
    payload = JSON.parse(b64UrlDecode(payloadB64).toString("utf8")) as Record<string, unknown>;
  } catch {
    throw new HttpError(401, "malformed bearer token");
  }
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) {
    throw new HttpError(401, "invalid token signature");
  }
  const exp = payload.exp;
  if (typeof exp === "number" && Date.now() / 1000 > exp) {
    throw new HttpError(401, "token expired");
  }
  const rawId = payload.id ?? payload.sub;
  const rawTenant = payload.tenant_id;
  const role = payload.role;
  if (typeof rawId !== "string" || !UUID_RE.test(rawId)) throw new HttpError(401, "invalid id/sub");
  if (typeof rawTenant !== "string" || !UUID_RE.test(rawTenant)) throw new HttpError(401, "invalid tenant_id");
  if (role !== "Scheduler" && role !== "Lead" && role !== "Admin") {
    throw new HttpError(401, "invalid role");
  }
  return { id: rawId.toLowerCase(), tenant_id: rawTenant.toLowerCase(), role };
}

export function getActor(req: Request): Operator {
  const auth = req.headers.authorization || "";
  if (!auth.toLowerCase().startsWith("bearer ")) throw new HttpError(401, "missing bearer token");
  const secret = process.env.JWT_SECRET || "";
  if (!secret) throw new HttpError(500, "JWT_SECRET not configured");
  return verifyJwtHs256(auth.slice(7).trim(), secret);
}

let poolInstance: Pool | null = null;

export function getPool(): Pool {
  if (!poolInstance) {
    const connectionString = process.env.DATABASE_URL || "";
    if (!connectionString) throw new Error("DATABASE_URL not configured");
    poolInstance = new Pool({ connectionString, max: 16 });
  }
  return poolInstance;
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
    const appliedRes = await client.query<{ filename: string }>("SELECT filename FROM schema_migrations");
    const applied = new Set(appliedRes.rows.map((r) => r.filename));
    const files = fs.readdirSync(migrationsDir).filter((f) => f.endsWith(".sql")).sort();
    for (const file of files) {
      if (applied.has(file)) continue;
      const sql = fs.readFileSync(path.join(migrationsDir, file), "utf8");
      await client.query("BEGIN");
      try {
        await client.query(sql);
        await client.query("INSERT INTO schema_migrations (filename) VALUES ($1)", [file]);
        await client.query("COMMIT");
      } catch (err) {
        await client.query("ROLLBACK");
        throw err;
      }
    }
  } finally {
    client.release();
  }
}
