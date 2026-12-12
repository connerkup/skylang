from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest

from skylang.loom.ast.nodes import (
    ConstructStatement,
    EnsureStatement,
    LookupStatement,
)
from skylang.loom.compile import compile_path, compile_source, write_artifacts
from skylang.loom.parser import parse_source
from skylang.loom.runtime import CheckoutReferenceExecutor


ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples" / "ecommerce" / "ECommerceStore.lx"
SOURCE = REF.read_text(encoding="utf-8")


def test_parser_builds_typed_multiline_constructor_and_idempotency():
    contract = parse_source(SOURCE).first_system().contracts[0]
    assert contract.idempotency == "requestId"
    assert isinstance(contract.body[0], LookupStatement)
    assert isinstance(contract.body[1], EnsureStatement)
    constructed = next(item for item in contract.body if isinstance(item, ConstructStatement))
    assert constructed.entity == "Order"
    assert set(constructed.fields) == {"id", "customerEmail", "totalAmount", "status"}
    assert not any(isinstance(item, str) for item in contract.body)


def test_parser_rejects_opaque_contract_operation():
    source = SOURCE.replace(
        "StoreDb.save(item, newOrder)", "doWhateverWith(item, newOrder)"
    )
    with pytest.raises(ValueError):
        parse_source(source)
    result = compile_source(source, source_dir=REF.parent)
    assert result.halted and not result.emissions
    assert result.diagnostics[0]["code"] in {"LXP001", "LXS001"}


def test_z3_finds_old_negative_total_counterexample_then_fixed_source_passes():
    old = SOURCE.replace(
        '      ensure quantity > 0 else reject("INVALID_QUANTITY")\n', ""
    )
    failed = compile_source(old, source_dir=REF.parent, run_surfaces=False)
    assert failed.halted and not failed.emissions
    order = next(
        item
        for item in failed.verify.obligations
        if item.entity == "Order" and item.invariant == "NonNegativeTotal"
    )
    assert order.status == "sat"
    assert order.counterexample

    fixed = compile_source(SOURCE, source_dir=REF.parent, run_surfaces=False)
    statuses = {
        (item.entity, item.invariant): item.status
        for item in fixed.verify.obligations
    }
    assert statuses[("Product", "NonNegativeStock")] == "unsat"
    assert statuses[("Order", "NonNegativeTotal")] == "unsat"
    assert fixed.verify.passed


def test_z3_rejects_wrong_decrement():
    source = SOURCE.replace("item.stock -= quantity", "item.stock -= quantity * 2")
    result = compile_source(source, source_dir=REF.parent, run_surfaces=False)
    obligation = next(
        item
        for item in result.verify.obligations
        if item.entity == "Product" and item.invariant == "NonNegativeStock"
    )
    assert result.halted
    assert obligation.status == "sat"
    assert obligation.counterexample


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        (
            lambda text: text.replace("    idempotency: requestId\n", ""),
            "LXG005",
        ),
        (
            lambda text: text.replace(
                "OrderFulfillmentQueue.emit(newOrder)",
                "OrderFulfillmentQueue.send(newOrder)",
            ),
            "LXS001",
        ),
        (
            lambda text: text.replace(
                "Relational<Product, Order>", "KeyValue"
            ),
            "LXR003",
        ),
        (
            lambda text: text.replace(
                "  contract Checkout", "  @target(Python)\n  contract Checkout"
            ),
            "LXG002",
        ),
        (
            lambda text: text.replace(
                "  contract Checkout", "  @override\n  contract Checkout"
            ),
            "LXG003",
        ),
        (
            lambda text: text.replace(
                "guarantee: Atomic, ExactlyOnce",
                "guarantee: Atomic, ExactlyOnce, MagicalDelivery",
            ),
            "LXG001",
        ),
    ],
)
def test_capability_failures_halt_without_emissions(mutator, expected_code):
    result = compile_source(mutator(SOURCE), source_dir=REF.parent)
    assert result.halted
    assert not result.emissions
    codes = {
        diagnostic.get("code")
        for diagnostic in result.diagnostics
    } | {
        diagnostic.code for diagnostic in result.guarantees.diagnostics
    }
    if expected_code == "LXS001":
        assert codes & {"LXS001", "LXP001"}
    else:
        assert expected_code in codes


