include "constitution.dfy"

module ClearLedgerDomain {
  import opened ClearLedgerConstitution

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
    else if new_reserve_floor + acc.collateral_pledged > acc.balance then
      Err(409, "FLOOR_ABOVE_UNENCUMBERED")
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
        var total_exp := TotalExposure(acc);
        if !(new_status == Frozen ||
          (new_status == Active && total_exp <= next_cap_val) ||
          (new_status == Restricted && total_exp <= new_max_outflow && total_exp <= next_cap_val))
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
    else if acc.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_ADMIN_ONLY")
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
    else if amount > src.balance - src.reserve_floor - src.collateral_pledged then
      Err(409, "INSUFFICIENT_UNENCUMBERED")
    else if src.daily_outflow > 500000000 - amount then
      Err(409, "OUTFLOW_CEILING")
    else
      var next_exp := src.daily_outflow + amount + src.escrow_locked + src.payout_hold + src.credit_drawn;
      if next_exp > UnwrapOr(src.override_cap, src.max_daily_outflow) then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else if src.status != Active && next_exp > src.max_daily_outflow then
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
      else if fee > acc.balance - acc.reserve_floor - acc.collateral_pledged then
        Err(409, "INSUFFICIENT_UNENCUMBERED")
      else if acc.daily_outflow > 500000000 - fee then
        Err(409, "OUTFLOW_CEILING")
      else
        var next_exp := acc.daily_outflow + fee + acc.escrow_locked + acc.payout_hold + acc.credit_drawn;
        if next_exp > UnwrapOr(acc.override_cap, acc.max_daily_outflow) then
          Err(409, "EXPOSURE_CAP_EXCEEDED")
        else if acc.status != Active && next_exp > acc.max_daily_outflow then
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
      var next_exp := acc.daily_outflow + acc.escrow_locked + amount + acc.payout_hold + acc.credit_drawn;
      if next_exp > UnwrapOr(acc.override_cap, acc.max_daily_outflow) then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else if acc.status != Active && next_exp > acc.max_daily_outflow then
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
    else if payout_amount > owner.balance - owner.reserve_floor - owner.collateral_pledged then
      Err(409, "INSUFFICIENT_UNENCUMBERED")
    else if owner.daily_outflow > 500000000 - payout_amount then
      Err(409, "OUTFLOW_CEILING")
    else
      var next_exp := owner.daily_outflow + payout_amount + (owner.escrow_locked - esc.amount) + owner.payout_hold + owner.credit_drawn;
      if next_exp > UnwrapOr(owner.override_cap, owner.max_daily_outflow) then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else if owner.status != Active && next_exp > owner.max_daily_outflow then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else
        Ok(Triple(
          owner.(
            balance := owner.balance - payout_amount,
            daily_outflow := owner.daily_outflow + payout_amount,
            escrow_locked := owner.escrow_locked - esc.amount
          ),
          ben.(balance := ben.balance + payout_amount),
          esc.(status := Settled)
        ))
  }

  function OpenFacility(
    actor: OperatorPrincipal,
    acc: Account,
    facility_id: string,
    collateral_cents: int,
    haircut_bps: int
  ): Outcome<Pair<Account, CreditFacility>> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if !(10000 <= collateral_cents <= 500000000) then
      Err(400, "BAD_COLLATERAL")
    else if !ValidHaircut(haircut_bps) then
      Err(400, "BAD_HAIRCUT")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if actor.role != Admin && collateral_cents >= DualControlLimit(actor.role, acc.tier) then
      Err(403, "DUAL_CONTROL")
    else if acc.collateral_pledged > 600000000 - collateral_cents then
      Err(409, "COLLATERAL_CEILING")
    else if acc.reserve_floor + acc.collateral_pledged + collateral_cents > acc.balance then
      Err(409, "INSUFFICIENT_UNENCUMBERED")
    else
      var bbase := CalcBorrowingBase(collateral_cents, haircut_bps);
      Ok(Pair(
        acc.(collateral_pledged := acc.collateral_pledged + collateral_cents),
        CreditFacility(
          id := facility_id,
          tenant_id := actor.tenant_id,
          account_id := acc.id,
          collateral_cents := collateral_cents,
          haircut_bps := haircut_bps,
          borrowing_base := bbase,
          drawn_principal := 0,
          accrued_interest := 0,
          status := Open
        )
      ))
  }

  function DrawCredit(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account,
    draw_amount: int
  ): Outcome<Pair<Account, CreditFacility>> {
    if !(1 <= draw_amount <= 500000000) then
      Err(400, "BAD_AMOUNT")
    else if fac.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if fac.status != Open then
      Err(409, "NOT_OPEN")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if acc.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else if actor.role != Admin && draw_amount >= DualControlLimit(actor.role, acc.tier) then
      Err(403, "DUAL_CONTROL")
    else if fac.drawn_principal + fac.accrued_interest + draw_amount > fac.borrowing_base then
      Err(409, "EXCEEDS_BORROWING_BASE")
    else if acc.credit_drawn > 500000000 - draw_amount then
      Err(409, "CREDIT_CEILING")
    else if acc.balance > 2000000000 - draw_amount then
      Err(409, "BALANCE_CEILING")
    else
      var next_exp := acc.daily_outflow + acc.escrow_locked + acc.payout_hold + acc.credit_drawn + draw_amount;
      if next_exp > UnwrapOr(acc.override_cap, acc.max_daily_outflow) then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else if acc.status != Active && next_exp > acc.max_daily_outflow then
        Err(409, "EXPOSURE_CAP_EXCEEDED")
      else
        Ok(Pair(
          acc.(credit_drawn := acc.credit_drawn + draw_amount, balance := acc.balance + draw_amount),
          fac.(drawn_principal := fac.drawn_principal + draw_amount)
        ))
  }

  function RevalueHaircut(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    new_haircut_bps: int,
    interest_add: int
  ): Outcome<CreditFacility> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if !ValidHaircut(new_haircut_bps) then
      Err(400, "BAD_HAIRCUT")
    else if !(0 <= interest_add <= 50000000) then
      Err(400, "BAD_INTEREST")
    else if fac.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if fac.status == Closed then
      Err(409, "CLOSED")
    else if fac.accrued_interest > 100000000 - interest_add then
      Err(409, "INTEREST_CEILING")
    else
      var next_base := CalcBorrowingBase(fac.collateral_cents, new_haircut_bps);
      var next_interest := fac.accrued_interest + interest_add;
      var next_status := if fac.drawn_principal + next_interest > next_base then MarginCalled else Open;
      Ok(fac.(
        haircut_bps := new_haircut_bps,
        borrowing_base := next_base,
        accrued_interest := next_interest,
        status := next_status
      ))
  }

  function RepayCredit(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account,
    repay_amount: int,
    settlement_fee: int
  ): Outcome<Pair<Account, CreditFacility>> {
    if !(1 <= repay_amount <= 500000000) then
      Err(400, "BAD_REPAY")
    else if !(0 <= settlement_fee <= 1000000) then
      Err(400, "BAD_FEE")
    else if fac.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if fac.status == Closed then
      Err(409, "CLOSED")
    else if repay_amount > fac.drawn_principal + fac.accrued_interest then
      Err(409, "OVERPAYMENT")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if acc.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else
      var total_debit := repay_amount + settlement_fee;
      if actor.role != Admin && total_debit >= DualControlLimit(actor.role, acc.tier) then
        Err(403, "DUAL_CONTROL")
      else if total_debit > acc.balance - acc.reserve_floor - acc.collateral_pledged then
        Err(409, "INSUFFICIENT_UNENCUMBERED")
      else if acc.daily_outflow > 500000000 - total_debit then
        Err(409, "OUTFLOW_CEILING")
      else
        var interest_paid := if repay_amount < fac.accrued_interest then repay_amount else fac.accrued_interest;
        var principal_paid := repay_amount - interest_paid;
        if acc.credit_drawn < principal_paid then
          Err(409, "CREDIT_MISMATCH")
        else
          var next_outflow := acc.daily_outflow + total_debit;
          var next_credit := acc.credit_drawn - principal_paid;
          var next_exp := next_outflow + acc.escrow_locked + acc.payout_hold + next_credit;
          if next_exp > UnwrapOr(acc.override_cap, acc.max_daily_outflow) then
            Err(409, "EXPOSURE_CAP_EXCEEDED")
          else if acc.status != Active && next_exp > acc.max_daily_outflow then
            Err(409, "EXPOSURE_CAP_EXCEEDED")
          else
            var next_interest := fac.accrued_interest - interest_paid;
            var next_principal := fac.drawn_principal - principal_paid;
            var next_status := if next_principal + next_interest <= fac.borrowing_base then Open else MarginCalled;
            Ok(Pair(
              acc.(balance := acc.balance - total_debit, daily_outflow := next_outflow, credit_drawn := next_credit),
              fac.(accrued_interest := next_interest, drawn_principal := next_principal, status := next_status)
            ))
  }

  function CloseFacility(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account
  ): Outcome<Pair<Account, CreditFacility>> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if fac.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if fac.status == Closed then
      Err(409, "ALREADY_CLOSED")
    else if fac.drawn_principal != 0 || fac.accrued_interest != 0 then
      Err(409, "OUTSTANDING_BALANCE")
    else if acc.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen then
      Err(409, "FROZEN")
    else if acc.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else if acc.collateral_pledged < fac.collateral_cents then
      Err(409, "COLLATERAL_MISMATCH")
    else
      Ok(Pair(
        acc.(collateral_pledged := acc.collateral_pledged - fac.collateral_cents),
        fac.(collateral_cents := 0, borrowing_base := 0, status := Closed)
      ))
  }

  function InitiatePayout(
    actor: OperatorPrincipal,
    acc: Account,
    ben: Account,
    payout_id: string,
    amount: int,
    expedited: bool
  ): Outcome<Pair<Account, PayoutRequest>> {
    if !(100 <= amount <= 500000000) then
      Err(400, "BAD_AMOUNT")
    else if acc.id == ben.id then
      Err(400, "ALIAS_ERROR")
    else if acc.tenant_id != actor.tenant_id || ben.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if acc.status == Frozen || ben.status == Frozen then
      Err(409, "FROZEN")
    else if acc.status == Restricted && actor.role != Admin then
      Err(403, "RESTRICTED_HOLD")
    else
      var fee := CalcPayoutFee(amount, expedited, acc.tier);
      var total_debit := amount + fee;
      if actor.role != Admin && total_debit >= DualControlLimit(actor.role, acc.tier) then
        Err(403, "DUAL_CONTROL")
      else if total_debit > acc.balance - acc.reserve_floor - acc.collateral_pledged then
        Err(409, "INSUFFICIENT_UNENCUMBERED")
      else if acc.daily_outflow > 500000000 - total_debit then
        Err(409, "OUTFLOW_CEILING")
      else if acc.payout_hold > 500000000 - amount then
        Err(409, "HOLD_CEILING")
      else
        var next_outflow := acc.daily_outflow + total_debit;
        var next_hold := acc.payout_hold + amount;
        var next_exp := next_outflow + acc.escrow_locked + next_hold + acc.credit_drawn;
        if next_exp > UnwrapOr(acc.override_cap, acc.max_daily_outflow) then
          Err(409, "EXPOSURE_CAP_EXCEEDED")
        else if acc.status != Active && next_exp > acc.max_daily_outflow then
          Err(409, "EXPOSURE_CAP_EXCEEDED")
        else
          Ok(Pair(
            acc.(balance := acc.balance - total_debit, daily_outflow := next_outflow, payout_hold := next_hold),
            PayoutRequest(
              id := payout_id,
              tenant_id := actor.tenant_id,
              account_id := acc.id,
              beneficiary_id := ben.id,
              initiator_id := actor.id,
              amount := amount,
              fee_charged := fee,
              expedited := expedited,
              under_review := false,
              status := Pending
            )
          ))
  }

  function FlagPayoutReview(actor: OperatorPrincipal, pay: PayoutRequest): Outcome<PayoutRequest> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if pay.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if pay.status != Pending then
      Err(409, "NOT_PENDING")
    else
      Ok(pay.(under_review := true))
  }

  function ApprovePayout(
    actor: OperatorPrincipal,
    pay: PayoutRequest,
    owner: Account,
    ben: Account
  ): Outcome<Triple<Account, Account, PayoutRequest>> {
    if !(actor.role == Supervisor || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if pay.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if pay.status != Pending then
      Err(409, "NOT_PENDING")
    else if actor.id == pay.initiator_id then
      Err(403, "SOD_VIOLATION")
    else if pay.under_review && actor.role != Admin then
      Err(403, "UNDER_REVIEW_ADMIN_ONLY")
    else if owner.tenant_id != actor.tenant_id || ben.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if owner.status == Frozen || ben.status == Frozen then
      Err(409, "FROZEN")
    else if owner.payout_hold < pay.amount then
      Err(409, "INSUFFICIENT_HOLD")
    else if ben.balance > 2000000000 - pay.amount then
      Err(409, "BALANCE_CEILING")
    else
      Ok(Triple(
        owner.(payout_hold := owner.payout_hold - pay.amount),
        ben.(balance := ben.balance + pay.amount),
        pay.(status := Approved)
      ))
  }

  function VoidPayout(
    actor: OperatorPrincipal,
    pay: PayoutRequest,
    owner: Account
  ): Outcome<Pair<Account, PayoutRequest>> {
    if pay.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if pay.status != Pending then
      Err(409, "NOT_PENDING")
    else if !((!pay.under_review && (actor.id == pay.initiator_id || actor.role == Supervisor || actor.role == Admin)) ||
      (pay.under_review && actor.role == Admin))
    then
      Err(403, "FORBIDDEN")
    else if owner.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if owner.status == Frozen then
      Err(409, "FROZEN")
    else if owner.payout_hold < pay.amount then
      Err(409, "INSUFFICIENT_HOLD")
    else if owner.balance > 2000000000 - pay.amount then
      Err(409, "BALANCE_CEILING")
    else
      Ok(Pair(
        owner.(payout_hold := owner.payout_hold - pay.amount, balance := owner.balance + pay.amount),
        pay.(status := Voided)
      ))
  }
}
