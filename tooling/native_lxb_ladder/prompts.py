"""Prompt templates for native LXB ladder worker / checker agents."""

from __future__ import annotations

from typing import Any


def _is_peel(sprint: dict[str, Any]) -> bool:
    kind = str(sprint.get("kind") or "").lower()
    sid = str(sprint.get("id") or "")
    return kind == "peel" or sid.startswith("P2")


def _is_tcb_mvp(sprint: dict[str, Any]) -> bool:
    kind = str(sprint.get("kind") or "").lower()
    return kind in ("tcb_mvp", "mouth")


def _is_floor11(sprint: dict[str, Any]) -> bool:
    kind = str(sprint.get("kind") or "").lower()
    sid = str(sprint.get("id") or "")
    return kind == "floor11" or sid.startswith("F11")


def _is_forge(sprint: dict[str, Any]) -> bool:
    kind = str(sprint.get("kind") or "").lower()
    sid = str(sprint.get("id") or "")
    return kind == "forge" or sid.startswith("Z")


def worker_prompt(
    sprint: dict[str, Any], *, attempt: int, max_attempts: int, prior_gate: str
) -> str:
    prior = ""
    if prior_gate:
        prior = (
            f"\n## Prior gate failure (attempt {attempt - 1})\n```\n"
            f"{prior_gate[:6000]}\n```\nFix this; do not repeat the same mistake.\n"
        )

    if _is_tcb_mvp(sprint):
        return _worker_tcb_mvp(
            sprint, attempt=attempt, max_attempts=max_attempts, prior=prior
        )
    if _is_floor11(sprint):
        return _worker_floor11(
            sprint, attempt=attempt, max_attempts=max_attempts, prior=prior
        )
    if _is_forge(sprint):
        return _worker_forge(
            sprint, attempt=attempt, max_attempts=max_attempts, prior=prior
        )
    if _is_peel(sprint):
        return _worker_peel(sprint, attempt=attempt, max_attempts=max_attempts, prior=prior)
    return _worker_native(sprint, attempt=attempt, max_attempts=max_attempts, prior=prior)


def _worker_tcb_mvp(
    sprint: dict[str, Any], *, attempt: int, max_attempts: int, prior: str
) -> str:
    gate = sprint.get("gate_tests") or [sprint["test"]]
    gate_list = "\n".join(f"   - `{t}`" for t in gate)
    return f"""You are the SkyLang **TCB MVP** worker agent on the build host.
Repo: ~/skylang (active SkyLang plane — deterministic TCB; never conflate with LLM or external ML runtimes).

Read `docs/TCB_MVP.md` first. Product TCB is Loom → Forge → Clay → machine.
LXB and Z3 are **host scaffolds**. Truth is **by construction** (E3).
This tranche is **not** Phase 9 form-densify and **not** a replica of host Lark / Z3 / LXBVM.

## Sprint
- id: {sprint["id"]}
- rung: {sprint["rung"]}
- kind: tcb_mvp
- title: {sprint["title"]}
- attempt: {attempt} / {max_attempts}

## Goal
{sprint["goal"]}

## Deliverables (required)
1. Implement the Mouth rung in Clay (`bootstrap/y0/`, especially `y0_elf_gen.ly` / parse / lower) and thin host oracles only as oracles.
2. Add pytest `{sprint["test"]}` (create or extend the named test module).
3. Mechanical gate must pass:
{gate_list}
4. Update `docs/TCB_MVP.md` (rung status), `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`, `DEVLOG.md`, and `tooling/native_lxb_ladder/README.md` — mark this rung landed with honesty bounds. Do **not** claim TCB MVP witnessed from this rung alone.
5. Run locally: `pytest -q` on the gate tests above. Local host: smokes only; elf_gen VM is slow — cache ELFs.

## Out of scope
{sprint["out_of_scope"]}
- Do **not** invent Floor 11 / Forge form densify. Grow a form only if this sealed fixture cannot be said without it.
- Do **not** put `import z3` or Python LXBVM on the product witness path.
- Do **not** treat N3-complete LXB AOT-in-Y, full `language_x.lark`, or Studio as the MVP.
- Stay strictly within this repository.
- Prefer reversible thin choices under the M6g-B thin lock (Call0–3 / ≤3 locals).
- Heavy AOT builds: use a configured remote aarch64 builder (`skylang_flex_run.sh`) rather than a small local host.
{prior}
When finished, end with a short summary of files changed and the pytest result.
"""


