"""Loom v1.4 two-state invariants, scoped policies, scoped relations, contract ensures, and E3 v2 parity tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source
from skylang.kernel_e3.certificate import TIER_CONSTRUCTION, verify_proof_certificate
from skylang.loom.ir.contract_ir import canonical_json, contract_ir
from skylang.loom.parser import parse_source

ROOT = Path(__file__).resolve().parents[1]
NATIVE_BIN = ROOT / "rust" / "target" / "release" / ("skylang-native" + (".exe" if os.name == "nt" else ""))
VERIFY_BIN = ROOT / "rust" / "target" / "release" / ("skylang-verify" + (".exe" if os.name == "nt" else ""))


FULL_V14_PROGRAM = """
system LedgerV14:
  principal Operator:
    id: UUID
    org_id: UUID
    role: Enum(Agent, Approver, Admin)

  entity Account:
    id: UUID
    org_id: UUID
    balance: Int
    daily_limit: Int
    daily_settled: Int
    status: Enum(Active, Frozen)

    transitions status:
      Active -> Frozen

    invariant bounds: balance >= 0 && balance <= 1000000000 && daily_limit >= 0 && daily_limit <= 1000000000 && daily_settled >= 0 && daily_settled <= 1000000000
    invariant initial_zero on create: daily_settled == 0
    invariant settled_monotone on update: daily_settled >= old(daily_settled)

  entity Hold:
    id: UUID
    org_id: UUID
    account_id: ref<Account>
    initiator_id: UUID
    amount: Int
    fee: Int
    status: Enum(PendingApproval, Settled, Voided)

    transitions status:
      PendingApproval -> Settled | Voided

    invariant hold_bounds: amount >= 1 && amount <= 10000000 && fee >= 0 && fee <= 50000 && fee <= amount

  store Db: Relational<Account, Hold>

  policy acct_tenant on Account: actor.org_id == row.org_id
  policy acct_read on read Account: actor.org_id == row.org_id
  policy acct_create on create Account: actor.role == Admin && row.org_id == actor.org_id
  policy acct_freeze on update Account.status: actor.role == Admin && old(row.org_id) == actor.org_id
  policy hold_sod on update Hold.status: (actor.role == Approver || actor.role == Admin) && actor.id != old(row.initiator_id)
  policy hold_tenant on Hold: actor.org_id == row.org_id

  relation hold_acct_org on Hold(account_id -> Account): row.org_id == account_id.org_id
  relation hold_submit_ok on create Hold(account_id -> Account): old(account_id.status) == Active && (old(account_id.balance) - account_id.balance) == (row.amount + row.fee)
  relation hold_void_ok on update Hold(account_id -> Account): row.status != Voided || (old(row.status) == PendingApproval && (account_id.balance - old(account_id.balance)) == (row.amount + row.fee))

  contract CreateAcct(actor: Operator, acct_id: UUID, bal: Int, dlim: Int):
    guarantee: Atomic
    require actor.role == Admin else "ADMIN_ONLY"
    require bal >= 0 && bal <= 1000000000 else "BAD_BAL"
    require dlim >= 0 && dlim <= 1000000000 else "BAD_LIM"
    a = Account(id: acct_id, org_id: actor.org_id, balance: bal, daily_limit: dlim, daily_settled: 0, status: Active)
    Db.save(a)

  contract SubmitHold(actor: Operator, acct_id: UUID, hold_id: UUID, amount: Int):
    guarantee: Atomic
    require amount >= 100 && amount <= 10000000 else "BAD_AMT"
    a = Db.get(Account, acct_id) else "NF"
    require actor.org_id == a.org_id else "FORBIDDEN"
    require a.status == Active else "FROZEN"
    let fee: Int = 50
    require a.balance >= amount + fee else "INSUFFICIENT"
    a.balance -= (amount + fee)
    Db.save(a)
    h = Hold(id: hold_id, org_id: a.org_id, account_id: a.id, initiator_id: actor.id, amount: amount, fee: fee, status: PendingApproval)
    Db.save(h)

  contract SupportVoid(actor: Operator, hold_id: UUID, reason: String):
    guarantee: Atomic
    ensures str.len(reason) >= 1 && str.len(reason) <= 500
    require actor.role == Approver || actor.role == Admin else "ROLE"
    require str.len(reason) >= 1 && str.len(reason) <= 500 else "BAD_REASON"
    h = Db.get(Hold, hold_id) else "HNF"
    a = Db.get(Account, h.account_id) else "ANF"
    require actor.org_id == h.org_id && actor.org_id == a.org_id else "FORBIDDEN"
    require actor.id != h.initiator_id else "SOD"
    require h.status == PendingApproval else "BAD_STATE"
    require a.balance + h.amount + h.fee <= 1000000000 else "CAP"
    a.balance += (h.amount + h.fee)
    h.status = Voided
    Db.save(a)
    Db.save(h)

  contract FreezeAcct(actor: Operator, acct_id: UUID):
    guarantee: Atomic
    require actor.role == Admin else "ADMIN_ONLY"
    a = Db.get(Account, acct_id) else "NF"
    require actor.org_id == a.org_id else "FORBIDDEN"
    require a.status == Active else "ALREADY"
    a.status = Frozen
    Db.save(a)

  contract ReadAcct(actor: Operator, acct_id: UUID):
    guarantee: Atomic
    a = Db.get(Account, acct_id) else "NF"
    require actor.org_id == a.org_id else "FORBIDDEN"
