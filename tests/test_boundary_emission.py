import pytest

from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import resolve_program
from skylang.loom.emitters.typescript import emit_typescript_system


def test_stitch_and_seam_typescript_emission():
    source = """
    system Inventory {
        contract Reserve(requestId: UUID, itemId: UUID, qty: Int) {
            onExecute {
                // mock contract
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
                ensure budget > 0 else reject("NO_BUDGET")
                while budget > 0 {
                    invoke Reserve(requestId: requestId, itemId: itemId, qty: quantity)
                    budget = budget - 1
                }
            }
        }
    }
    """
    program = parse_source(source)
    resolve_program(program)
    
    # Emit typescript
    ts_code = emit_typescript_system(program.first_system())
    
    # Assert stitch type union is emitted
    assert "export type InventoryInputs =" in ts_code
    assert '| { type: "RequestReserve"; requestId: string; itemId: string; quantity: number }' in ts_code
    assert '| { type: "Tick" }' in ts_code

    # Assert seam class is emitted
    assert "export class CheckoutPump {" in ts_code
    assert "constructor(public requestId: string, public itemId: string, public quantity: number, public budget: number, public timeout: number)" in ts_code
    assert "public async run(): Promise<void> {" in ts_code
    
    # Assert loop statements are translated correctly
    assert 'if (!((this.budget > 0))) throw new HttpError(400, "NO_BUDGET");' in ts_code
    assert "while ((this.budget > 0)) {" in ts_code
    assert "await reserveRouterExecute({ requestId: this.requestId, itemId: this.itemId, qty: this.quantity });" in ts_code
    assert "this.budget = (this.budget - 1);" in ts_code