def test_sql_contains_invariants_idempotency_and_stable_outbox_keys():
    sql = compile_source(
        SOURCE, source_dir=REF.parent, run_surfaces=False
    ).emissions["sql"]
    assert "CONSTRAINT non_negative_stock CHECK (stock >= 0)" in sql
    assert "PRIMARY KEY (contract_name, idempotency_key)" in sql
    assert "request_hash CHAR(64) NOT NULL" in sql
    assert "response JSONB" in sql
    assert "event_id UUID PRIMARY KEY" in sql
    assert "UNIQUE (contract_name, idempotency_key, effect_name)" in sql
    assert "PRIMARY KEY (consumer_name, event_id)" in sql


def test_typescript_transaction_and_dispatcher_are_truthful():
    emissions = compile_source(
        SOURCE, source_dir=REF.parent, run_surfaces=False
    ).emissions
    router = emissions["typescript"]
    dispatcher = emissions["dispatcher"]
    transaction = router[router.index("db.transaction"):router.index(
        "return res.status(result.status)"
    )]

    assert "eventQueue" not in router
    assert ".send(" not in transaction
    assert "return res.status(result.status)" in router
    assert router.index("return res.status(result.status)") > router.index("});")
    assert "onConflict" in router and "prior.request_hash !== requestHash" in router
    assert 'new HttpError(409, "IDEMPOTENCY_KEY_REUSED")' in router
    assert 'new HttpError(409, "IDEMPOTENCY_CLAIM_LOST")' in router
    assert "prior.completed_at !== null" in router
    assert "stableEventId(requestId" in router
    assert "(item.price * quantity)" in router
    assert "Number.isInteger(quantity)" in router
    assert "quantity <= 0" not in router.split("Number.isInteger(quantity)")[1].split("\n")[0]
    assert "UUID_RE" in router and "EMAIL_RE" in router
    assert "item.stock -= quantity" in router
    assert 'update({ stock: item.stock })' in router
    assert "const newOrder = {" in router
    assert 'StoreDb.save' not in router
    assert router.index("item.stock -= quantity") < router.index(
        'update({ stock: item.stock })'
    )
    assert router.index("const newOrder = {") < router.index(
        '.insert(writeMoney(newOrder, ["total_amount"]))'
    )
    assert router.count("randomUUID()") == 1

    # Money crosses the database boundary as an exact decimal string and is held
    # in minor units in memory, so no monetary value passes through float64.
    assert 'readMoney(item, ["price"])' in router
    assert router.index('readMoney(item, ["price"])') < router.index(
        "(item.price * quantity)"
    )
    assert 'readMoney(newOrder, ["total_amount"])' in router
    assert "parseFloat" not in router and "Number(item.price)" not in router

    assert ".skipLocked()" in dispatcher
    assert "await eventQueue.send" in dispatcher
    assert "at-least-once" in dispatcher
    assert "deduplicate by the stable message eventId" in dispatcher


def test_reference_executor_retry_and_concurrency_semantics():
    executor = CheckoutReferenceExecutor("product-1", Decimal("19.99"), 10)
    request = {
        "request_id": "6ba7b810-9dad-11d1-80b4-00c04fd430c8",
        "product_id": "product-1",
        "quantity": 2,
        "customer_email": "buyer@example.com",
    }
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: executor.checkout(**request), range(16)))
    assert all(result == results[0] for result in results)
    assert len(executor.orders) == 1
    assert len(executor.outbox) == 1
    assert executor.stock == 8

    conflict = executor.checkout(**{**request, "quantity": 3})
    assert conflict.status == 409
    assert len(executor.orders) == len(executor.outbox) == 1


