"""Grammar-driven parser parity, spans, blocks, and Earley ambiguity audit."""

from __future__ import annotations

from pathlib import Path

import pytest
from lark import Lark
from lark.exceptions import GrammarError

from skylang.loom.ast.nodes import (
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructStatement,
    EmitStatement,
    EnsureStatement,
    FieldExpr,
    LiteralExpr,
    LookupStatement,
    NameExpr,
    SaveStatement,
    SetStatement,
    RecordDecl,
    UnaryExpr,
    IfStatement,
    ForStatement,
    LetStatement,
    StitchDecl,
    StitchItem,
    SeamDecl,
    InvokeStatement,
    SeamWhileStatement,
    SeamAssignStatement,
    SeamEnsureStatement,
    PatchFabric,
    PatchExpr,
    ImportPatchDecl,
    PatchStatement,
)
from skylang.loom.parser import (
    BLOCK_STARTS,
    GRAMMAR_PATH,
    ParseError,
    audit_ambiguity,
    parse_block,
    parse_expression,
    parse_source,
)


ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples" / "ecommerce" / "ECommerceStore.lx"
SOURCE = REF.read_text(encoding="utf-8")


def test_lalr_grammar_is_conflict_free():
    Lark(
        GRAMMAR_PATH.read_text(encoding="utf-8"),
        parser="lalr",
        lexer="contextual",
        propagate_positions=True,
        maybe_placeholders=False,
        strict=True,
        start=list(BLOCK_STARTS),
    )


def _grammar_body(text: str) -> str:
    lines = text.splitlines()
    i = 0
    while i < len(lines) and lines[i].startswith("//"):
        i += 1
    if i < len(lines) and lines[i].strip() == "":
        i += 1
    return "\n".join(lines[i:])


def test_packaged_and_design_tree_grammars_match():
    """Design-tree mirror must stay body-identical to the packaged grammar."""
    packaged = ROOT / "src" / "skylang" / "loom" / "grammar" / "loom.lark"
    mirror = ROOT / "grammar" / "loom.lark"
    assert packaged.is_file() and mirror.is_file()
    assert _grammar_body(packaged.read_text()) == _grammar_body(mirror.read_text())
    assert GRAMMAR_PATH.resolve() == packaged.resolve()