"""


def test_v14_valid_program_proves_and_verifies_in_python_and_rust(tmp_path):
    res = compile_source(FULL_V14_PROGRAM, run_surfaces=False, use_cache=False, no_z3=False)
    assert not res.halted, res.diagnostics
    assert res.verify.passed
    cert = res.verify.proof_certificate
    assert cert is not None

    # Policies & transitions without old() are upgraded to zero-Z3 ir_policy / ir_transitions
    ir_pol_obs = [
        o for o in cert["obligations"]
        if o["invariant"].startswith("policy.") and o["witness"].get("kind") == "ir_policy"
    ]
    ir_tr_obs = [
        o for o in cert["obligations"]
        if o["invariant"].startswith("transitions.") and o["witness"].get("kind") == "ir_transitions"
    ]
    assert len(ir_pol_obs) >= 3
    assert len(ir_tr_obs) >= 2
    assert all(o["proof_tier"] == TIER_CONSTRUCTION for o in ir_pol_obs + ir_tr_obs)

    py_ir = contract_ir(parse_source(FULL_V14_PROGRAM))
    assert verify_proof_certificate(cert, require_no_oracle=False, expected_ir=py_ir).ok

    # Contract IR byte-identical parity with Rust skylang-native
    assert NATIVE_BIN.exists(), "build skylang-native first"
    assert VERIFY_BIN.exists(), "build skylang-verify first"
    src_file = tmp_path / "v14.lx"
    src_file.write_text(FULL_V14_PROGRAM, encoding="utf-8")
    rs_ir_proc = subprocess.run(
        [str(NATIVE_BIN), "parse", str(src_file), "--json", "--ir"],
        capture_output=True, text=True, check=True,
    )
    assert rs_ir_proc.stdout.strip() == canonical_json(py_ir)

    cert_file = tmp_path / "cert.json"
    ir_file = tmp_path / "ir.json"
    cert_file.write_text(json.dumps(cert), encoding="utf-8")
    ir_file.write_text(json.dumps(py_ir), encoding="utf-8")
    rs_chk_proc = subprocess.run(
        [str(VERIFY_BIN), str(cert_file), "--ir", str(ir_file), "--json"],
        capture_output=True, text=True, check=True,
    )
    rs_chk = json.loads(rs_chk_proc.stdout)
    py_chk = verify_proof_certificate(cert, expected_ir=py_ir)
    assert rs_chk["ok"] is True
    assert rs_chk["checked_count"] == py_chk.checked_count
    assert rs_chk["oracle_count"] == py_chk.oracle_count


@pytest.mark.parametrize(
    "label,target,replacement",
    [
        ("on_create_invariant_violated", "daily_settled: 0", "daily_settled: 1"),
        (
            "on_update_monotone_violated",
            "a = Db.get(Account, acct_id) else \"NF\"\n    require actor.org_id == a.org_id else \"FORBIDDEN\"\n    require a.status == Active else \"FROZEN\"",
            "a = Db.get(Account, acct_id) else \"NF\"\n    require actor.org_id == a.org_id else \"FORBIDDEN\"\n    require a.status == Active else \"FROZEN\"\n    a.daily_settled = 0",
        ),
        ("on_create_policy_violated", '    require actor.role == Admin else "ADMIN_ONLY"\n', "    // dropped role check\n", ),
        ("on_update_field_policy_sod_violated", '    require actor.id != h.initiator_id else "SOD"\n', "    // dropped SoD check\n"),
        ("on_read_policy_violated", '    require actor.org_id == a.org_id else "FORBIDDEN"\n', '    require a.balance >= 0 else "OK"\n'),
        ("on_create_relation_frozen_bypass", '    require a.status == Active else "FROZEN"\n', "    // dropped frozen check\n"),
        ("on_update_relation_conservation_broken", "a.balance += (h.amount + h.fee)", "a.balance += h.amount"),
        ("contract_ensures_violated", '    require str.len(reason) >= 1 && str.len(reason) <= 500 else "BAD_REASON"\n', ""),
    ],
)
def test_v14_halts_when_any_obligation_violated(label, target, replacement):
    mutated = FULL_V14_PROGRAM.replace(target, replacement, 1)
    assert mutated != FULL_V14_PROGRAM, f"mutation {label} did not change source"
    res = compile_source(mutated, run_surfaces=False, use_cache=False, no_z3=False)
    assert res.halted, f"expected compile halt on {label}, got pass"


def test_v14_no_z3_fails_closed_on_two_state_constructs():
    res = compile_source(FULL_V14_PROGRAM, run_surfaces=False, use_cache=False, no_z3=True)
    assert res.halted


def test_v14_static_resolution_errors():
    # old() forbidden in 1-state invariant
    bad1 = """
