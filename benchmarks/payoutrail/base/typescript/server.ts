import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { promisify } from "node:util";
import knex from "knex";
import { ApiError, serve } from "./http";

const db = knex({ client: "pg", connection: process.env.DATABASE_URL });
const exec = promisify(execFile);

async function get(table: string, where: Record<string, string>) {
  const row = await db(table).where(where).first();
  if (!row) throw new ApiError(404, "NOT_FOUND");
  return row;
}

const payout = (owner: string, id: string) => get("payouts", { account_id: owner, id });

serve({
  async open(id, funded) {
    const [account] = await db("accounts").insert({ id, funded, available: funded }).returning("*");
    return account;
  },
  account: (id) => get("accounts", { id }),
  async create(owner, id, amount, mode) {
    const [row] = await db("payouts").insert({
      id, account_id: owner, amount, fee: Math.ceil(amount / 100), mode,
    }).returning("*");
    return row;
  },
  payout,
  async pay(owner, id) {
    const { amount, fee, mode } = await payout(owner, id);
    // v1 submits a fresh provider request and records the result locally.
    let accepted: boolean;
    try {
      const result = await exec(process.env.SKYLANG_PYTHON_BIN!, [
        "-m", "benchmarks.payoutrail.provider", randomUUID(), id, String(amount), String(mode),
      ]);
      accepted = result.stdout.trim() === "true";
    } catch {
      throw new ApiError(409, "PROVIDER_UNAVAILABLE");
    }
    const row = await db.transaction(async (trx) => {
      if (accepted) {
        const total = amount + fee;
        await trx("accounts").where({ id: owner }).update({
          available: trx.raw("available - ?", [total]), spent: trx.raw("spent + ?", [total]),
        });
      }
      const [updated] = await trx("payouts").where({ id }).update({
        status: accepted ? "Paid" : "Failed",
      }).returning("*");
      return updated;
    });
    return { status: 200, payout: row };
  },
});
