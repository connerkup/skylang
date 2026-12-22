import express from "express";

export class ApiError extends Error {
  constructor(public status: number, public code: string) {
    super(code);
  }
}

export interface PayoutRail {
  open(tenant: string, funded: number): Promise<unknown>;
  account(tenant: string): Promise<unknown>;
  create(tenant: string, id: string, amount: number, mode: number): Promise<unknown>;
  payout(tenant: string, id: string): Promise<unknown>;
  pay(tenant: string, id: string, attemptId: string, pause: boolean): Promise<{
    status: number; payout: unknown;
  }>;
}

const uuid = (value: unknown): string => {
  if (typeof value !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)) {
    throw new ApiError(400, "BAD_ID");
  }
  return value.toLowerCase();
};

const integer = (value: number, min: number, max: number): number => {
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new ApiError(400, "BAD_TERMS");
  }
  return value;
};

export function serve(rail: PayoutRail) {
  const app = express();
  const tenants: Record<string, string> = JSON.parse(process.env.PAYOUTRAIL_TENANTS!);
  app.use(express.json());
  app.get("/readyz", (_req, res) => res.json({ ok: true }));
  app.post("/:resource/:action", async (req, res) => {
    const token = req.get("authorization")?.match(/^Bearer (.+)$/)?.[1];
    if (!token || !Object.hasOwn(tenants, token)) {
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
    const tenant = tenants[token];
    const body = req.body ?? {};
    try {
      switch (req.path) {
        case "/accounts/open":
          return res.json(await rail.open(tenant, integer(body.funded, 0, 1000000)));
        case "/accounts/read":
          return res.json(await rail.account(tenant));
        case "/payouts/create":
          return res.json(await rail.create(tenant, uuid(body.payoutId),
            integer(body.amount, 1, 10000), integer(body.mode, 0, 3)));
        case "/payouts/read":
          return res.json(await rail.payout(tenant, uuid(body.payoutId)));
        case "/payouts/pay": {
          const result = await rail.pay(tenant, uuid(body.payoutId), uuid(body.attemptId), body.pauseAfterCharge === true);
          return res.status(result.status).json(result.payout);
        }
        default:
          return res.status(404).json({ error: "NOT_FOUND" });
      }
    } catch (err) {
      const { status, code } = err as { status?: number; code?: string };
      if (status && code) return res.status(status).json({ error: code });
      if (code === "23505") return res.status(409).json({ error: "DUPLICATE_RESOURCE" });
      if (code === "23503") return res.status(404).json({ error: "NOT_FOUND" });
      console.error(err);
      return res.status(500).json({ error: "INTERNAL_ERROR" });
    }
  });
  app.listen(Number(process.env.PORT), "127.0.0.1");
}