def _worker_native(
    sprint: dict[str, Any], *, attempt: int, max_attempts: int, prior: str
) -> str:
    return f"""You are the SkyLang **native LXB** worker agent on the build host.
Repo: ~/skylang (active SkyLang plane — deterministic TCB; never conflate with LLM or external ML runtimes).

## Sprint
- id: {sprint["id"]}
- rung: {sprint["rung"]}
- title: {sprint["title"]}
- attempt: {attempt} / {max_attempts}

## Goal
{sprint["goal"]}

## Deliverables (required)
1. Implement the AOT/runtime changes needed for this rung in `src/language_x/vm/aot_compiler.py` (and thin helpers if needed).
2. Add pytest `{sprint["test"]}` in `tests/test_wedge_native_aot.py` that matches Python `VirtualMachine` behavior for the declared tiny fixture.
3. Keep prior native wedges green (`tests/test_wedge_native_aot.py` existing tests + earlier N1* if present).
4. Update `docs/NATIVE_CLOSED_LOOP_SCOUT.md`, `DEVLOG.md`, and brief ROADMAP/AGENTS notes — mark the rung landed with honesty bounds.
5. Run locally: `pytest -q {sprint["test"]}` and `pytest -q tests/test_wedge_native_aot.py`.

## Out of scope
{sprint["out_of_scope"]}
- Do **not** claim full closed-loop driver native, zero-Python, or Floor 11 complete.
- Stay strictly within this repository.
- Prefer reversible thin choices. Read `docs/NATIVE_CLOSED_LOOP_SCOUT.md` first.
{prior}
When finished, end with a short summary of files changed and the pytest result.
"""


def _worker_peel(
    sprint: dict[str, Any], *, attempt: int, max_attempts: int, prior: str
) -> str:
    gate = sprint.get("gate_tests") or [sprint["test"]]
    gate_list = "\n".join(f"   - `{t}`" for t in gate)
    return f"""You are the SkyLang **Phase 2 host-peel** worker agent on the build host.
Repo: ~/skylang (active SkyLang plane — deterministic TCB; never conflate with LLM or external ML runtimes).

## Sprint
- id: {sprint["id"]}
- rung: {sprint["rung"]}
- kind: peel
- title: {sprint["title"]}
- attempt: {attempt} / {max_attempts}

## Goal
{sprint["goal"]}

## Deliverables (required)
1. Implement the peel (tooling / bootstrap / thin public API / docs) — **not** a new native AOT opcode wedge unless the goal explicitly requires it.
2. Add pytest `{sprint["test"]}` (create the test module if missing).
3. Mechanical gate must pass:
{gate_list}
4. Update `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`, `docs/NATIVE_CLOSED_LOOP_SCOUT.md` (brief), `DEVLOG.md`, and `tooling/native_lxb_ladder/README.md` — mark this peel landed with honesty bounds.
5. Run locally: `pytest -q` on the gate tests above.

## Out of scope
{sprint["out_of_scope"]}
- Do **not** claim zero-Python, host retirement, full Loom-in-Y, or Forge-in-Y.
- Do **not** silently rebuild heavy frozen artifacts inside ordinary pytest (fail-closed freshness is OK; rebuild belongs in tooling/CI).
- Stay strictly within this repository.
- Prefer reversible thin choices. Read `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md` Phase 2 first.
{prior}
When finished, end with a short summary of files changed and the pytest result.
"""


def _worker_floor11(
    sprint: dict[str, Any], *, attempt: int, max_attempts: int, prior: str
) -> str:
    gate = sprint.get("gate_tests") or [sprint["test"]]
    gate_list = "\n".join(f"   - `{t}`" for t in gate)
    return f"""You are the SkyLang **Phase 3 Floor 11** worker agent on the build host.
Repo: ~/skylang (active SkyLang plane — deterministic TCB; never conflate with LLM or external ML runtimes).

## Sprint
- id: {sprint["id"]}
- rung: {sprint["rung"]}
- kind: floor11
- title: {sprint["title"]}
- attempt: {attempt} / {max_attempts}

## Goal
{sprint["goal"]}

## Deliverables (required)
1. Grow / deepen LX-in-Y in `bootstrap/y0/lx_parser.ly` (+ thin host helpers in tests only if needed). Stay under M6g-B thin lock (Call0–3 / ≤3 locals/params).
2. Add wedge fixtures under `bootstrap/y0/` as needed and pytest `{sprint["test"]}` in `tests/test_lx_in_y_self_host.py` (extend that module).
3. Keep prior Floor 11 tests green (`tests/test_lx_in_y_self_host.py` full file).
4. Mechanical gate must pass:
{gate_list}
5. Update `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`, `docs/BOOTSTRAP_PROGRESS_M6.md` (Floor 11 honesty), `DEVLOG.md`, and `tooling/native_lxb_ladder/README.md` — mark this rung landed with honesty bounds.
6. Run locally: `pytest -q tests/test_lx_in_y_self_host.py`.

## Out of scope
{sprint["out_of_scope"]}
- Do **not** claim full `language_x.lark`, full Loom-in-Y, Forge-in-Y, zero-Python, or host retirement.
- Do **not** expand guarantee vocabulary / NL→Loom.
- Stay strictly within this repository.
- Prefer reversible thin choices. Read `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md` Phase 3 and existing `lx_parser.ly` header first.
{prior}
When finished, end with a short summary of files changed and the pytest result.
"""