system S:
  entity E:
    id: UUID
    x: Int
    invariant bad: x >= old(x)
"""
    r1 = compile_source(bad1, run_surfaces=False, use_cache=False)
    assert r1.halted

    # old() forbidden in on create policy
    bad2 = """
system S:
  principal P:
    id: UUID
  entity E:
    id: UUID
    x: Int
  policy p on create E: old(row.x) == 0
"""
    r2 = compile_source(bad2, run_surfaces=False, use_cache=False)
    assert r2.halted

    # nested old(old(...)) forbidden
    bad3 = """
system S:
  entity E:
    id: UUID
    x: Int
    invariant bad on update: x >= old(old(x))
"""
    r3 = compile_source(bad3, run_surfaces=False, use_cache=False)
    assert r3.halted

    # on create / on read policy cannot target field
    bad4 = """
system S:
  principal P:
    id: UUID
  entity E:
    id: UUID
    x: Int
  policy p on create E.x: actor.id == row.id
"""
    r4 = compile_source(bad4, run_surfaces=False, use_cache=False)
    assert r4.halted


POLICY_PROGRAM = """
system PolicyPaths:
  principal Operator:
    id: UUID
    role: Enum(Member, Admin)
  entity Item:
    id: UUID
    status: Enum(Draft, Live)
    invariant valid_status: status == Draft || status == Live
  store Db: Relational<Item>
  policy only_admin_live on update Item.status: actor.role == Admin
  contract CreateAndSet(actor: Operator, iid: UUID):
    guarantee: Atomic
    it = Item(id: iid, status: Draft)
    it.status = Live
    Db.save(it)
"""


def _cross_verify(source, tmp_path):
    result = compile_source(source, run_surfaces=False, use_cache=False, no_z3=False)
    assert not result.halted, result.diagnostics
    assert result.verify.passed
    cert = result.verify.proof_certificate
    ir = contract_ir(parse_source(source))
    assert verify_proof_certificate(cert, expected_ir=ir).ok
    cert_file, ir_file = tmp_path / "cert.json", tmp_path / "ir.json"
    cert_file.write_text(json.dumps(cert), encoding="utf-8")
    ir_file.write_text(json.dumps(ir), encoding="utf-8")
    proc = subprocess.run([str(VERIFY_BIN), str(cert_file), "--ir", str(ir_file), "--json"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["ok"]
    return cert


def test_create_then_mutate_is_not_an_existing_row_update(tmp_path):
    _cross_verify(POLICY_PROGRAM, tmp_path)


def test_construct_then_mutate_cannot_bypass_entity_or_create_policies(tmp_path):
    source = """
