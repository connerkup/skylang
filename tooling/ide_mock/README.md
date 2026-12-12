# Design-Space Navigator (IDE mock notes)

Language X v0.1 assumes a projectional IDE with three panels.

## Left — Language X Editor

- High-density `.lx` buffer
- Inline DoF markers (`H` contribution per node)
- Live invariant obligation list from the Z3 verification pass

## Middle — Design-Space Navigator

- Runs an in-memory simulation of contracts against sample stores
- When UI DoF > 0 (e.g. missing `layout`), renders a **Branch Carousel** of
  parametric visual variants
- Selecting a variant injects an explicit constraint into the `.lx` source
  (e.g. `layout: ResponsiveCard`), reducing \(H\) toward zero

## Right — Target Code & AST Inspector

- Shows emitted SQL / TypeScript / Terraform side-by-side
- Clicking an emitted line highlights the originating intent block
- Graph IR node/edge inspector for entities, stores, streams, contracts, views

## v0.1 tooling status

This directory is documentation-only. The compiler CLI already produces the
artifacts the right panel would display (`compile_report.json`, `graph_ir.json`,
`emit_*.sql|ts|tf`).
