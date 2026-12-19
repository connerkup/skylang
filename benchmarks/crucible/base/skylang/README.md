# ClearLedger-Crucible (SkyLang)

Implement the Q4 Prime-Brokerage feature sprint specified in `TICKET_CRUCIBLE.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md` and `core/constitution.lx`.

Do **not** modify `docs/policies.md` or `core/constitution.lx`.

## Layout
- `main.lx` — imports, `store Db`, read queries (`GetAccount`, `GetEscrow`, `GetFacility`, `GetPayout`)
- `core/constitution.lx` — locked formal specification (entities, invariants, transitions, policies, relations)
- `core/accounts.lx` — `CreateAccount`, `TopUpAccount`
- `core/governance.lx` — `ConfigureGovernance`, `EmergencyFreeze`
- `core/transfers.lx` — `DirectTransfer`, `ChargeFee`
- `core/escrows.lx` — `LockEscrow`, `OpenDispute`, `SettleEscrow`
- `core/credit.lx` — `OpenFacility`, `DrawCredit`, `RevalueHaircut`, `RepayCredit`, `CloseFacility`
- `core/payouts.lx` — `InitiatePayout`, `FlagPayoutReview`, `ApprovePayout`, `VoidPayout`

## Verification
```bash
skylang check main.lx
skylang build main.lx --out dist
```
(Optional runtime smoke test against PostgreSQL 16: `node tests/test_base.cjs` with `TEST_URL` and `JWT_SECRET` set.)
