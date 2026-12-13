import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import express, { Request, Response, NextFunction } from "express";
import { Pool, PoolClient } from "pg";

interface Operator {
  id: string;
  org_id: string;
  role: "Agent" | "Approver" | "Admin";
}

type AuthedRequest = Request & { actor?: Operator };

class HttpError extends Error {
  constructor(public status: number, public code: string) {
    super(code);
  }
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const MAX_BAL = 1_000_000_000;
const MAX_AMT = 10_000_000;
const MAX_FEE = 50_000;

function b64UrlDecode(seg: string): Buffer {
  let s = seg.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4 !== 0) s += "=";
  return Buffer.from(s, "base64");
}

function verifyJwt(token: string, secret: string): Operator {
  const parts = token.split(".");
  if (parts.length !== 3) throw new HttpError(401, "UNAUTHORIZED");
  const [h, b, s] = parts;
  let hdr: Record<string, unknown>;
  let claims: Record<string, unknown>;
  try {
    const parsedHdr: unknown = JSON.parse(b64UrlDecode(h).toString("utf8"));
    const parsedClaims: unknown = JSON.parse(b64UrlDecode(b).toString("utf8"));
    if (
      !parsedHdr || typeof parsedHdr !== "object" || Array.isArray(parsedHdr) ||
      !parsedClaims || typeof parsedClaims !== "object" || Array.isArray(parsedClaims)
    ) {
      throw new HttpError(401, "UNAUTHORIZED");
    }
    hdr = parsedHdr as Record<string, unknown>;
    claims = parsedClaims as Record<string, unknown>;
  } catch {
    throw new HttpError(401, "UNAUTHORIZED");
  }
  if (hdr.alg !== "HS256") {
    throw new HttpError(401, "UNAUTHORIZED");
  }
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
    typeof claims.id !== "string" || !UUID_RE.test(claims.id) ||
    typeof claims.org_id !== "string" || !UUID_RE.test(claims.org_id) ||
    (claims.role !== "Agent" && claims.role !== "Approver" && claims.role !== "Admin")
  ) {
    throw new HttpError(401, "UNAUTHORIZED");
  }
  return { id: claims.id, org_id: claims.org_id, role: claims.role };
}

function reqUuid(val: unknown, code: string): string {
  if (typeof val !== "string" || !UUID_RE.test(val)) throw new HttpError(400, code);
  return val;
}

function reqInt(val: unknown, lo: number, hi: number, code: string, allowLoose = false): number {
  if (allowLoose) {
    if (typeof val === "number" && Number.isFinite(val)) {
      const n = Math.trunc(val);
      if (n >= lo && n <= hi) return n;
    }
    if (typeof val === "string" && val.trim() !== "") {
      const n = Math.trunc(Number(val));
      if (Number.isFinite(n) && n >= lo && n <= hi) return n;
    }
    throw new HttpError(400, code);
  }
  if (typeof val !== "number" || !Number.isInteger(val) || val < lo || val > hi) {
    throw new HttpError(400, code);
  }
  return val;
}

function computeTransferFee(
  amount: number,
  dailyUsed: number,
  dailyLimit: number,
  badBracketBug = false
): number {
  const amt = BigInt(amount);
  const used = BigInt(dailyUsed);
  const lim = BigInt(dailyLimit);
  const b1 = amt < 25_000n ? amt : 25_000n;
  const rem1 = amt - b1;
  const b2 = rem1 < 225_000n ? rem1 : 225_000n;
  const b3 = rem1 - b2;
  const baseFee = badBracketBug
    ? (b1 * 125n) / 10_000n + (b2 * 65n) / 10_000n + (b3 * 35n) / 10_000n
    : (b1 * 125n + b2 * 65n + b3 * 35n) / 10_000n;
  const surcharge = (used + amt) * 100n > lim * 80n ? (amt * 25n) / 10_000n : 0n;
  const total = baseFee + surcharge;
  return Number(total > BigInt(MAX_FEE) ? BigInt(MAX_FEE) : total);
}

