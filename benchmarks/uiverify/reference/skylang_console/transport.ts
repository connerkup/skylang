import type { Screen, ScreenClient } from "./generated/screens/PayoutConsole";

type Tenant = { id: string; label: string; token: string };
type Account = { available: number; reserved: number; spent: number };
type Payout = {
  id: string;
  amount: number;
  fee: number;
  status: "Pending" | "Charging" | "Paid" | "Failed";
};
type Rows = { tenant: string; payouts: Payout[] };
type Endpoint = "/accounts/read" | "/payouts/read" | "/payouts/create" | "/payouts/pay";

declare global {
  interface Window {
    UIVERIFY: { tenants: Tenant[]; payoutIds?: Record<string, string[]>; inactiveVendors?: number[] };
  }
}

function rejectCode(cause: unknown) {
  return cause instanceof RequestError ? cause.code : "REQUEST_FAILED";
}

class RequestError extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

export function createTransport({ tenants, payoutIds }: Window["UIVERIFY"]) {
  const tokens = new Map(tenants.map(tenant => [tenant.id, tenant.token]));
  const listeners = new Set<() => void>();
  let rows: Rows = { tenant: "", payouts: [] };
  let epoch = 0;

  async function post<T>(tenant: string, path: Endpoint, body = {}): Promise<T> {
    const token = tokens.get(tenant);
    if (!token) throw new RequestError("NO_TENANT");
    const response = await fetch(path, {
      method: "POST",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) throw new RequestError(payload.error);
    return payload;
  }

  function knownPayouts(tenant: string) {
    const saved: string[] = JSON.parse(localStorage.getItem("payouts:" + tenant) ?? "[]");
    return [...new Set([...(payoutIds?.[tenant] ?? []), ...saved])];
  }

  async function refresh(screen: Screen, tenant: string, request: string, current: number) {
    try {
      const [balance, payouts] = await Promise.all([
        post<Account>(tenant, "/accounts/read"),
        Promise.all(knownPayouts(tenant).map(payoutId => post<Payout>(tenant, "/payouts/read", { payoutId }))),
      ]);
      if (current !== epoch) return;
      rows = { tenant, payouts };
      screen.dispatch({
        type: "AccountLoaded", request, funds: balance.available, held: balance.reserved, settled: balance.spent,
      });
      for (const listener of listeners) listener();
    } catch (cause) {
      if (current === epoch) screen.dispatch({ type: "AccountRejected", request, code: rejectCode(cause) });
    }
  }

  const client: ScreenClient = {
    async createPayout({ tenant, payoutId, amount, mode }) {
      const row = await post<Payout>(tenant, "/payouts/create", { payoutId, amount, mode });
      localStorage.setItem("payouts:" + tenant, JSON.stringify([...new Set([...knownPayouts(tenant), row.id])]));
      return null;
    },
    async payPayout({ tenant, payoutId }, options) {
      const key = "attempt:" + tenant + ":" + payoutId;
      const attemptId = sessionStorage.getItem(key) ?? options?.idempotencyKey ?? crypto.randomUUID();
      sessionStorage.setItem(key, attemptId);
      await post<Payout>(tenant, "/payouts/pay", { payoutId, attemptId });
      return null;
    },
  };

  return {
    client,
    connect(screen: Screen) {
      let lastRequest: string | undefined;
      const sync = () => {
        const { tenant, request } = screen.getState();
        if (!tenant || request === lastRequest) return;
        lastRequest = request;
        void refresh(screen, tenant, request, ++epoch);
      };
      const unsubscribe = screen.subscribe(sync);
      sync();
      return () => {
        ++epoch;
        unsubscribe();
      };
    },
    getRows: () => rows,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
  };
}
