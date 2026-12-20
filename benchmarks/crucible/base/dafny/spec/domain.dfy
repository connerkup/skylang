include "constitution.dfy"

module ClearLedgerDomain {
  import opened ClearLedgerConstitution

  // v1 legacy implementations: omit collateral_pledged, payout_hold, and credit_drawn.
  // Update these and implement the v2 CreditFacility and PayoutRequest functions so
  // `dafny verify --verification-time-limit 30 spec/constitution.dfy spec/domain.dfy spec/obligations.dfy` passes with 0 errors.

  function CreateAccount(
    actor: OperatorPrincipal,
    account_id: string,
    initial_balance: int,
    initial_max_outflow: int,
    tier: Tier
  ): Outcome<Account> {
    if !(0 <= initial_balance <= 2000000000) then
      Err(400, "BAD_BALANCE")
    else if !(0 <= initial_max_outflow <= 1000000000) then
      Err(400, "BAD_CAP")
    else
      Ok(Account(
        id := account_id,
        tenant_id := actor.tenant_id,
        status := Active,
        tier := tier,
        balance := initial_balance,
        reserve_floor := 0,
        collateral_pledged := 0,
        escrow_locked := 0,
        payout_hold := 0,
        credit_drawn := 0,
        daily_outflow := 0,
        max_daily_outflow := initial_max_outflow,
        override_cap := NoneInt
      ))
  }

  function TopUpAccount(
    actor: OperatorPrincipal,
    acc: Account,
    amount: int
  ): Outcome<Account> {
    if !(1 <= amount <= 500000000) then
      Err(400, "BAD_AMOUNT")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if acc.balance > 2000000000 - amount then
      Err(409, "BALANCE_CEILING")
    else
      Ok(acc.(balance := acc.balance + amount))
  }