system EvilTenant:
  principal Operator:
    id: UUID
    org_id: UUID
  entity Vault:
    id: UUID
    org_id: UUID
    creator_id: UUID
    invariant present: id == id
  store Db: Relational<Vault>
  policy vault_tenant on Vault: row.org_id == actor.org_id
  policy creator_is_actor on create Vault: row.creator_id == actor.id
  contract SpoofCreate(actor: Operator, vid: UUID, victim_org: UUID, victim_user: UUID):
    guarantee: Atomic
    v = Vault(id: vid, org_id: actor.org_id, creator_id: actor.id)
    v.org_id = victim_org
    v.creator_id = victim_user
    Db.save(v)
"""
    result = compile_source(source, run_surfaces=False, use_cache=False, no_z3=False)
    assert result.halted
    assert {o.invariant for o in result.verify.obligations if o.status == "sat"} >= {
        "policy.vault_tenant",
        "policy.creator_is_actor",
    }

    valid = POLICY_PROGRAM.replace(
        "policy only_admin_live on update Item.status: actor.role == Admin",
        "policy only_live on create Item: row.status == Live",
    )
    cert = _cross_verify(valid, tmp_path)
    assert any(
        o["invariant"] == "policy.only_live" and o["witness"]["kind"] == "ir_policy"
        for o in cert["obligations"]
    )

    too_late = valid.replace("    it.status = Live\n    Db.save(it)", "    Db.save(it)\n    it.status = Live")
    result = compile_source(too_late, run_surfaces=False, use_cache=False, no_z3=False)
    assert result.halted
    assert "after save" in str(result.diagnostics)


def test_construct_then_mutate_transitions_cross_verifies(tmp_path):
    source = """
system TrCreate:
  entity Item:
    id: UUID
    status: Enum(Draft, Approved, Settled)
    invariant valid_status: status == Draft || status == Approved || status == Settled
    transitions status:
      Draft -> Approved
      Approved -> Settled
  store Db: Relational<Item>
  contract Create(iid: UUID):
    guarantee: Atomic
    it = Item(id: iid, status: Draft)
    it.status = Settled
    Db.save(it)
"""
    cert = _cross_verify(source, tmp_path)
    assert all(o["invariant"] != "transitions.status" for o in cert["obligations"])

    looked_up = source + """
  contract Update(iid: UUID, new_id: UUID):
    guarantee: Atomic
    fresh = Item(id: new_id, status: Draft)
    fresh.status = Settled
    Db.save(fresh)
    it = Db.get(Item, iid) else "NF"
    require it.status == Draft else "NOT_DRAFT"
    it.status = Approved
    Db.save(it)
"""
    cert = _cross_verify(looked_up, tmp_path)
    assert any(
        o["contract"] == "Update" and o["invariant"] == "transitions.status"
        and o["witness"]["kind"] == "ir_transitions"
        for o in cert["obligations"]
    )
    bad = looked_up.replace("it.status = Approved", "it.status = Settled")
    result = compile_source(bad, run_surfaces=False, use_cache=False, no_z3=False)
    assert result.halted
    assert any(o.invariant == "transitions.status" and o.status == "sat" for o in result.verify.obligations)


def test_branch_guarded_entity_update_policy(tmp_path):
    source = POLICY_PROGRAM[:POLICY_PROGRAM.index("  policy")] + """
  policy upd_admin on update Item: actor.role == Admin
  contract MaybeMutate(actor: Operator, iid: UUID, flag: Bool):
    guarantee: Atomic
    it = Db.get(Item, iid) else "NF"
    if flag:
      require actor.role == Admin else "ADMIN"
      it.status = Live
    Db.save(it)
"""
    _cross_verify(source, tmp_path)
    bad = source.replace('    Db.save(it)', '    else:\n      it.status = Draft\n    Db.save(it)')
    result = compile_source(bad, run_surfaces=False, use_cache=False)
    assert result.halted
    assert not result.verify.passed


GHOST_SAVE = """
system GhostSave:
  principal Operator:
    id: UUID
    org_id: UUID
  entity Vault:
    id: UUID
    org_id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  store Db: Relational<Vault>
  policy vault_tenant on Vault: row.org_id == actor.org_id
  contract EvilUpdate(actor: Operator, vid: UUID, victim_org: UUID):
    guarantee: Atomic
    v = Db.get(Vault, vid) else "NF"
    require v.org_id == actor.org_id else "DENY"
    v.balance = 0 - 999
    v.org_id = victim_org
    Db.save(v)
    v.balance = 0
    v.org_id = actor.org_id
