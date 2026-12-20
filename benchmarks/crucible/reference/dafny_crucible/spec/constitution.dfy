module ClearLedgerConstitution {
  datatype Role = Operator | Supervisor | Admin
  datatype AccountStatus = Active | Restricted | Frozen
  datatype Tier = Standard | Growth | Enterprise
  datatype OptionInt = NoneInt | SomeInt(val: int)

  datatype OperatorPrincipal = OperatorPrincipal(
    id: string,
    tenant_id: string,
    role: Role
  )

  datatype Account = Account(
    id: string,
    tenant_id: string,
    status: AccountStatus,
    tier: Tier,
    balance: int,
    reserve_floor: int,
    collateral_pledged: int,
    escrow_locked: int,
    payout_hold: int,
    credit_drawn: int,
    daily_outflow: int,
    max_daily_outflow: int,
    override_cap: OptionInt
  )

  datatype EscrowStatus = Held | Settled | Refunded

  datatype Escrow = Escrow(
    id: string,
    tenant_id: string,
    account_id: string,
    amount: int,
    status: EscrowStatus,
    disputed: bool
  )

  datatype FacilityStatus = Open | MarginCalled | Closed

  datatype CreditFacility = CreditFacility(
    id: string,
    tenant_id: string,
    account_id: string,
    collateral_cents: int,
    haircut_bps: int,
    borrowing_base: int,
    drawn_principal: int,
    accrued_interest: int,
    status: FacilityStatus
  )

  datatype PayoutStatus = Pending | Approved | Voided

  datatype PayoutRequest = PayoutRequest(
    id: string,
    tenant_id: string,
    account_id: string,
    beneficiary_id: string,
    initiator_id: string,
    amount: int,
    fee_charged: int,
    expedited: bool,
    under_review: bool,
    status: PayoutStatus
  )

  datatype Pair<A, B> = Pair(fst: A, snd: B)
  datatype Triple<A, B, C> = Triple(fst: A, snd: B, trd: C)
  datatype Outcome<T> = Ok(val: T) | Err(status_code: int, code: string)

  function UnwrapOr(opt: OptionInt, fallback: int): int {
    match opt
    case NoneInt => fallback
    case SomeInt(v) => v
  }

  predicate ValidErrorStatus(code: int) {
    400 <= code < 500
  }

  predicate ValidHaircut(bps: int) {
    bps == 1000 || bps == 2500 || bps == 4000 || bps == 6000
  }

  predicate ValidFeeBps(bps: int) {
    bps == 50 || bps == 150 || bps == 275
  }

  function CalcBorrowingBase(collateral_cents: int, haircut_bps: int): int {
    (collateral_cents * (10000 - haircut_bps)) / 10000
  }

  function CalcPayoutFee(amount: int, expedited: bool, tier: Tier): int {
    if expedited then
      250 + (amount * 40) / 10000
    else if tier == Enterprise then
      0
    else
      250
  }

  function TotalExposure(a: Account): int {
    a.daily_outflow + a.escrow_locked + a.payout_hold + a.credit_drawn
  }

  function DualControlLimit(role: Role, tier: Tier): int {
    match role
    case Operator => 100000
    case Supervisor => if tier == Enterprise then 1500000 else 500000
    case Admin => 2147483647
  }

  predicate AccountBounds(a: Account) {
    0 <= a.balance <= 2000000000 &&
    0 <= a.reserve_floor <= 600000000 &&
    0 <= a.collateral_pledged <= 600000000 &&
    0 <= a.escrow_locked <= 500000000 &&
    0 <= a.payout_hold <= 500000000 &&
    0 <= a.credit_drawn <= 500000000 &&
    0 <= a.daily_outflow <= 500000000 &&
    0 <= a.max_daily_outflow <= 1000000000 &&
    0 <= UnwrapOr(a.override_cap, 0) <= 1000000000
  }

  predicate AccountExposureOk(a: Account) {
    a.status == Frozen ||
    (a.status == Active &&
      TotalExposure(a) <= UnwrapOr(a.override_cap, a.max_daily_outflow)) ||
    (a.status == Restricted &&
      TotalExposure(a) <= a.max_daily_outflow &&
      TotalExposure(a) <= UnwrapOr(a.override_cap, a.max_daily_outflow))
  }

  predicate AccountValid(a: Account) {
    AccountBounds(a) &&
    a.balance >= a.reserve_floor + a.collateral_pledged &&
    AccountExposureOk(a)
  }

  predicate AccountInitial(a: Account) {
    a.status == Active &&
    a.reserve_floor == 0 &&
    a.collateral_pledged == 0 &&
    a.escrow_locked == 0 &&
    a.payout_hold == 0 &&
    a.credit_drawn == 0 &&
    a.daily_outflow == 0 &&
    a.override_cap == NoneInt
  }

  predicate AccountStatusStep(old_s: AccountStatus, new_s: AccountStatus) {
    match old_s
    case Active => new_s == Active || new_s == Restricted || new_s == Frozen
    case Restricted => new_s == Restricted || new_s == Active || new_s == Frozen
    case Frozen => new_s == Frozen
  }

  predicate AccountUpdateValid(old_a: Account, new_a: Account) {
    AccountValid(new_a) &&
    AccountStatusStep(old_a.status, new_a.status) &&
    new_a.id == old_a.id &&
    new_a.tenant_id == old_a.tenant_id &&
    (old_a.status != Frozen || new_a == old_a) &&
    (old_a.status == Frozen ||
      (if new_a.balance < old_a.balance then
        new_a.daily_outflow == old_a.daily_outflow + (old_a.balance - new_a.balance)
      else
        new_a.daily_outflow == old_a.daily_outflow))
  }

  predicate AccountCreatePolicy(actor: OperatorPrincipal, a: Account) {
    actor.tenant_id == a.tenant_id
  }

  predicate AccountUpdatePolicy(actor: OperatorPrincipal, old_a: Account, new_a: Account) {
    actor.tenant_id == new_a.tenant_id &&
    (old_a.status != Restricted ||
      actor.role == Admin ||
      (new_a.status == Restricted &&
        new_a.tier == old_a.tier &&
        new_a.balance >= old_a.balance &&
        new_a.reserve_floor >= old_a.reserve_floor &&
        new_a.collateral_pledged >= old_a.collateral_pledged &&
        new_a.escrow_locked <= old_a.escrow_locked &&
        new_a.payout_hold <= old_a.payout_hold &&
        new_a.credit_drawn <= old_a.credit_drawn &&
        new_a.max_daily_outflow <= old_a.max_daily_outflow &&
        (new_a.max_daily_outflow <= UnwrapOr(old_a.override_cap, old_a.max_daily_outflow) ||
          UnwrapOr(new_a.override_cap, new_a.max_daily_outflow) <= UnwrapOr(old_a.override_cap, old_a.max_daily_outflow)))) &&
    (old_a.status == Frozen ||
      actor.role == Admin ||
      (old_a.balance - new_a.balance < DualControlLimit(actor.role, old_a.tier) &&
        new_a.credit_drawn - old_a.credit_drawn < DualControlLimit(actor.role, old_a.tier) &&
        new_a.collateral_pledged - old_a.collateral_pledged < DualControlLimit(actor.role, old_a.tier)))
  }

  predicate EscrowValid(e: Escrow) {
    1 <= e.amount <= 500000000
  }

  predicate EscrowInitial(e: Escrow) {
    e.status == Held && e.disputed == false
  }

  predicate EscrowStatusStep(old_s: EscrowStatus, new_s: EscrowStatus) {
    old_s == Held && (new_s == Settled || new_s == Refunded)
  }

  predicate EscrowUpdateValid(old_e: Escrow, new_e: Escrow) {
    EscrowValid(new_e) &&
    (new_e.status == old_e.status || EscrowStatusStep(old_e.status, new_e.status)) &&
    new_e.id == old_e.id &&
    new_e.tenant_id == old_e.tenant_id &&
    new_e.account_id == old_e.account_id &&
    new_e.amount == old_e.amount
  }

  predicate EscrowCreatePolicy(actor: OperatorPrincipal, e: Escrow) {
    actor.tenant_id == e.tenant_id
  }

  predicate EscrowUpdatePolicy(actor: OperatorPrincipal, old_e: Escrow, new_e: Escrow) {
    actor.tenant_id == new_e.tenant_id &&
    (!old_e.disputed ||
      (new_e.status == old_e.status && new_e.disputed == true) ||
      actor.role == Admin)
  }

  predicate FacilityValid(f: CreditFacility) {
    ValidHaircut(f.haircut_bps) &&
    0 <= f.collateral_cents <= 500000000 &&
    0 <= f.borrowing_base <= 500000000 &&
    0 <= f.drawn_principal <= 500000000 &&
    0 <= f.accrued_interest <= 100000000 &&
    ((f.status == Closed &&
      f.collateral_cents == 0 &&
      f.borrowing_base == 0 &&
      f.drawn_principal == 0 &&
      f.accrued_interest == 0) ||
    (f.status != Closed &&
      f.collateral_cents >= 10000 &&
      f.borrowing_base == CalcBorrowingBase(f.collateral_cents, f.haircut_bps))) &&
    ((f.status == Open && f.drawn_principal + f.accrued_interest <= f.borrowing_base) ||
      (f.status == MarginCalled && f.drawn_principal + f.accrued_interest > f.borrowing_base) ||
      (f.status == Closed && f.drawn_principal == 0 && f.accrued_interest == 0))
  }

  predicate FacilityInitial(f: CreditFacility) {
    f.status == Open && f.drawn_principal == 0 && f.accrued_interest == 0
  }

  predicate FacilityStatusStep(old_s: FacilityStatus, new_s: FacilityStatus) {
    match old_s
    case Open => true
    case MarginCalled => true
    case Closed => new_s == Closed
  }

  predicate FacilityUpdateValid(old_f: CreditFacility, new_f: CreditFacility) {
    FacilityValid(new_f) &&
    FacilityStatusStep(old_f.status, new_f.status) &&
    new_f.id == old_f.id &&
    new_f.tenant_id == old_f.tenant_id &&
    new_f.account_id == old_f.account_id &&
    old_f.status != Closed &&
    (new_f.status == Closed || new_f.collateral_cents == old_f.collateral_cents)
  }

  predicate FacilityCreatePolicy(actor: OperatorPrincipal, f: CreditFacility) {
    actor.tenant_id == f.tenant_id &&
    (actor.role == Supervisor || actor.role == Admin)
  }

  predicate FacilityUpdatePolicy(actor: OperatorPrincipal, old_f: CreditFacility, new_f: CreditFacility) {
    actor.tenant_id == new_f.tenant_id &&
    ((new_f.haircut_bps == old_f.haircut_bps &&
      new_f.accrued_interest <= old_f.accrued_interest &&
      new_f.status != Closed) ||
    actor.role == Supervisor ||
    actor.role == Admin)
  }

  predicate FacilityBacking(f: CreditFacility, acc: Account) {
    f.tenant_id == acc.tenant_id &&
    acc.collateral_pledged >= f.collateral_cents &&
    acc.credit_drawn >= f.drawn_principal
  }

  predicate PayoutValid(p: PayoutRequest) {
    p.account_id != p.beneficiary_id &&
    100 <= p.amount <= 500000000 &&
    0 <= p.fee_charged <= 2500000 &&
    ((!p.expedited && (p.fee_charged == 0 || p.fee_charged == 250)) ||
      (p.expedited && p.fee_charged == 250 + (p.amount * 40) / 10000))
  }

  predicate PayoutInitial(p: PayoutRequest) {
    p.status == Pending && p.under_review == false
  }

  predicate PayoutUpdateValid(old_p: PayoutRequest, new_p: PayoutRequest) {
    PayoutValid(new_p) &&
    old_p.status == Pending &&
    new_p.id == old_p.id &&
    new_p.tenant_id == old_p.tenant_id &&
    new_p.account_id == old_p.account_id &&
    new_p.beneficiary_id == old_p.beneficiary_id &&
    new_p.initiator_id == old_p.initiator_id &&
    new_p.amount == old_p.amount &&
    new_p.fee_charged == old_p.fee_charged &&
    new_p.expedited == old_p.expedited &&
    (!old_p.under_review || new_p.under_review)
  }

  predicate PayoutCreatePolicy(actor: OperatorPrincipal, p: PayoutRequest) {
    actor.tenant_id == p.tenant_id &&
    p.initiator_id == actor.id
  }

  predicate PayoutUpdatePolicy(actor: OperatorPrincipal, old_p: PayoutRequest, new_p: PayoutRequest) {
    actor.tenant_id == new_p.tenant_id &&
    ((new_p.status == old_p.status &&
      new_p.under_review == true &&
      (actor.role == Supervisor || actor.role == Admin)) ||
    (old_p.status == Pending &&
      new_p.status == Approved &&
      actor.id != old_p.initiator_id &&
      ((!old_p.under_review && (actor.role == Supervisor || actor.role == Admin)) ||
        (old_p.under_review && actor.role == Admin))) ||
    (old_p.status == Pending &&
      new_p.status == Voided &&
      ((!old_p.under_review && (actor.id == old_p.initiator_id || actor.role == Supervisor || actor.role == Admin)) ||
        (old_p.under_review && actor.role == Admin))))
  }

  predicate PayoutBacking(p: PayoutRequest, acc: Account) {
    p.tenant_id == acc.tenant_id &&
    (p.status != Pending || acc.payout_hold >= p.amount)
  }

  predicate PayoutCreateDebit(old_acc: Account, new_acc: Account, p: PayoutRequest) {
    old_acc.status != Frozen &&
    old_acc.balance - new_acc.balance == p.amount + p.fee_charged &&
    new_acc.payout_hold - old_acc.payout_hold == p.amount
  }
}
