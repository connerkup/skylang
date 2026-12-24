# SkyLang `v1.7.0` Release Notes

SkyLang `v1.7.0` hardens Loom for real-world full-stack applications based on end-to-end stress testing across five production and open-source schemas (`launchfizz_core`, `vesperspatial_core`, `documenso/documenso`, `calcom/cal.com`, and `dubinc/dub`), followed by live PostgreSQL 16 + Express + polyglot fabric + browser-store dogfooding.

## Highlights

1. **Verified Screen Numeric Support (`#120`)**
   - Added `Quantity`, `Currency`, `Optional<Quantity>`, and `Optional<Currency>` to verified screen state, `scoped state`, and `mirrors Entity.field`.
   - Propagated expected `Currency(CODE)` type arguments onto `Decimal` literals and widened `some(expr)` for compatible optional values.

2. **Workflow Projections, FK Grouping, and Partial Unique SQL (`#121`)**
   - Extended workflow `call` argument resolution to project fields from `principals` and `entities`, allowing FK `Ref<Entity>` / `Optional<Ref<Entity>>` values to satisfy `UUID` / `Optional<UUID>` parameters.
   - Registered entities before validating `record` fields (keeping collision checks intact) and allowed `Db.group` over `ref<Entity>` foreign keys with `key: UUID` / `Optional<UUID>` / `ref<Entity>`.
   - Enabled the `row.` qualifier (`row.<field>`, `row.<field>.isNone`, `row.<field>.isSome`) strictly in partial unique index SQL emission while keeping entity `CHECK` constraints strict.

3. **Cursor Pagination up to `Page<E, 100>` (`#122`)**
   - Added `MAX_PAGE_LEN = 100` while retaining `MAX_BOUNDED_LIST_LEN = 32` for `List<E, N>` and `Map<K, V, N>`.
   - Used O(1) symbolic-length Z3 allocation for large `Page<E, N>` queries when elements are not indexed, quantified, or iterated, preserving witness-row RLS proofs and falling back to full element allocation when `forall`, `ArrayAccess`, or `for` inspects elements.

4. **Workflow Endpoint JWT Principal Hardening (`#123`)**
   - Fixed a P0 security gap found during live PostgreSQL 16 + Express dogfooding where `POST /api/workflows/<slug>` skipped JWT principal authentication and accepted spoofed `body.requester`.
   - Workflows with a `principal` parameter now mount `requirePrincipalMiddleware`, overwrite `wfInput[principal]` from verified JWT claims (`SKYLANG_PRINCIPAL_LOCAL`), and emit `<Workflow>WorkflowClientInput = Omit<<Workflow>WorkflowInput, "<principal>">` in `client.ts`.

## Operational Notes

- **TypeScript fabric runtime:** Run TypeScript-fabric services from the compiled `dist/` build (`npm run build && npm start`, which executes `tsc && tsc -p tsconfig.fabrics.json`) rather than running uncompiled `.ts` sources directly with `tsx`, because `_invokeTypeScriptFabric` resolves compiled `fabrics/<Name>/<file>.js` relative to `dist/`.
- **Release status:** Epic `#12` (Fabric-First sprint) is now closed. The `v1.7.0` git tag remains held until maintainer-only issue `#73` (PyPI Trusted Publisher and registry tokens) is configured.
