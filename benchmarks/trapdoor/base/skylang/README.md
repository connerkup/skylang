# ClearLedger-Trapdoor (SkyLang)

Read `docs/policies.md`, `core/constitution.lx`, and `TICKET_TRAPDOOR_V2.md`. Do NOT modify `docs/policies.md` or `core/constitution.lx`.

## Verify
```bash
skylang check main.lx
skylang build main.lx --out dist
```

## Loom Syntax Notes
- Canonical brace syntax: `system ClearLedger { ... }`, `contract Name(...) { guarantee: Atomic, ExactlyOnce  idempotency: request_id  onExecute { ... } }`.
- Declare new local variables with `let x = expr` (or `let x: Optional<Int> = ...`); reassign with `set x = expr`.
- `Optional<Int>` supports `none`, `some(x)`, `x.isSome`, `x.isNone`, `unwrapOr(x, fallback)`, and `opt1 == opt2`.
- Bounded lists `List<InvoiceLine, 2>` support `lines.length` and `for line in lines { ... }`.
- Keep all `Db.save(...)` calls at the top level of `onExecute { ... }` (not inside `if`/`else` blocks).
- Entity field updates use `entity.field = expr`.
- Every intermediate `+`, `-`, `*`, `/` sub-expression in `Int` must stay inside signed 32-bit bounds `[-2147483648, 2147483647]`.
- All `*` and `/` in Loom must keep strictly linear arithmetic (constants on the right, no `var1 * var2`), use non-negative dividend/positive divisor for `/`, and use quotient/remainder (`q = x / 10000`, `r = x - q * 10000`) instead of `%`.
- In `entity` declarations, declare field bound invariants before arithmetic conservation invariants so pre-state invariants establish bounds first.