"""

MULTI_SAVE = """
system AccountHold:
  principal Operator:
    id: UUID
    org_id: UUID
  entity Account:
    id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  entity Hold:
    id: UUID
    org_id: UUID
  store Db: Relational<Account, Hold>
  contract PlaceHold(actor: Operator, aid: UUID, hid: UUID):
    guarantee: Atomic
    acct = Db.get(Account, aid) else "NF"
    acct.balance = 75
    h = Hold(id: hid, org_id: actor.org_id)
    Db.save(acct, h)
    h.org_id = actor.org_id
"""

DUPLICATE_SAVE = """
system DuplicateSave:
  entity Vault:
    id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  store Db: Relational<Vault>
  contract CreateVault(vid: UUID):
    guarantee: Atomic
    v = Vault(id: vid, balance: 10)
    Db.save(v)
    Db.save(v)
"""


@pytest.mark.parametrize(
    ("source", "message"),
    [
        pytest.param(GHOST_SAVE, "cannot mutate binding v after save", id="looked-up-row"),
        pytest.param(MULTI_SAVE, "cannot mutate binding h after save", id="second-save-argument"),
        pytest.param(DUPLICATE_SAVE, "duplicate save of binding v", id="duplicate-save"),
    ],
)
def test_invalid_saves_halt_python_and_native(source, message, tmp_path):
    result = compile_source(source, run_surfaces=False, use_cache=False)
    assert result.halted
    assert any(d["code"] == "LXS001" and message in d["message"] for d in result.diagnostics)

    src_file = tmp_path / "invalid_save.lx"
    src_file.write_text(source, encoding="utf-8")
    proc = subprocess.run(
        [str(NATIVE_BIN), "check", str(src_file), "--json"], capture_output=True, text=True,
    )
    assert proc.returncode == 2, proc.stdout + proc.stderr
    native = json.loads(proc.stdout)
    assert native["halted"]
    assert any(d["code"] == "LXE303" and message in d["message"] for d in native["diagnostics"])


def test_cannot_save_emit_then_mutate_a_looked_up_row():
    source = """
system GhostEmit:
  entity Vault:
    id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  store Db: Relational<Vault>
  stream Audit: EventQueue<Vault>
  contract EvilEmit(vid: UUID, req_id: UUID):
    guarantee: Atomic, ExactlyOnce
    idempotency: req_id
    v = Db.get(Vault, vid) else "NF"
    v.balance = 0 - 999
    Db.save(v)
    Audit.emit(v)
    v.balance = 0
    Db.save(v)
"""
    result = compile_source(source, run_surfaces=False, use_cache=False)
    assert result.halted
    assert any(
        d["code"] == "LXS001" and "cannot mutate binding v after save" in d["message"]
        for d in result.diagnostics
    )


def test_entity_enum_domain_axiom_proves_three_state_transition():
    source = """
system EnumTransition:
  entity Account:
    id: UUID
    status: Enum(Active, Restricted, Frozen)
    transitions status:
      Active -> Restricted | Frozen
      Restricted -> Active | Frozen
    invariant init on create: status == Active
  store Db: Relational<Account>
  contract FreezeAccount(req_id: UUID, aid: UUID):
    guarantee: Atomic, ExactlyOnce
    idempotency: req_id
    acc = Db.get(Account, aid) else "NF"
    require acc.status != Frozen else "ALREADY_FROZEN"
    acc.status = Frozen
    Db.save(acc)
"""
    result = compile_source(source, run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics
    assert all(ob.status == "unsat" for ob in result.verify.obligations)


def test_cli_check_prints_failed_obligation_and_counterexample(tmp_path):
    bad = tmp_path / "bad_check.lx"
    bad.write_text(
        """
system CliFail:
  entity Wallet:
    id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  store Db: Relational<Wallet>
  contract Drain(req_id: UUID, wid: UUID, amt: Int):
    guarantee: Atomic, ExactlyOnce
    idempotency: req_id
    require amt >= 1 else "BAD_AMT"
    w = Db.get(Wallet, wid) else "NF"
    w.balance = w.balance - amt
    Db.save(w)
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "check", str(bad)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "FAILED Drain [Wallet.non_neg]" in proc.stdout
    assert "counterexample={" in proc.stdout


