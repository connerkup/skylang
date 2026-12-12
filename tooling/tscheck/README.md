# TypeScript emission type-check harness

`tests/test_typescript_typecheck.py` writes emitted routers and dispatchers into
`generated/` and runs the real TypeScript compiler against them, with genuine
`express` and `knex` typings installed.

This catches emission defects that substring assertions cannot: duplicate
module-scope declarations, unresolved bindings, and invalid query-builder calls.

```bash
cd tooling/tscheck && npm install
cd ../.. && python -m pytest tests/test_typescript_typecheck.py -q
```

The tests skip automatically when `node_modules/` is absent, so the default
suite stays runnable without a Node toolchain.

`infrastructure.ts` is a craftsman-owned stub. Language X binds to it and never
generates connection wiring.