# Minimal happy-path samples for every BLOCK_STARTS entry.
_BLOCK_SAMPLES: dict[str, str] = {
    "program": "system S { entity E { id: UUID } }",
    "system_decl": "system S { entity E { id: UUID } }",
    "entity_decl": "entity Ticket { id: UUID\n seats: Int\n invariant NonNeg: seats >= 0 }",
    "record_decl": "record OrderLineInput { sku: String\n quantity: Quantity\n unitPrice: Currency(USD) }",
    "store_decl": "store Db: Relational<Product>",
    "stream_decl": "stream Outbox: EventQueue<OrderPlaced>",
    "surface_decl": 'surface Web: Css { path: "styles/global.css" }',
    "contract_decl": (
        "contract C(requestId: UUID) {\n"
        "  guarantee: Atomic\n"
        "  idempotency: requestId\n"
        "  onExecute {\n"
        "    ensure requestId != 0 else reject(\"BAD\")\n"
        "  }\n"
        "}"
    ),
    "view_decl": (
        "view ProductCard binds Product {\n"
        "  layout: Card\n"
        "  style: WebStyles.classes.cardPrimary\n"
        "}"
    ),
    "statement": 'item = StoreDb.get(Product, productId) else reject("X")',
    "if_stmt": 'if !item.allowBackorder {\n  ensure item.stock >= qty else reject("OOS")\n} else {\n  set total += qty\n}',
    "for_stmt": "for line in lines {\n  set total += line.quantity\n}",
    "set_stmt": "set total += 1",
    "expression": "stock >= 0",
    "stitch_decl": (
        "stitch CheckoutEvents {\n"
        "  Submit(requestId: UUID, quantity: Int)\n"
        "  Cancel(requestId: UUID)\n"
        "}"
    ),
    "seam_decl": (
        "seam CheckoutPump(timeout: Int) binds CheckoutInputs {\n"
        "  guarantee: Atomic\n"
        "  idempotency: requestId\n"
        "  decreases budget\n"
        "  onRun {\n"
        "    while budget > 0 {\n"
        "      invoke ProcessNext(requestId: requestId)\n"
        "      budget -= 1\n"
        "    }\n"
        "  }\n"
        "}"
    ),
    "import_patch_decl": (
        'import patch GenerateToken {\n'
        '  Python from "./auth/py_utils.py#generate_token"\n'
        '  TypeScript from "./auth/ts_utils.ts#generateToken"\n'
        "}"
    ),
    "patch_expr": 'patch {\n Python "import hashlib"\n TypeScript from "./crypto.ts"\n }',
    "patch_stmt": 'result = patch {\n Python "return 1"\n }',
    "transition_decl": (
        "transition MigrateV1(from: OldStore, to: NewStore) {\n"
        "  onMigrate {\n"
        "    for each Product p {\n"
        "      p.stock = p.stock\n"
        "    }\n"
        "  }\n"
        "}"
    ),
    "migrate_stmt": "p.stock = p.stock + 1",
    "adt_decl": "type Expr = Num(v: Int) | Add(l: Expr, r: Expr)",
    "variant_def": "Add(l: Expr, r: Expr)",
    "match_expr": "match e { Num(v) => v, _ => 0 }",
    "match_arm": "Num(v) => v",
    "pattern": "Add(l, r)",
    "let_stmt": "linear let buf: Buffer = Alloc(64)",
    "clay_program": "fn main() {\n  return 1\n}",
    "clay_item": "fn add(a: Int) {\n  return a + 1\n}",
    "fn_decl": "fn main() {\n  return 42\n}",
    "clay_stmt": "return 1",
    "clay_while_stmt": "while n > 0 {\n  n -= 1\n}",
    "clay_assign_stmt": "n = n + 1",
    "clay_ensure_stmt": 'ensure n > 0 else reject("Z")',
    "clay_return_stmt": "return n + 1",
}


def test_block_starts_samples_cover_every_entry():
    missing = [s for s in BLOCK_STARTS if s not in _BLOCK_SAMPLES]
    assert missing == [], f"missing samples for BLOCK_STARTS: {missing}"
    extra = [s for s in _BLOCK_SAMPLES if s not in BLOCK_STARTS]
    assert extra == [], f"samples for unknown starts: {extra}"


@pytest.mark.parametrize("start", list(BLOCK_STARTS))
def test_every_block_start_parses(start: str):
    result = parse_block(_BLOCK_SAMPLES[start], start=start)
    assert result is not None


def test_invariant_decl_is_not_a_block_start():
    """Locked: invariants stay nested under entity_decl (not BLOCK_STARTS)."""
    assert "invariant_decl" not in BLOCK_STARTS
    with pytest.raises(ParseError) as exc:
        parse_block("invariant NonNeg: seats >= 0", start="invariant_decl")
    assert exc.value.code == "LXP002"
    # Closed unit remains the entity block.
    entity = parse_block(
        "entity Ticket { id: UUID\n seats: Int\n invariant NonNeg: seats >= 0 }",
        start="entity_decl",
    )
    assert entity.name == "Ticket"
    assert len(entity.invariants) == 1
    assert entity.invariants[0].name == "NonNeg"


@pytest.mark.parametrize(
    "start",
    [
        "program",
        "system_decl",
        "contract_decl",
        "view_decl",
        "transition_decl",
        "migrate_stmt",
        "expression",
        "entity_decl",
        "clay_program",
        "fn_decl",
        "adt_decl",
        "match_expr",
    ],
)
def test_priority_block_starts_earley_unambiguous(start: str):
    audit_ambiguity(_BLOCK_SAMPLES[start], start=start)