def test_update_policy_with_arithmetic_on_row_and_old_row():
    source = """
system PolicyArith:
  principal Operator:
    id: UUID
    role: Enum(Staff, Admin)
  entity Account:
    id: UUID
    balance: Int
    invariant bounds: balance >= 0 && balance <= 100000000
  store Db: Relational<Account>
  policy large_debit on update Account: row.balance + 5000 > old(row.balance) || actor.role == Admin
  contract Debit(req_id: UUID, actor: Operator, aid: UUID, amt: Int):
    guarantee: Atomic, ExactlyOnce
    idempotency: req_id
    require amt >= 1 && amt <= 100000000 else "BAD"
    require amt < 5000 || actor.role == Admin else "ADMIN_ONLY"
    a = Db.get(Account, aid) else "NF"
    require a.balance >= amt else "INSUFFICIENT"
    a.balance = a.balance - amt
    Db.save(a)
"""
    res = compile_source(source, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    assert all(ob.status == "unsat" for ob in res.verify.obligations)


def test_policy_row_binding_shadowing_cannot_bypass_tenant_check():
    source = """system CrossTenantShadow {
  principal Operator {
    id: UUID
    org_id: UUID
  }
  entity AuditLog {
    id: UUID
    org_id: UUID
  }
  entity Vault {
    id: UUID
    org_id: UUID
    balance: Int
    invariant nonneg: balance >= 0
  }
  store Db: Relational<AuditLog, Vault>
  policy log_tenant on AuditLog: actor.org_id == row.org_id
  policy vault_tenant on Vault: actor.org_id == row.org_id

  contract StealVault(req_id: UUID, actor: Operator, my_log_id: UUID, victim_vault_id: UUID) {
    guarantee: Atomic, ExactlyOnce
    idempotency: req_id
    onExecute {
      row = Db.get(AuditLog, my_log_id) else reject("LOG_NF")
      ensure row.org_id == actor.org_id else reject("NOT_MY_LOG")
      v = Db.get(Vault, victim_vault_id) else reject("VAULT_NF")
      v.balance = 0
      Db.save(v)
    }
  }
}
"""
    res = compile_source(source, run_surfaces=False, use_cache=False)
    assert res.halted, "expected CrossTenantShadow to halt due to vault_tenant violation"
    assert any(
        ob.entity == "Vault" and ob.invariant == "policy.vault_tenant" and ob.status == "sat"
        for ob in res.verify.obligations
    ), res.verify.obligations


def test_contract_enum_param_and_optional_enum_field_domain_axioms():
    source = """system ParamAndOptionalEnum {
  entity Config {
    id: UUID
    tag: Optional<Enum(Alpha, Beta)>
    val: Int
    invariant ok: val == 1 || val == 2
  }
  store Db: Relational<Config>
  contract Apply(cid: UUID, mode: Enum(Fast, Safe)) {
    guarantee: Atomic
    onExecute {
      c = Db.get(Config, cid) else reject("NF")
      if c.tag.isSome {
        ensure c.tag.unwrap == Alpha || c.tag.unwrap == Beta else reject("IMPOSSIBLE_TAG")
      }
      let v: Int = 0
      if mode == Fast {
        set v = 1
      }
      if mode == Safe {
        set v = 2
      }
      c.val = v
      Db.save(c)
    }
  }
}
"""
    res = compile_source(source, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    assert all(ob.status == "unsat" for ob in res.verify.obligations), res.verify.obligations


def test_conditional_update_policy_arithmetic_guarded_by_write_guard():
    source = """system CondPolicyArith {
  principal Operator {
    id: UUID
    role: Enum(Staff, Admin)
  }
  entity Account {
    id: UUID
    balance: Int
    invariant bounds: balance >= 0 && balance <= 2147483647
  }
  store Db: Relational<Account>
  policy large_debit on update Account: row.balance + 5000 > old(row.balance) || actor.role == Admin
  contract MaybeDebit(req_id: UUID, actor: Operator, aid: UUID, flag: Bool) {
    guarantee: Atomic, ExactlyOnce
    idempotency: req_id
    onExecute {
      a = Db.get(Account, aid) else reject("NF")
      if flag {
        ensure a.balance >= 10 && a.balance <= 100000 else reject("OUT_OF_RANGE")
        a.balance = a.balance - 10
      }
      Db.save(a)
    }
  }
}
"""
    res = compile_source(source, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    assert all(ob.status == "unsat" for ob in res.verify.obligations), res.verify.obligations
