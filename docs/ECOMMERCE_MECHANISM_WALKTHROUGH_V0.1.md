# Ecommerce walkthrough — mechanism by mechanism

**Status: grounding cheatsheet.**  
Pairs `examples/ecommerce/ECommerceStore.lx` with
[`MECHANISM_KERNEL_V0.1.md`](MECHANISM_KERNEL_V0.1.md). Keywords are paint;
mechanisms are the machine.

## The story in one sentence

Checkout loads a product, checks quantity and stock, decrements stock, creates
an order, saves both, and enqueues a fulfillment event — **all in one DB
transaction**, **at most once per `requestId`**, with **invariants and money
math proved** before any code is emitted.

## Map

### Mechanisms 1–2 — Typed shape + state predicates

```text
entity Product {
  id: UUID
  name: String
  price: Currency(USD)    // money = exact minor units, not float
  stock: Int              // int4-bounded

  invariant NonNegativeStock: stock >= 0
  invariant ValidPrice: price > 0.00
  invariant PriceCeiling: price <= 1000000.00   // so price*qty can't overflow Currency
}

entity Order {
  …
  invariant NonNegativeTotal: totalAmount >= 0
}
```

| Mechanism | Here |
| --- | --- |
| 1 Typed durable shape | Product/Order fields + Currency/Int bounds |
| 2 State predicates | Three Product invariants + Order total |

`PriceCeiling` exists because the proof gate (7) demands that `price * quantity`
stay inside Currency when `quantity <= 1000`.

### Mechanism 3 — Durable places

```text
store StoreDb: Relational<Product, Order>
stream OrderFulfillmentQueue: EventQueue<Order>
```

Rows live in Postgres-shaped storage. Fulfillment intents live in an outbox
queue. These are what Atomic/ExactlyOnce *attach to*.

### Not kernel — surface binding

```text
surface WebStyles: CSS { path: "styles/global.css" … }
```

Foreign CSS handle. Useful for UI experiments; **not** on the proved txn path.
Ignore while learning the machine.

### Mechanisms 4, 8, 9 — Closed transition + capabilities

```text
contract Checkout(requestId: UUID, productId: UUID, quantity: Int, customerEmail: Email) {
  guarantee: Atomic, ExactlyOnce
  idempotency: requestId
  onExecute { … }
}
```

| Mechanism | Here |
| --- | --- |
| 4 Closed transition | One finite `onExecute` body — no loops |
| 8 Txn capability | `Atomic` → one Postgres txn for saves + outbox insert |
| 9 Idempotency capability | `ExactlyOnce` + key `requestId` → replay same response / 409 on key reuse |

Inputs are just typed parameters. `requestId` is the **bound** for once-only.

### Mechanisms 5–6 — Guards and effects (the body)

```text
item = StoreDb.get(Product, productId) else reject("PRODUCT_NOT_FOUND")
```
**6 Lookup** — bind `item` or abort.

```text
ensure quantity > 0 else reject("INVALID_QUANTITY")
ensure quantity <= 1000 else reject("QUANTITY_TOO_LARGE")
ensure item.stock >= quantity else reject("INSUFFICIENT_STOCK")
```
**5 Abort guards** — fail closed; no “else do something else.”  
`quantity <= 1000` is also a **proof premise** so `price * quantity` cannot
overflow Currency under `PriceCeiling`.

```text
item.stock -= quantity
```
**6 Assign** — in-memory mutation of the bound product.

```text
newOrder = Order(
  id: UUID.generate(),
  customerEmail: customerEmail,
  totalAmount: item.price * quantity,
  status: Pending
)
```
**6 Construct** — new Order value; `*` is Currency×Int → Currency (tower).

```text
StoreDb.save(item, newOrder)
OrderFulfillmentQueue.emit(newOrder)
```
**6 Persist + emit** — write rows and durable outbox intent (same txn under Atomic).

### Mechanism 7 — Proof gate (invisible in source)

No keyword. At compile time the solver must show, among other things:

- after `stock -= quantity`, `NonNegativeStock` still holds (using the stock guard)
- `totalAmount` and intermediates stay in Currency (using quantity ceiling + price ceiling)
- overflow side conditions are `unsat` under those premises

If any obligation is `sat` / `unknown` / `timeout` → compile halts. No emission.

### Mechanism 10 — Emission

From this program the toolchain writes (see `examples/ecommerce/emissions/`):

- Postgres DDL (`INT`, `NUMERIC(12,2)`, CHECKs from invariants)
- TypeScript router (txn + claim/replay for `requestId`)
- Outbox dispatcher (at-least-once broker delivery — runtime note, not a
  `guarantee:` name)

### Not kernel — view

```text
view CheckoutCard binds Checkout { … }
```

Presentation wishes bound to the contract. **Decorative relative to the machine.**
The checkout still works with no view.

## Linear reading of `onExecute`

```text
lookup product
→ guard qty > 0
→ guard qty ≤ 1000          (proof bound + business rule)
→ guard stock ≥ qty
→ mutate stock
→ construct order (price * qty)
→ save product + order
→ emit fulfillment intent
```

One path. Aborts only exit. That is the whole closed-core story.

## What to remember

1. **Shape + invariants** constrain the world.  
2. **Guards** choose abort vs continue (not branching business logic).  
3. **Effects** are the six forms ending in save/emit.  
4. **Proof** checks the world can’t be broken.  
5. **Atomic / ExactlyOnce** are how it runs on Postgres — tested, not Z3-proved.

Rename any keyword you want later; keep this pipeline.