def test_failed_proof_writes_only_diagnostic_report(tmp_path: Path):
    broken = tmp_path / "Broken.lx"
    broken.write_text(
        SOURCE.replace("item.stock -= quantity", "item.stock -= quantity * 2"),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    result = compile_path(broken, out_dir=out)
    assert result.halted
    write_artifacts(result, out)
    assert (out / "compile_report.json").exists()
    forbidden = {
        "graph_ir.json",
        "emit_sql.sql",
        "emit_typescript.ts",
        "emit_dispatcher.ts",
        "emit_terraform.tf",
        "bindings.lxmap.json",
    }
    assert not forbidden.intersection(path.name for path in out.rglob("*"))
    assert not (out / "surfaces").exists()


def test_missing_save_halts_without_writes():
    source = SOURCE.replace("      StoreDb.save(item, newOrder)\n", "")
    result = compile_source(source, source_dir=REF.parent, run_surfaces=False)
    assert result.halted and not result.emissions
    assert any(d.get("code") == "LXS001" for d in result.diagnostics)
    message = " ".join(d["message"] for d in result.diagnostics)
    assert "unsaved" in message or "never saved" in message


def test_multi_lookup_mutations_use_matching_keys():
    source = SOURCE.replace(
        """  contract Checkout(requestId: UUID, productId: UUID, quantity: Int, customerEmail: Email) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId

    onExecute {
      item = StoreDb.get(Product, productId) else reject("PRODUCT_NOT_FOUND")

      ensure quantity > 0 else reject("INVALID_QUANTITY")
      ensure quantity <= 1000 else reject("QUANTITY_TOO_LARGE")
      ensure item.stock >= quantity else reject("INSUFFICIENT_STOCK")

      item.stock -= quantity
      newOrder = Order(
        id: UUID.generate(),
        customerEmail: customerEmail,
        totalAmount: item.price * quantity,
        status: Pending
      )

      StoreDb.save(item, newOrder)
      OrderFulfillmentQueue.emit(newOrder)
    }
  }""",
        """  contract Checkout(requestId: UUID, productId: UUID, productId2: UUID, quantity: Int, customerEmail: Email) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId

    onExecute {
      item = StoreDb.get(Product, productId) else reject("PRODUCT_NOT_FOUND")
      item2 = StoreDb.get(Product, productId2) else reject("PRODUCT_NOT_FOUND")

      ensure quantity > 0 else reject("INVALID_QUANTITY")
      ensure quantity <= 1000 else reject("QUANTITY_TOO_LARGE")
      ensure item.stock >= quantity else reject("INSUFFICIENT_STOCK")
      ensure item2.stock >= quantity else reject("INSUFFICIENT_STOCK")

      item.stock -= quantity
      item2.stock -= quantity
      newOrder = Order(
        id: UUID.generate(),
        customerEmail: customerEmail,
        totalAmount: item.price * quantity,
        status: Pending
      )

      StoreDb.save(item, item2, newOrder)
      OrderFulfillmentQueue.emit(newOrder)
    }
  }""",
    )
    # Drop the view so DoF stays locked without CheckoutCard binding params.
    source = source.split("  // 4. Interaction")[0].rstrip() + "\n}\n"
    result = compile_source(source, source_dir=REF.parent, run_surfaces=False)
    assert not result.halted, result.diagnostics
    router = result.emissions["typescript"]
    assert 'where({ id: productId }).update({ stock: item.stock })' in router
    assert 'where({ id: productId2 }).update({ stock: item2.stock })' in router
    assert router.count('trx("products").where') >= 4  # 2 locks + 2 updates
    assert 'where({ id: productId }).forUpdate()' in router
    assert 'where({ id: productId2 }).forUpdate()' in router


def test_ensure_only_contract_emits_without_crash():
    source = """
system Probe {
  entity Ticket {
    id: UUID
    seats: Int
    invariant NonNegativeSeats: seats >= 0
  }
  store Db: Relational<Ticket>
  contract Reserve(requestId: UUID, ticketId: UUID, seats: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ticket = Db.get(Ticket, ticketId) else reject("MISSING")
      ensure seats > 0 else reject("BAD")
      ensure ticket.seats >= seats else reject("FULL")
      ticket.seats -= seats
      Db.save(ticket)
    }
  }
}
"""
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    assert "ticket.seats -= seats" in result.emissions["typescript"]
    assert 'update({ seats: ticket.seats })' in result.emissions["typescript"]
    assert "body: null" in result.emissions["typescript"]


def test_duplicate_emit_and_malformed_entity_fail_closed():
    dup = SOURCE.replace(
        "      OrderFulfillmentQueue.emit(newOrder)\n",
        "      OrderFulfillmentQueue.emit(newOrder)\n"
        "      OrderFulfillmentQueue.emit(newOrder)\n",
    )
    result = compile_source(dup, source_dir=REF.parent, run_surfaces=False)
    assert result.halted and not result.emissions
    assert "duplicate emit" in result.diagnostics[0]["message"]

    malformed = SOURCE.replace("    stock: Int\n", "    stock Int\n")
    result = compile_source(malformed, source_dir=REF.parent, run_surfaces=False)
    assert result.halted and not result.emissions
    assert result.diagnostics[0]["code"] in {"LXP001", "LXS001"}

    duplicate_field = SOURCE.replace(
        "    stock: Int\n", "    stock: Int\n    stock: Int\n"
    )
    result = compile_source(duplicate_field, source_dir=REF.parent, run_surfaces=False)
    assert result.halted and not result.emissions
    assert "duplicate field" in result.diagnostics[0]["message"]

    junk = "noise before\n" + SOURCE
    result = compile_source(junk, source_dir=REF.parent, run_surfaces=False)
    assert result.halted and not result.emissions
    assert result.diagnostics[0]["code"] in {"LXP001", "LXS001"}


def test_failed_proof_does_not_write_surfaces(tmp_path: Path):
    source = SOURCE.replace("item.stock -= quantity", "item.stock -= quantity * 2")
    broken = tmp_path / "BrokenProof.lx"
    broken.write_text(source, encoding="utf-8")
    # Provide the CSS surface file so a non-fail-closed compiler could write it.
    styles = tmp_path / "styles"
    styles.mkdir()
    (styles / "global.css").write_text(
        (REF.parent / "styles" / "global.css").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    result = compile_path(broken, out_dir=out)
    assert result.halted
    write_artifacts(result, out)
    assert (out / "compile_report.json").exists()
    assert not (out / "bindings.lxmap.json").exists()
    assert not (out / "surfaces").exists()
    assert not result.emissions


def test_all_contracts_are_emitted():
    source = """
system Dual {
  entity Item {
    id: UUID
    stock: Int
    invariant NonNegativeStock: stock >= 0
  }
  store Db: Relational<Item>
  contract Alpha(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      ensure qty > 0 else reject("INVALID_QUANTITY")
      ensure item.stock >= qty else reject("FULL")
      item.stock -= qty
      Db.save(item)
    }
  }
  contract Beta(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      ensure qty > 0 else reject("INVALID_QUANTITY")
      ensure item.stock >= qty else reject("FULL")
      item.stock -= qty
      Db.save(item)
    }
  }
}
"""
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    router = result.emissions["typescript"]
    assert "export const alphaRouter" in router
    assert "export const betaRouter" in router
    assert router.count('.post("/alpha"') == 1
    assert router.count('.post("/beta"') == 1
    # Shared module scope must declare imports and helpers exactly once.
    assert router.count('import { Router }') == 1
    assert router.count("class HttpError") == 1
    assert router.count("function canonical") == 1
    assert router.count("function stableEventId") == 1
    assert router.count("const UUID_RE") == 1