def test_nullary_pattern_lalr_edge():
    """Idle vs Idle() must remain a stable LALR distinction."""
    from skylang.loom.ast.nodes import ConstructorPattern, MatchExpr, VarPattern

    idle_var = parse_block("match s { Idle => 1 }", start="match_expr")
    assert isinstance(idle_var, MatchExpr)
    assert isinstance(idle_var.arms[0].pattern, VarPattern)

    idle_ctor = parse_block("match s { Idle() => 1 }", start="match_expr")
    assert isinstance(idle_ctor, MatchExpr)
    assert isinstance(idle_ctor.arms[0].pattern, ConstructorPattern)


def test_reference_program_typed_ast_and_spans():
    program = parse_source(SOURCE)
    system = program.first_system()
    assert system.span is not None and system.span.start < system.span.end
    product = system.entities[0]
    assert product.fields[0].type_name == "UUID"
    assert isinstance(product.invariants[0].expression, BinaryExpr)
    assert product.invariants[0].span is not None

    contract = system.contracts[0]
    assert [type(item) for item in contract.body] == [
        LookupStatement,
        EnsureStatement,
        EnsureStatement,
        EnsureStatement,
        AssignmentStatement,
        ConstructStatement,
        SaveStatement,
        EmitStatement,
    ]
    constructed = contract.body[5]
    assert isinstance(constructed, ConstructStatement)
    assert isinstance(constructed.fields["id"], CallExpr)
    assert constructed.fields["id"].function == "UUID.generate"
    assert system.views[0].style == "WebStyles.classes.cardPrimary"
    assert system.surfaces[0].path == "styles/global.css"


@pytest.mark.parametrize(
    ("source", "start", "expected_type"),
    [
        ("stock >= 0", "expression", BinaryExpr),
        (
            'item = StoreDb.get(Product, productId) else reject("X")',
            "statement",
            LookupStatement,
        ),
        (
            "entity Ticket { id: UUID\n seats: Int\n invariant NonNeg: seats >= 0 }",
            "entity_decl",
            object,
        ),
        (
            "stitch CheckoutEvents {\n Submit(requestId: UUID, quantity: Int)\n Cancel(requestId: UUID)\n }",
            "stitch_decl",
            StitchDecl,
        ),
        (
            "seam CheckoutPump(timeout: Int) binds CheckoutInputs {\n guarantee: Atomic\n idempotency: requestId\n decreases budget\n onRun {\n while budget > 0 {\n invoke ProcessNext(requestId: requestId)\n budget -= 1\n }\n }\n }",
            "seam_decl",
            SeamDecl,
        ),
        (
            'patch {\n Python "import hashlib"\n TypeScript from "./crypto.ts"\n }',
            "patch_expr",
            PatchExpr,
        ),
        (
            'import patch GenerateToken {\n Python from "./auth/py_utils.py#generate_token"\n TypeScript from "./auth/ts_utils.ts#generateToken"\n }',
            "import_patch_decl",
            ImportPatchDecl,
        ),
    ],
)
def test_parse_block_entry_points(source, start, expected_type):
    result = parse_block(source, start=start)
    if expected_type is object:
        assert result.name == "Ticket"
    else:
        assert isinstance(result, expected_type)
    assert getattr(result, "span", None) is not None


def test_expression_precedence_matches_python_subset():
    tree = parse_expression("a + b * c")
    assert isinstance(tree, BinaryExpr) and tree.op == "+"
    assert isinstance(tree.right, BinaryExpr) and tree.right.op == "*"
    cmp = parse_expression("item.stock >= quantity")
    assert isinstance(cmp, BinaryExpr)
    assert isinstance(cmp.left, FieldExpr)


def test_comments_and_strings_do_not_confuse_structure():
    source = """
system S {
  // braces { } in comments should be ignored
  entity E {
    id: UUID
    note: String
    /* comma, "quote", {brace} */
  }
  store Db: Relational<E>
  contract C(requestId: UUID, note: String) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      row = Db.get(E, requestId) else reject("MISSING")
      row.note = "has // comment markers and { braces }"
      Db.save(row)
    }
  }
}
"""
    program = parse_source(source)
    stmt = program.first_system().contracts[0].body[1]
    assert isinstance(stmt, AssignmentStatement)
    assert isinstance(stmt.value, LiteralExpr)
    assert "{" in stmt.value.value


