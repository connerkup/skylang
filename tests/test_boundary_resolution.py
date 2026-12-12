import pytest

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import ResolutionError, resolve_program


def test_valid_seam_and_stitch_resolution():
    source = """
    system Inventory {
        entity Item {
            id: UUID
            stock: Int
            invariant NonNeg: stock >= 0
        }
        store Db: Relational<Item>

        contract Reserve(requestId: UUID, itemId: UUID, qty: Int) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                item = Db.get(Item, itemId) else reject("MISSING")
                ensure item.stock >= qty else reject("INSUFFICIENT")
                item.stock -= qty
                Db.save(item)
            }
        }

        stitch InventoryInputs {
            RequestReserve(requestId: UUID, itemId: UUID, quantity: Int)
            Tick()
        }

        seam CheckoutPump(requestId: UUID, itemId: UUID, quantity: Int, budget: Int, timeout: Int) binds InventoryInputs {
            guarantee: Atomic
            idempotency: requestId
            decreases budget
            onRun {
                while budget > 0 {
                    invoke Reserve(requestId: requestId, itemId: itemId, qty: quantity)
                    budget = budget - 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolved = resolve_program(program)
    system = resolved.systems["Inventory"]
    
    # Assert stitch is resolved
    assert "Inventory/stitch:InventoryInputs" in resolved.by_id
    resolved_stitch = system.stitches["InventoryInputs"]
    assert resolved_stitch.stitch.name == "InventoryInputs"

    # Assert seam is resolved
    assert "Inventory/seam:CheckoutPump" in resolved.by_id
    resolved_seam = system.seams["CheckoutPump"]
    assert resolved_seam.seam.name == "CheckoutPump"
    assert resolved_seam.stitch_id == resolved_stitch.id


def test_seam_binds_unknown_stitch_raises():
    source = """
    system S {
        seam CheckoutPump binds MissingStitch {
            onRun {
                invoke DoNothing()
            }
        }
    }
    """
    program = parse_source(source)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert "binds unknown stitch MissingStitch" in str(exc_info.value)


def test_seam_invokes_unknown_contract_raises():
    source = """
    system S {
        stitch Inputs {
            Tick()
        }
        seam CheckoutPump binds Inputs {
            onRun {
                invoke MissingContract()
            }
        }
    }
    """
    program = parse_source(source)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert "invokes unknown contract MissingContract" in str(exc_info.value)


def test_seam_invoke_mismatched_arguments_raises():
    base_source = """
    system S {
        contract DoSomething(id: UUID, val: Int) {
            onExecute {
                ensure val > 0 else reject("BAD")
            }
        }
        stitch Inputs {
            Tick()
        }
    """

    # 1. Test missing argument
    missing_source = base_source + """
        seam Pump binds Inputs {
            onRun {
                invoke DoSomething(id: someId)
            }
        }
    }
    """
    program = parse_source(missing_source)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert "is missing required arguments: ['val']" in str(exc_info.value)

    # 2. Test extra argument
    extra_source = base_source + """
        seam Pump binds Inputs {
            onRun {
                invoke DoSomething(id: someId, val: 5, extraArg: 10)
            }
        }
    }
    """
    program = parse_source(extra_source)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert "supplies undeclared arguments: ['extraArg']" in str(exc_info.value)


def test_seam_duplicate_params_raises():
    source = """
    system S {
        stitch Inputs { Tick() }
        seam Pump(timeout: Int, timeout: String) binds Inputs {
            onRun {}
        }
    }
    """
    program = parse_source(source)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert "duplicate parameter timeout in seam Pump" in str(exc_info.value)


def test_seam_invalid_idempotency_raises():
    source = """
    system S {
        stitch Inputs { Tick() }
        seam Pump(timeout: Int) binds Inputs {
            idempotency: missingKey
            onRun {}
        }
    }
    """
    program = parse_source(source)
    with pytest.raises(ResolutionError) as exc_info:
        resolve_program(program)
    assert "idempotency key 'missingKey' is not a parameter of seam Pump" in str(exc_info.value)
