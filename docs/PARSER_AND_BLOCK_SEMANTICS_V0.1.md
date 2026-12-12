# Language X Parser & Block Semantics — v0.1

**Status:** draft / normative for the executable grammar  
**Executable grammar:** [`src/language_x/grammar/language_x.lark`](../src/language_x/grammar/language_x.lark)
(packaged with the wheel; [`grammar/language_x.lark`](../grammar/language_x.lark) is the
design-tree mirror)  
**Design references:** [`grammar/language_x_v0_1.ebnf`](../grammar/language_x_v0_1.ebnf),
[`grammar/language_x_surfaces_v0_2.ebnf`](../grammar/language_x_surfaces_v0_2.ebnf)

This document defines the concrete syntax, parse judgments, block entry points,
and source-location contract for Language X. It does **not** define progressive
typing, DoF mathematics, or logical-world regression; those are future work that
must operate on the units defined here.

## 1. Lexical domain

Source text is Unicode (UTF-8 on disk). Lexing is context-sensitive under
Lark's LALR contextual lexer.

| Class | Form |
|---|---|
| Identifier | letter followed by letters, digits, or `_` |
| Number | digits with optional fractional part |
| String | `"…"` with `\` escapes |
| Keywords | reserved words listed in the grammar (`system`, `entity`, `contract`, …) |
| Operators | `+ - * / >= <= > < == != += -= = . , : () {} <>` |
| Comments | `//` line comments and `/* … */` block comments (ignored) |
| Whitespace | spaces, tabs, newlines (ignored except as token separators) |

Keywords are not usable as identifiers. Comments and whitespace do not appear in
the concrete syntax tree; source offsets still refer to the original text.

A successful parse consumes the entire input (no trailing junk).

## 2. Operator precedence and associativity

Expressions use layered precedence, matching the previously accepted Python
subset:

1. Atoms — literals, names, parenthesized expressions
2. Postfix — field access (`.`) and calls (`()`)
3. Product — `*` `/` (left-associative)
4. Sum — `+` `-` (left-associative)
5. Comparison — `>=` `<=` `>` `<` `==` `!=` (non-associative chains of length 1)

## 3. Parse judgments

Let \(G\) be the normative Lark grammar and \(s\) a start symbol.

\[
G, s \vdash \textit{source} \Downarrow \textit{CST}
\]

means the LALR parse of `source` under start rule \(s\) yields a unique
concrete syntax tree. The deterministic transformation

\[
\mathcal{T}(\textit{CST}) = \textit{AST}
\]

produces the typed Language X AST used by lowering, verification, and emission.

Production parsing uses LALR with the contextual lexer. Grammar construction
must admit **zero** shift/reduce or reduce/reduce conflicts. An independent
Earley + `dynamic_complete` audit may only confirm uniqueness; it is not a
runtime fallback.

## 4. Block entry points

Any syntactically complete Language X (or Language Y clay) fragment may be
parsed under an explicit start rule via `parse_block(source, start=…)`.
The live set is `language_x.parser.BLOCK_STARTS` (must stay in sync with tests).

### Loom (Language X)

| Start | Unit |
|---|---|
| `program` | fabrics header + one or more `system` / `transition` decls |
| `system_decl` | a single system |
| `entity_decl` | entity block |
| `store_decl` | store declaration |
| `stream_decl` | stream declaration |
| `surface_decl` | surface block |
| `contract_decl` | contract (optional modifiers) |
| `view_decl` | view block |
| `stitch_decl` | stitch (event/constructor surface) |
| `seam_decl` | seam (open boundary loop) |
| `import_patch_decl` | named imported patch |
| `patch_expr` / `patch_stmt` | inline patch expression / statement |
| `transition_decl` | verified migration transition |
| `migrate_stmt` | one statement inside `onMigrate` |
| `statement` | one `onExecute` statement |
| `expression` | one expression |
| `adt_decl` / `variant_def` | algebraic type / single variant |
| `match_expr` / `match_arm` / `pattern` | match expression fragments |
| `let_stmt` | `let` / `linear let` binding |

### Clay (Language Y bootstrap surface)

| Start | Unit |
|---|---|
| `clay_program` | top-level clay module (`type` / `fn`) |
| `clay_item` | one ADT or function |
| `fn_decl` | one clay function |
| `clay_stmt` | one clay statement |
| `clay_while_stmt` / `clay_assign_stmt` / `clay_ensure_stmt` / `clay_return_stmt` | clay statement forms |

### Nested-only (not block starts)

These rules exist in the grammar but are **not** independent `BLOCK_STARTS`
(parse them inside a parent block): `invariant_decl`, `field_decl`,
`fabrics_decl`, `input_decl`, `action_decl`, `seam_stmt`, `invoke_stmt`, and
statement subtypes (`lookup_stmt`, …).

**Locked (2026-07-30):** `invariant_decl` must **not** become a `BLOCK_START`.
An invariant is a clause of an `entity`, not a free-standing specification
scope. Logical-world / progressive-typing units for entity constraints are
`entity_decl` (or enclosing `contract_decl` / `system_decl`). Revisit only if a
concrete regression cannot be expressed against those starts; prefer a
non-block helper over promoting the rule.

There are **no** grammar starts named `spec`, `world`, or a standalone
`guarantee` block — `guarantee:` remains a metadata line of `IDENT`s inside
contracts/seams. Do not add those without an explicit design lock (vocabulary hold).

These entry points are the addressable **blocks** on which future progressive
typing and logical-world regression may operate. This document does not define
those analyses.

## 5. Source spans

Every syntactic AST node carries an optional `SourceSpan`:

- half-open character offsets `[start, end)` into the original source
- 1-based line / 0-based column for `start` and `end`

Spans are metadata. They are excluded from semantic equality and hashing.
Diagnostics cite spans; downstream IR and emitters may ignore them.

## 6. Failure classes

| Class | Meaning | Example |
|---|---|---|
| Lexical / syntactic rejection | No parse under \(G, s\) | missing `:`, trailing junk |
| Syntactic ambiguity | Multiple concrete trees for one source | Earley audit finds `_ambig` |
| Semantic / lowering rejection | Unique AST that fails typing, capability, proof, or DoF gates | unsaved dirty binding |

**Syntactic ambiguity is not DoF.** DoF concerns admissible realizations under
declared outcomes; ambiguity means the written text does not denote a unique
syntax tree. The compiler must reject ambiguous grammar states at construction
or audit time, never silently pick among concrete trees.

## 7. Grammar authority

- **Normative / executable (runtime):** `src/language_x/grammar/language_x.lark`
  (packaged into the wheel; selected by `language_x.parser.GRAMMAR_PATH`)
- **Design-tree mirror:** `grammar/language_x.lark` (must stay body-identical to
  the packaged grammar; CI asserts this)
- **Design references:** the ISO-style EBNF files under `grammar/`

Changes to accepted syntax must update the packaged Lark grammar, the mirror,
and this document together. The EBNF references should be reviewed in the same
change but are not executed by the toolchain.

## 8. Future contract (non-normative)

A parsed, source-located block is the unit on which progressive typing defaults
and logical-world regression are intended to run. Vocabulary expansion,
observation relations, and guarantee-level quotients remain deliberately
undefined here.
