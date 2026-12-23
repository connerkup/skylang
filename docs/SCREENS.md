# Verified Loom screens

A Loom screen describes the state and events behind a browser UI. A `stitch`
declares the typed actions the renderer can dispatch. A `screen Name via Stitch`
owns state, derived values, invariants, and handlers for those actions. A
handler can refuse an event with `ensure ... else reject("CODE")` or `send` a
declared contract or query. The completion arrives in `on accept` or `on reject`.
Keep request flags and server reject codes in screen state so the rendering can
reflect the same rules the verifier checks.

## Build a screen

Run from the repository root with the SkyLang CLI installed.

```sh
skylang check tests/fixtures/screens/payout_console.lx
skylang build tests/fixtures/screens/payout_console.lx --out generated
```

The build emits `ui_ir.json` with screen declarations, routes, proof status,
diagnostics, and preconditions checked by the server. Use `skylang check --out generated`
to emit the UI IR during a check. UI IR is separate from Contract IR.

The generated `screens/<Name>.ts` core has no runtime dependencies.
`createScreen(client)` gives each window its own store, including
`getState`, `derived`, `dispatch`, and `subscribe`. Dispatch commits only
after the event's guards pass. `lastRefusal` exposes a local guard failure
and a reject handler can expose the server's exact error code.
Pass `{ monitor: true }` to check invariants at runtime and include the
event trace in a failure. The optional React adapter `useScreen` subscribes
to the store and exposes its state, derived values, and dispatcher.

A `route` maps each value of a screen's Enum state field to a URL hash.
`bindHistory(screen, window)` translates browser navigation into `navigate`
events and updates the URL when the screen changes routes. If a deep link
is refused, the binding tries preceding routes in declaration order.
Declare wizard routes in progression order. Put prerequisite checks and
draft resets in the Loom `on navigate` handler so links and browser Back and
Forward are subject to the same rules. The binding returns an unsubscribe function.
Pass an optional state-to-string function as the third argument to create a
history entry when a context such as the tenant changes at the same URL.

## Read verification results

The compiler uses Z3 to check the initial state and event transitions. Failed
obligations can include an event trace or counterexample.

| Code | Screen check |
| --- | --- |
| `LXU201` | A screen invariant can fail initially or after an event. |
| `LXU202` | A proof is undecided or an expression's definedness could not be established. Inspect the verification status in `ui_ir.json`. |
| `LXU203` | A send can violate a contract precondition that the screen can establish. |
| `LXU204` | A send precondition depends on server state and is checked by the server. |
| `LXU205` | A reject handler can leave a reject code unhandled or violate an invariant. |
| `LXU206` | A send can run while another request to the same target is pending. |

## Check and test the renderer

The [UIVerify PayoutRail reference](../benchmarks/uiverify/reference/skylang_console/console.lx)
is a runnable screen with a React entry point and a transport for the existing
PayoutRail service. Its [benchmark design](../benchmarks/uiverify/BENCHMARK_DESIGN.md)
describes the backend and Node prerequisites. From the reference directory,
run the following commands. The esbuild command uses the benchmark's local
Node dependencies installed in `benchmarks/uiverify`.

```sh
skylang check console.lx
skylang build console.lx --out generated
skylang check-ui main.tsx --build-dir generated
skylang check-ui . --build-dir generated --allow-file transport.ts
npx --no-install esbuild main.tsx --bundle --format=iife --jsx=automatic --outfile=dist/bundle.js
```

`check-ui` reports direct SDK imports (`LXU301`), direct network calls
(`LXU302`), and browser history mutations when the build contains a route
(`LXU303`). Aim the check at the rendering directory to scan helper files,
and allow-list the transport with `--allow-file` when it lives there. The
check recognizes source patterns. Runtime behavior still needs testing.

For renderers with conformance hooks, `skylang ui-conformance generated --bundle dist/bundle.js`
runs seeded event sequences in jsdom and compares the rendering with the
generated core. Install Node.js 20 or later and make TypeScript and jsdom
available in the app or build directory. Annotate observations with `data-lx-state` or
`data-lx-derive` and controls with `data-lx-action` and JSON `data-lx-args`.
The build's `screens/<Name>.hooks.json` lists the supported fields and actions.
See the [conformance fixture](../tests/fixtures/screens/payout_conformance.ts)
for an example. UIVerify uses its own `data-testid` observation contract and
drives the reference against PayoutRail.

| Scope | What it covers |
| --- | --- |
| Proved | Declared screen invariants, modeled send preconditions and reject paths, and single-flight for each declared send target when screen verification passes. |
| Tested | Generated core and DOM agreement for a conformance run's sampled events. UIVerify separately tests transport inputs, server-backed statuses, balances, stale responses, and browser history. |
| Free | Layout, styling, component structure, and behavior outside the declarations and observations. The adapter, DOM event wiring, and server responses sit outside the screen proof. |
