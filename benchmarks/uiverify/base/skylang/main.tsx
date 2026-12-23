import React, { useState } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { PayoutConsole, useScreen } from "./generated/screens";
import { createTransport } from "./transport";

const { tenants, inactiveVendors = [] } = window.UIVERIFY;
const vendors = ["Acme Supplies", "Beacon Logistics", "Cedar Services", "Delta Tools"];
const transport = createTransport(window.UIVERIFY);
const screen = PayoutConsole.createScreen(transport.client);
screen.dispatch({ type: "SwitchTenant", tenant: tenants[0].id });
PayoutConsole.bindHistory(screen, window);
transport.connect(screen);

function Console() {
  const { state, derived, dispatch, canDispatch } = useScreen(screen);
  const [activePayment, setActivePayment] = useState("");
  const busy = state.creating || derived.paying;
  const tenantLabel = tenants.find(tenant => tenant.id === state.tenant)?.label;

  return (
    <main aria-label={tenantLabel + " payout console"}>
      <h1>PayoutRail Console</h1>
      <label>Tenant
        <select data-testid="tenant-switcher" value={state.tenant} disabled={busy}
          onChange={event => {
            const tenant = event.currentTarget.value;
            flushSync(() => dispatch({ type: "SwitchTenant", tenant }));
          }}>
          {tenants.map(tenant => <option key={tenant.id} value={tenant.id}>{tenant.label}</option>)}
        </select>
      </label>
      <dl>
        <dt>Available cents</dt><dd><output data-testid="balance-available">{state.account_loaded ? state.available : ""}</output></dd>
        <dt>Reserved cents</dt><dd><output data-testid="balance-reserved">{state.account_loaded ? state.reserved : ""}</output></dd>
        <dt>Spent cents</dt><dd><output data-testid="balance-spent">{state.account_loaded ? state.spent : ""}</output></dd>
      </dl>
      <div data-testid="error" role="alert">{state.error}</div>
      {state.step === "List" ? (
        <>
          <button data-testid="refresh" disabled={!canDispatch({ type: "Refresh" })}
            onClick={() => dispatch({ type: "Refresh" })}>Refresh</button>
          <button data-testid="new-payout" disabled={busy || !state.account_loaded}
            onClick={() => dispatch({ type: "OpenNew" })}>New payout</button>
          <table data-testid="payout-table">
            <thead><tr><th>Payout</th><th>Amount</th><th>Fee</th><th>Status</th><th>Payment</th></tr></thead>
            <tbody>
              {state.payouts.map(row => {
                const action = { Pending: "Pay", Failed: "Retry", Charging: null, Paid: null }[row.status];
                return (
                  <tr key={row.id} data-testid={"payout-row-" + row.id}>
                    <td data-testid={"payout-id-" + row.id}>{row.id}</td>
                    <td data-testid={"payout-amount-" + row.id}>{row.amount}</td>
                    <td data-testid={"payout-fee-" + row.id}>{row.fee}</td>
                    <td data-testid={"payout-status-" + row.id}>
                      {derived.paying && activePayment === row.id ? "Paid" : row.status}
                    </td>
                    <td>{action && (
                      <button data-testid={action.toLowerCase() + "-" + row.id}
                        disabled={busy || !state.account_loaded}
                        onClick={() => {
                          setActivePayment(row.id);
                          dispatch(action === "Pay"
                            ? { type: "Pay", payoutId: row.id, cents: row.amount, feeCents: row.fee }
                            : { type: "Retry", payoutId: row.id });
                        }}>{action}</button>
                    )}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      ) : (
        <section>
          {state.step === "Vendor" && (
            <>
              <h2 data-testid="wizard-vendor">Choose a vendor</h2>
              <label>Vendor
                <select data-testid="vendor" value={state.vendor_text} onChange={event => {
                  const text = event.currentTarget.value;
                  const mode = Number(text);
                  dispatch({ type: "SelectVendor", mode, text, active: !inactiveVendors.includes(mode) });
                }}>
                  <option value="">Choose a vendor</option>
                  {vendors.map((label, mode) => <option key={mode} value={mode}
                    disabled={inactiveVendors.includes(mode)}>{label}</option>)}
                </select>
              </label>
              <button data-testid="wizard-next" disabled={!canDispatch({ type: "Next" })}
                onClick={() => dispatch({ type: "Next" })}>Next</button>
            </>
          )}
          {state.step === "Amount" && (
            <>
              <h2 data-testid="wizard-amount">Enter the amount</h2>
              <label>Amount in cents
                <input data-testid="amount" type="text" inputMode="numeric" value={state.amount_text}
                  onChange={event => {
                    const text = event.currentTarget.value;
                    const cents = /^\d+$/.test(text) ? Number(text) : 0;
                    dispatch({ type: "EnterAmount", text, cents: Number.isSafeInteger(cents) ? cents : 0 });
                  }} />
              </label>
              <button data-testid="wizard-next" disabled={!canDispatch({ type: "Next" })}
                onClick={() => dispatch({ type: "Next" })}>Next</button>
            </>
          )}
          {state.step === "Confirm" && (
            <>
              <h2 data-testid="wizard-confirm">Confirm payout</h2>
              <dl>
                <dt>Vendor</dt><dd><output data-testid="confirm-vendor">{vendors[state.vendor_mode]}</output></dd>
                <dt>Amount in cents</dt><dd><output data-testid="confirm-amount">{state.amount}</output></dd>
                <dt>Fee in cents</dt><dd><output data-testid="confirm-fee">{derived.fee}</output></dd>
                <dt>Total in cents</dt><dd><output data-testid="confirm-total">{derived.total}</output></dd>
              </dl>
              <button data-testid="confirm-create" disabled={!canDispatch({ type: "Create" })}
                onClick={() => dispatch({ type: "Create" })}>Create payout</button>
            </>
          )}
          <button data-testid="cancel" disabled={!canDispatch({ type: "Cancel" })}
            onClick={() => dispatch({ type: "Cancel" })}>Cancel</button>
        </section>
      )}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<Console />);