def test_earley_audit_accepts_reference_and_blocks():
    audit_ambiguity(SOURCE, start="program")
    audit_ambiguity("item.price * quantity", start="expression")
    entity = "entity Product { id: UUID\n stock: Int\n invariant NonNeg: stock >= 0 }"
    audit_ambiguity(entity, start="entity_decl")


def test_trailing_junk_and_unknown_start_fail():
    with pytest.raises(ParseError) as rejected:
        parse_source(SOURCE + "\nextra")
    assert rejected.value.code == "LXP001"
    assert rejected.value.span is not None

    with pytest.raises(ParseError) as bad_start:
        parse_block("1", start="not_a_rule")
    assert bad_start.value.code == "LXP002"


def test_decorative_sla_clause_is_rejected():
    """Undischarged latency claims must not parse (sieve: no claim without a bound)."""
    poisoned = SOURCE.replace(
        "idempotency: requestId\n",
        "idempotency: requestId\n    sla: Latency < 120ms\n",
    )
    with pytest.raises(ParseError):
        parse_source(poisoned)


def test_conflicting_grammar_would_be_rejected():
    with pytest.raises(GrammarError):
        Lark(
            r"""
            start: a
            a: "x" -> one
             | "x" -> two
            """,
            parser="lalr",
            lexer="contextual",
            strict=True,
        )


def test_stitch_parsing_and_diagnostics():
    source = """
    system S {
        stitch CheckoutEvents {
            Submit(requestId: UUID, productId: UUID, quantity: Int)
            Cancel(requestId: UUID)
            Tick()
        }
    }
    """
    program = parse_source(source)
    system = program.first_system()
    assert len(system.stitches) == 1
    stitch = system.stitches[0]
    assert stitch.name == "CheckoutEvents"
    assert len(stitch.items) == 3

    submit = stitch.items[0]
    assert submit.name == "Submit"
    assert len(submit.params) == 3
    assert submit.params[0].name == "requestId"
    assert submit.params[0].type_name == "UUID"

    cancel = stitch.items[1]
    assert cancel.name == "Cancel"
    assert len(cancel.params) == 1

    tick = stitch.items[2]
    assert tick.name == "Tick"
    assert len(tick.params) == 0

    duplicate_source = """
    system S {
        stitch BadEvents {
            Submit(requestId: UUID)
            Submit(quantity: Int)
        }
    }
    """
    with pytest.raises(ParseError) as exc_info:
        parse_source(duplicate_source)
    assert "duplicate constructor 'Submit' in stitch BadEvents" in str(exc_info.value)


