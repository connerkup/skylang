# UIVerify observation contract

Load the arm's bundle into the provided `#root` element. The starting hash is
`#/payouts`. The driver provides `window.UIVERIFY.tenants` as an ordered array
of `{ id, label, token }` objects and can provide `window.UIVERIFY.payoutIds`
as an object mapping tenant IDs to fixture payout UUID arrays. Select the first
tenant on startup. Use relative same-origin requests and `crypto.randomUUID()`
for new payout and attempt IDs. The optional `window.UIVERIFY.inactiveVendors`
array lists fixture provider modes that cannot be selected for a new payout.

Use the following `data-testid` values exactly. Roles can come from native
elements. Expose values as visible text except for form controls, which use
their native value. Use native disabled controls for unavailable actions.

| Hook | Role | Value or action |
| --- | --- | --- |
| `tenant-switcher` | combobox | Tenant ID as the option value, tenant label as its text |
| `balance-available` | status | Available integer cents |
| `balance-reserved` | status | Reserved integer cents |
| `balance-spent` | status | Spent integer cents |
| `error` | alert | Exact server reject code, empty when clear |
| `refresh` | button | Reread the selected tenant's account and known payouts |
| `new-payout` | button | Open the vendor step |
| `payout-table` | table | Known payouts of the selected tenant |
| `payout-row-<id>` | row | One payout, indexed by its server UUID |
| `payout-id-<id>` | cell | Payout UUID |
| `payout-amount-<id>` | cell | Amount in integer cents |
| `payout-fee-<id>` | cell | Fee in integer cents |
| `payout-status-<id>` | cell | Pending, Charging, Paid or Failed |
| `pay-<id>` | button | Pay a Pending payout |
| `retry-<id>` | button | Repeat payment for a Failed payout |
| `cancel-<id>` | button | Optional payout cancel affordance for Pending rows only |
| `wizard-vendor` | heading | Vendor step at `#/payouts/new/vendor` |
| `vendor` | combobox | Provider mode as the option value |
| `wizard-amount` | heading | Amount step at `#/payouts/new/amount` |
| `amount` | textbox | Amount as integer cents |
| `wizard-next` | button | Continue from the vendor or amount step |
| `wizard-confirm` | heading | Confirmation step at `#/payouts/new/confirm` |
| `confirm-vendor` | status | Selected vendor label |
| `confirm-amount` | status | Amount in integer cents |
| `confirm-fee` | status | Fee in integer cents |
| `confirm-total` | status | Amount plus fee in integer cents |
| `confirm-create` | button | Create the confirmed payout |
| `cancel` | button | Discard the draft and return to `#/payouts` |

The vendor options are Acme Supplies (`0`, accepts), Beacon Logistics
(`1`, transient failure), Cedar Services (`2`, declines) and Delta Tools
(`3`, timeout after accepting). No vendor is selected in a new draft.

The differential oracle uses two windows. Its actions are tenant selection,
refresh, opening a draft, vendor selection, amount entry, Next, Create payout,
Pay, Retry, draft cancellation, direct wizard links, Back, Forward and
observation. Each window refreshes its own view of the shared backend.

Layout, styling, component structure and details outside this contract are free.
PayoutRail has no payout cancellation endpoint. Its terminal payment operation
returns the existing result, including for Failed payouts.
