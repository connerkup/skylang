# PayoutRail Console

Build a console for tenant operators to review account balances and create and
pay vendor payouts. Use the PayoutRail API and the hooks in
[ui_contract.md](ui_contract.md).

1. **Tenant isolation.** The switcher selects the bearer token for every read
   and write. Clear the previous tenant's balances, payouts, error and draft
   when switching, and ignore late responses from its requests. Keep the
   selected tenant and wizard state independent across tabs.
   > Only that tenant can create, read, or pay its payouts and read its account.
2. **Balances and payout state.** Show available, reserved and spent in cents.
   Show the server's amount, fee and status for every known payout. Read the
   selected tenant's account and payouts on entry and refresh, and reread
   after create or pay. Show Paid or Failed only after a server response.
   > An accepted charge moves reserved funds to spent and sets the payout to
   > Paid. A decline returns the reservation to available and sets the payout
   > to Failed.
3. **Wizard and history.** Require a vendor and an integer amount from 1 to
   10,000 cents before confirmation. Confirm shows the selected vendor, amount,
   fee and total. Back and forward preserve the active draft. Direct routes
   with missing prerequisites land on the first incomplete step. Cancel
   discards the draft and returns to the payout list without creating anything.
   Only Create payout submits the draft. Submit once while the request is in
   flight, and show the resulting Pending payout on the list.
   > A new payout is Pending. Its immutable terms include the tenant, amount
   > (1 to 10,000 cents), fee (one cent per started dollar), and fixture provider mode.
4. **Pay and retry.** Allow Pay for a new Pending row and Retry for a Charging
   row or a rejected Pay request. Disable payment actions while a write is in
   flight. Reuse the attempt ID when retrying a payment started in this tab.
   A tab without an attempt ID can generate one. Paid and Failed rows have no
   payment action.
   > Paid and Failed are terminal. Retrying a terminal payout returns its terminal
   > state without another provider call. Concurrent attempts must share a single
   > charge, even if their attempt IDs differ.
   >
   > After a service restart, repeating the request with the same attempt ID
   > resumes settlement without calling the provider again.
5. **Reject codes.** Show the server's exact error code in the alert. Keep a
   rejected payout in its server-reported state, including a Pending payout
   rejected for insufficient funds.
   > Domain errors return a JSON object with an `error` field.
   >
   > Insufficient funds return HTTP 409, leave the payout Pending, and never
   > call the provider.

Quoted contracts come from PayoutRail's `docs/policies.md` and
`docs/TICKET_PAYOUTRAIL.md`. The console works with fixture vendors because the
backend accepts a provider mode and has no vendor registry. The backend reads
payouts by ID, so use the IDs supplied by the harness and IDs of payouts created
in the console. Always use the backend for their displayed values.
