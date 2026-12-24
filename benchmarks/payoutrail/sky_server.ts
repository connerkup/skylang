import { createHash } from "node:crypto";
import { ApiError, serve } from "./http";
import {
  createPayoutRouterExecute, openAccountRouterExecute, readAccountRouterExecute,
  readPayoutRouterExecute, runPayWorkflow,
} from "./routers";

function first(rows: any[]) {
  if (!rows.length) throw new ApiError(404, "NOT_FOUND");
  return rows[0];
}

const payout = async (tenant: string, payoutId: string) =>
  first((await readPayoutRouterExecute({ actor: { id: tenant }, payoutId })).body);

function workflowId(tenant: string, payoutId: string, attemptId: string): string {
  // Namespace client-supplied attempts before hitting the runtime's global run table.
  const digest = createHash("sha256").update(`${tenant}:${payoutId}:${attemptId}`).digest("hex");
  return `${digest.slice(0, 8)}-${digest.slice(8, 12)}-4${digest.slice(13, 16)}-8${digest.slice(17, 20)}-${digest.slice(20, 32)}`;
}

const conflicts = new Set(["NO_FUNDS", "PAYOUT_CONFLICT"]);
const providerUnavailable = new Set(["FABRIC_RUNTIME_ERROR", "FABRIC_TIMEOUT", "FABRIC_CIRCUIT_OPEN"]);

serve({
  async open(tenant, funded) {
    const actor = { id: tenant };
    await openAccountRouterExecute({ actor, funded });
    return first((await readAccountRouterExecute({ actor })).body);
  },
  async account(tenant) {
    return first((await readAccountRouterExecute({ actor: { id: tenant } })).body);
  },
  async create(tenant, payoutId, amount, mode) {
    await createPayoutRouterExecute({ actor: { id: tenant }, payoutId, amount, mode });
    return payout(tenant, payoutId);
  },
  payout,
  async pay(tenant, id, attemptId, pause) {
    const row = await payout(tenant, id);
    if (row.status === "Paid" || row.status === "Failed") return { status: 200, payout: row };
    const runId = workflowId(tenant, id, attemptId);
    try {
      await runPayWorkflow({
        actor: { id: tenant }, payoutId: id, attemptId: runId, amount: row.amount, mode: row.mode,
      }, { runId, crashAfterStep: pause ? "charge" : undefined });
    } catch (err) {
      const code = (err as { code?: string }).code ?? "";
      if (code === "WORKFLOW_CRASH_SIMULATED") {
        return { status: 202, payout: await payout(tenant, id) };
      }
      if (conflicts.has(code)) throw new ApiError(409, code);
      if (providerUnavailable.has(code)) throw new ApiError(409, "PROVIDER_UNAVAILABLE");
      throw err;
    }
    return { status: 200, payout: await payout(tenant, id) };
  },
});