def _worker_forge(
    sprint: dict[str, Any], *, attempt: int, max_attempts: int, prior: str
) -> str:
    gate = sprint.get("gate_tests") or [sprint["test"]]
    gate_list = "\n".join(f"   - `{t}`" for t in gate)
    return f"""You are the SkyLang **Phase 4 Forge-in-Y** worker agent on the build host.
Repo: ~/skylang (active SkyLang plane — deterministic TCB; never conflate with LLM or external ML runtimes).

## Sprint
- id: {sprint["id"]}
- rung: {sprint["rung"]}
- kind: forge
- title: {sprint["title"]}
- attempt: {attempt} / {max_attempts}

## Goal
{sprint["goal"]}

## Deliverables (required)
1. Grow thin Forge-in-Y in `bootstrap/y0/z_lower.ly` and/or `bootstrap/y0/z_parse.ly` (+ fixtures under `bootstrap/y0/`). Stay under M6g-B thin lock (Call0–3 / ≤3 locals/params).
2. Add pytest `{sprint["test"]}` in `tests/test_z_in_y_self_host.py` (extend that module).
3. Keep prior Forge tests green (`tests/test_z_in_y_self_host.py` full file).
4. Mechanical gate must pass:
{gate_list}
5. Update `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`, `docs/BOOTSTRAP_PROGRESS_M6.md`, `DEVLOG.md`, and `tooling/native_lxb_ladder/README.md` — mark this rung landed with honesty bounds.
6. Run locally: `pytest -q tests/test_z_in_y_self_host.py`.

## Out of scope
{sprint["out_of_scope"]}
- Do **not** claim full `language_z.lark`, self-hosted Forge, zero-Python, or CompCert.
- Do **not** rewrite `lx_parser.ly` / Floor 11 in this sprint.
- Stay strictly within this repository.
- Prefer reversible thin choices. Read `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md` Phase 4 / Phase 6 and existing `z_lower.ly` header first.
{prior}
When finished, end with a short summary of files changed and the pytest result.
"""


def checker_prompt(
    sprint: dict[str, Any], *, gate_log: str, worker_summary: str
) -> str:
    if _is_tcb_mvp(sprint):
        honesty = (
            "Honesty: docs must not claim TCB MVP witnessed, full Loom grammar, "
            "Z3-in-Y, LXBVM-as-product, CompCert, or Phase 9 densify from this rung alone. "
            "H-ret2 / N3 / Floor 11 fingerprint ≠ TCB MVP."
        )
        intent = (
            "Test path exists and matches TCB MVP Mouth intent (Clay→ELF eval 42, "
            "Clay text on the path, Forge feeding compile, Loom driving the triad, "
            "or MVP install without Studio) — not a Floor 11 fingerprint densify "
            "and not a Y replica of N3-complete LXB AOT."
        )
    elif _is_floor11(sprint):
        honesty = (
            "Honesty: docs must not claim full language_x.lark / full Loom-in-Y / "
            "Forge-in-Y / zero-Python / host retirement from this rung alone."
        )
        intent = (
            "Test path exists and matches Floor 11 intent (structural join, sealed "
            "LX→Y IR slice, or thin emit bridge) — not a fingerprint-only regression claim "
            "if the sprint asked for structural/parse/emit progress."
        )
    elif _is_forge(sprint):
        honesty = (
            "Honesty: docs must not claim full language_z.lark / self-hosted Forge / "
            "zero-Python / CompCert from this rung alone."
        )
        intent = (
            "Test path exists and matches Forge-in-Y intent (sealed Z subset, planted-IR "
            "or Z-text parse differential vs host) — not a native AOT opcode wedge."
        )
    elif _is_peel(sprint):
        honesty = (
            "Honesty: docs may mark this sealed peel / H-ret rung landed, but must not "
            "claim a zero-Python full toolchain, CompCert, full Loom-in-Y, or throwing "
            "away Python for Loom parse/prove from this peel alone."
        )
        intent = (
            "Test path exists and matches the peel intent (freshness/attach/encoding "
            "or sealed C-kernel run of a declared fixture — not a fake native AOT claim "
            "and not arbitrary unpublished programs)."
        )
    else:
        honesty = (
            "Honesty: docs must not claim full C1-on-native / zero-Python / Floor 11 complete."
        )
        intent = (
            "Test path exists and matches the sprint intent (tiny fixture, not full driver)."
        )

    return f"""You are the SkyLang native LXB **checker** agent (review only — do not implement large features).

## Sprint under review
- id: {sprint["id"]}
- rung: {sprint["rung"]}
- title: {sprint["title"]}
- expected test: `{sprint["test"]}`

## Mechanical gate log (authoritative)
```
{gate_log[:8000]}
```

## Worker summary
```
{worker_summary[:4000]}
```

## Check
1. Confirm the mechanical gate passed. If gate failed → FAIL.
2. {honesty}
3. {intent}
4. Deterministic TCB only (no LLM or external runtime conflation).
5. Out of scope items were not silently claimed as done.

## Output (mandatory)
End your final message with exactly one of these lines alone:
CHECKER: PASS
or
CHECKER: FAIL
If FAIL, one short paragraph above explaining why.
"""
