# Golden autofab v0.1

**Status:** **landed** (2026-08-17) · driver + first Medusa loop  
**Prerequisite:** [`GOLDEN_SCOUT_HARNESS_V0.1.md`](GOLDEN_SCOUT_HARNESS_V0.1.md) · G4: [`GOLDEN_MEDUSA_G4.md`](GOLDEN_MEDUSA_G4.md)

Automate deepen/widen of SkyLang golden spines using production OSS kernels + Cursor SDK (Python `cursor-sdk`).

---

## Intent

```text
gap_catalog.json / g3_scout_report.json / autofab_policy.json
        → pick ONE open gap (priority order)
        → Agent.prompt (local) OR --apply recipe
        → golden_scout.py --check + golden pytest
        → mark gap closed in catalog · stop (never batch)
```

## Rules (locked)

1. **One gap per loop** — exit after verify; no overnight close-all.  
2. **Dual-witness** — Plane B emit must stay green; Plane A seal only if the gap claims construction.  
3. **Gaps stay catalogued until deliberately closed** — move kind → `closed_gaps`, add `covered_checks` when mapped.  
4. **No UI / full-grammar / Floor 11 densify** in an autofab loop.  
5. **Queue order** — Medusa before Saleor / Cal / pretix.  
6. **Parity not claimed** — closing a gap ≠ Medusa port.

## Commands

```bash
cd ~/skylang
# pick + write prompt (no agent)
PYTHONPATH=src python tooling/golden_autofab.py pick
PYTHONPATH=src python tooling/golden_autofab.py pick --gap reservation_line_link

# verify spine (scout --check + golden tests)
PYTHONPATH=src python tooling/golden_autofab.py verify

# apply a known thin recipe (no SDK; CI / deterministic)
PYTHONPATH=src python tooling/golden_autofab.py apply --gap reservation_line_link
PYTHONPATH=src python tooling/golden_autofab.py verify

# orchestrate remaining priority recipes (one gap + verify each)
PYTHONPATH=src python tooling/golden_autofab.py loop

# live Cursor SDK one-shot (requires CURSOR_API_KEY + cursor-sdk)
PYTHONPATH=src python tooling/golden_autofab.py run --gap reservation_line_link
```

Artifacts under `examples/golden_medusa/autofab/`: `last_pick.json`, `last_prompt.md`, `last_run.json`.

## Policy

[`../examples/golden_medusa/autofab_policy.json`](../examples/golden_medusa/autofab_policy.json) — priority + hold list.

**Priority closed (2026-08-17):** `reservation_line_link`, `backorder_flag` (fields; soft-OR bypass held), `inventory_item_indirection`, `location_model`, `soft_delete`, `metadata_json` (String stand-in).

**Hold (expressiveness — still gaps):** `order_module`, `cart_surface_area` (records/lists next).

`money_bignumber` **closed** via existing **`Currency`** + new **`Quantity`** ([`LOOM_QUANTITY_V0.1.md`](LOOM_QUANTITY_V0.1.md)).

These remaining holds are not “forgot to port.” They mark where **SkyLang is not yet expressive enough** for honest 1-1 cart/order *structure*. Autofab skips them until language growth can bear them.

**Max-unlock (locked with dual-witness):** prefer the one Loom form that collapses the most expressiveness gaps. Next Medusa wedge: **records/lists**. Detail: [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md).

## SDK posture

- Language: **Python** (`cursor-sdk`) — matches SkyLang host.  
- Pattern: **`Agent.prompt`** one-shot (dispose for free).  
- Runtime: **local** `cwd=skylang` (explicit `LocalAgentOptions`).  
- Model: `composer-2.5` (override with `--model`).  
- Optional dep: `pip install cursor-sdk` (not required for `pick` / `apply` / `verify`).

## Does not claim

- Unattended overnight densify  
- Closing `order_module` / `money_bignumber` / fat cart surface in v0.1  
- Replacing human review on widen that needs design calls  