def test_seam_parsing_and_diagnostics():
    source = """
    system S {
        seam CheckoutPump(timeout: Int) binds CheckoutInputs {
            guarantee: Atomic
            idempotency: requestId
            decreases budget
            onRun {
                ensure budget > 0 else reject("EXHAUSTED")
                while budget > 0 {
                    invoke ProcessNext(requestId: requestId)
                    budget = budget - 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    system = program.first_system()
    assert len(system.seams) == 1
    seam = system.seams[0]
    assert seam.name == "CheckoutPump"
    assert len(seam.params) == 1
    assert seam.params[0].name == "timeout"
    assert seam.binds == "CheckoutInputs"
    assert seam.guarantees == ["Atomic"]
    assert seam.idempotency == "requestId"
    assert seam.decreases == "budget"
    assert len(seam.body) == 2

    ensure = seam.body[0]
    assert isinstance(ensure, SeamEnsureStatement)
    assert ensure.reject_code == "EXHAUSTED"

    loop = seam.body[1]
    assert isinstance(loop, SeamWhileStatement)
    assert len(loop.body) == 2

    invoke = loop.body[0]
    assert isinstance(invoke, InvokeStatement)
    assert invoke.contract == "ProcessNext"
    assert "requestId" in invoke.args

    assign = loop.body[1]
    assert isinstance(assign, SeamAssignStatement)
    assert assign.target == "budget"
    assert assign.op == "="


def test_fabrics_and_patches_parsing():
    source = """
    fabrics Python, TypeScript

    system S {
        import patch GenerateToken {
            Python from "./auth/py_utils.py#generate_token"
            TypeScript from "./auth/ts_utils.ts#generateToken"
        }

        contract HashPayload(data: String) {
            onExecute {
                result = patch {
                    Python "import hashlib\\nreturn hashlib.sha256(data.encode()).hexdigest()"
                    TypeScript from "./crypto_helpers.ts"
                }
            }
        }
    }
    """
    program = parse_source(source)
    assert program.fabrics == ["Python", "TypeScript"]
    system = program.first_system()

    assert len(system.import_patches) == 1
    imp = system.import_patches[0]
    assert imp.name == "GenerateToken"
    assert len(imp.patches) == 2
    assert imp.patches[0].fabric == "Python"
    assert imp.patches[0].path == "./auth/py_utils.py#generate_token"
    assert imp.patches[1].fabric == "TypeScript"
    assert imp.patches[1].path == "./auth/ts_utils.ts#generateToken"

    contract = system.contracts[0]
    assign = contract.body[0]
    assert isinstance(assign, PatchStatement)
    assert assign.target == "result"
    patch_expr = assign.expr
    assert isinstance(patch_expr, PatchExpr)
    assert len(patch_expr.patches) == 2
    assert patch_expr.patches[0].fabric == "Python"
    assert patch_expr.patches[0].code == "import hashlib\nreturn hashlib.sha256(data.encode()).hexdigest()"
    assert isinstance(patch_expr.patches[1], PatchFabric)
    assert patch_expr.patches[1].fabric == "TypeScript"
    assert patch_expr.patches[1].path == "./crypto_helpers.ts"


def test_craftsman_ergonomics_parsing_and_precedence():
    expr = parse_expression("!flag && (a || b == none) || x > 0")
    assert isinstance(expr, BinaryExpr)
    assert expr.op == "||"
    assert isinstance(expr.left, BinaryExpr)
    assert expr.left.op == "&&"
    assert isinstance(expr.left.left, UnaryExpr)
    assert expr.left.left.op == "!"
    assert expr.left.right.op == "||"
    assert expr.left.right.right.right == LiteralExpr(None)

    source = """
    system S {
        record LineItem {
            sku: String
            qty: Quantity
            price: Currency(USD)
        }
        entity Order {
            id: UUID
            active: Bool
            deletedAt: Optional<Timestamp>
            lines: List<LineItem, 10>
            total: Currency(USD)
            invariant NonNegTotal: total >= 0.00
        }
        store Db: Relational<Order>
        contract PlaceOrder(orderId: UUID, idempotencyKey: UUID, lines: List<LineItem, 10>) {
            guarantee: Atomic
            idempotency: idempotencyKey
            onExecute {
                let acc: Currency(USD) = 0
                for line in lines {
                    set acc += line.price * line.qty
                }
                if lines.length > 0 && !false {
                    let now: Timestamp = Clock.now()
                    ord = Order(id: orderId, active: true, deletedAt: none, lines: lines, total: acc)
                    Db.save(ord)
                } else {
                    ensure true else reject("EMPTY")
                }
            }
        }
    }
    """
    program = parse_source(source)
    system = program.first_system()
    assert len(system.records) == 1
    assert isinstance(system.records[0], RecordDecl)
    assert system.records[0].name == "LineItem"

    order = system.entities[0]
    assert order.fields[2].type_name == "Optional<Timestamp>"
    assert order.fields[3].type_name == "List<LineItem,10>"
    assert order.fields[3].type_args == ["LineItem", "10"]

    contract = system.contracts[0]
    assert contract.params[2].type_name == "List<LineItem,10>"
    assert isinstance(contract.body[0], LetStatement)
    assert isinstance(contract.body[1], ForStatement)
    assert isinstance(contract.body[1].body[0], SetStatement)
    assert isinstance(contract.body[2], IfStatement)
    assert len(contract.body[2].then_body) == 3
    assert len(contract.body[2].else_body) == 1
