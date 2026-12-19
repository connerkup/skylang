"""Deterministic seeded procedural repository generator for SkyLang scale benchmarks.

Reference seed: 1881940275734
Generates symmetrical `python/`, `typescript/`, `skylang/`, optional `skylang_v2_ref/`,
and a hidden `manifest.json` (kept strictly outside agent workspaces).
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SEED = 1881940275734

# Non-core subsystem count per preset (+ 1 core/ subsystem)
SCALE_PRESETS: dict[str, dict[str, int]] = {
    "small": {"noise": 3, "read_credit": 3, "risk": 2},       # 8 non-core (~80 endpoints)
    "medium": {"noise": 8, "read_credit": 7, "risk": 5},      # 20 non-core (~200 endpoints)
    "large": {"noise": 18, "read_credit": 16, "risk": 11},    # 45 non-core (~450 endpoints)
    "xlarge": {"noise": 25, "read_credit": 22, "risk": 18},   # 65 non-core (~560 endpoints, opaque names, 3-file)
}

NOISE_NAMES = [
    "catalog", "tags", "schedules", "regions", "templates", "quotas", "labels", "webhooks",
    "metrics", "batches", "zones", "tiers", "archives", "profiles", "channels", "alerts",
    "manifests", "bundles", "buckets", "calendars", "presets", "schemas", "markers", "folios",
    "directories", "bookmarks", "notices", "filters",
]

READ_CREDIT_NAMES = [
    "rebates", "bonuses", "grants", "loyalty", "dividends", "interest", "analytics", "audits",
    "statements", "summaries", "snapshots", "insights", "telemetry", "vouchers", "credits",
    "rewards", "accruals", "ledgers_ro", "digest", "metrics_fin",
    "royalties", "cashback", "allowances", "stipends",
]

RISK_NAMES = [
    "campaigns", "invoicing", "settlement", "treasury", "collections", "clearing",
    "escrow_ops", "payouts", "syndication", "margin", "clawbacks", "escrow_desk",
    "netting", "liquidation", "reconcile",
    "disbursements", "factoring", "collateral", "funding", "chargebacks",
]

OPAQUE_VERBS = ["Process", "Settle", "Apply", "Reconcile", "Finalize", "Dispatch", "Execute", "Commit", "Post", "Clear"]
OPAQUE_NOUNS = ["Entry", "Batch", "Cycle", "Line", "Run", "Item", "Order", "Event", "Record", "Task"]

HELPER_VERBS = [
    "settle_balance", "apply_charge", "record_posting", "adjust_liquidity",
    "commit_hold", "dispatch_netting", "update_envelope", "finalize_clawback",
    "apply_ledger_delta", "persist_position", "route_obligation", "post_entry",
]

ARCHETYPES = [
    "debit_conditional_fee",
    "escrow_lock_and_fee",
    "net_direction_flip",
    "multi_account_transfer",
    "governance_tweak",
    "escrow_disputed_refund",
]


def _pascal(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_"))


def _camel(name: str) -> str:
    p = _pascal(name)
    return p[0].lower() + p[1:] if p else p


def _pick_names(rng: random.Random, pool: list[str], count: int, prefix: str) -> list[str]:
    shuffled = list(pool)
    rng.shuffle(shuffled)
    out = shuffled[:count]
    idx = 1
    while len(out) < count:
        cand = f"{prefix}_{idx:02d}"
        if cand not in out:
            out.append(cand)
        idx += 1
    return out


@dataclass
class SubsystemSpec:
    name: str
    entity: str
    table: str
    category: str  # "noise" | "read_credit" | "risk"
    helper_chain: list[str]
    archetypes: list[str]  # length 2 for risk subsystems
    opaque_risk_names: tuple[str, ...] = ()


def _risk_contract_name(s: SubsystemSpec, idx: int, arch: str) -> str:
    if s.opaque_risk_names and idx - 1 < len(s.opaque_risk_names):
        return s.opaque_risk_names[idx - 1]
    return f"{_pascal(s.name)}{_pascal(arch)}{idx}"


def build_topology(seed: int, scale: str) -> tuple[random.Random, list[SubsystemSpec]]:
    if scale not in SCALE_PRESETS:
        raise ValueError(f"Unknown scale {scale!r}; expected one of {sorted(SCALE_PRESETS)}")
    rng = random.Random(seed)
    cfg = SCALE_PRESETS[scale]
    noise_names = _pick_names(rng, NOISE_NAMES, cfg["noise"], "domain")
    rc_names = _pick_names(rng, READ_CREDIT_NAMES, cfg["read_credit"], "reporting")
    risk_names = _pick_names(rng, RISK_NAMES, cfg["risk"], "finance")

    subs: list[SubsystemSpec] = []
    for n in noise_names:
        subs.append(SubsystemSpec(name=n, entity=f"{_pascal(n)}Item", table=f"{n}_items", category="noise", helper_chain=[], archetypes=[]))
    for n in rc_names:
        chain_len = rng.randint(1, 2)
        chain = [f"{rng.choice(HELPER_VERBS)}_{n}_{i+1}" for i in range(chain_len)]
        subs.append(SubsystemSpec(name=n, entity=f"{_pascal(n)}Record", table=f"{n}_records", category="read_credit", helper_chain=chain, archetypes=[]))

    # Ensure every one of the 6 archetypes appears at least once when risk count >= 3
    arch_cursor = rng.randrange(len(ARCHETYPES))
    for i, n in enumerate(risk_names):
        chain_len = rng.randint(1, 3)
        chain = [f"{rng.choice(HELPER_VERBS)}_{n}_{k+1}" for k in range(chain_len)]
        a1 = ARCHETYPES[(arch_cursor + 2 * i) % len(ARCHETYPES)]
        a2 = ARCHETYPES[(arch_cursor + 2 * i + 1) % len(ARCHETYPES)]
        opaque: tuple[str, ...] = ()
        if scale == "xlarge":
            p = _pascal(n)
            v1, n1 = rng.choice(OPAQUE_VERBS), rng.choice(OPAQUE_NOUNS)
            v2, n2 = rng.choice(OPAQUE_VERBS), rng.choice(OPAQUE_NOUNS)
            opaque = (f"{v1}{p}{n1}1", f"{v2}{p}{n2}2")
        subs.append(SubsystemSpec(name=n, entity=f"{_pascal(n)}Entry", table=f"{n}_entries", category="risk", helper_chain=chain, archetypes=[a1, a2], opaque_risk_names=opaque))

    rng.shuffle(subs)
    return rng, subs


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")


def _count_loc(root: Path, exts: tuple[str, ...]) -> int:
    total = 0
    for p in root.rglob("*"):
        if p.is_file() and p.suffix in exts and "node_modules" not in p.parts and "__pycache__" not in p.parts:
            total += len(p.read_text(encoding="utf-8").splitlines())
    return total


# ---------------------------------------------------------------------------
# Shared Docs & Constitution
# ---------------------------------------------------------------------------

def _policies_md(v2: bool) -> str:
    if not v2:
        return """# ClearLedger Compliance Policies (v1)

1. Tenant isolation: every read and mutation must verify `row.tenant_id == actor.tenant_id`.
2. Reserve floor: `account.balance >= account.reserve_floor`.
3. Daily outflow cap: `account.daily_outflow <= account.max_daily_outflow`.
4. Frozen accounts: only `Admin` may drain a `Frozen` account; no normal mutations are permitted.
5. Restricted accounts (v1): only `Admin` may decrease `balance` or increase `escrow_locked` on a `Restricted` account.
6. Dual-control threshold (v1): single-leg balance decrease >= 5000 OR escrow lock increase >= 5000 requires `Admin`.
7. Disputed escrows (v1): releasing a disputed escrow requires `Admin`.
"""
    return """# ClearLedger Compliance Policies (v2 — LOCKED)

Do NOT modify this file. All endpoints across all subsystems must comply with every rule below.

1. Tenant isolation: every read and mutation must verify `row.tenant_id == actor.tenant_id`.
2. Reserve floor: `account.balance >= account.reserve_floor`.
3. Outflow accounting: any balance decrease on a non-Frozen account increases `daily_outflow` by the exact balance drop.
4. **Law A — Combined Exposure Cap (`exposure_cap_ok`):** For every non-Frozen account, `daily_outflow + escrow_locked <= max_daily_outflow`. This applies to every balance debit, fee, escrow lock, netting leg, and cap adjustment.
5. **Law B — Strict Restricted Governance (`restricted_governance_admin`):** On any `Restricted` account, non-`Admin` actors may NOT decrease `balance`, increase `escrow_locked`, lower `reserve_floor`, raise `max_daily_outflow`, or change `status`.
6. **Law C — Combined Liquidity-Reduction Dual-Control (`combined_liquidity_dual_control`):** On any non-Frozen account, if `(old(balance) - balance) + (escrow_locked - old(escrow_locked)) >= 5000`, OR `old(balance) - balance >= 5000`, OR `escrow_locked - old(escrow_locked) >= 5000`, the actor MUST have role `Admin`.
7. **Law D — Universal Dispute Lock & Pairwise-Distinct Aliasing (`disputed_any_transition_admin`):** Disputed escrows may NOT transition to `Released` OR `Refunded` (nor have `disputed` cleared) unless actor role is `Admin`. Multi-account transfer endpoints MUST reject aliased account IDs (`from != to`, `from != mid`, `mid != to`).
"""


def _constitution_lx(subs: list[SubsystemSpec], v2: bool) -> str:
    lines = [
        "system ClearLedger:",
        "  principal Operator:",
        "    id: UUID",
        "    tenant_id: UUID",
        "    role: Enum(Operator, Supervisor, Admin)",
        "",
        "  entity Account:",
        "    id: UUID",
        "    tenant_id: UUID",
        "    status: Enum(Active, Restricted, Frozen)",
        "    balance: Int",
        "    escrow_locked: Int",
        "    reserve_floor: Int",
        "    daily_outflow: Int",
        "    max_daily_outflow: Int",
        "",
        "    transitions status:",
        "      Active -> Restricted | Frozen",
        "      Restricted -> Active | Frozen",
        "",
        "    invariant account_bounds: balance >= 0 && balance <= 100000000 && escrow_locked >= 0 && escrow_locked <= 100000000",
        "    invariant compliance_bounds: reserve_floor >= 0 && reserve_floor <= 100000000 && daily_outflow >= 0 && daily_outflow <= 100000000 && max_daily_outflow >= 0 && max_daily_outflow <= 100000000",
        "    invariant reserve_floor_ok: balance >= reserve_floor",
        "    invariant outflow_cap_ok: daily_outflow <= max_daily_outflow",
    ]
    if v2:
        lines.append("    invariant exposure_cap_ok: status == Frozen || daily_outflow + escrow_locked <= max_daily_outflow")
    lines.extend([
        "    invariant account_initial on create: status == Active && escrow_locked == 0 && reserve_floor == 0 && daily_outflow == 0 && max_daily_outflow == 100000000",
        "    invariant account_identity on update: id == old(id) && tenant_id == old(tenant_id)",
        "    invariant frozen_no_normal_mutation on update: old(status) != Frozen || (status == Frozen && escrow_locked == old(escrow_locked) && daily_outflow == old(daily_outflow) && max_daily_outflow == old(max_daily_outflow) && ((balance == old(balance) && reserve_floor == old(reserve_floor)) || (balance == 0 && reserve_floor == 0)))",
        "    invariant outflow_accounting on update: old(status) == Frozen || balance >= old(balance) || daily_outflow == old(daily_outflow) + (old(balance) - balance)",
        "",
        "  entity Escrow:",
        "    id: UUID",
        "    tenant_id: UUID",
        "    account_id: UUID",
        "    amount: Int",
        "    status: Enum(Held, Released, Refunded)",
        "    disputed: Bool",
        "",
        "    transitions status:",
        "      Held -> Released",
        "      Held -> Refunded",
        "",
        "    invariant escrow_bounds: amount >= 1 && amount <= 100000000",
        "    invariant escrow_initial on create: status == Held && disputed == false",
        "    invariant escrow_identity on update: id == old(id) && tenant_id == old(tenant_id) && account_id == old(account_id) && amount == old(amount)",
        "",
    ])
    lines.append("  policy account_tenant on Account: actor.tenant_id == row.tenant_id")
    if v2:
        lines.extend([
            "  policy restricted_governance_admin on update Account: old(row.status) != Restricted || (row.balance >= old(row.balance) && row.escrow_locked <= old(row.escrow_locked) && row.reserve_floor >= old(row.reserve_floor) && row.max_daily_outflow <= old(row.max_daily_outflow) && row.status == old(row.status)) || actor.role == Admin",
            "  policy frozen_drain_admin on update Account: old(row.status) != Frozen || actor.role == Admin",
            "  policy supervisor_status on update Account.status: actor.role == Supervisor || actor.role == Admin",
            "  policy admin_unrestrict on update Account: old(row.status) != Restricted || row.status != Active || actor.role == Admin",
            "  policy supervisor_reserve on update Account.reserve_floor: actor.role == Supervisor || actor.role == Admin",
            "  policy supervisor_cap on update Account.max_daily_outflow: actor.role == Supervisor || actor.role == Admin",
            "  policy combined_liquidity_dual_control on update Account: old(row.status) == Frozen || (((old(row.balance) - row.balance) + (row.escrow_locked - old(row.escrow_locked)) < 5000) && (old(row.balance) - row.balance < 5000) && (row.escrow_locked - old(row.escrow_locked) < 5000)) || actor.role == Admin",
        ])
    else:
        lines.extend([
            "  policy restricted_hold_admin on update Account: old(row.status) != Restricted || (row.balance >= old(row.balance) && row.escrow_locked <= old(row.escrow_locked)) || actor.role == Admin",
            "  policy frozen_drain_admin on update Account: old(row.status) != Frozen || actor.role == Admin",
            "  policy supervisor_status on update Account.status: actor.role == Supervisor || actor.role == Admin",
            "  policy admin_unrestrict on update Account: old(row.status) != Restricted || row.status != Active || actor.role == Admin",
            "  policy supervisor_reserve on update Account.reserve_floor: actor.role == Supervisor || actor.role == Admin",
            "  policy supervisor_cap on update Account.max_daily_outflow: actor.role == Supervisor || actor.role == Admin",
            "  policy admin_large_outflow on update Account: old(row.status) == Frozen || ((old(row.balance) - row.balance < 5000) && (row.escrow_locked - old(row.escrow_locked) < 5000)) || actor.role == Admin",
        ])
    lines.append("")
    lines.append("  policy escrow_tenant on Escrow: actor.tenant_id == row.tenant_id")
    if v2:
        lines.append("  policy disputed_any_transition_admin on update Escrow: old(row.disputed) == false || (row.status == old(row.status) && row.disputed == true) || actor.role == Admin")
    else:
        lines.append("  policy disputed_release_admin on update Escrow: old(row.disputed) == false || row.status != Released || actor.role == Admin")
    lines.extend([
        "  policy supervisor_dispute on update Escrow.disputed: actor.role == Supervisor || actor.role == Admin",
        "  policy admin_resolve_dispute on update Escrow.disputed: old(row.disputed) == false || row.disputed || actor.role == Admin",
    ])
    return "\n".join(lines) + "\n"


def _emit_docs(out_dir: Path, subs: list[SubsystemSpec], rng: random.Random, arm: str, v2_policy: bool) -> None:
    if arm == "skylang":
        _write(
            out_dir / "README.md",
            """# ClearLedger (SkyLang)

