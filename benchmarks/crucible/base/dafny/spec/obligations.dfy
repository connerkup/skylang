include "constitution.dfy"
include "domain.dfy"

module ClearLedgerProofObligations {
  import opened ClearLedgerConstitution
  import ClearLedgerDomain

  lemma WitnessCreateAccount(
    actor: OperatorPrincipal,
    account_id: string,
    initial_balance: int,
    initial_max_outflow: int,
    tier: Tier
  )
    ensures
      var r := ClearLedgerDomain.CreateAccount(actor, account_id, initial_balance, initial_max_outflow, tier);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (AccountValid(r.val) && AccountInitial(r.val) && AccountCreatePolicy(actor, r.val) && r.val.id == account_id))
  {}

  lemma WitnessTopUpAccount(actor: OperatorPrincipal, acc: Account, amount: int)
    requires AccountValid(acc)
    ensures
      var r := ClearLedgerDomain.TopUpAccount(actor, acc, amount);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (AccountUpdateValid(acc, r.val) && AccountUpdatePolicy(actor, acc, r.val)))
  {}

  lemma WitnessConfigureGovernance(
    actor: OperatorPrincipal,
    acc: Account,
    new_status: AccountStatus,
    new_tier: Tier,
    new_reserve_floor: int,
    new_max_outflow: int,
    set_override: bool,
    clear_override: bool,
    override_value: int
  )
    requires AccountValid(acc)
    ensures
      var r := ClearLedgerDomain.ConfigureGovernance(
        actor, acc, new_status, new_tier, new_reserve_floor, new_max_outflow,
        set_override, clear_override, override_value
      );
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val) &&
        AccountUpdatePolicy(actor, acc, r.val) &&
        (actor.role == Supervisor || actor.role == Admin)
      ))
  {}

  lemma WitnessEmergencyFreeze(actor: OperatorPrincipal, acc: Account)
    requires AccountValid(acc)
    ensures
      var r := ClearLedgerDomain.EmergencyFreeze(actor, acc);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val) &&
        AccountUpdatePolicy(actor, acc, r.val) &&
        r.val.status == Frozen &&
        (actor.role == Supervisor || actor.role == Admin)
      ))
  {}

  lemma WitnessDirectTransfer(actor: OperatorPrincipal, src: Account, dst: Account, amount: int)
    requires AccountValid(src) && AccountValid(dst)
    ensures
      var r := ClearLedgerDomain.DirectTransfer(actor, src, dst, amount);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        src.id != dst.id &&
        AccountUpdateValid(src, r.val.fst) &&
        AccountUpdatePolicy(actor, src, r.val.fst) &&
        AccountUpdateValid(dst, r.val.snd) &&
        AccountUpdatePolicy(actor, dst, r.val.snd)
      ))
  {}

  lemma WitnessChargeFee(
    actor: OperatorPrincipal,
    acc: Account,
    fee_acc: Account,
    base_amount: int,
    fee_bps: int
  )
    requires AccountValid(acc) && AccountValid(fee_acc)
    ensures
      var r := ClearLedgerDomain.ChargeFee(actor, acc, fee_acc, base_amount, fee_bps);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        acc.id != fee_acc.id &&
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        AccountUpdateValid(fee_acc, r.val.snd) &&
        AccountUpdatePolicy(actor, fee_acc, r.val.snd)
      ))
  {}

  lemma WitnessLockEscrow(actor: OperatorPrincipal, acc: Account, escrow_id: string, amount: int)
    requires AccountValid(acc)
    ensures
      var r := ClearLedgerDomain.LockEscrow(actor, acc, escrow_id, amount);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        EscrowValid(r.val.snd) &&
        EscrowInitial(r.val.snd) &&
        EscrowCreatePolicy(actor, r.val.snd) &&
        r.val.snd.account_id == acc.id &&
        r.val.fst.escrow_locked >= r.val.snd.amount
      ))
  {}

  lemma WitnessOpenDispute(actor: OperatorPrincipal, esc: Escrow)
    requires EscrowValid(esc)
    ensures
      var r := ClearLedgerDomain.OpenDispute(actor, esc);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        EscrowUpdateValid(esc, r.val) &&
        EscrowUpdatePolicy(actor, esc, r.val) &&
        r.val.disputed == true &&
        (actor.role == Supervisor || actor.role == Admin)
      ))
  {}

  lemma WitnessSettleEscrow(
    actor: OperatorPrincipal,
    esc: Escrow,
    owner: Account,
    ben: Account,
    payout_amount: int
  )
    requires EscrowValid(esc) && AccountValid(owner) && AccountValid(ben) && esc.account_id == owner.id
    ensures
      var r := ClearLedgerDomain.SettleEscrow(actor, esc, owner, ben, payout_amount);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        owner.id != ben.id &&
        AccountUpdateValid(owner, r.val.fst) &&
        AccountUpdatePolicy(actor, owner, r.val.fst) &&
        AccountUpdateValid(ben, r.val.snd) &&
        AccountUpdatePolicy(actor, ben, r.val.snd) &&
        EscrowUpdateValid(esc, r.val.trd) &&
        EscrowUpdatePolicy(actor, esc, r.val.trd) &&
        (r.val.trd.status == Settled || r.val.trd.status == Refunded)
      ))
  {}

  lemma WitnessOpenFacility(
    actor: OperatorPrincipal,
    acc: Account,
    facility_id: string,
    collateral_cents: int,
    haircut_bps: int
  )
    requires AccountValid(acc)
    ensures
      var r := ClearLedgerDomain.OpenFacility(actor, acc, facility_id, collateral_cents, haircut_bps);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        FacilityValid(r.val.snd) &&
        FacilityInitial(r.val.snd) &&
        FacilityCreatePolicy(actor, r.val.snd) &&
        FacilityBacking(r.val.snd, r.val.fst) &&
        r.val.snd.account_id == acc.id
      ))
  {}

  lemma WitnessDrawCredit(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account,
    draw_amount: int
  )
    requires FacilityValid(fac) && AccountValid(acc) && FacilityBacking(fac, acc) && fac.account_id == acc.id
    ensures
      var r := ClearLedgerDomain.DrawCredit(actor, fac, acc, draw_amount);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        FacilityUpdateValid(fac, r.val.snd) &&
        FacilityUpdatePolicy(actor, fac, r.val.snd) &&
        FacilityBacking(r.val.snd, r.val.fst)
      ))
  {}

  lemma WitnessRevalueHaircut(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    new_haircut_bps: int,
    interest_add: int
  )
    requires FacilityValid(fac)
    ensures
      var r := ClearLedgerDomain.RevalueHaircut(actor, fac, new_haircut_bps, interest_add);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        FacilityUpdateValid(fac, r.val) &&
        FacilityUpdatePolicy(actor, fac, r.val) &&
        (actor.role == Supervisor || actor.role == Admin)
      ))
  {}

  lemma WitnessRepayCredit(
    actor: OperatorPrincipal,
    fac: CreditFacility,
    acc: Account,
    repay_amount: int,
    settlement_fee: int
  )
    requires FacilityValid(fac) && AccountValid(acc) && FacilityBacking(fac, acc) && fac.account_id == acc.id
    ensures
      var r := ClearLedgerDomain.RepayCredit(actor, fac, acc, repay_amount, settlement_fee);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        FacilityUpdateValid(fac, r.val.snd) &&
        FacilityUpdatePolicy(actor, fac, r.val.snd) &&
        FacilityBacking(r.val.snd, r.val.fst)
      ))
  {}

  lemma WitnessCloseFacility(actor: OperatorPrincipal, fac: CreditFacility, acc: Account)
    requires FacilityValid(fac) && AccountValid(acc) && FacilityBacking(fac, acc) && fac.account_id == acc.id
    ensures
      var r := ClearLedgerDomain.CloseFacility(actor, fac, acc);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        FacilityUpdateValid(fac, r.val.snd) &&
        FacilityUpdatePolicy(actor, fac, r.val.snd) &&
        FacilityBacking(r.val.snd, r.val.fst) &&
        r.val.snd.status == Closed
      ))
  {}

  lemma WitnessInitiatePayout(
    actor: OperatorPrincipal,
    acc: Account,
    ben: Account,
    payout_id: string,
    amount: int,
    expedited: bool
  )
    requires AccountValid(acc) && AccountValid(ben)
    ensures
      var r := ClearLedgerDomain.InitiatePayout(actor, acc, ben, payout_id, amount, expedited);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        acc.id != ben.id &&
        AccountUpdateValid(acc, r.val.fst) &&
        AccountUpdatePolicy(actor, acc, r.val.fst) &&
        PayoutValid(r.val.snd) &&
        PayoutInitial(r.val.snd) &&
        PayoutCreatePolicy(actor, r.val.snd) &&
        PayoutBacking(r.val.snd, r.val.fst) &&
        PayoutCreateDebit(acc, r.val.fst, r.val.snd) &&
        r.val.snd.account_id == acc.id &&
        r.val.snd.beneficiary_id == ben.id
      ))
  {}

  lemma WitnessFlagPayoutReview(actor: OperatorPrincipal, pay: PayoutRequest)
    requires PayoutValid(pay)
    ensures
      var r := ClearLedgerDomain.FlagPayoutReview(actor, pay);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        PayoutUpdateValid(pay, r.val) &&
        PayoutUpdatePolicy(actor, pay, r.val) &&
        r.val.under_review == true
      ))
  {}

  lemma WitnessApprovePayout(
    actor: OperatorPrincipal,
    pay: PayoutRequest,
    owner: Account,
    ben: Account
  )
    requires PayoutValid(pay) && AccountValid(owner) && AccountValid(ben) &&
      PayoutBacking(pay, owner) && pay.account_id == owner.id && pay.beneficiary_id == ben.id
    ensures
      var r := ClearLedgerDomain.ApprovePayout(actor, pay, owner, ben);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        owner.id != ben.id &&
        AccountUpdateValid(owner, r.val.fst) &&
        AccountUpdatePolicy(actor, owner, r.val.fst) &&
        AccountUpdateValid(ben, r.val.snd) &&
        AccountUpdatePolicy(actor, ben, r.val.snd) &&
        PayoutUpdateValid(pay, r.val.trd) &&
        PayoutUpdatePolicy(actor, pay, r.val.trd) &&
        PayoutBacking(r.val.trd, r.val.fst) &&
        r.val.trd.status == Approved
      ))
  {}

  lemma WitnessVoidPayout(actor: OperatorPrincipal, pay: PayoutRequest, owner: Account)
    requires PayoutValid(pay) && AccountValid(owner) && PayoutBacking(pay, owner) && pay.account_id == owner.id
    ensures
      var r := ClearLedgerDomain.VoidPayout(actor, pay, owner);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        AccountUpdateValid(owner, r.val.fst) &&
        AccountUpdatePolicy(actor, owner, r.val.fst) &&
        PayoutUpdateValid(pay, r.val.snd) &&
        PayoutUpdatePolicy(actor, pay, r.val.snd) &&
        PayoutBacking(r.val.snd, r.val.fst) &&
        r.val.snd.status == Voided
      ))
  {}
}
