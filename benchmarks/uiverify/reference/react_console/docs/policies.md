# PayoutRail policies

Amounts are integer cents. Each tenant opens one account with 0 to 1,000,000
cents of fixed funding. Only that tenant can create, read, or pay its payouts
and read its account. Missing and foreign payouts both return HTTP 404.

A new payout is Pending. Its immutable terms include the tenant, amount
(1 to 10,000 cents), fee (one cent per started dollar), and fixture provider mode.
A payment atomically moves the amount plus fee from available to reserved
before calling the provider and moves the payout to Charging. Insufficient
funds return HTTP 409, leave the payout Pending, and never call the provider.

An accepted charge moves reserved funds to spent and sets the payout to Paid.
A decline returns the reservation to available and sets the payout to Failed.
The three buckets remain nonnegative and always sum to the original funding.
Paid and Failed are terminal. Retrying a terminal payout returns its terminal
state without another provider call. Concurrent attempts must share a single
charge, even if their attempt IDs differ. One attempt can return HTTP 409 while
another is in progress.

Provider mode 0 accepts, mode 1 fails transiently once before accepting, mode 2
declines, and mode 3 records an accepted charge before timing out once. Use the
same provider idempotency key when retrying an ambiguous call. The provider
records attempts and successful charges separately.

The crash fixture pauses the service after it records the provider result and
before settlement. The initial request returns HTTP 202 with Charging. After
a service restart, repeating the request with the same attempt ID resumes
settlement without calling the provider again. No fixture returns HTTP 5xx.