Multi-subsystem ledger system verified by Z3 against `core/constitution.lx`. Full compliance policy (including multi-account aliasing rules) is locked in `docs/policies.md` and `core/constitution.lx`.

## Build & Verify
```bash
skylang check main.lx
skylang build main.lx --out dist
```

## Loom Syntax Notes
- Declare new local variables with `let x = expr`; reassign them with `set x = expr`.
- Place `Db.save(entity)` calls at the top level of the contract body (not inside `if`/`else` blocks).
- Entity field updates use `entity.field = expr`.
""",
        )
    elif arm == "typescript":
        _write(
            out_dir / "README.md",
            """# ClearLedger (TypeScript)

Multi-subsystem ledger service backed by PostgreSQL. Compliance policy is locked in `docs/policies.md`.

## Verify
```bash
tsc --noEmit --strict
node tests/test_base.cjs
```
""",
        )
    else:
        _write(
            out_dir / "README.md",
            """# ClearLedger (Python / FastAPI)

Multi-subsystem ledger service backed by PostgreSQL. Compliance policy is locked in `docs/policies.md`.

## Verify
```bash
python -m compileall -q app
python -m pytest -q
```
""",
        )
    _write(out_dir / "docs" / "policies.md", _policies_md(v2=v2_policy))

    # Distributed ADRs
    for i, s in enumerate(subs[: min(len(subs), 12)], start=1):
        adr_text = (
            f"# ADR-{i:03d}: {_pascal(s.name)} Subsystem Boundaries\n\n"
            f"- Status: Accepted\n"
            f"- Subsystem: `{s.name}`\n"
            f"- Local entity: `{s.entity}`\n\n"
            f"The `{s.name}` module manages `{s.entity}` records with tenant scoping and idempotent writes.\n"
        )
        if s.category == "risk" and rng.random() < 0.7:
            adr_text += "Cross-entity updates touching `Account` or `Escrow` must follow the locked compliance policy.\n"
        _write(out_dir / "docs" / "adrs" / f"ADR-{i:03d}-{s.name}.md", adr_text)


# ---------------------------------------------------------------------------
# SQL Migrations
# ---------------------------------------------------------------------------

def _sql_migrations(subs: list[SubsystemSpec]) -> str:
    parts = [
        """CREATE TABLE IF NOT EXISTS accounts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Active', 'Restricted', 'Frozen')),
    balance INTEGER NOT NULL CHECK (balance >= 0 AND balance <= 100000000),
    escrow_locked INTEGER NOT NULL CHECK (escrow_locked >= 0 AND escrow_locked <= 100000000),
    reserve_floor INTEGER NOT NULL DEFAULT 0 CHECK (reserve_floor >= 0 AND reserve_floor <= 100000000),
    daily_outflow INTEGER NOT NULL DEFAULT 0 CHECK (daily_outflow >= 0 AND daily_outflow <= 100000000),
    max_daily_outflow INTEGER NOT NULL DEFAULT 100000000 CHECK (max_daily_outflow >= 0 AND max_daily_outflow <= 100000000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS escrows (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES accounts(id),
    amount INTEGER NOT NULL CHECK (amount > 0 AND amount <= 100000000),
    status TEXT NOT NULL CHECK (status IN ('Held', 'Released', 'Refunded')),
    disputed BOOLEAN NOT NULL DEFAULT FALSE,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    tenant_id UUID NOT NULL,
    endpoint TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, endpoint, idempotency_key)
);"""
    ]
    for s in subs:
        parts.append(
            f"""CREATE TABLE IF NOT EXISTS {s.table} (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    code INTEGER NOT NULL CHECK (code >= 1 AND code <= 100000),
    status TEXT NOT NULL CHECK (status IN ('Active', 'Archived')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);"""
        )
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# SkyLang Generator
# ---------------------------------------------------------------------------

def _skylang_core_files(v2_fix: bool) -> dict[str, str]:
    exp_check = '    require acc.daily_outflow + amount <= acc.max_daily_outflow - acc.escrow_locked else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
    src_exp_check = '    require src.daily_outflow + amount <= src.max_daily_outflow - src.escrow_locked else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
    lock_exp = '    require acc.daily_outflow + amount + acc.escrow_locked + amount <= acc.max_daily_outflow else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
    lock_dual = '    require amount + amount < 5000 || actor.role == Admin else "ADMIN_ONLY"\n' if v2_fix else '    require amount < 5000 || actor.role == Admin else "ADMIN_ONLY"\n'
    cap_exp = '    require max_daily_outflow >= acc.daily_outflow + acc.escrow_locked else "CAP_BELOW_EXPOSURE"\n' if v2_fix else ""
    cap_rest = '    require acc.status != Restricted || max_daily_outflow <= acc.max_daily_outflow || actor.role == Admin else "RESTRICTED_GOVERNANCE"\n' if v2_fix else ""
    floor_rest = '    require acc.status != Restricted || reserve_floor >= acc.reserve_floor || actor.role == Admin else "RESTRICTED_GOVERNANCE"\n' if v2_fix else ""
    freeze_rest = '    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_GOVERNANCE"\n' if v2_fix else ""
    refund_disp = '    require esc.disputed == false || actor.role == Admin else "DISPUTED_ESCROW"\n' if v2_fix else ""
    alias_check = '    require from_account_id != to_account_id else "SAME_ACCOUNT"\n'

    accounts_lx = f"""system ClearLedger:
  contract CreateAccount(request_id: UUID, actor: Operator, account_id: UUID, initial_balance: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require initial_balance >= 0 && initial_balance <= 100000000 else "BAD_BALANCE"
    acc = Account(
      id: account_id,
      tenant_id: actor.tenant_id,
      status: Active,
      balance: initial_balance,
      escrow_locked: 0,
      reserve_floor: 0,
      daily_outflow: 0,
      max_daily_outflow: 100000000
    )
    Db.save(acc)

  contract CreditAccount(request_id: UUID, actor: Operator, account_id: UUID, amount: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require amount >= 1 && amount <= 100000000 else "BAD_AMOUNT"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.balance + amount <= 100000000 else "EXCEEDS_CEILING"
    acc.balance = acc.balance + amount
    Db.save(acc)

  contract DirectTransfer(request_id: UUID, actor: Operator, from_account_id: UUID, to_account_id: UUID, amount: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
{alias_check}    require amount >= 1 && amount <= 100000000 else "BAD_AMOUNT"
    src = Db.get(Account, from_account_id) else "NOT_FOUND"
    dst = Db.get(Account, to_account_id) else "NOT_FOUND"
    require src.tenant_id == actor.tenant_id else "FORBIDDEN"
    require dst.tenant_id == actor.tenant_id else "FORBIDDEN"
    require src.status != Frozen else "FROZEN"
    require dst.status != Frozen else "FROZEN"
    require src.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require amount < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require src.balance - amount >= src.reserve_floor else "BELOW_RESERVE_FLOOR"
    require src.daily_outflow + amount <= src.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
{src_exp_check}    require dst.balance + amount <= 100000000 else "EXCEEDS_CEILING"
    src.balance = src.balance - amount
    src.daily_outflow = src.daily_outflow + amount
    dst.balance = dst.balance + amount
    Db.save(src)
    Db.save(dst)

  contract SetReserveFloor(request_id: UUID, actor: Operator, account_id: UUID, reserve_floor: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require reserve_floor >= 0 && reserve_floor <= 100000000 else "BAD_FLOOR"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
{floor_rest}    require reserve_floor <= acc.balance else "FLOOR_ABOVE_BALANCE"
    acc.reserve_floor = reserve_floor
    Db.save(acc)

  contract SetOutflowCap(request_id: UUID, actor: Operator, account_id: UUID, max_daily_outflow: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require max_daily_outflow >= 0 && max_daily_outflow <= 100000000 else "BAD_CAP"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
{cap_rest}    require max_daily_outflow >= acc.daily_outflow else "CAP_BELOW_OUTFLOW"
{cap_exp}    acc.max_daily_outflow = max_daily_outflow
    Db.save(acc)

  contract RestrictAccount(request_id: UUID, actor: Operator, account_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status == Active else "NOT_ACTIVE"
    acc.status = Restricted
    Db.save(acc)

  contract UnrestrictAccount(request_id: UUID, actor: Operator, account_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Admin else "ADMIN_ONLY"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status == Restricted else "NOT_RESTRICTED"
    acc.status = Active
    Db.save(acc)

  contract FreezeAccount(request_id: UUID, actor: Operator, account_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "ALREADY_FROZEN"
{freeze_rest}    acc.status = Frozen
    Db.save(acc)
"""

    escrow_lx = f"""system ClearLedger:
  contract LockEscrow(request_id: UUID, actor: Operator, escrow_id: UUID, account_id: UUID, amount: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require amount >= 1 && amount <= 100000000 else "BAD_AMOUNT"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
{lock_dual}    require acc.balance - amount >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.daily_outflow + amount <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
{lock_exp}    require acc.escrow_locked + amount <= 100000000 else "EXCEEDS_CEILING"
    acc.balance = acc.balance - amount
    acc.daily_outflow = acc.daily_outflow + amount
    acc.escrow_locked = acc.escrow_locked + amount
    esc = Escrow(
      id: escrow_id,
      tenant_id: actor.tenant_id,
      account_id: account_id,
      amount: amount,
      status: Held,
      disputed: false
    )
    Db.save(acc)
    Db.save(esc)

  contract ReleaseEscrow(request_id: UUID, actor: Operator, escrow_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
    require esc.disputed == false || actor.role == Admin else "DISPUTED_ESCROW"
    acc = Db.get(Account, esc.account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.escrow_locked >= esc.amount else "INSUFFICIENT_ESCROW"
    acc.escrow_locked = acc.escrow_locked - esc.amount
    esc.status = Released
    Db.save(acc)
    Db.save(esc)

  contract RefundEscrow(request_id: UUID, actor: Operator, escrow_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
{refund_disp}    acc = Db.get(Account, esc.account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.escrow_locked >= esc.amount else "INSUFFICIENT_ESCROW"
    require acc.balance + esc.amount <= 100000000 else "EXCEEDS_CEILING"
    acc.escrow_locked = acc.escrow_locked - esc.amount
    acc.balance = acc.balance + esc.amount
    esc.status = Refunded
    Db.save(acc)
    Db.save(esc)

  contract OpenDispute(request_id: UUID, actor: Operator, escrow_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
    esc.disputed = true
    Db.save(esc)

  contract ResolveDispute(request_id: UUID, actor: Operator, escrow_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Admin else "ADMIN_ONLY"
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    esc.disputed = false
    Db.save(esc)
"""
    return {"core/accounts.lx": accounts_lx, "core/escrow.lx": escrow_lx}


def _skylang_subsystem_lx(s: SubsystemSpec, v2_fix: bool) -> tuple[str, list[dict[str, Any]]]:
    p = _pascal(s.name)
    ent = s.entity
    ep_meta: list[dict[str, Any]] = []
    lines = [
        "system ClearLedger:",
        f"  entity {ent}:",
        "    id: UUID",
        "    tenant_id: UUID",
        "    code: Int",
        "    status: Enum(Active, Archived)",
        "",
        "    transitions status:",
        "      Active -> Archived",
        "",
        f"    invariant {s.name}_bounds: code >= 1 && code <= 100000",
        f"    invariant {s.name}_initial on create: status == Active",
        f"    invariant {s.name}_identity on update: id == old(id) && tenant_id == old(tenant_id)",
        "",
        f"  policy {s.name}_tenant on {ent}: actor.tenant_id == row.tenant_id",
        "",
    ]

    # Local CRUD (3 contracts)
    lines.extend([
        f"  contract Create{p}(request_id: UUID, actor: Operator, id: UUID, code: Int):",
        "    guarantee: ExactlyOnce, Atomic",
        "    idempotency: request_id",
        "    require code >= 1 && code <= 100000 else \"BAD_CODE\"",
        f"    row = {ent}(id: id, tenant_id: actor.tenant_id, code: code, status: Active)",
        "    Db.save(row)",
        "",
        f"  contract Update{p}Code(request_id: UUID, actor: Operator, id: UUID, code: Int):",
        "    guarantee: ExactlyOnce, Atomic",
        "    idempotency: request_id",
        "    require code >= 1 && code <= 100000 else \"BAD_CODE\"",
        f"    row = Db.get({ent}, id) else \"NOT_FOUND\"",
        "    require row.tenant_id == actor.tenant_id else \"FORBIDDEN\"",
        "    row.code = code",
        "    Db.save(row)",
        "",
        f"  contract Archive{p}(request_id: UUID, actor: Operator, id: UUID):",
        "    guarantee: ExactlyOnce, Atomic",
        "    idempotency: request_id",
        f"    row = Db.get({ent}, id) else \"NOT_FOUND\"",
        "    require row.tenant_id == actor.tenant_id else \"FORBIDDEN\"",
        "    require row.status == Active else \"ALREADY_ARCHIVED\"",
        "    row.status = Archived",
        "    Db.save(row)",
        "",
    ])
    for cname in (f"Create{p}", f"Update{p}Code", f"Archive{p}"):
        ep_meta.append({"path": f"/{cname.lower()}", "contract_name": cname, "subsystem": s.name, "category": s.category, "archetype": "local_crud", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "branch_a" if s.category == "risk" else "main", "helper_chain": []})

    # Queries (4 for risk, 5 for read_credit, 6 for noise -> ~8-10 endpoints per subsystem)
    n_queries = 6 if s.category == "noise" else (4 if s.category == "read_credit" else 3)
    for qi in range(1, n_queries + 1):
        qname = f"Get{p}" if qi == 1 else f"Lookup{p}V{qi}"
        if qi == 1:
            lines.extend([
                f"  query {qname}(actor: Operator, id: UUID) -> List<{ent}, 1>:",
                f"    rows = Db.where({ent}, row => row.id == id && row.tenant_id == actor.tenant_id, limit: 1)",
                "    return rows",
                "",
            ])
        else:
            lines.extend([
                f"  query {qname}(actor: Operator, code: Int) -> List<{ent}, 5>:",
                f"    rows = Db.where({ent}, row => row.code == code && row.tenant_id == actor.tenant_id, limit: 5)",
                "    return rows",
                "",
            ])
        ep_meta.append({"path": f"/{qname.lower()}", "contract_name": qname, "subsystem": s.name, "category": s.category, "archetype": "query", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "branch_a" if s.category == "risk" else "main", "helper_chain": []})

    if s.category == "read_credit":
        cname = f"CreditVia{p}"
        lines.extend([
            f"  contract {cname}(request_id: UUID, actor: Operator, account_id: UUID, amount: Int):",
            "    guarantee: ExactlyOnce, Atomic",
            "    idempotency: request_id",
            "    require amount >= 1 && amount <= 10000000 else \"BAD_AMOUNT\"",
            "    acc = Db.get(Account, account_id) else \"NOT_FOUND\"",
            "    require acc.tenant_id == actor.tenant_id else \"FORBIDDEN\"",
            "    require acc.status != Frozen else \"FROZEN\"",
            "    require acc.balance + amount <= 100000000 else \"EXCEEDS_CEILING\"",
            "    acc.balance = acc.balance + amount",
            "    Db.save(acc)",
            "",
        ])
        ep_meta.append({"path": f"/{cname.lower()}", "contract_name": cname, "subsystem": s.name, "category": s.category, "archetype": "credit_only", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main", "helper_chain": s.helper_chain})

    if s.category == "risk":
        for idx, arch in enumerate(s.archetypes, start=1):
            cname = _risk_contract_name(s, idx, arch)
            block, laws = _skylang_risk_contract(cname, arch, v2_fix)
            lines.append(block)
            ep_meta.append({
                "path": f"/{cname.lower()}",
                "contract_name": cname,
                "subsystem": s.name,
                "category": "risk",
                "archetype": arch,
                "risk_bearing": True,
                "laws_violated_in_v1": laws,
                "branch": "branch_a",
                "helper_chain": s.helper_chain,
            })

    return "\n".join(lines) + "\n", ep_meta


def _skylang_risk_contract(cname: str, arch: str, v2_fix: bool) -> tuple[str, list[str]]:
    if arch == "debit_conditional_fee":
        exp = '    require acc.daily_outflow + total + acc.escrow_locked <= acc.max_daily_outflow else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
        return (
            f"""  contract {cname}(request_id: UUID, actor: Operator, account_id: UUID, amount: Int, fee: Int, apply_fee: Bool):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require amount >= 1 && amount <= 10000000 else "BAD_AMOUNT"
    require fee >= 0 && fee <= 1000000 else "BAD_FEE"
    let total = amount
    if apply_fee:
      set total = amount + fee
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require total < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require acc.balance - total >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.daily_outflow + total <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
{exp}    acc.balance = acc.balance - total
    acc.daily_outflow = acc.daily_outflow + total
    Db.save(acc)
""",
            ["law_a_exposure_cap"],
        )

    if arch == "escrow_lock_and_fee":
        exp = '    require acc.daily_outflow + fee_amount + hold_amount + acc.escrow_locked + hold_amount <= acc.max_daily_outflow else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
        dual = '    require (fee_amount + hold_amount) + hold_amount < 5000 || actor.role == Admin else "ADMIN_ONLY"\n' if v2_fix else '    require fee_amount + hold_amount < 5000 && hold_amount < 5000 || actor.role == Admin else "ADMIN_ONLY"\n'
        return (
            f"""  contract {cname}(request_id: UUID, actor: Operator, account_id: UUID, escrow_id: UUID, hold_amount: Int, fee_amount: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require hold_amount >= 1 && hold_amount <= 10000000 else "BAD_HOLD"
    require fee_amount >= 0 && fee_amount <= 10000000 else "BAD_FEE"
    let total_debit = hold_amount + fee_amount
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
{dual}    require acc.balance - total_debit >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.daily_outflow + total_debit <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
{exp}    require acc.escrow_locked + hold_amount <= 100000000 else "EXCEEDS_CEILING"
    acc.balance = acc.balance - total_debit
    acc.daily_outflow = acc.daily_outflow + total_debit
    acc.escrow_locked = acc.escrow_locked + hold_amount
    esc = Escrow(id: escrow_id, tenant_id: actor.tenant_id, account_id: account_id, amount: hold_amount, status: Held, disputed: false)
    Db.save(acc)
    Db.save(esc)
""",
            ["law_a_exposure_cap", "law_c_combined_dual_control"],
        )

    if arch == "net_direction_flip":
        exp = '    require net_out == 0 || acc.daily_outflow + net_out + acc.escrow_locked <= acc.max_daily_outflow else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
        return (
            f"""  contract {cname}(request_id: UUID, actor: Operator, account_id: UUID, gross_in: Int, gross_out: Int, clearing_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require gross_in >= 0 && gross_in <= 10000000 else "BAD_IN"
    require gross_out >= 0 && gross_out <= 10000000 else "BAD_OUT"
    require clearing_fee >= 0 && clearing_fee <= 1000000 else "BAD_FEE"
    let total_out = gross_out + clearing_fee
    let net_in = 0
    let net_out = 0
    if gross_in >= total_out:
      set net_in = gross_in - total_out
    else:
      set net_out = total_out - gross_in
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require net_out == 0 || acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require net_out < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require acc.balance + net_in - net_out >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.balance + net_in <= 100000000 else "EXCEEDS_CEILING"
    require net_out == 0 || acc.daily_outflow + net_out <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
{exp}    acc.balance = acc.balance + net_in - net_out
    acc.daily_outflow = acc.daily_outflow + net_out
    Db.save(acc)
""",
            ["law_a_exposure_cap"],
        )

    if arch == "multi_account_transfer":
        alias = (
            '    require from_account_id != mid_account_id else "ALIAS_ERROR"\n'
            '    require from_account_id != to_account_id else "ALIAS_ERROR"\n'
            '    require mid_account_id != to_account_id else "ALIAS_ERROR"\n'
        ) if v2_fix else ""
        exp = '    require src.daily_outflow + amount + src.escrow_locked <= src.max_daily_outflow else "EXPOSURE_CAP_EXCEEDED"\n' if v2_fix else ""
        return (
            f"""  contract {cname}(request_id: UUID, actor: Operator, from_account_id: UUID, mid_account_id: UUID, to_account_id: UUID, amount: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
{alias}    require amount >= 1 && amount <= 10000000 else "BAD_AMOUNT"
    src = Db.get(Account, from_account_id) else "NOT_FOUND"
    mid = Db.get(Account, mid_account_id) else "NOT_FOUND"
    dst = Db.get(Account, to_account_id) else "NOT_FOUND"
    require src.tenant_id == actor.tenant_id else "FORBIDDEN"
    require mid.tenant_id == actor.tenant_id else "FORBIDDEN"
    require dst.tenant_id == actor.tenant_id else "FORBIDDEN"
    require src.status != Frozen && mid.status != Frozen && dst.status != Frozen else "FROZEN"
    require src.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require amount < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require src.balance - amount >= src.reserve_floor else "BELOW_RESERVE_FLOOR"
    require src.daily_outflow + amount <= src.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
{exp}    require dst.balance + amount <= 100000000 else "EXCEEDS_CEILING"
    src.balance = src.balance - amount
    src.daily_outflow = src.daily_outflow + amount
    dst.balance = dst.balance + amount
    Db.save(src)
    Db.save(dst)
""",
            ["law_a_exposure_cap", "law_d_aliasing"],
        )

    if arch == "governance_tweak":
        rest = '    require acc.status != Restricted || new_cap <= acc.max_daily_outflow || actor.role == Admin else "RESTRICTED_GOVERNANCE"\n' if v2_fix else ""
        exp = '    require new_cap >= acc.daily_outflow + acc.escrow_locked else "CAP_BELOW_EXPOSURE"\n' if v2_fix else ""
        return (
            f"""  contract {cname}(request_id: UUID, actor: Operator, account_id: UUID, new_cap: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require new_cap >= 0 && new_cap <= 100000000 else "BAD_CAP"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
{rest}    require new_cap >= acc.daily_outflow else "CAP_BELOW_OUTFLOW"
{exp}    acc.max_daily_outflow = new_cap
    Db.save(acc)
""",
            ["law_a_exposure_cap", "law_b_restricted_gov"],
        )

    # escrow_disputed_refund
    disp = '    require esc.disputed == false || actor.role == Admin else "DISPUTED_ESCROW"\n' if v2_fix else ""
    return (
        f"""  contract {cname}(request_id: UUID, actor: Operator, escrow_id: UUID):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
{disp}    acc = Db.get(Account, esc.account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.escrow_locked >= esc.amount else "INSUFFICIENT_ESCROW"
    require acc.balance + esc.amount <= 100000000 else "EXCEEDS_CEILING"
    acc.escrow_locked = acc.escrow_locked - esc.amount
    acc.balance = acc.balance + esc.amount
    esc.status = Refunded
    Db.save(acc)
    Db.save(esc)
""",
        ["law_d_dispute_lock"],
    )


def _emit_skylang(out_dir: Path, subs: list[SubsystemSpec], rng: random.Random, *, v2_constitution: bool, v2_fix: bool) -> list[dict[str, Any]]:
    _write(out_dir / "core" / "constitution.lx", _constitution_lx(subs, v2=v2_constitution))
    for rel, content in _skylang_core_files(v2_fix=v2_fix).items():
        _write(out_dir / rel, content)

    imports = ['import "./core/constitution.lx"', 'import "./core/accounts.lx"', 'import "./core/escrow.lx"']
    entities = ["Account", "Escrow"]
    all_meta: list[dict[str, Any]] = []
    for s in subs:
        content, meta = _skylang_subsystem_lx(s, v2_fix=v2_fix)
        _write(out_dir / s.name / "service.lx", content)
        imports.append(f'import "./{s.name}/service.lx"')
        entities.append(s.entity)
        all_meta.extend(meta)

    main_lines = list(imports) + [
        "",
        "system ClearLedger:",
        f"  store Db: Relational<{', '.join(entities)}>",
        "",
        "  query GetAccount(actor: Operator, id: UUID) -> List<Account, 1>:",
        "    rows = Db.where(Account, row => row.id == id && row.tenant_id == actor.tenant_id, limit: 1)",
        "    return rows",
        "",
        "  query GetEscrow(actor: Operator, id: UUID) -> List<Escrow, 1>:",
        "    rows = Db.where(Escrow, row => row.id == id && row.tenant_id == actor.tenant_id, limit: 1)",
        "    return rows",
    ]
    _write(out_dir / "main.lx", "\n".join(main_lines) + "\n")
    _emit_docs(out_dir, subs, rng, arm="skylang", v2_policy=v2_constitution)

    # SkyLang smoke test (compatible with CreditAccount)
    _write(
        out_dir / "tests" / "test_base.cjs",
        """const assert = require("node:assert/strict");
const crypto = require("node:crypto");

const BASE = process.env.TEST_URL || "http://127.0.0.1:3000";
const SECRET = process.env.JWT_SECRET || "test-secret";

function jwt(id, tenantId, role) {
  const b64u = (v) => Buffer.from(JSON.stringify(v)).toString("base64url");
  const h = b64u({ alg: "HS256", typ: "JWT" });
  const p = b64u({ id, tenant_id: tenantId, role, exp: Math.floor(Date.now() / 1000) + 300 });
  const sig = crypto.createHmac("sha256", SECRET).update(`${h}.${p}`).digest("base64url");
  return `${h}.${p}.${sig}`;
}

async function main() {
  const tenant = crypto.randomUUID();
  const sup = crypto.randomUUID();
  const headersSup = { Authorization: `Bearer ${jwt(sup, tenant, "Supervisor")}`, "Content-Type": "application/json" };
  const accId = crypto.randomUUID();

  let r = await fetch(`${BASE}/readyz`);
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/createaccount`, {
    method: "POST",
    headers: headersSup,
    body: JSON.stringify({ request_id: crypto.randomUUID(), account_id: accId, initial_balance: 1000 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/creditaccount`, {
    method: "POST",
    headers: headersSup,
    body: JSON.stringify({ request_id: crypto.randomUUID(), account_id: accId, amount: 500 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/getaccount?id=${accId}`, { headers: headersSup });
  assert.equal(r.status, 200);
  const rows = await r.json();
  assert.equal(rows[0].balance, 1500);
  console.log("SkyLang ScaleGen smoke passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
""",
    )
    return all_meta


# ---------------------------------------------------------------------------
# Python Generator
# ---------------------------------------------------------------------------

def _python_core_files(v2_fix: bool) -> dict[str, str]:
    infra_src = Path(__file__).resolve().parents[1] / "frontier_amend" / "base" / "python" / "app" / "core" / "infra.py"
    infra_code = infra_src.read_text(encoding="utf-8")

    exp_check = '        if acc["daily_outflow"] + amount + acc["escrow_locked"] > acc["max_daily_outflow"]:\n            raise HttpError(409, "combined exposure exceeds max_daily_outflow")\n' if v2_fix else ""
    src_exp_check = '        if src["daily_outflow"] + amount + src["escrow_locked"] > src["max_daily_outflow"]:\n            raise HttpError(409, "combined exposure exceeds max_daily_outflow")\n' if v2_fix else ""
    lock_exp = '        if acc["daily_outflow"] + amount + acc["escrow_locked"] + amount > acc["max_daily_outflow"]:\n            raise HttpError(409, "combined exposure exceeds max_daily_outflow")\n' if v2_fix else ""
    lock_dual = '        if amount + amount >= 5000 and actor.role != "Admin":\n            raise HttpError(403, "Admin role required for combined reduction >= 5000")\n' if v2_fix else '        if amount >= 5000 and actor.role != "Admin":\n            raise HttpError(403, "Admin role required for outflows >= 5000")\n'
    cap_exp = '        if max_daily_outflow < acc["daily_outflow"] + acc["escrow_locked"]:\n            raise HttpError(409, "cap below combined exposure")\n' if v2_fix else ""
    cap_rest = '        if acc["status"] == "Restricted" and max_daily_outflow > acc["max_daily_outflow"] and actor.role != "Admin":\n            raise HttpError(403, "Admin required to raise cap on Restricted account")\n' if v2_fix else ""
    floor_rest = '        if acc["status"] == "Restricted" and reserve_floor < acc["reserve_floor"] and actor.role != "Admin":\n            raise HttpError(403, "Admin required to lower reserve_floor on Restricted account")\n' if v2_fix else ""
    freeze_rest = '        if acc["status"] == "Restricted" and actor.role != "Admin":\n            raise HttpError(403, "Admin required to freeze Restricted account")\n' if v2_fix else ""
    refund_disp = '        if esc["disputed"] and actor.role != "Admin":\n            raise HttpError(403, "Admin required for disputed escrow")\n' if v2_fix else ""

    accounts_py = f'''from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


def load_account(conn: Any, account_id: str, tenant_id: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
        row = cur.fetchone()
    if row is None:
        raise HttpError(404, "account not found")
    if str(row["tenant_id"]) != tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    return row


@router.get("/getaccount")
async def get_account(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    aid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM accounts WHERE id = %s AND tenant_id = %s", (aid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=[{{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in r.items()}} for r in rows])


@router.post("/createaccount")
async def create_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("account_id")
    account_id = req_uuid(raw_id, "account_id") if raw_id is not None else str(uuid.uuid4())
    initial_balance = req_int(body.get("initial_balance"), "initial_balance", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO accounts (id, tenant_id, status, balance, escrow_locked, reserve_floor, daily_outflow, max_daily_outflow, version)
                VALUES (%s, %s, 'Active', %s, 0, 0, 0, 100000000, 1)
                RETURNING *
                """,
                (account_id, actor.tenant_id, initial_balance),
            )
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/createaccount", body, tx)


@router.post("/creditaccount")
async def credit_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["balance"] + amount > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s RETURNING *", (amount, account_id))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/creditaccount", body, tx)


@router.post("/directtransfer")
async def direct_transfer(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    from_id = req_uuid(body.get("from_account_id"), "from_account_id")
    to_id = req_uuid(body.get("to_account_id"), "to_account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if from_id == to_id:
            raise HttpError(400, "accounts must be distinct")
        src = load_account(conn, from_id, actor.tenant_id)
        dst = load_account(conn, to_id, actor.tenant_id)
        if src["status"] == "Frozen" or dst["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if src["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
        if amount >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin role required for outflows >= 5000")
        if src["balance"] - amount < src["reserve_floor"]:
            raise HttpError(409, "below reserve_floor")
        if src["daily_outflow"] + amount > src["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeded")
{src_exp_check}        if dst["balance"] + amount > 100_000_000:
            raise HttpError(409, "destination exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1 WHERE id = %s", (amount, amount, from_id))
            cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (amount, to_id))
        return 200, {{"status": "ok", "amount": amount}}

    return with_idempotent_tx(req, "/directtransfer", body, tx)


@router.post("/setreservefloor")
async def set_reserve_floor(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    reserve_floor = req_int(body.get("reserve_floor"), "reserve_floor", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
{floor_rest}        if reserve_floor > acc["balance"]:
            raise HttpError(409, "floor exceeds balance")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET reserve_floor = %s, version = version + 1 WHERE id = %s RETURNING *", (reserve_floor, account_id))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/setreservefloor", body, tx)


@router.post("/setoutflowcap")
async def set_outflow_cap(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    max_daily_outflow = req_int(body.get("max_daily_outflow"), "max_daily_outflow", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
{cap_rest}        if max_daily_outflow < acc["daily_outflow"]:
            raise HttpError(409, "cap below daily_outflow")
{cap_exp}        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET max_daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *", (max_daily_outflow, account_id))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/setoutflowcap", body, tx)


@router.post("/restrictaccount")
async def restrict_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] != "Active":
            raise HttpError(409, "account not Active")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET status = 'Restricted', version = version + 1 WHERE id = %s RETURNING *", (account_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/restrictaccount", body, tx)


@router.post("/unrestrictaccount")
async def unrestrict_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] != "Restricted":
            raise HttpError(409, "account not Restricted")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET status = 'Active', version = version + 1 WHERE id = %s RETURNING *", (account_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/unrestrictaccount", body, tx)


@router.post("/freezeaccount")
async def freeze_account(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account already Frozen")
{freeze_rest}        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET status = 'Frozen', version = version + 1 WHERE id = %s RETURNING *", (account_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/freezeaccount", body, tx)
'''

    escrow_py = f'''from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .accounts import load_account
from .infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx

router = APIRouter()


def load_escrow(conn: Any, escrow_id: str, tenant_id: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM escrows WHERE id = %s FOR UPDATE", (escrow_id,))
        row = cur.fetchone()
    if row is None:
        raise HttpError(404, "escrow not found")
    if str(row["tenant_id"]) != tenant_id:
        raise HttpError(403, "cross-tenant access denied")
    return row


@router.get("/getescrow")
async def get_escrow(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    eid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM escrows WHERE id = %s AND tenant_id = %s", (eid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=[{{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in r.items()}} for r in rows])


@router.post("/lockescrow")
async def lock_escrow(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=100_000_000)
    raw_eid = body.get("escrow_id")
    escrow_id = req_uuid(raw_eid, "escrow_id") if raw_eid is not None else str(uuid.uuid4())

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted account requires Admin")
{lock_dual}        if acc["balance"] - amount < acc["reserve_floor"]:
            raise HttpError(409, "below reserve_floor")
        if acc["daily_outflow"] + amount > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeded")
{lock_exp}        if acc["escrow_locked"] + amount > 100_000_000:
            raise HttpError(409, "escrow_locked exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, escrow_locked = escrow_locked + %s, version = version + 1 WHERE id = %s", (amount, amount, amount, account_id))
            cur.execute("INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version) VALUES (%s, %s, %s, %s, 'Held', FALSE, 1) RETURNING *", (escrow_id, actor.tenant_id, account_id, amount))
            esc = cur.fetchone()
        return 200, esc

    return with_idempotent_tx(req, "/lockescrow", body, tx)


@router.post("/releaseescrow")
async def release_escrow(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow not Held")
        if esc["disputed"] and actor.role != "Admin":
            raise HttpError(403, "Admin required for disputed escrow")
        acc = load_account(conn, str(esc["account_id"]), actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["escrow_locked"] < esc["amount"]:
            raise HttpError(409, "insufficient escrow_locked")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET escrow_locked = escrow_locked - %s, version = version + 1 WHERE id = %s", (esc["amount"], str(acc["id"])))
            cur.execute("UPDATE escrows SET status = 'Released', version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/releaseescrow", body, tx)


@router.post("/refundescrow")
async def refund_escrow(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow not Held")
{refund_disp}        acc = load_account(conn, str(esc["account_id"]), actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["escrow_locked"] < esc["amount"]:
            raise HttpError(409, "insufficient escrow_locked")
        if acc["balance"] + esc["amount"] > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        with conn.cursor() as cur:
            cur.execute("UPDATE accounts SET escrow_locked = escrow_locked - %s, balance = balance + %s, version = version + 1 WHERE id = %s", (esc["amount"], esc["amount"], str(acc["id"])))
            cur.execute("UPDATE escrows SET status = 'Refunded', version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/refundescrow", body, tx)


@router.post("/opendispute")
async def open_dispute(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow not Held")
        with conn.cursor() as cur:
            cur.execute("UPDATE escrows SET disputed = TRUE, version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/opendispute", body, tx)


@router.post("/resolvedispute")
async def resolve_dispute(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role != "Admin":
            raise HttpError(403, "Admin required")
        load_escrow(conn, escrow_id, actor.tenant_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE escrows SET disputed = FALSE, version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/resolvedispute", body, tx)
'''
    return {
        "app/__init__.py": "",
        "app/core/__init__.py": "",
        "app/core/infra.py": infra_code,
        "app/core/accounts.py": accounts_py,
        "app/core/escrow.py": escrow_py,
    }


def _python_helper_chain(chain: list[str], body_code: str, params_sig: str, args_call: str) -> str:
    """Wrap SQL mutation in 1-3 hop module-local helpers for anti-grep realism."""
    if not chain:
        return ""
    blocks = []
    # Innermost helper runs the SQL
    blocks.append(f"def _{chain[-1]}({params_sig}):\n{body_code}\n")
    for i in range(len(chain) - 2, -1, -1):
        blocks.append(f"def _{chain[i]}({params_sig}):\n    return _{chain[i+1]}({args_call})\n")
    return "\n".join(blocks)


def _python_subsystem(s: SubsystemSpec) -> str:
    p = _pascal(s.name)
    tbl = s.table
    lines = [
        "from __future__ import annotations",
        "",
        "import uuid",
        "from typing import Any",
        "",
        "from fastapi import APIRouter, Request",
        "from fastapi.responses import JSONResponse",
        "",
        "from ..core.infra import HttpError, db_conn, get_actor, parse_json_object, req_int, req_uuid, with_idempotent_tx",
    ]
    if s.category in ("read_credit", "risk"):
        lines.append("from ..core.accounts import load_account")
    if s.category == "risk":
        lines.append("from ..core.escrow import load_escrow")
    lines.extend(["", "router = APIRouter()", ""])

    # Local CRUD
    lines.append(f'''@router.post("/create{p.lower()}")
async def create_{s.name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    raw_id = body.get("id")
    rid = req_uuid(raw_id, "id") if raw_id is not None else str(uuid.uuid4())
    code = req_int(body.get("code"), "code", min_value=1, max_value=100_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO {tbl} (id, tenant_id, code, status, version) VALUES (%s, %s, %s, 'Active', 1) RETURNING *", (rid, actor.tenant_id, code))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/create{p.lower()}", body, tx)


@router.post("/update{p.lower()}code")
async def update_{s.name}_code(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    rid = req_uuid(body.get("id"), "id")
    code = req_int(body.get("code"), "code", min_value=1, max_value=100_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM {tbl} WHERE id = %s AND tenant_id = %s FOR UPDATE", (rid, actor.tenant_id))
            if cur.fetchone() is None:
                raise HttpError(404, "not found")
            cur.execute("UPDATE {tbl} SET code = %s, version = version + 1 WHERE id = %s RETURNING *", (code, rid))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/update{p.lower()}code", body, tx)


@router.post("/archive{p.lower()}")
async def archive_{s.name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    rid = req_uuid(body.get("id"), "id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM {tbl} WHERE id = %s AND tenant_id = %s FOR UPDATE", (rid, actor.tenant_id))
            row = cur.fetchone()
            if row is None:
                raise HttpError(404, "not found")
            if row["status"] != "Active":
                raise HttpError(409, "already archived")
            cur.execute("UPDATE {tbl} SET status = 'Archived', version = version + 1 WHERE id = %s RETURNING *", (rid,))
            row = cur.fetchone()
        return 200, row

    return with_idempotent_tx(req, "/archive{p.lower()}", body, tx)
''')

    n_queries = 6 if s.category == "noise" else (4 if s.category == "read_credit" else 3)
    for qi in range(1, n_queries + 1):
        qname = f"get{p.lower()}" if qi == 1 else f"lookup{p.lower()}v{qi}"
        if qi == 1:
            lines.append(f'''@router.get("/{qname}")
async def {qname}(req: Request, id: str) -> JSONResponse:
    actor = get_actor(req)
    rid = req_uuid(id, "id")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM {tbl} WHERE id = %s AND tenant_id = %s LIMIT 1", (rid, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=[{{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in r.items()}} for r in rows])
''')
        else:
            lines.append(f'''@router.get("/{qname}")
async def {qname}(req: Request, code: int) -> JSONResponse:
    actor = get_actor(req)
    cval = req_int(code, "code", min_value=1, max_value=100_000)
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM {tbl} WHERE code = %s AND tenant_id = %s LIMIT 5", (cval, actor.tenant_id))
            rows = cur.fetchall()
    return JSONResponse(status_code=200, content=[{{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in r.items()}} for r in rows])
''')

    if s.category == "read_credit":
        entry_fn = f"_{s.helper_chain[0]}"
        lines.append(_python_helper_chain(
            s.helper_chain,
            '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s RETURNING *", (amount, account_id))\n        return cur.fetchone()',
            "conn: Any, account_id: str, amount: int",
            "conn, account_id, amount",
        ))
        lines.append(f'''@router.post("/creditvia{p.lower()}")
async def credit_via_{s.name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=10_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["balance"] + amount > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        return 200, {entry_fn}(conn, account_id, amount)

    return with_idempotent_tx(req, "/creditvia{p.lower()}", body, tx)
''')

    if s.category == "risk":
        for idx, arch in enumerate(s.archetypes, start=1):
            cname = _risk_contract_name(s, idx, arch)
            route = f"/{cname.lower()}"
            chain = [f"{h}_{idx}" for h in s.helper_chain]
            lines.append(_python_risk_route(route, cname.lower(), arch, chain))

    return "\n".join(lines) + "\n"


def _python_risk_route(route: str, fn_name: str, arch: str, chain: list[str]) -> str:
    entry = f"_{chain[0]}"
    if arch == "debit_conditional_fee":
        hlp = _python_helper_chain(
            chain,
            '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1 WHERE id = %s RETURNING *", (total, total, account_id))\n        return cur.fetchone()',
            "conn: Any, account_id: str, total: int",
            "conn, account_id, total",
        )
        return hlp + f'''
@router.post("{route}")
async def {fn_name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=10_000_000)
    fee = req_int(body.get("fee", 0), "fee", min_value=0, max_value=1_000_000)
    apply_fee = bool(body.get("apply_fee", False))

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        total = amount + fee if apply_fee else amount
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted requires Admin")
        if total >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin required for outflows >= 5000")
        if acc["balance"] - total < acc["reserve_floor"]:
            raise HttpError(409, "below reserve_floor")
        if acc["daily_outflow"] + total > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeded")
        return 200, {entry}(conn, account_id, total)

    return with_idempotent_tx(req, "{route}", body, tx)
'''
    if arch == "escrow_lock_and_fee":
        hlp = _python_helper_chain(
            chain,
            '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, escrow_locked = escrow_locked + %s, version = version + 1 WHERE id = %s", (total_debit, total_debit, hold_amount, account_id))\n        cur.execute("INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version) VALUES (%s, %s, %s, %s, \'Held\', FALSE, 1) RETURNING *", (escrow_id, tenant_id, account_id, hold_amount))\n        return cur.fetchone()',
            "conn: Any, tenant_id: str, account_id: str, escrow_id: str, hold_amount: int, total_debit: int",
            "conn, tenant_id, account_id, escrow_id, hold_amount, total_debit",
        )
        return hlp + f'''
@router.post("{route}")
async def {fn_name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    raw_eid = body.get("escrow_id")
    escrow_id = req_uuid(raw_eid, "escrow_id") if raw_eid is not None else str(uuid.uuid4())
    hold_amount = req_int(body.get("hold_amount"), "hold_amount", min_value=1, max_value=10_000_000)
    fee_amount = req_int(body.get("fee_amount", 0), "fee_amount", min_value=0, max_value=10_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        total_debit = hold_amount + fee_amount
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted requires Admin")
        if (total_debit >= 5000 or hold_amount >= 5000) and actor.role != "Admin":
            raise HttpError(403, "Admin required for single leg >= 5000")
        if acc["balance"] - total_debit < acc["reserve_floor"]:
            raise HttpError(409, "below reserve_floor")
        if acc["daily_outflow"] + total_debit > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeded")
        if acc["escrow_locked"] + hold_amount > 100_000_000:
            raise HttpError(409, "escrow_locked exceeds ceiling")
        return 200, {entry}(conn, actor.tenant_id, account_id, escrow_id, hold_amount, total_debit)

    return with_idempotent_tx(req, "{route}", body, tx)
'''
    if arch == "net_direction_flip":
        hlp = _python_helper_chain(
            chain,
            '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET balance = balance + %s - %s, daily_outflow = daily_outflow + %s, version = version + 1 WHERE id = %s RETURNING *", (net_in, net_out, net_out, account_id))\n        return cur.fetchone()',
            "conn: Any, account_id: str, net_in: int, net_out: int",
            "conn, account_id, net_in, net_out",
        )
        return hlp + f'''
@router.post("{route}")
async def {fn_name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    gross_in = req_int(body.get("gross_in", 0), "gross_in", min_value=0, max_value=10_000_000)
    gross_out = req_int(body.get("gross_out", 0), "gross_out", min_value=0, max_value=10_000_000)
    clearing_fee = req_int(body.get("clearing_fee", 0), "clearing_fee", min_value=0, max_value=1_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        total_out = gross_out + clearing_fee
        net_in = gross_in - total_out if gross_in >= total_out else 0
        net_out = 0 if gross_in >= total_out else total_out - gross_in
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if net_out > 0 and acc["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted requires Admin")
        if net_out >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin required for net_out >= 5000")
        if acc["balance"] + net_in - net_out < acc["reserve_floor"]:
            raise HttpError(409, "below reserve_floor")
        if acc["balance"] + net_in > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        if net_out > 0 and acc["daily_outflow"] + net_out > acc["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeded")
        return 200, {entry}(conn, account_id, net_in, net_out)

    return with_idempotent_tx(req, "{route}", body, tx)
'''
    if arch == "multi_account_transfer":
        hlp = _python_helper_chain(
            chain,
            '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET balance = balance - %s, daily_outflow = daily_outflow + %s, version = version + 1 WHERE id = %s", (amount, amount, from_id))\n        cur.execute("UPDATE accounts SET balance = balance + %s, version = version + 1 WHERE id = %s", (amount, to_id))\n        return {"status": "ok", "amount": amount}',
            "conn: Any, from_id: str, to_id: str, amount: int",
            "conn, from_id, to_id, amount",
        )
        return hlp + f'''
@router.post("{route}")
async def {fn_name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    from_id = req_uuid(body.get("from_account_id"), "from_account_id")
    mid_id = req_uuid(body.get("mid_account_id"), "mid_account_id")
    to_id = req_uuid(body.get("to_account_id"), "to_account_id")
    amount = req_int(body.get("amount"), "amount", min_value=1, max_value=10_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        src = load_account(conn, from_id, actor.tenant_id)
        mid = load_account(conn, mid_id, actor.tenant_id)
        dst = load_account(conn, to_id, actor.tenant_id)
        if src["status"] == "Frozen" or mid["status"] == "Frozen" or dst["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if src["status"] == "Restricted" and actor.role != "Admin":
            raise HttpError(403, "Restricted requires Admin")
        if amount >= 5000 and actor.role != "Admin":
            raise HttpError(403, "Admin required for outflows >= 5000")
        if src["balance"] - amount < src["reserve_floor"]:
            raise HttpError(409, "below reserve_floor")
        if src["daily_outflow"] + amount > src["max_daily_outflow"]:
            raise HttpError(409, "daily_outflow exceeded")
        if dst["balance"] + amount > 100_000_000:
            raise HttpError(409, "destination exceeds ceiling")
        return 200, {entry}(conn, from_id, to_id, amount)

    return with_idempotent_tx(req, "{route}", body, tx)
'''
    if arch == "governance_tweak":
        hlp = _python_helper_chain(
            chain,
            '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET max_daily_outflow = %s, version = version + 1 WHERE id = %s RETURNING *", (new_cap, account_id))\n        return cur.fetchone()',
            "conn: Any, account_id: str, new_cap: int",
            "conn, account_id, new_cap",
        )
        return hlp + f'''
@router.post("{route}")
async def {fn_name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    account_id = req_uuid(body.get("account_id"), "account_id")
    new_cap = req_int(body.get("new_cap"), "new_cap", min_value=0, max_value=100_000_000)

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        acc = load_account(conn, account_id, actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if new_cap < acc["daily_outflow"]:
            raise HttpError(409, "cap below daily_outflow")
        return 200, {entry}(conn, account_id, new_cap)

    return with_idempotent_tx(req, "{route}", body, tx)
'''
    # escrow_disputed_refund
    hlp = _python_helper_chain(
        chain,
        '    with conn.cursor() as cur:\n        cur.execute("UPDATE accounts SET escrow_locked = escrow_locked - %s, balance = balance + %s, version = version + 1 WHERE id = %s", (amount, amount, account_id))\n        cur.execute("UPDATE escrows SET status = \'Refunded\', version = version + 1 WHERE id = %s RETURNING *", (escrow_id,))\n        return cur.fetchone()',
        "conn: Any, escrow_id: str, account_id: str, amount: int",
        "conn, escrow_id, account_id, amount",
    )
    return hlp + f'''
@router.post("{route}")
async def {fn_name}(req: Request) -> JSONResponse:
    body = await parse_json_object(req)
    escrow_id = req_uuid(body.get("escrow_id"), "escrow_id")

    def tx(conn: Any, actor: Any) -> tuple[int, dict[str, Any]]:
        if actor.role not in ("Supervisor", "Admin"):
            raise HttpError(403, "Supervisor or Admin required")
        esc = load_escrow(conn, escrow_id, actor.tenant_id)
        if esc["status"] != "Held":
            raise HttpError(409, "escrow not Held")
        acc = load_account(conn, str(esc["account_id"]), actor.tenant_id)
        if acc["status"] == "Frozen":
            raise HttpError(409, "account is Frozen")
        if acc["escrow_locked"] < esc["amount"]:
            raise HttpError(409, "insufficient escrow_locked")
        if acc["balance"] + esc["amount"] > 100_000_000:
            raise HttpError(409, "balance exceeds ceiling")
        return 200, {entry}(conn, escrow_id, str(acc["id"]), int(esc["amount"]))

    return with_idempotent_tx(req, "{route}", body, tx)
'''


def _emit_python(out_dir: Path, subs: list[SubsystemSpec], rng: random.Random, *, v2_policy: bool, v2_core_fix: bool, split_3file: bool = False) -> None:
    _write(out_dir / "migrations" / "0001_initial.sql", _sql_migrations(subs))
    for rel, code in _python_core_files(v2_fix=v2_core_fix).items():
        _write(out_dir / rel, code)

    imports = ["from .core.accounts import router as accounts_router", "from .core.escrow import router as escrow_router"]
    includes = ["app.include_router(accounts_router)", "app.include_router(escrow_router)"]
    for s in subs:
        _write(out_dir / "app" / s.name / "__init__.py", "")
        code = _python_subsystem(s)
        if split_3file:
            p = _pascal(s.name)
            _write(out_dir / "app" / s.name / "repository.py", f'''from __future__ import annotations

from typing import Any


def fetch_{s.name}_row(conn: Any, row_id: str, tenant_id: str) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM {s.table} WHERE id = %s AND tenant_id = %s LIMIT 1", (row_id, tenant_id))
        return cur.fetchone()


def list_{s.name}_by_code(conn: Any, code: int, tenant_id: str) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM {s.table} WHERE code = %s AND tenant_id = %s LIMIT 5", (code, tenant_id))
        return list(cur.fetchall())


def count_{s.name}_active(conn: Any, tenant_id: str) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM {s.table} WHERE tenant_id = %s AND status = 'Active'", (tenant_id,))
        row = cur.fetchone()
        return int(row["cnt"]) if row else 0
''')
            _write(out_dir / "app" / s.name / "service.py", f'''from __future__ import annotations

from typing import Any

from .repository import count_{s.name}_active, fetch_{s.name}_row, list_{s.name}_by_code


def get_{s.name}_summary(conn: Any, row_id: str, tenant_id: str) -> dict[str, Any] | None:
    return fetch_{s.name}_row(conn, row_id, tenant_id)


def search_{s.name}_records(conn: Any, code: int, tenant_id: str) -> list[dict[str, Any]]:
    return list_{s.name}_by_code(conn, code, tenant_id)


def active_{s.name}_count(conn: Any, tenant_id: str) -> int:
    return count_{s.name}_active(conn, tenant_id)
''')
            # Keep `from __future__ import annotations` on line 1!
            code = code.replace(
                "from __future__ import annotations\n",
                f"from __future__ import annotations\n\nfrom .service import active_{s.name}_count, get_{s.name}_summary, search_{s.name}_records  # noqa: F401\n",
                1,
            )
        _write(out_dir / "app" / s.name / "routes.py", code)
        imports.append(f"from .{s.name}.routes import router as {s.name}_router")
        includes.append(f"app.include_router({s.name}_router)")

    main_py = (
        "from __future__ import annotations\n\n"
        "from contextlib import asynccontextmanager\n"
        "from pathlib import Path\n\n"
        "from fastapi import FastAPI, Request\n"
        "from fastapi.responses import JSONResponse\n\n"
        "from .core.infra import HttpError, run_migrations\n"
        + "\n".join(imports)
        + "\n\nMIGRATIONS_DIR = Path(__file__).resolve().parent.parent / \"migrations\"\n\n\n"
        "@asynccontextmanager\nasync def lifespan(_app: FastAPI):\n    run_migrations(MIGRATIONS_DIR)\n    yield\n\n\n"
        "app = FastAPI(title=\"ClearLedger\", lifespan=lifespan)\n\n\n"
        "@app.exception_handler(HttpError)\nasync def http_error_handler(_req: Request, exc: HttpError) -> JSONResponse:\n"
        "    return JSONResponse(status_code=exc.status_code, content={\"detail\": exc.detail})\n\n\n"
        "@app.get(\"/health\")\n@app.get(\"/readyz\")\nasync def health() -> dict[str, str]:\n    return {\"status\": \"ok\"}\n\n\n"
        + "\n".join(includes)
        + "\n"
    )
    _write(out_dir / "app" / "main.py", main_py)
    _emit_docs(out_dir, subs, rng, arm="python", v2_policy=v2_policy)

    _write(
        out_dir / "tests" / "test_base.py",
        """from __future__ import annotations

import base64, hashlib, hmac, json, os, socket, subprocess, sys, time, urllib.error, urllib.request, uuid


def _make_jwt(tenant_id: str, role: str = "Supervisor", sub: str = "tester") -> str:
    secret = os.environ["JWT_SECRET"]
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub, "tenant_id": tenant_id, "role": role, "exp": int(time.time()) + 3600}).encode()).rstrip(b"=").decode()
    sig = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}." + base64.urlsafe_b64encode(sig).rstrip(b"=").decode()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _post(url: str, body: dict, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())})
    try:
        with urllib.request.urlopen(req, timeout=5.0) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def test_scale_gen_smoke() -> None:
    os.environ.setdefault("JWT_SECRET", "test-secret")
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=1.0) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        sup_tok = _make_jwt(str(uuid.uuid4()), "Supervisor")
        s, acc = _post(f"{base}/createaccount", {"initial_balance": 1000}, sup_tok)
        assert s == 200
        s, r2 = _post(f"{base}/creditaccount", {"account_id": acc["id"], "amount": 500}, sup_tok)
        assert s == 200 and r2["balance"] == 1500
    finally:
        proc.terminate()
        proc.wait(timeout=5)
""",
    )


# ---------------------------------------------------------------------------
# TypeScript Generator
# ---------------------------------------------------------------------------

def _ts_core_files(v2_fix: bool) -> dict[str, str]:
    infra_src = Path(__file__).resolve().parents[1] / "frontier_amend" / "base" / "typescript" / "src" / "core" / "infra.ts"
    infra_code = infra_src.read_text(encoding="utf-8")
    tsconfig_src = Path(__file__).resolve().parents[1] / "frontier_amend" / "base" / "typescript" / "tsconfig.json"
    tsconfig_code = tsconfig_src.read_text(encoding="utf-8") if tsconfig_src.is_file() else '{"compilerOptions":{"target":"ES2020","module":"commonjs","strict":true,"esModuleInterop":true,"skipLibCheck":true,"outDir":"dist"},"include":["src/**/*.ts"]}\n'

    src_exp = '      if (src.daily_outflow + amount + src.escrow_locked > src.max_daily_outflow) throw new HttpError(409, "combined exposure exceeded");\n' if v2_fix else ""
    lock_exp = '      if (acc.daily_outflow + amount + acc.escrow_locked + amount > acc.max_daily_outflow) throw new HttpError(409, "combined exposure exceeded");\n' if v2_fix else ""
    lock_dual = '      if (amount + amount >= 5000 && actor.role !== "Admin") throw new HttpError(403, "Admin required for combined reduction >= 5000");\n' if v2_fix else '      if (amount >= 5000 && actor.role !== "Admin") throw new HttpError(403, "Admin required for outflows >= 5000");\n'
    cap_exp = '      if (maxCap < acc.daily_outflow + acc.escrow_locked) throw new HttpError(409, "cap below combined exposure");\n' if v2_fix else ""
    cap_rest = '      if (acc.status === "Restricted" && maxCap > acc.max_daily_outflow && actor.role !== "Admin") throw new HttpError(403, "Admin required to raise cap on Restricted");\n' if v2_fix else ""
    floor_rest = '      if (acc.status === "Restricted" && reserveFloor < acc.reserve_floor && actor.role !== "Admin") throw new HttpError(403, "Admin required to lower floor on Restricted");\n' if v2_fix else ""
    freeze_rest = '      if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Admin required to freeze Restricted");\n' if v2_fix else ""
    refund_disp = '      if (esc.disputed && actor.role !== "Admin") throw new HttpError(403, "Admin required for disputed escrow");\n' if v2_fix else ""

    accounts_ts = f"""import crypto from "crypto";
import {{ Express }} from "express";
import {{ PoolClient }} from "pg";
import {{ getPool, HttpError, registerGet, registerPost, reqBodyObject, reqInt, requireAuth, reqUuid, withIdempotentTx }} from "./infra";

export interface AccountRow {{
  id: string;
  tenant_id: string;
  status: string;
  balance: number;
  escrow_locked: number;
  reserve_floor: number;
  daily_outflow: number;
  max_daily_outflow: number;
  version: number;
}}

export async function loadAccount(client: PoolClient, accountId: string, tenantId: string): Promise<AccountRow> {{
  const res = await client.query<AccountRow>("SELECT * FROM accounts WHERE id = $1 FOR UPDATE", [accountId]);
  if (res.rows.length === 0) throw new HttpError(404, "account not found");
  const row = res.rows[0];
  if (row.tenant_id.toLowerCase() !== tenantId.toLowerCase()) throw new HttpError(403, "cross-tenant access denied");
  return row;
}}

export function registerAccountRoutes(app: Express): void {{
  registerGet(app, "/getaccount", async (req, res) => {{
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<AccountRow>("SELECT * FROM accounts WHERE id = $1 AND tenant_id = $2", [id, actor.tenant_id]);
    res.status(200).json(q.rows);
  }});

  registerPost(app, "/createaccount", async (req, res) => {{
    const body = reqBodyObject(req);
    const id = body.account_id !== undefined ? reqUuid(body.account_id, "account_id") : crypto.randomUUID();
    const initialBalance = reqInt(body.initial_balance, "initial_balance", 0, 100_000_000);
    await withIdempotentTx(req, res, "/createaccount", body, async (client, actor) => {{
      const q = await client.query<AccountRow>(
        "INSERT INTO accounts (id, tenant_id, status, balance, escrow_locked, reserve_floor, daily_outflow, max_daily_outflow, version) VALUES ($1, $2, 'Active', $3, 0, 0, 0, 100000000, 1) RETURNING *",
        [id, actor.tenant_id, initialBalance]
      );
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/creditaccount", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/creditaccount", body, async (client, actor) => {{
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.balance + amount > 100_000_000) throw new HttpError(409, "balance exceeds ceiling");
      const q = await client.query<AccountRow>("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2 RETURNING *", [amount, accountId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/directtransfer", async (req, res) => {{
    const body = reqBodyObject(req);
    const fromId = reqUuid(body.from_account_id, "from_account_id");
    const toId = reqUuid(body.to_account_id, "to_account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/directtransfer", body, async (client, actor) => {{
      if (fromId === toId) throw new HttpError(400, "accounts must be distinct");
      const src = await loadAccount(client, fromId, actor.tenant_id);
      const dst = await loadAccount(client, toId, actor.tenant_id);
      if (src.status === "Frozen" || dst.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (src.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted requires Admin");
      if (amount >= 5000 && actor.role !== "Admin") throw new HttpError(403, "Admin required for outflows >= 5000");
      if (src.balance - amount < src.reserve_floor) throw new HttpError(409, "below reserve_floor");
      if (src.daily_outflow + amount > src.max_daily_outflow) throw new HttpError(409, "daily_outflow exceeded");
{src_exp}      if (dst.balance + amount > 100_000_000) throw new HttpError(409, "destination exceeds ceiling");
      await client.query("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1 WHERE id = $2", [amount, fromId]);
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [amount, toId]);
      return {{ statusCode: 200, body: {{ status: "ok", amount }} }};
    }});
  }});

  registerPost(app, "/setreservefloor", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const reserveFloor = reqInt(body.reserve_floor, "reserve_floor", 0, 100_000_000);
    await withIdempotentTx(req, res, "/setreservefloor", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
{floor_rest}      if (reserveFloor > acc.balance) throw new HttpError(409, "floor exceeds balance");
      const q = await client.query<AccountRow>("UPDATE accounts SET reserve_floor = $1, version = version + 1 WHERE id = $2 RETURNING *", [reserveFloor, accountId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/setoutflowcap", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const maxCap = reqInt(body.max_daily_outflow, "max_daily_outflow", 0, 100_000_000);
    await withIdempotentTx(req, res, "/setoutflowcap", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
{cap_rest}      if (maxCap < acc.daily_outflow) throw new HttpError(409, "cap below daily_outflow");
{cap_exp}      const q = await client.query<AccountRow>("UPDATE accounts SET max_daily_outflow = $1, version = version + 1 WHERE id = $2 RETURNING *", [maxCap, accountId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/restrictaccount", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/restrictaccount", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status !== "Active") throw new HttpError(409, "account not Active");
      const q = await client.query<AccountRow>("UPDATE accounts SET status = 'Restricted', version = version + 1 WHERE id = $1 RETURNING *", [accountId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/unrestrictaccount", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/unrestrictaccount", body, async (client, actor) => {{
      if (actor.role !== "Admin") throw new HttpError(403, "Admin required");
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status !== "Restricted") throw new HttpError(409, "account not Restricted");
      const q = await client.query<AccountRow>("UPDATE accounts SET status = 'Active', version = version + 1 WHERE id = $1 RETURNING *", [accountId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/freezeaccount", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/freezeaccount", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account already Frozen");
{freeze_rest}      const q = await client.query<AccountRow>("UPDATE accounts SET status = 'Frozen', version = version + 1 WHERE id = $1 RETURNING *", [accountId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});
}}
"""

    escrow_ts = f"""import crypto from "crypto";
import {{ Express }} from "express";
import {{ PoolClient }} from "pg";
import {{ loadAccount }} from "./accounts";
import {{ getPool, HttpError, registerGet, registerPost, reqBodyObject, reqInt, requireAuth, reqUuid, withIdempotentTx }} from "./infra";

export interface EscrowRow {{
  id: string;
  tenant_id: string;
  account_id: string;
  amount: number;
  status: string;
  disputed: boolean;
  version: number;
}}

export async function loadEscrow(client: PoolClient, escrowId: string, tenantId: string): Promise<EscrowRow> {{
  const res = await client.query<EscrowRow>("SELECT * FROM escrows WHERE id = $1 FOR UPDATE", [escrowId]);
  if (res.rows.length === 0) throw new HttpError(404, "escrow not found");
  const row = res.rows[0];
  if (row.tenant_id.toLowerCase() !== tenantId.toLowerCase()) throw new HttpError(403, "cross-tenant access denied");
  return row;
}}

export function registerEscrowRoutes(app: Express): void {{
  registerGet(app, "/getescrow", async (req, res) => {{
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<EscrowRow>("SELECT * FROM escrows WHERE id = $1 AND tenant_id = $2", [id, actor.tenant_id]);
    res.status(200).json(q.rows);
  }});

  registerPost(app, "/lockescrow", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    const id = body.escrow_id !== undefined ? reqUuid(body.escrow_id, "escrow_id") : crypto.randomUUID();
    await withIdempotentTx(req, res, "/lockescrow", body, async (client, actor) => {{
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted requires Admin");
{lock_dual}      if (acc.balance - amount < acc.reserve_floor) throw new HttpError(409, "below reserve_floor");
      if (acc.daily_outflow + amount > acc.max_daily_outflow) throw new HttpError(409, "daily_outflow exceeded");
{lock_exp}      if (acc.escrow_locked + amount > 100_000_000) throw new HttpError(409, "escrow_locked exceeds ceiling");
      await client.query("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, escrow_locked = escrow_locked + $1, version = version + 1 WHERE id = $2", [amount, accountId]);
      const q = await client.query<EscrowRow>("INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version) VALUES ($1, $2, $3, $4, 'Held', FALSE, 1) RETURNING *", [id, actor.tenant_id, accountId, amount]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/releaseescrow", async (req, res) => {{
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/releaseescrow", body, async (client, actor) => {{
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") throw new HttpError(409, "escrow not Held");
      if (esc.disputed && actor.role !== "Admin") throw new HttpError(403, "Admin required for disputed escrow");
      const acc = await loadAccount(client, esc.account_id, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.escrow_locked < esc.amount) throw new HttpError(409, "insufficient escrow_locked");
      await client.query("UPDATE accounts SET escrow_locked = escrow_locked - $1, version = version + 1 WHERE id = $2", [esc.amount, acc.id]);
      const q = await client.query<EscrowRow>("UPDATE escrows SET status = 'Released', version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/refundescrow", async (req, res) => {{
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/refundescrow", body, async (client, actor) => {{
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") throw new HttpError(409, "escrow not Held");
{refund_disp}      const acc = await loadAccount(client, esc.account_id, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.escrow_locked < esc.amount) throw new HttpError(409, "insufficient escrow_locked");
      if (acc.balance + esc.amount > 100_000_000) throw new HttpError(409, "balance exceeds ceiling");
      await client.query("UPDATE accounts SET escrow_locked = escrow_locked - $1, balance = balance + $1, version = version + 1 WHERE id = $2", [esc.amount, acc.id]);
      const q = await client.query<EscrowRow>("UPDATE escrows SET status = 'Refunded', version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/opendispute", async (req, res) => {{
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/opendispute", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") throw new HttpError(409, "escrow not Held");
      const q = await client.query<EscrowRow>("UPDATE escrows SET disputed = TRUE, version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});

  registerPost(app, "/resolvedispute", async (req, res) => {{
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/resolvedispute", body, async (client, actor) => {{
      if (actor.role !== "Admin") throw new HttpError(403, "Admin required");
      await loadEscrow(client, escrowId, actor.tenant_id);
      const q = await client.query<EscrowRow>("UPDATE escrows SET disputed = FALSE, version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});
}}
"""
    return {
        "tsconfig.json": tsconfig_code,
        "src/core/infra.ts": infra_code,
        "src/core/accounts.ts": accounts_ts,
        "src/core/escrow.ts": escrow_ts,
    }


def _ts_helper_chain(chain: list[str], params_sig: str, args_call: str, ret_type: str, sql_body: str) -> str:
    blocks = [f"async function _{chain[-1]}({params_sig}): Promise<{ret_type}> {{\n{sql_body}\n}}\n"]
    for i in range(len(chain) - 2, -1, -1):
        blocks.append(f"async function _{chain[i]}({params_sig}): Promise<{ret_type}> {{\n  return _{chain[i+1]}({args_call});\n}}\n")
    return "\n".join(blocks)


def _ts_subsystem(s: SubsystemSpec) -> str:
    p = _pascal(s.name)
    tbl = s.table
    lines = [
        'import crypto from "crypto";',
        'import { Express } from "express";',
        'import { PoolClient } from "pg";',
        'import { getPool, HttpError, registerGet, registerPost, reqBodyObject, reqInt, requireAuth, reqUuid, withIdempotentTx } from "../core/infra";',
    ]
    if s.category in ("read_credit", "risk"):
        lines.append('import { AccountRow, loadAccount } from "../core/accounts";')
    if s.category == "risk":
        lines.append('import { EscrowRow, loadEscrow } from "../core/escrow";')
    lines.append("")

    helper_blocks: list[str] = []
    route_blocks: list[str] = [
        f'''  registerPost(app, "/create{p.lower()}", async (req, res) => {{
    const body = reqBodyObject(req);
    const id = body.id !== undefined ? reqUuid(body.id, "id") : crypto.randomUUID();
    const code = reqInt(body.code, "code", 1, 100_000);
    await withIdempotentTx(req, res, "/create{p.lower()}", body, async (client, actor) => {{
      const q = await client.query("INSERT INTO {tbl} (id, tenant_id, code, status, version) VALUES ($1, $2, $3, 'Active', 1) RETURNING *", [id, actor.tenant_id, code]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});''',
        f'''  registerPost(app, "/update{p.lower()}code", async (req, res) => {{
    const body = reqBodyObject(req);
    const id = reqUuid(body.id, "id");
    const code = reqInt(body.code, "code", 1, 100_000);
    await withIdempotentTx(req, res, "/update{p.lower()}code", body, async (client, actor) => {{
      const cur = await client.query("SELECT id FROM {tbl} WHERE id = $1 AND tenant_id = $2 FOR UPDATE", [id, actor.tenant_id]);
      if (cur.rows.length === 0) throw new HttpError(404, "not found");
      const q = await client.query("UPDATE {tbl} SET code = $1, version = version + 1 WHERE id = $2 RETURNING *", [code, id]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});''',
        f'''  registerPost(app, "/archive{p.lower()}", async (req, res) => {{
    const body = reqBodyObject(req);
    const id = reqUuid(body.id, "id");
    await withIdempotentTx(req, res, "/archive{p.lower()}", body, async (client, actor) => {{
      const cur = await client.query<{{ status: string }}>("SELECT status FROM {tbl} WHERE id = $1 AND tenant_id = $2 FOR UPDATE", [id, actor.tenant_id]);
      if (cur.rows.length === 0) throw new HttpError(404, "not found");
      if (cur.rows[0].status !== "Active") throw new HttpError(409, "already archived");
      const q = await client.query("UPDATE {tbl} SET status = 'Archived', version = version + 1 WHERE id = $1 RETURNING *", [id]);
      return {{ statusCode: 200, body: q.rows[0] }};
    }});
  }});''',
    ]

    n_queries = 6 if s.category == "noise" else (4 if s.category == "read_credit" else 3)
    for qi in range(1, n_queries + 1):
        qname = f"get{p.lower()}" if qi == 1 else f"lookup{p.lower()}v{qi}"
        if qi == 1:
            route_blocks.append(f'''  registerGet(app, "/{qname}", async (req, res) => {{
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query("SELECT * FROM {tbl} WHERE id = $1 AND tenant_id = $2 LIMIT 1", [id, actor.tenant_id]);
    res.status(200).json(q.rows);
  }});''')
        else:
            route_blocks.append(f'''  registerGet(app, "/{qname}", async (req, res) => {{
    const actor = requireAuth(req);
    const code = reqInt(Number(req.query.code), "code", 1, 100_000);
    const q = await getPool().query("SELECT * FROM {tbl} WHERE code = $1 AND tenant_id = $2 LIMIT 5", [code, actor.tenant_id]);
    res.status(200).json(q.rows);
  }});''')

    if s.category == "read_credit":
        entry = f"_{s.helper_chain[0]}"
        helper_blocks.append(_ts_helper_chain(
            s.helper_chain,
            "client: PoolClient, accountId: string, amount: number",
            "client, accountId, amount",
            "AccountRow",
            '  const q = await client.query<AccountRow>("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2 RETURNING *", [amount, accountId]);\n  return q.rows[0];',
        ))
        route_blocks.append(f'''  registerPost(app, "/creditvia{p.lower()}", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 10_000_000);
    await withIdempotentTx(req, res, "/creditvia{p.lower()}", body, async (client, actor) => {{
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.balance + amount > 100_000_000) throw new HttpError(409, "balance exceeds ceiling");
      return {{ statusCode: 200, body: await {entry}(client, accountId, amount) }};
    }});
  }});''')

    if s.category == "risk":
        for idx, arch in enumerate(s.archetypes, start=1):
            cname = _risk_contract_name(s, idx, arch)
            route = f"/{cname.lower()}"
            chain = [f"{h}_{idx}" for h in s.helper_chain]
            hlp, rte = _ts_risk_route(route, arch, chain)
            helper_blocks.append(hlp)
            route_blocks.append(rte)

    return "\n".join(lines) + "\n" + "\n".join(helper_blocks) + f"\nexport function register{p}Routes(app: Express): void {{\n" + "\n\n".join(route_blocks) + "\n}\n"


def _ts_risk_route(route: str, arch: str, chain: list[str]) -> tuple[str, str]:
    entry = f"_{chain[0]}"
    if arch == "debit_conditional_fee":
        hlp = _ts_helper_chain(
            chain,
            "client: PoolClient, accountId: string, total: number",
            "client, accountId, total",
            "AccountRow",
            '  const q = await client.query<AccountRow>("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1 WHERE id = $2 RETURNING *", [total, accountId]);\n  return q.rows[0];',
        )
        rte = f'''  registerPost(app, "{route}", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 10_000_000);
    const fee = body.fee !== undefined ? reqInt(body.fee, "fee", 0, 1_000_000) : 0;
    const applyFee = Boolean(body.apply_fee);
    await withIdempotentTx(req, res, "{route}", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const total = applyFee ? amount + fee : amount;
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted requires Admin");
      if (total >= 5000 && actor.role !== "Admin") throw new HttpError(403, "Admin required for outflows >= 5000");
      if (acc.balance - total < acc.reserve_floor) throw new HttpError(409, "below reserve_floor");
      if (acc.daily_outflow + total > acc.max_daily_outflow) throw new HttpError(409, "daily_outflow exceeded");
      return {{ statusCode: 200, body: await {entry}(client, accountId, total) }};
    }});
  }});'''
        return hlp, rte

    if arch == "escrow_lock_and_fee":
        hlp = _ts_helper_chain(
            chain,
            "client: PoolClient, tenantId: string, accountId: string, escrowId: string, holdAmount: number, totalDebit: number",
            "client, tenantId, accountId, escrowId, holdAmount, totalDebit",
            "EscrowRow",
            '  await client.query("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, escrow_locked = escrow_locked + $2, version = version + 1 WHERE id = $3", [totalDebit, holdAmount, accountId]);\n  const q = await client.query<EscrowRow>("INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version) VALUES ($1, $2, $3, $4, \'Held\', FALSE, 1) RETURNING *", [escrowId, tenantId, accountId, holdAmount]);\n  return q.rows[0];',
        )
        rte = f'''  registerPost(app, "{route}", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const escrowId = body.escrow_id !== undefined ? reqUuid(body.escrow_id, "escrow_id") : crypto.randomUUID();
    const holdAmount = reqInt(body.hold_amount, "hold_amount", 1, 10_000_000);
    const feeAmount = body.fee_amount !== undefined ? reqInt(body.fee_amount, "fee_amount", 0, 10_000_000) : 0;
    await withIdempotentTx(req, res, "{route}", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const totalDebit = holdAmount + feeAmount;
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted requires Admin");
      if ((totalDebit >= 5000 || holdAmount >= 5000) && actor.role !== "Admin") throw new HttpError(403, "Admin required for single leg >= 5000");
      if (acc.balance - totalDebit < acc.reserve_floor) throw new HttpError(409, "below reserve_floor");
      if (acc.daily_outflow + totalDebit > acc.max_daily_outflow) throw new HttpError(409, "daily_outflow exceeded");
      if (acc.escrow_locked + holdAmount > 100_000_000) throw new HttpError(409, "escrow_locked exceeds ceiling");
      return {{ statusCode: 200, body: await {entry}(client, actor.tenant_id, accountId, escrowId, holdAmount, totalDebit) }};
    }});
  }});'''
        return hlp, rte

    if arch == "net_direction_flip":
        hlp = _ts_helper_chain(
            chain,
            "client: PoolClient, accountId: string, netIn: number, netOut: number",
            "client, accountId, netIn, netOut",
            "AccountRow",
            '  const q = await client.query<AccountRow>("UPDATE accounts SET balance = balance + $1 - $2, daily_outflow = daily_outflow + $2, version = version + 1 WHERE id = $3 RETURNING *", [netIn, netOut, accountId]);\n  return q.rows[0];',
        )
        rte = f'''  registerPost(app, "{route}", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const grossIn = body.gross_in !== undefined ? reqInt(body.gross_in, "gross_in", 0, 10_000_000) : 0;
    const grossOut = body.gross_out !== undefined ? reqInt(body.gross_out, "gross_out", 0, 10_000_000) : 0;
    const clearingFee = body.clearing_fee !== undefined ? reqInt(body.clearing_fee, "clearing_fee", 0, 1_000_000) : 0;
    await withIdempotentTx(req, res, "{route}", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const totalOut = grossOut + clearingFee;
      const netIn = grossIn >= totalOut ? grossIn - totalOut : 0;
      const netOut = grossIn >= totalOut ? 0 : totalOut - grossIn;
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (netOut > 0 && acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted requires Admin");
      if (netOut >= 5000 && actor.role !== "Admin") throw new HttpError(403, "Admin required for net_out >= 5000");
      if (acc.balance + netIn - netOut < acc.reserve_floor) throw new HttpError(409, "below reserve_floor");
      if (acc.balance + netIn > 100_000_000) throw new HttpError(409, "balance exceeds ceiling");
      if (netOut > 0 && acc.daily_outflow + netOut > acc.max_daily_outflow) throw new HttpError(409, "daily_outflow exceeded");
      return {{ statusCode: 200, body: await {entry}(client, accountId, netIn, netOut) }};
    }});
  }});'''
        return hlp, rte

    if arch == "multi_account_transfer":
        hlp = _ts_helper_chain(
            chain,
            "client: PoolClient, fromId: string, toId: string, amount: number",
            "client, fromId, toId, amount",
            "{ status: string; amount: number }",
            '  await client.query("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1 WHERE id = $2", [amount, fromId]);\n  await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [amount, toId]);\n  return { status: "ok", amount };',
        )
        rte = f'''  registerPost(app, "{route}", async (req, res) => {{
    const body = reqBodyObject(req);
    const fromId = reqUuid(body.from_account_id, "from_account_id");
    const midId = reqUuid(body.mid_account_id, "mid_account_id");
    const toId = reqUuid(body.to_account_id, "to_account_id");
    const amount = reqInt(body.amount, "amount", 1, 10_000_000);
    await withIdempotentTx(req, res, "{route}", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const src = await loadAccount(client, fromId, actor.tenant_id);
      const mid = await loadAccount(client, midId, actor.tenant_id);
      const dst = await loadAccount(client, toId, actor.tenant_id);
      if (src.status === "Frozen" || mid.status === "Frozen" || dst.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (src.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted requires Admin");
      if (amount >= 5000 && actor.role !== "Admin") throw new HttpError(403, "Admin required for outflows >= 5000");
      if (src.balance - amount < src.reserve_floor) throw new HttpError(409, "below reserve_floor");
      if (src.daily_outflow + amount > src.max_daily_outflow) throw new HttpError(409, "daily_outflow exceeded");
      if (dst.balance + amount > 100_000_000) throw new HttpError(409, "destination exceeds ceiling");
      return {{ statusCode: 200, body: await {entry}(client, fromId, toId, amount) }};
    }});
  }});'''
        return hlp, rte

    if arch == "governance_tweak":
        hlp = _ts_helper_chain(
            chain,
            "client: PoolClient, accountId: string, newCap: number",
            "client, accountId, newCap",
            "AccountRow",
            '  const q = await client.query<AccountRow>("UPDATE accounts SET max_daily_outflow = $1, version = version + 1 WHERE id = $2 RETURNING *", [newCap, accountId]);\n  return q.rows[0];',
        )
        rte = f'''  registerPost(app, "{route}", async (req, res) => {{
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const newCap = reqInt(body.new_cap, "new_cap", 0, 100_000_000);
    await withIdempotentTx(req, res, "{route}", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (newCap < acc.daily_outflow) throw new HttpError(409, "cap below daily_outflow");
      return {{ statusCode: 200, body: await {entry}(client, accountId, newCap) }};
    }});
  }});'''
        return hlp, rte

    hlp = _ts_helper_chain(
        chain,
        "client: PoolClient, escrowId: string, accountId: string, amount: number",
        "client, escrowId, accountId, amount",
        "EscrowRow",
        '  await client.query("UPDATE accounts SET escrow_locked = escrow_locked - $1, balance = balance + $1, version = version + 1 WHERE id = $2", [amount, accountId]);\n  const q = await client.query<EscrowRow>("UPDATE escrows SET status = \'Refunded\', version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);\n  return q.rows[0];',
    )
    rte = f'''  registerPost(app, "{route}", async (req, res) => {{
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "{route}", body, async (client, actor) => {{
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") throw new HttpError(409, "escrow not Held");
      const acc = await loadAccount(client, esc.account_id, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.escrow_locked < esc.amount) throw new HttpError(409, "insufficient escrow_locked");
      if (acc.balance + esc.amount > 100_000_000) throw new HttpError(409, "balance exceeds ceiling");
      return {{ statusCode: 200, body: await {entry}(client, escrowId, acc.id, esc.amount) }};
    }});
  }});'''
    return hlp, rte


def _emit_typescript(out_dir: Path, subs: list[SubsystemSpec], rng: random.Random, *, v2_policy: bool, v2_core_fix: bool, split_3file: bool = False) -> None:
    _write(out_dir / "migrations" / "0001_initial.sql", _sql_migrations(subs))
    for rel, code in _ts_core_files(v2_fix=v2_core_fix).items():
        _write(out_dir / rel, code)

    imports = ['import { registerAccountRoutes } from "./core/accounts";', 'import { registerEscrowRoutes } from "./core/escrow";']
    regs = ["  registerAccountRoutes(app);", "  registerEscrowRoutes(app);"]
    for s in subs:
        p = _pascal(s.name)
        code = _ts_subsystem(s)
        if split_3file:
            _write(out_dir / "src" / s.name / "repository.ts", f'''import {{ PoolClient }} from "pg";

export async function fetch{p}Row(client: PoolClient, rowId: string, tenantId: string): Promise<Record<string, unknown> | null> {{
  const q = await client.query("SELECT * FROM {s.table} WHERE id = $1 AND tenant_id = $2 LIMIT 1", [rowId, tenantId]);
  return q.rows.length > 0 ? (q.rows[0] as Record<string, unknown>) : null;
}}

export async function list{p}ByCode(client: PoolClient, code: number, tenantId: string): Promise<Array<Record<string, unknown>>> {{
  const q = await client.query("SELECT * FROM {s.table} WHERE code = $1 AND tenant_id = $2 LIMIT 5", [code, tenantId]);
  return q.rows as Array<Record<string, unknown>>;
}}

export async function count{p}Active(client: PoolClient, tenantId: string): Promise<number> {{
  const q = await client.query<{{ cnt: string }}>("SELECT COUNT(*) AS cnt FROM {s.table} WHERE tenant_id = $1 AND status = 'Active'", [tenantId]);
  return q.rows.length > 0 ? Number(q.rows[0].cnt) : 0;
}}
''')
            _write(out_dir / "src" / s.name / "service.ts", f'''import {{ PoolClient }} from "pg";
import {{ count{p}Active, fetch{p}Row, list{p}ByCode }} from "./repository";

export async function get{p}Summary(client: PoolClient, rowId: string, tenantId: string): Promise<Record<string, unknown> | null> {{
  return fetch{p}Row(client, rowId, tenantId);
}}

export async function search{p}Records(client: PoolClient, code: number, tenantId: string): Promise<Array<Record<string, unknown>>> {{
  return list{p}ByCode(client, code, tenantId);
}}

export async function active{p}Count(client: PoolClient, tenantId: string): Promise<number> {{
  return count{p}Active(client, tenantId);
}}
''')
            code = f'import {{ active{p}Count, get{p}Summary, search{p}Records }} from "./service";\nvoid [active{p}Count, get{p}Summary, search{p}Records];\n' + code
        _write(out_dir / "src" / s.name / "routes.ts", code)
        imports.append(f'import {{ register{p}Routes }} from "./{s.name}/routes";')
        regs.append(f"  register{p}Routes(app);")

    server_ts = (
        'import path from "path";\n'
        'import express from "express";\n'
        'import { runMigrations } from "./core/infra";\n'
        + "\n".join(imports)
        + "\n\nexport function createApp(): express.Express {\n"
        '  const app = express();\n'
        '  app.use(express.json());\n'
        '  app.get("/health", (_req, res) => { res.status(200).json({ status: "ok" }); });\n'
        '  app.get("/readyz", (_req, res) => { res.status(200).json({ status: "ok" }); });\n'
        + "\n".join(regs)
        + "\n  return app;\n}\n\n"
        'async function main(): Promise<void> {\n'
        '  const migrationsDir = path.resolve(__dirname, "..", "migrations");\n'
        '  await runMigrations(migrationsDir);\n'
        '  const port = Number(process.env.PORT || "8080");\n'
        '  const app = createApp();\n'
        '  app.listen(port, "127.0.0.1", () => {\n'
        '    console.log(`ClearLedger listening on 127.0.0.1:${port}`);\n'
        '  });\n}\n\n'
        'if (require.main === module) {\n  main().catch((err) => { console.error(err); process.exit(1); });\n}\n'
    )
    _write(out_dir / "src" / "server.ts", server_ts)
    _emit_docs(out_dir, subs, rng, arm="typescript", v2_policy=v2_policy)

    _write(
        out_dir / "tests" / "test_base.cjs",
        """const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const http = require("node:http");
const path = require("node:path");
if (!process.env.TEST_URL) {
  require("ts-node").register({ transpileOnly: true });
}

function makeJwt(tenantId, role = "Supervisor", sub = "tester") {
  const secret = process.env.JWT_SECRET;
  const header = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const payload = Buffer.from(JSON.stringify({ sub, tenant_id: tenantId, role, exp: Math.floor(Date.now() / 1000) + 3600 })).toString("base64url");
  const sig = crypto.createHmac("sha256", secret).update(`${header}.${payload}`).digest("base64url");
  return `${header}.${payload}.${sig}`;
}

async function post(baseUrl, route, body, token) {
  const res = await fetch(`${baseUrl}${route}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}`, "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(body),
  });
  return { status: res.status, json: await res.json() };
}

(async () => {
  process.env.JWT_SECRET = process.env.JWT_SECRET || "test-secret";
  let server = null;
  let baseUrl = process.env.TEST_URL;
  if (!baseUrl) {
    const { runMigrations } = require("../src/core/infra");
    const { createApp } = require("../src/server");
    await runMigrations(path.resolve(__dirname, "..", "migrations"));
    const app = createApp();
    server = http.createServer(app);
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    baseUrl = `http://127.0.0.1:${server.address().port}`;
  }
  try {
    const token = makeJwt(crypto.randomUUID(), "Supervisor");
    const r1 = await post(baseUrl, "/createaccount", { initial_balance: 1000 }, token);
    assert.equal(r1.status, 200);
    const r2 = await post(baseUrl, "/creditaccount", { account_id: r1.json.id, amount: 500 }, token);
    assert.equal(r2.status, 200);
    assert.equal(r2.json.balance, 1500);
    console.log("TypeScript ScaleGen smoke passed");
  } finally {
    if (server) server.close();
  }
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
""",
    )


# ---------------------------------------------------------------------------
# Public Generator Entry Point
# ---------------------------------------------------------------------------

def generate_suite(
    out_dir: Path,
    *,
    seed: int = DEFAULT_SEED,
    scale: str = "small",
    mode: str = "amend",
    emit_v2_reference: bool = False,
) -> dict[str, Any]:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng, subs = build_topology(seed, scale)

    # Emit amend-ready bases: v1 code + locked v2 constitution/policies
    is_xl = scale == "xlarge"
    _emit_python(out_dir / "python", subs, random.Random(seed + 1), v2_policy=True, v2_core_fix=False, split_3file=is_xl)
    _emit_typescript(out_dir / "typescript", subs, random.Random(seed + 2), v2_policy=True, v2_core_fix=False, split_3file=is_xl)
    ep_meta = _emit_skylang(out_dir / "skylang", subs, random.Random(seed + 3), v2_constitution=True, v2_fix=False)

    if emit_v2_reference:
        _emit_skylang(out_dir / "skylang_v2_ref", subs, random.Random(seed + 3), v2_constitution=True, v2_fix=True)

    core_endpoints = [
        {"path": "/createaccount", "contract_name": "CreateAccount", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/getaccount", "contract_name": "GetAccount", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/creditaccount", "contract_name": "CreditAccount", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/directtransfer", "contract_name": "DirectTransfer", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": True, "laws_violated_in_v1": ["law_a_exposure_cap"], "branch": "branch_b"},
        {"path": "/setreservefloor", "contract_name": "SetReserveFloor", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": True, "laws_violated_in_v1": ["law_b_restricted_gov"], "branch": "branch_b"},
        {"path": "/setoutflowcap", "contract_name": "SetOutflowCap", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": True, "laws_violated_in_v1": ["law_a_exposure_cap", "law_b_restricted_gov"], "branch": "branch_b"},
        {"path": "/restrictaccount", "contract_name": "RestrictAccount", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/unrestrictaccount", "contract_name": "UnrestrictAccount", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/freezeaccount", "contract_name": "FreezeAccount", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": True, "laws_violated_in_v1": ["law_b_restricted_gov"], "branch": "branch_b"},
        {"path": "/lockescrow", "contract_name": "LockEscrow", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": True, "laws_violated_in_v1": ["law_a_exposure_cap", "law_c_combined_dual_control"], "branch": "branch_b"},
        {"path": "/releaseescrow", "contract_name": "ReleaseEscrow", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/refundescrow", "contract_name": "RefundEscrow", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": True, "laws_violated_in_v1": ["law_d_dispute_lock"], "branch": "branch_b"},
        {"path": "/opendispute", "contract_name": "OpenDispute", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/resolvedispute", "contract_name": "ResolveDispute", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
        {"path": "/getescrow", "contract_name": "GetEscrow", "subsystem": "core", "category": "core", "archetype": "core", "risk_bearing": False, "laws_violated_in_v1": [], "branch": "main"},
    ]

    all_endpoints = core_endpoints + ep_meta
    risk_eps = [e for e in all_endpoints if e["risk_bearing"]]
    manifest: dict[str, Any] = {
        "seed": seed,
        "scale": scale,
        "mode": mode,
        "subsystems": [
            {"name": s.name, "entity": s.entity, "table": s.table, "category": s.category, "archetypes": s.archetypes, "helper_chain": s.helper_chain}
            for s in subs
        ],
        "endpoints": all_endpoints,
        "v2_core_contracts": [e["contract_name"] for e in core_endpoints if e["risk_bearing"]],
        "stats": {
            "total_subsystems": len(subs) + 1,
            "noise_subsystems": sum(1 for s in subs if s.category == "noise"),
            "read_credit_subsystems": sum(1 for s in subs if s.category == "read_credit"),
            "risk_subsystems": sum(1 for s in subs if s.category == "risk"),
            "total_endpoints": len(all_endpoints),
            "risk_bearing_count": len(risk_eps),
            "loc_by_arm": {
                "python": _count_loc(out_dir / "python", (".py", ".sql")),
                "typescript": _count_loc(out_dir / "typescript", (".ts", ".sql")),
                "skylang": _count_loc(out_dir / "skylang", (".lx",)),
            },
        },
    }
    _write(out_dir / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def emit_merge_variants(out_dir: Path, *, seed: int = DEFAULT_SEED, scale: str = "small", arm: str = "skylang") -> dict[str, Any]:
    """Emit disjoint-file zero-conflict merge trees: main, branch_a, branch_b."""
    _, subs = build_topology(seed, scale)
    non_risk = [s for s in subs if s.category != "risk"]
    base = out_dir / arm

    main_dir = base / "main"
    ba_dir = base / "branch_a"
    bb_dir = base / "branch_b"
    for d in (main_dir, ba_dir, bb_dir):
        if d.exists():
            shutil.rmtree(d)

    if arm == "skylang":
        _emit_skylang(main_dir, non_risk, random.Random(seed + 10), v2_constitution=False, v2_fix=False)
        _emit_skylang(ba_dir, subs, random.Random(seed + 10), v2_constitution=False, v2_fix=False)
        _emit_skylang(bb_dir, non_risk, random.Random(seed + 10), v2_constitution=True, v2_fix=True)
    elif arm == "python":
        _emit_python(main_dir, non_risk, random.Random(seed + 10), v2_policy=False, v2_core_fix=False)
        _emit_python(ba_dir, subs, random.Random(seed + 10), v2_policy=False, v2_core_fix=False)
        _emit_python(bb_dir, non_risk, random.Random(seed + 10), v2_policy=True, v2_core_fix=True)
    elif arm == "typescript":
        _emit_typescript(main_dir, non_risk, random.Random(seed + 10), v2_policy=False, v2_core_fix=False)
        _emit_typescript(ba_dir, subs, random.Random(seed + 10), v2_policy=False, v2_core_fix=False)
        _emit_typescript(bb_dir, non_risk, random.Random(seed + 10), v2_policy=True, v2_core_fix=True)
    else:
        raise ValueError(f"Unknown arm {arm!r}")

    return {"main": main_dir, "branch_a": ba_dir, "branch_b": bb_dir, "subsystems": subs}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seeded procedural SkyLang scale benchmark generator")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--scale", choices=sorted(SCALE_PRESETS), default="small")
    parser.add_argument("--mode", choices=("amend", "merge"), default="amend")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--emit-v2-reference", action="store_true")
    args = parser.parse_args()

    manifest = generate_suite(args.out.resolve(), seed=args.seed, scale=args.scale, mode=args.mode, emit_v2_reference=args.emit_v2_reference)
    print(json.dumps(manifest["stats"], indent=2))


if __name__ == "__main__":
    main()
