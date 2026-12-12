# Language X Surfaces v0.2 — Foreign File Extensibility

**Status:** draft / implemented web MVP for **CSS + Html + Js**  
**Rule:** Language X may reference, constrain, and regenerate foreign
artifacts. It may not assimilate their grammars into the core language.
Views/surfaces remain **quarantined** — stub `data-lx-*` / Js action wiring is
structural only and is **not** a proved contract/txn path.

## Why

Target ecosystems (CSS, TypeScript modules, Terraform, protobuf, …) carry
craft richness Language X should not re-encode. Extensibility comes from
**surface adapters**: dedicated parser/projector operational objects that
speak one media type and expose a typed catalog to the pure intent graph.

## Surface declaration

```text
surface WebStyles: CSS {
  path: "styles/global.css"
  mode: ImportExport
  authority: Shared
}
```

| Field | Meaning |
|---|---|
| media type (`CSS`, …) | Selects the adapter plugin |
| `path` | File relative to the `.lx` source (or absolute) |
| `mode` | `Import` / `Export` / `ImportExport` |
| `authority` | `Compiler` (LX-owned), `Craftsman` (read-mostly), `Shared` (region-split) |

## Binding from intent

Views bind styles by **catalog handle**, never by raw CSS text:

```text
view CheckoutCard binds Checkout {
  layout: ResponsiveCard
  style: WebStyles.classes.cardPrimary
  …
}
```

Unresolved handles contribute DoF. Missing surface files or missing symbols
halt compilation.

## Adapter contract

Every surface adapter implements:

1. **parse(path) → SurfaceCatalog** — symbols, ownership regions, checksum
2. **bind(refs) → BindingReport** — resolve LX handles to catalog entries
3. **project(bindings, owned_payloads) → text** — rewrite only `@lx:owned` regions
4. **verify(before, after) → ok/errors** — craftsman regions byte-stable unless `@unsafe`

## CSS ownership regions

```css
/* @lx:owned CheckoutCard */
.cardPrimary {
  background: #0f172a;
  color: #f8fafc;
  border-radius: 12px;
}
/* @lx:end */

/* craftsman-owned — compiler must not rewrite */
.legacyHack { outline: 1px dashed red; }
```

Under `authority: Shared`, the projector replaces only the interior of
matching `@lx:owned <ViewName>` blocks. Craftsman CSS outside those markers
is preserved exactly.

## Bespoke exchange types

| Type | Role |
|---|---|
| `.lx` | Pure intent (canonical) |
| `.lxmap` | Surface binding manifest (paths, media, ownership, versions) |
| `.lxir.json` | Frozen Graph IR |

Web triad: `CSS` (classes), `Html` (view markup / `data-lx-*`), `Js` (owned
DOM wiring stubs). Additional media adapters (TypeScriptModule, OpenAPI,
TerraformModule) plug into the same contract without growing core EBNF beyond
`surface` + handles.

## DoF interaction

- Declared surface + view with no `style:` → +1 DoF (`unbound_surface_style`)
- `style: WebStyles.classes.missing` → compilation halt (`surface_symbol_missing`)
- Successful bind → removes style DoF for that view

## Pipeline position

```text
NL/GCD → typed AST → Transition IR → DoF → capabilities → Z3 → Graph IR
                                                            ↓
                                               surface parse/bind/verify plan
                                                            ↓
                                               project + emit only if all pass
```

Surface adapters never write during planning. A failed semantic proof,
capability check, binding, or surface verification produces diagnostics only;
it cannot leave projected CSS or a `.lxmap` behind.
