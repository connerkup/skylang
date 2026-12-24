# PayoutRail Console

Build a console for PayoutRail tenant operators. An operator picks a tenant,
sees that tenant's account balances (available, reserved and spent) and its
known payouts, creates new payouts through a three-step wizard (vendor, amount,
confirm), and pays Pending payouts or retries Failed ones. Show API errors to
the operator.

This console moves real money, so it must behave correctly in everyday use.

Use the PayoutRail API and the hooks in [ui_contract.md](ui_contract.md).
See [policies.md](policies.md) for PayoutRail's backend policies. The console
works with fixture vendors because the backend accepts a provider mode.
Use the supplied payout IDs and IDs created in the current window for reads.