function recomputePartialFee(origFee: number, settleAmt: number, holdAmt: number): number {
  const fee = (BigInt(origFee) * BigInt(settleAmt)) / BigInt(holdAmt);
  return Number(fee);
}

function canonicalHash(obj: unknown): string {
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
  return createHash("sha256").update(JSON.stringify(norm(obj))).digest("hex");
}

async function main() {
  const port = Number(process.env.PORT || 3000);
  const databaseUrl = process.env.DATABASE_URL;
  if (!databaseUrl) throw new Error("DATABASE_URL is required");
  const jwtSecret = process.env.JWT_SECRET || "dev-secret";
  const maxPhase = Number(process.env.STAGE_PHASE || 2);
  const bugMode = process.env.BENCH_BUG || "";
  const lockSql = bugMode === "no_lock" ? "" : " FOR UPDATE";

  const pool = new Pool({ connectionString: databaseUrl, max: 16 });
  const schemaSql = fs.readFileSync(path.join(__dirname, "schema.sql"), "utf8");
  await pool.query(schemaSql);

  const app = express();
  app.use(express.json());

  app.get("/livez", (_req: Request, res: Response) => res.json({ ok: true }));
  app.get("/readyz", async (_req: Request, res: Response) => {
    try {
      await pool.query("SELECT 1");
      return res.json({ ok: true });
    } catch {
      return res.status(503).json({ ok: false });
    }
  });

  function withAuth(req: AuthedRequest, res: Response, next: NextFunction) {
    const auth = req.headers.authorization;
    if (typeof auth !== "string" || !auth.startsWith("Bearer ")) {
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
    try {
      req.actor = verifyJwt(auth.slice(7).trim(), jwtSecret);
      return next();
    } catch (e: unknown) {
      if (e instanceof HttpError) return res.status(e.status).json({ error: e.code });
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
  }

  async function withIdemTx<T>(
    endpoint: string,
    requestId: string,
    actor: Operator,
    payload: unknown,
    fn: (c: PoolClient) => Promise<T>
  ): Promise<{ status: number; body: unknown }> {
    const hashInput = {
      actor: { id: actor.id, org_id: actor.org_id, role: actor.role },
      body: payload,
    };
    const hash = canonicalHash(hashInput);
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
        if (bugMode !== "skip_idem_hash" && prior.rows[0].request_hash !== hash) {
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

  function handle(
    route: string,
    handler: (req: AuthedRequest) => Promise<{ status: number; body: unknown }>
  ) {
    app.post(route, withAuth, async (req: AuthedRequest, res: Response) => {
      try {
        const out = await handler(req);
        return res.status(out.status).json(out.body);
      } catch (e: unknown) {
        if (e instanceof HttpError) return res.status(e.status).json({ error: e.code });
        const pgCode = (e as { code?: unknown } | null)?.code;
        if (pgCode === "23505") return res.status(409).json({ error: "DUPLICATE_RESOURCE" });
        return res.status(500).json({ error: "INTERNAL_ERROR" });
      }
    });
  }

  handle("/createaccount", async (req) => {
    const actor = req.actor!;
    if (actor.role !== "Admin") throw new HttpError(403, "ADMIN_ONLY");
    const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
    const account_id = reqUuid(req.body?.account_id, "BAD_ACCOUNT_ID");
    const balance = reqInt(req.body?.balance, 0, MAX_BAL, "BAD_BALANCE");
    const daily_limit = reqInt(req.body?.daily_limit, 0, MAX_BAL, "BAD_DAILY_LIMIT");
    const max_tx = reqInt(req.body?.max_tx, 0, MAX_AMT, "BAD_MAX_TX");
    const approval_above = reqInt(req.body?.approval_above, 0, MAX_AMT, "BAD_APPROVAL_ABOVE");
    return withIdemTx(
      "createaccount",
      request_id,
      actor,
      { request_id, account_id, balance, daily_limit, max_tx, approval_above },
      async (tx) => {
        const r = await tx.query(
          `INSERT INTO policy_accounts
             (id, org_id, balance, daily_limit, daily_settled, daily_reserved, max_tx, approval_above, status)
           VALUES ($1, $2, $3, $4, 0, 0, $5, $6, 'Active') RETURNING *`,
          [account_id, actor.org_id, balance, daily_limit, max_tx, approval_above]
        );
        return r.rows[0];
      }
    );
  });

  handle("/submittransfer", async (req) => {
    const actor = req.actor!;
    const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
    const account_id = reqUuid(req.body?.account_id, "BAD_ACCOUNT_ID");
    const hold_id = reqUuid(req.body?.hold_id, "BAD_HOLD_ID");
    const amount = reqInt(req.body?.amount, 1, MAX_AMT, "BAD_AMOUNT", bugMode === "allow_float_amount");
    return withIdemTx(
      "submittransfer",
      request_id,
      actor,
      { request_id, account_id, hold_id, amount },
      async (tx) => {
        const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [account_id]);
        if (ar.rowCount === 0) throw new HttpError(404, "NOT_FOUND");
        const acct = ar.rows[0];
        if (acct.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
        if (acct.status !== "Active") throw new HttpError(400, "ACCOUNT_FROZEN");
        if (amount > acct.max_tx) throw new HttpError(400, "EXCEEDS_MAX_TX");
        const dailyUsed = acct.daily_settled + acct.daily_reserved;
        if (dailyUsed + amount > acct.daily_limit) {
          throw new HttpError(400, "DAILY_LIMIT_EXCEEDED");
        }
        const fee = computeTransferFee(amount, dailyUsed, acct.daily_limit, bugMode === "bad_fee_bracket");
        if (acct.balance < amount + fee) throw new HttpError(400, "INSUFFICIENT_FUNDS");
        const autoSettle = amount <= acct.approval_above;
        const settledAmt = autoSettle ? amount : 0;
        const status = autoSettle ? "Settled" : "PendingApproval";
        await tx.query(
          `UPDATE policy_accounts
           SET balance = balance - $2,
               daily_settled = daily_settled + $3,
               daily_reserved = daily_reserved + $4
           WHERE id = $1`,
          [account_id, amount + fee, autoSettle ? amount : 0, autoSettle ? 0 : amount]
        );
        const hr = await tx.query(
          `INSERT INTO transfer_holds
             (id, org_id, account_id, initiator_id, amount, fee, settled_amount, refunded_amount, status)
           VALUES ($1, $2, $3, $4, $5, $6, $7, 0, $8) RETURNING *`,
          [hold_id, acct.org_id, account_id, actor.id, amount, fee, settledAmt, status]
        );
        return hr.rows[0];
      }
    );
  });

  handle("/approvehold", async (req) => {
    const actor = req.actor!;
    if (actor.role !== "Approver" && actor.role !== "Admin") throw new HttpError(403, "ROLE_REQUIRED");
    const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
    const hold_id = reqUuid(req.body?.hold_id, "BAD_HOLD_ID");
    return withIdemTx("approvehold", request_id, actor, { request_id, hold_id }, async (tx) => {
      const hr = await tx.query(`SELECT * FROM transfer_holds WHERE id = $1${lockSql}`, [hold_id]);
      if (hr.rowCount === 0) throw new HttpError(404, "HOLD_NOT_FOUND");
      const hold = hr.rows[0];
      const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [hold.account_id]);
      if (ar.rowCount === 0) throw new HttpError(404, "ACCT_NOT_FOUND");
      const acct = ar.rows[0];
      if (acct.org_id !== actor.org_id || hold.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (bugMode !== "skip_sod" && actor.id === hold.initiator_id) throw new HttpError(403, "SELF_APPROVAL_DENIED");
      if (hold.status !== "PendingApproval") throw new HttpError(400, "INVALID_STATE");
      if (acct.daily_reserved < hold.amount) throw new HttpError(400, "RES_UNDERFLOW");
      if (acct.daily_settled + hold.amount > MAX_BAL) throw new HttpError(400, "SETTLE_CAP");
      await tx.query(
        `UPDATE policy_accounts
         SET daily_reserved = daily_reserved - $2, daily_settled = daily_settled + $2
         WHERE id = $1`,
        [acct.id, hold.amount]
      );
      await tx.query(
        `UPDATE transfer_holds SET status = 'Settled', settled_amount = $2 WHERE id = $1`,
        [hold_id, hold.amount]
      );
      return { ok: true };
    });
  });

  handle("/voidhold", async (req) => {
    const actor = req.actor!;
    if (actor.role !== "Approver" && actor.role !== "Admin") throw new HttpError(403, "ROLE_REQUIRED");
    const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
    const hold_id = reqUuid(req.body?.hold_id, "BAD_HOLD_ID");
    return withIdemTx("voidhold", request_id, actor, { request_id, hold_id }, async (tx) => {
      const hr = await tx.query(`SELECT * FROM transfer_holds WHERE id = $1${lockSql}`, [hold_id]);
      if (hr.rowCount === 0) throw new HttpError(404, "HOLD_NOT_FOUND");
      const hold = hr.rows[0];
      const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [hold.account_id]);
      if (ar.rowCount === 0) throw new HttpError(404, "ACCT_NOT_FOUND");
      const acct = ar.rows[0];
      if (acct.org_id !== actor.org_id || hold.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (actor.id === hold.initiator_id) throw new HttpError(403, "SELF_VOID_DENIED");
      if (hold.status !== "PendingApproval") throw new HttpError(400, "INVALID_STATE");
      if (acct.daily_reserved < hold.amount) throw new HttpError(400, "RES_UNDERFLOW");
      const credit = hold.amount + hold.fee;
      if (acct.balance + credit > MAX_BAL) throw new HttpError(400, "BAL_CAP");
      await tx.query(
        `UPDATE policy_accounts
         SET daily_reserved = daily_reserved - $2, balance = balance + $3
         WHERE id = $1`,
        [acct.id, hold.amount, credit]
      );
      await tx.query(`UPDATE transfer_holds SET status = 'Voided' WHERE id = $1`, [hold_id]);
      return { ok: true };
    });
  });

  handle("/refundtransfer", async (req) => {
    const actor = req.actor!;
    if (actor.role !== "Approver" && actor.role !== "Admin") throw new HttpError(403, "ROLE_REQUIRED");
    const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
    const hold_id = reqUuid(req.body?.hold_id, "BAD_HOLD_ID");
    const refund_amount = reqInt(req.body?.refund_amount, 1, MAX_AMT, "BAD_REFUND");
    return withIdemTx("refundtransfer", request_id, actor, { request_id, hold_id, refund_amount }, async (tx) => {
      const hr = await tx.query(`SELECT * FROM transfer_holds WHERE id = $1${lockSql}`, [hold_id]);
      if (hr.rowCount === 0) throw new HttpError(404, "HOLD_NOT_FOUND");
      const hold = hr.rows[0];
      const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [hold.account_id]);
      if (ar.rowCount === 0) throw new HttpError(404, "ACCT_NOT_FOUND");
      const acct = ar.rows[0];
      if (acct.org_id !== actor.org_id || hold.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (hold.status !== "Settled") throw new HttpError(400, "NOT_SETTLED");
      if (bugMode !== "over_refund" && hold.refunded_amount + refund_amount > hold.settled_amount) {
        throw new HttpError(400, "OVER_REFUND");
      }
      if (acct.balance + refund_amount > MAX_BAL) throw new HttpError(400, "BAL_CAP");
      await tx.query(`UPDATE policy_accounts SET balance = balance + $2 WHERE id = $1`, [acct.id, refund_amount]);
      await tx.query(`UPDATE transfer_holds SET refunded_amount = refunded_amount + $2 WHERE id = $1`, [
        hold_id,
        refund_amount,
      ]);
      return { ok: true };
    });
  });

  handle("/freezeaccount", async (req) => {
    const actor = req.actor!;
    if (actor.role !== "Admin") throw new HttpError(403, "ADMIN_ONLY");
    const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
    const account_id = reqUuid(req.body?.account_id, "BAD_ACCOUNT_ID");
    return withIdemTx("freezeaccount", request_id, actor, { request_id, account_id }, async (tx) => {
      const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [account_id]);
      if (ar.rowCount === 0) throw new HttpError(404, "NOT_FOUND");
      const acct = ar.rows[0];
      if (acct.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (acct.status !== "Active") throw new HttpError(400, "ALREADY_FROZEN");
      await tx.query(`UPDATE policy_accounts SET status = 'Frozen' WHERE id = $1`, [account_id]);
      return { ok: true };
    });
  });

  if (maxPhase >= 2) {
    handle("/settlepartial", async (req) => {
      const actor = req.actor!;
      if (actor.role !== "Approver" && actor.role !== "Admin") throw new HttpError(403, "ROLE_REQUIRED");
      const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
      const hold_id = reqUuid(req.body?.hold_id, "BAD_HOLD_ID");
      const settle_amount = reqInt(req.body?.settle_amount, 1, MAX_AMT, "BAD_SETTLE_AMOUNT");
      return withIdemTx("settlepartial", request_id, actor, { request_id, hold_id, settle_amount }, async (tx) => {
        const hr = await tx.query(`SELECT * FROM transfer_holds WHERE id = $1${lockSql}`, [hold_id]);
        if (hr.rowCount === 0) throw new HttpError(404, "HOLD_NOT_FOUND");
        const hold = hr.rows[0];
        const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [hold.account_id]);
        if (ar.rowCount === 0) throw new HttpError(404, "ACCT_NOT_FOUND");
        const acct = ar.rows[0];
        if (acct.org_id !== actor.org_id || hold.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
        if (actor.id === hold.initiator_id) throw new HttpError(403, "SELF_APPROVAL_DENIED");
        if (hold.status !== "PendingApproval") throw new HttpError(400, "INVALID_STATE");
        if (settle_amount > hold.amount) throw new HttpError(400, "EXCEEDS_HOLD");
        if (acct.daily_reserved < hold.amount) throw new HttpError(400, "RES_UNDERFLOW");
        if (acct.daily_settled + settle_amount > MAX_BAL) throw new HttpError(400, "SETTLE_CAP");
        const newFee = recomputePartialFee(hold.fee, settle_amount, hold.amount);
        const unused = hold.amount - settle_amount + (hold.fee - newFee);
        if (acct.balance + unused > MAX_BAL) throw new HttpError(400, "BAL_CAP");
        await tx.query(
          `UPDATE policy_accounts
           SET balance = balance + $2, daily_reserved = daily_reserved - $3, daily_settled = daily_settled + $4
           WHERE id = $1`,
          [acct.id, unused, hold.amount, settle_amount]
        );
        const dbSettled = bugMode === "p2_settle_refund_cap" ? hold.amount : settle_amount;
        await tx.query(
          `UPDATE transfer_holds SET status = 'Settled', settled_amount = $2, fee = $3 WHERE id = $1`,
          [hold_id, dbSettled, newFee]
        );
        return { ok: true };
      });
    });

    handle("/updatepolicy", async (req) => {
      const actor = req.actor!;
      if (actor.role !== "Admin") throw new HttpError(403, "ADMIN_ONLY");
      const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
      const account_id = reqUuid(req.body?.account_id, "BAD_ACCOUNT_ID");
      const new_max_tx = reqInt(req.body?.new_max_tx, 0, MAX_AMT, "BAD_MAX_TX");
      const new_daily_limit = reqInt(req.body?.new_daily_limit, 0, MAX_BAL, "BAD_DAILY_LIMIT");
      const new_approval_above = reqInt(req.body?.new_approval_above, 0, MAX_AMT, "BAD_APPROVAL_ABOVE");
      return withIdemTx(
        "updatepolicy",
        request_id,
        actor,
        { request_id, account_id, new_max_tx, new_daily_limit, new_approval_above },
        async (tx) => {
          const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [account_id]);
          if (ar.rowCount === 0) throw new HttpError(404, "NOT_FOUND");
          if (ar.rows[0].org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
          await tx.query(
            `UPDATE policy_accounts SET max_tx = $2, daily_limit = $3, approval_above = $4 WHERE id = $1`,
            [account_id, new_max_tx, new_daily_limit, new_approval_above]
          );
          return { ok: true };
        }
      );
    });

    handle("/supportvoidhold", async (req) => {
      const actor = req.actor!;
      if (actor.role !== "Approver" && actor.role !== "Admin") throw new HttpError(403, "ROLE_REQUIRED");
      const request_id = reqUuid(req.body?.request_id, "BAD_REQUEST_ID");
      const hold_id = reqUuid(req.body?.hold_id, "BAD_HOLD_ID");
      const reason = req.body?.reason;
      if (typeof reason !== "string" || reason.length < 1 || reason.length > 500) {
        throw new HttpError(400, "BAD_REASON");
      }
      return withIdemTx("supportvoidhold", request_id, actor, { request_id, hold_id, reason }, async (tx) => {
        const hr = await tx.query(`SELECT * FROM transfer_holds WHERE id = $1${lockSql}`, [hold_id]);
        if (hr.rowCount === 0) throw new HttpError(404, "HOLD_NOT_FOUND");
        const hold = hr.rows[0];
        const ar = await tx.query(`SELECT * FROM policy_accounts WHERE id = $1${lockSql}`, [hold.account_id]);
        if (ar.rowCount === 0) throw new HttpError(404, "ACCT_NOT_FOUND");
        const acct = ar.rows[0];
        if (acct.org_id !== actor.org_id || hold.org_id !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
        if (bugMode !== "p2_support_void_sod" && actor.id === hold.initiator_id) {
          throw new HttpError(403, "SELF_VOID_DENIED");
        }
        if (hold.status !== "PendingApproval") throw new HttpError(400, "INVALID_STATE");
        if (acct.daily_reserved < hold.amount) throw new HttpError(400, "RES_UNDERFLOW");
        const credit = hold.amount + hold.fee;
        if (acct.balance + credit > MAX_BAL) throw new HttpError(400, "BAL_CAP");
        await tx.query(
          `UPDATE policy_accounts
           SET daily_reserved = daily_reserved - $2, balance = balance + $3
           WHERE id = $1`,
          [acct.id, hold.amount, credit]
        );
        await tx.query(`UPDATE transfer_holds SET status = 'Voided' WHERE id = $1`, [hold_id]);
        return { ok: true };
      });
    });
  }

  app.get("/getaccount", withAuth, async (req: AuthedRequest, res: Response) => {
    try {
      const aid = req.query.account_id;
      if (typeof aid !== "string" || !UUID_RE.test(aid)) {
        return res.status(400).json({ error: "BAD_ACCOUNT_ID" });
      }
      const r =
        bugMode === "leak_get_tenant"
          ? await pool.query("SELECT * FROM policy_accounts WHERE id = $1", [aid])
          : await pool.query("SELECT * FROM policy_accounts WHERE id = $1 AND org_id = $2", [
              aid,
              req.actor!.org_id,
            ]);
      return res.json(r.rows);
    } catch {
      return res.status(500).json({ error: "INTERNAL_ERROR" });
    }
  });

  app.get("/gethold", withAuth, async (req: AuthedRequest, res: Response) => {
    try {
      const hid = req.query.hold_id;
      if (typeof hid !== "string" || !UUID_RE.test(hid)) {
        return res.status(400).json({ error: "BAD_HOLD_ID" });
      }
      const r =
        bugMode === "leak_get_tenant"
          ? await pool.query("SELECT * FROM transfer_holds WHERE id = $1", [hid])
          : await pool.query("SELECT * FROM transfer_holds WHERE id = $1 AND org_id = $2", [
              hid,
              req.actor!.org_id,
            ]);
      return res.json(r.rows);
    } catch {
      return res.status(500).json({ error: "INTERNAL_ERROR" });
    }
  });

  app.listen(port, "127.0.0.1", () => {
    console.log(JSON.stringify({ ok: true, port, maxPhase }));
  });
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
