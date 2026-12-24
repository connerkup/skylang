# Agent JSON Repair Loop & `skylang mcp`

SkyLang attaches a standardized `skylang.repair.v1` object under `"repair"` on machine-readable CLI outputs (`check --json`, `compile --json`, `build --json`, `collapse --json`, `collapse --plan --json`, and `merge`) without altering existing top-level keys.

## `skylang.repair.v1` Schema

```json
{
  "schema": "skylang.repair.v1",
  "ok": false,
  "action_required": "discharge_proof_obligations",
  "items": [
    {
      "code": "LXV001",
      "stage": "verify",
      "severity": "error",
      "file": "main.lx",
      "span": { "line": 12, "column": 12, "end_line": 12, "end_column": 20 },
      "system": "Vault",
      "contract": "Withdraw",
      "entity": "Account",
      "invariant": "NonNeg",
      "symbol": "Withdraw:Account.NonNeg",
      "status": "sat",
      "message": "Obligation failed in Withdraw [Account.NonNeg] (status=sat)",
      "hint": "Add a precondition `ensure` guard...",
      "counterexample": { "acc_balance_pre": "0", "param_amt": "1" },
      "unsat_core": [],
      "witness": {}
    }
  ]
}
```

### `action_required` Values

- `none`: all checks passed.
- `fix_parse_or_syntax`: parse, import, duplicate-symbol, or lowering error (`LXP001`, `LXS001`, `LXR001`).
- `resolve_dof_conflict`: overspecified `DoF = 0` scope (`LXV002`) with parsed `unsat_core` array.
- `discharge_proof_obligations`: failed Z3/E3 invariant, policy, transition, overflow, or Forge obligation (`LXV001`, `LZF001`, `LXV003`).
- `collapse_open_dof`: `skylang build` halted on `dof: open` or unrealized `abstract contract` (`LXD002`).
- `fix_refinement`: `--refines` or collapse refinement mismatch (`LXD001`).
- `fix_migration_lock`: unsafe lockfile migration (`LXM001`).
- `resolve_semantic_merge`: `WorldDiff` three-way conflict (`LXW008`, `LXW00x`).

## Zero-Dependency MCP Server (`skylang mcp`)

Start the deterministic, zero-LLM stdio MCP guardrail server:

```bash
skylang mcp --root /path/to/workspace
```

Flags:

- `--root <dir>`: confines every tool path argument to `<dir>` (rejecting path traversal and NUL bytes).
- `--no-z3`: defaults `skylang_check` to the constructive E3 kernel without Z3.

Framing: automatically detects both standard MCP newline-delimited JSON (`ndjson`) and `Content-Length:` headers, replying in the same format.

Tools:

| Tool | Purpose |
|---|---|
| `skylang_check` | Verify `.lx` file or project (plus optional `refines`) and return `repair` payload |
| `skylang_collapse` | Plan (`plan_only: true`) or collapse open-DoF specs with `repair` payload |
| `skylang_world_diff` | Compare two `.lx` revisions or diff against `skylang.lock.json` |
| `skylang_merge` | Three-way `WorldDiff` composition with `repair` payload |
