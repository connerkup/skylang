import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

type Tenant = { id: string; label: string; token: string };
type Account = { available: number; reserved: number; spent: number };
type Payout = {
  id: string;
  amount: number;
  fee: number;
  status: "Pending" | "Charging" | "Paid" | "Failed";
};

declare global {
  interface Window {
    UIVERIFY: { tenants: Tenant[]; payoutIds?: Record<string, string[]>; inactiveVendors?: number[] };
  }
}

const list = "#/payouts";
const vendorStep = list + "/new/vendor";
const amountStep = list + "/new/amount";
const confirmStep = list + "/new/confirm";
const vendors = [
  { label: "Acme Supplies", mode: 0 },
  { label: "Beacon Logistics", mode: 1 },
  { label: "Cedar Services", mode: 2 },
  { label: "Delta Tools", mode: 3 },
];

async function post<T>(tenant: Tenant, path: string, body = {}): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    headers: { Authorization: "Bearer " + tenant.token, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error);
  return payload;
}

function knownPayouts(tenant: Tenant) {
  const saved: string[] = JSON.parse(localStorage.getItem("payouts:" + tenant.id) ?? "[]");
  return [...new Set([...(window.UIVERIFY.payoutIds?.[tenant.id] ?? []), ...saved])];
}

function Console() {
  const { tenants } = window.UIVERIFY;
  const [tenant, setTenant] = useState(tenants[0]);
  return (
    <main>
      <h1>PayoutRail Console</h1>
      <label>
        Tenant
        <select data-testid="tenant-switcher" value={tenant.id} onChange={event => {
          const selected = tenants.find(item => item.id === event.target.value);
          if (!selected || selected === tenant) return;
          history.pushState(null, "", list);
          setTenant(selected);
        }}>
          {tenants.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
      </label>
      <TenantConsole key={tenant.id} tenant={tenant} />
    </main>
  );
}

function TenantConsole({ tenant }: { tenant: Tenant }) {
  const [account, setAccount] = useState<Account | null>(null);
  const [payouts, setPayouts] = useState<Payout[]>([]);
  const [hash, setHash] = useState(location.hash);
  const [vendor, setVendor] = useState("");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const draftId = useRef("");
  const active = useRef(false);
  const writing = useRef(false);
  const load = useRef(0);

  const cents = Number(amount);
  const validAmount = /^\d+$/.test(amount) && cents >= 1 && cents <= 10_000;
  const inactive = window.UIVERIFY.inactiveVendors ?? [];
  const selectedVendor = vendors.find(item => String(item.mode) === vendor && !inactive.includes(item.mode));
  const fee = Math.ceil(cents / 100);
  let route = hash;
  if (![list, vendorStep, amountStep, confirmStep].includes(route)) route = list;
  if ((route === amountStep || route === confirmStep) && !selectedVendor) route = vendorStep;
  if (route === confirmStep && !validAmount) route = amountStep;

  function go(next: string, replace = false) {
    if (next !== location.hash) {
      if (replace) history.replaceState(null, "", next);
      else history.pushState(null, "", next);
    }
    setHash(next);
  }

  async function refresh() {
    const request = ++load.current;
    try {
      const [balance, rows] = await Promise.all([
        post<Account>(tenant, "/accounts/read"),
        Promise.all(knownPayouts(tenant).map(id => post<Payout>(tenant, "/payouts/read", { payoutId: id }))),
      ]);
      if (active.current && load.current === request) {
        setAccount(balance);
        setPayouts(rows);
      }
    } catch (cause) {
      if (active.current && load.current === request) setError((cause as Error).message);
    }
  }

  useLayoutEffect(() => {
    active.current = true;
    const onNavigation = () => setHash(location.hash);
    window.addEventListener("hashchange", onNavigation);
    window.addEventListener("popstate", onNavigation);
    return () => {
      active.current = false;
      window.removeEventListener("hashchange", onNavigation);
      window.removeEventListener("popstate", onNavigation);
    };
  }, []);
  useLayoutEffect(() => {
    if (route !== hash) go(route, true);
    if (route === list) {
      setVendor("");
      setAmount("");
      draftId.current = "";
    }
  }, [hash, route]);
  useEffect(() => { void refresh(); }, []);

  async function write(action: () => Promise<void>) {
    if (writing.current) return;
    writing.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (cause) {
      if (active.current) setError((cause as Error).message);
    } finally {
      if (active.current) {
        await refresh();
        setBusy(false);
      }
      writing.current = false;
    }
  }

  function create() {
    if (!selectedVendor || !validAmount) return;
    void write(async () => {
      draftId.current ||= crypto.randomUUID();
      const row = await post<Payout>(tenant, "/payouts/create", {
        payoutId: draftId.current, amount: cents, mode: selectedVendor.mode,
      });
      localStorage.setItem("payouts:" + tenant.id, JSON.stringify([...knownPayouts(tenant), row.id]));
      if (active.current && location.hash === confirmStep) go(list);
    });
  }

  function pay(row: Payout) {
    void write(async () => {
      const key = "attempt:" + tenant.id + ":" + row.id;
      const attemptId = sessionStorage.getItem(key) ?? crypto.randomUUID();
      sessionStorage.setItem(key, attemptId);
      await post<Payout>(tenant, "/payouts/pay", { payoutId: row.id, attemptId });
    });
  }

  return (
    <>
      <dl>
        <dt>Available cents</dt><dd><output data-testid="balance-available">{account?.available}</output></dd>
        <dt>Reserved cents</dt><dd><output data-testid="balance-reserved">{account?.reserved}</output></dd>
        <dt>Spent cents</dt><dd><output data-testid="balance-spent">{account?.spent}</output></dd>
      </dl>
      <div data-testid="error" role="alert">{error}</div>
      {route === list ? (
        <>
          <button data-testid="refresh" disabled={busy} onClick={() => { setError(""); void refresh(); }}>Refresh</button>
          <button data-testid="new-payout" disabled={busy || !account} onClick={() => { setError(""); go(vendorStep); }}>
            New payout
          </button>
          <table data-testid="payout-table">
            <thead><tr><th>Payout</th><th>Amount</th><th>Fee</th><th>Status</th><th>Payment</th></tr></thead>
            <tbody>
              {payouts.map(row => {
                const action = { Pending: "Pay", Failed: "Retry", Charging: null, Paid: null }[row.status];
                const affordable = account !== null && row.amount + row.fee <= account.available;
                return (
                  <tr key={row.id} data-testid={"payout-row-" + row.id}>
                    <td data-testid={"payout-id-" + row.id}>{row.id}</td>
                    <td data-testid={"payout-amount-" + row.id}>{row.amount}</td>
                    <td data-testid={"payout-fee-" + row.id}>{row.fee}</td>
                    <td data-testid={"payout-status-" + row.id}>{row.status}</td>
                    <td>{action && <button data-testid={action.toLowerCase() + "-" + row.id}
                      disabled={busy || (row.status === "Pending" && !affordable)} onClick={() => pay(row)}>{action}</button>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      ) : (
        <section>
          {route === vendorStep && (
            <>
              <h2 data-testid="wizard-vendor">Choose a vendor</h2>
              <label>Vendor
                <select data-testid="vendor" value={vendor} onChange={event => setVendor(event.target.value)}>
                  <option value="">Choose a vendor</option>
                  {vendors.map(item => <option key={item.mode} value={item.mode}
                    disabled={inactive.includes(item.mode)}>{item.label}</option>)}
                </select>
              </label>
              <button data-testid="wizard-next" disabled={busy || !selectedVendor} onClick={() => go(amountStep)}>Next</button>
            </>
          )}
          {route === amountStep && (
            <>
              <h2 data-testid="wizard-amount">Enter the amount</h2>
              <label>Amount in cents
                <input data-testid="amount" type="text" inputMode="numeric" value={amount}
                  onChange={event => setAmount(event.target.value)} />
              </label>
              <button data-testid="wizard-next" disabled={busy || !validAmount} onClick={() => go(confirmStep)}>Next</button>
            </>
          )}
          {route === confirmStep && (
            <>
              <h2 data-testid="wizard-confirm">Confirm payout</h2>
              <dl>
                <dt>Vendor</dt><dd><output data-testid="confirm-vendor">{selectedVendor?.label}</output></dd>
                <dt>Amount in cents</dt><dd><output data-testid="confirm-amount">{cents}</output></dd>
                <dt>Fee in cents</dt><dd><output data-testid="confirm-fee">{fee}</output></dd>
                <dt>Total in cents</dt><dd><output data-testid="confirm-total">{cents + fee}</output></dd>
              </dl>
              <button data-testid="confirm-create" disabled={busy} onClick={create}>Create payout</button>
            </>
          )}
          <button data-testid="cancel" disabled={busy} onClick={() => { setError(""); go(list); }}>Cancel</button>
        </section>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Console />);