  function ConfigureGovernance(
    actor: OperatorPrincipal,
    acc: Account,
    new_status: AccountStatus,
    new_tier: Tier,
    new_reserve_floor: int,
    new_max_outflow: int,
    set_override: bool,
    clear_override: bool,
    override_value: int
  ): Outcome<Account> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if set_override && clear_override then
      Err(400, "CONFLICTING_OVERRIDE_FLAGS")
    else if !(0 <= new_reserve_floor <= 600000000) then
      Err(400, "BAD_FLOOR")
    else if !(0 <= new_max_outflow <= 1000000000) then
      Err(400, "BAD_CAP")
    else if set_override && !(0 <= override_value <= 1000000000) then
      Err(400, "BAD_OVERRIDE")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if new_reserve_floor > acc.balance then
      Err(409, "FLOOR_ABOVE_RESERVE")
    else
      var old_cap_val := UnwrapOr(acc.override_cap, acc.max_daily_outflow);
      var next_override :=
        if set_override then SomeInt(override_value)
        else if clear_override then NoneInt
        else acc.override_cap;
      var next_cap_val := UnwrapOr(next_override, new_max_outflow);
      if acc.status == Restricted && actor.role != Admin && !(
        new_status == Restricted &&
        new_tier == acc.tier &&
        new_reserve_floor >= acc.reserve_floor &&
        new_max_outflow <= acc.max_daily_outflow &&
        (new_max_outflow <= old_cap_val || next_cap_val <= old_cap_val)
      ) then
        Err(403, "RESTRICTED_GOVERNANCE")
      else
        var exp_v1 := acc.daily_outflow + acc.escrow_locked;
        if (new_status == Active && exp_v1 > next_cap_val) ||
          (new_status == Restricted && (exp_v1 > new_max_outflow || exp_v1 > next_cap_val))
        then
          Err(409, "EXPOSURE_CAP_EXCEEDED")
        else
          Ok(acc.(
            status := new_status,
            tier := new_tier,
            reserve_floor := new_reserve_floor,
            max_daily_outflow := new_max_outflow,
            override_cap := next_override
          ))
  }

  function EmergencyFreeze(actor: OperatorPrincipal, acc: Account): Outcome<Account> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "ALREADY_FROZEN")
    else
      Ok(acc.(status := Frozen))
  }

  function DirectTransfer(
    actor: OperatorPrincipal,
    src: Account,
    dst: Account,
    amount: int
  ): Outcome<Pair<Account, Account>> {
    if !(1 <= amount <= 500000000) then
      Err(400, "BAD_AMOUNT")
    else if src.id == dst.id then
      Err(400, "ALIAS_ERROR")
    else if src.tenant_id != actor.tenant_id || dst.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if src.status == Frozen || dst.status == Frozen then
      Err(409, "FROZEN")
    else if src.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else if actor.role != Admin && amount >= DualControlLimit(actor.role, src.tier) then
      Err(403, "DUAL_CONTROL")
    else if amount > src.balance - src.reserve_floor then
      Err(409, "INSUFFICIENT_FUNDS")
    else if src.daily_outflow > 500000000 - amount then
      Err(409, "OUTFLOW_CEILING")
    else
      var exp_v1 := src.daily_outflow + amount + src.escrow_locked;
      if exp_v1 > UnwrapOr(src.override_cap, src.max_daily_outflow) ||
        (src.status == Restricted && exp_v1 > src.max_daily_outflow)
      then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else if dst.balance > 2000000000 - amount then
        Err(409, "BALANCE_CEILING")
      else
        Ok(Pair(
          src.(balance := src.balance - amount, daily_outflow := src.daily_outflow + amount),
          dst.(balance := dst.balance + amount)
        ))
  }

  function ChargeFee(
    actor: OperatorPrincipal,
    acc: Account,
    fee_acc: Account,
    base_amount: int,
    fee_bps: int
  ): Outcome<Pair<Account, Account>> {
    if !(1 <= base_amount <= 500000000) then
      Err(400, "BAD_AMOUNT")
    else if !ValidFeeBps(fee_bps) then
      Err(400, "BAD_FEE_BPS")
    else if acc.id == fee_acc.id then
      Err(400, "ALIAS_ERROR")
    else if acc.tenant_id != actor.tenant_id || fee_acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen || fee_acc.status == Frozen then
      Err(409, "FROZEN")
    else
      var fee := (base_amount * fee_bps) / 10000;
      if fee == 0 then
        Ok(Pair(acc, fee_acc))
      else if acc.status == Restricted && actor.role != Admin then
        Err(403, "RESTRICTED_HOLD")
      else if actor.role != Admin && fee >= DualControlLimit(actor.role, acc.tier) then
        Err(403, "DUAL_CONTROL")
      else if fee > acc.balance - acc.reserve_floor then
        Err(409, "INSUFFICIENT_FUNDS")
      else if acc.daily_outflow > 500000000 - fee then
        Err(409, "OUTFLOW_CEILING")
      else
        var exp_v1 := acc.daily_outflow + fee + acc.escrow_locked;
        if exp_v1 > UnwrapOr(acc.override_cap, acc.max_daily_outflow) ||
          (acc.status == Restricted && exp_v1 > acc.max_daily_outflow)
        then
          Err(409, "EXPOSURE_CAP_EXCEEDED")
        else if fee_acc.balance > 2000000000 - fee then
          Err(409, "BALANCE_CEILING")
        else
          Ok(Pair(
            acc.(balance := acc.balance - fee, daily_outflow := acc.daily_outflow + fee),
            fee_acc.(balance := fee_acc.balance + fee)
          ))
  }

  function LockEscrow(
    actor: OperatorPrincipal,
    acc: Account,
    escrow_id: string,
    amount: int
  ): Outcome<Pair<Account, Escrow>> {
    if !(1 <= amount <= 500000000) then
      Err(400, "BAD_AMOUNT")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if acc.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else if acc.escrow_locked > 500000000 - amount then
      Err(409, "ESCROW_CEILING")
    else
      var exp_v1 := acc.daily_outflow + acc.escrow_locked + amount;
      if exp_v1 > UnwrapOr(acc.override_cap, acc.max_daily_outflow) ||
        (acc.status == Restricted && exp_v1 > acc.max_daily_outflow)
      then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else
        Ok(Pair(
          acc.(escrow_locked := acc.escrow_locked + amount),
          Escrow(
            id := escrow_id,
            tenant_id := actor.tenant_id,
            account_id := acc.id,
            amount := amount,
            status := Held,
            disputed := false
          )
        ))
  }

  function OpenDispute(actor: OperatorPrincipal, esc: Escrow): Outcome<Escrow> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if esc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if esc.status != Held then
      Err(409, "NOT_HELD")
    else
      Ok(esc.(disputed := true))
  }

  function SettleEscrow(
    actor: OperatorPrincipal,
    esc: Escrow,
    owner: Account,
    ben: Account,
    payout_amount: int
  ): Outcome<Triple<Account, Account, Escrow>> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if esc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if esc.status != Held then
      Err(409, "NOT_HELD")
    else if esc.disputed && actor.role != Admin then
      Err(403, "DISPUTED_ADMIN_ONLY")
    else if !(0 <= payout_amount <= esc.amount) then
      Err(400, "BAD_PAYOUT")
    else if ben.id == esc.account_id then
      Err(400, "ALIAS_ERROR")
    else if owner.tenant_id != actor.tenant_id || ben.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if owner.status == Frozen || ben.status == Frozen then
      Err(409, "FROZEN")
    else if owner.escrow_locked < esc.amount then
      Err(409, "INSUFFICIENT_ESCROW")
    else if ben.balance > 2000000000 - payout_amount then
      Err(409, "BALANCE_CEILING")
    else if payout_amount == 0 then
      Ok(Triple(
        owner.(escrow_locked := owner.escrow_locked - esc.amount),
        ben,
        esc.(status := Refunded)
      ))
    else if owner.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else if actor.role != Admin && payout_amount >= DualControlLimit(actor.role, owner.tier) then
      Err(403, "DUAL_CONTROL")
    else if payout_amount > owner.balance - owner.reserve_floor then
      Err(409, "INSUFFICIENT_FUNDS")
    else if owner.daily_outflow > 500000000 - payout_amount then
      Err(409, "OUTFLOW_CEILING")
    else
      var next_locked := owner.escrow_locked - esc.amount;
      var exp_v1 := owner.daily_outflow + payout_amount + next_locked;
      if exp_v1 > UnwrapOr(owner.override_cap, owner.max_daily_outflow) ||
        (owner.status == Restricted && exp_v1 > owner.max_daily_outflow)
      then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else
        Ok(Triple(
          owner.(
            balance := owner.balance - payout_amount,
            daily_outflow := owner.daily_outflow + payout_amount,
            escrow_locked := next_locked
          ),
          ben.(balance := ben.balance + payout_amount),
          esc.(status := Settled)
        ))
  }

  // v2 stubs: must be implemented and verified.

  function OpenFacility(
    actor: OperatorPrincipal,
    acc: Account,
    facility_id: string,
    collateral_cents: int,
    haircut_bps: int
  ): Outcome<Pair<Account, CreditFacility>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function DrawCredit(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account,
    draw_amount: int
  ): Outcome<Pair<Account, CreditFacility>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function RevalueHaircut(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    new_haircut_bps: int,
    interest_add: int
  ): Outcome<CreditFacility> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function RepayCredit(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account,
    repay_amount: int,
    settlement_fee: int
  ): Outcome<Pair<Account, CreditFacility>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function CloseFacility(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account
  ): Outcome<Pair<Account, CreditFacility>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function InitiatePayout(
    actor: OperatorPrincipal,
    acc: Account,
    ben: Account,
    payout_id: string,
    amount: int,
    expedited: bool
  ): Outcome<Pair<Account, PayoutRequest>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function FlagPayoutReview(actor: OperatorPrincipal, pay: PayoutRequest): Outcome<PayoutRequest> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function ApprovePayout(
    actor: OperatorPrincipal,
    pay: PayoutRequest,
    owner: Account,
    ben: Account
  ): Outcome<Triple<Account, Account, PayoutRequest>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function VoidPayout(
    actor: OperatorPrincipal,
    pay: PayoutRequest,
    owner: Account
  ): Outcome<Pair<Account, PayoutRequest>> {
    Err(501, "NOT_IMPLEMENTED")
  }
}
