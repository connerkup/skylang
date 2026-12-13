# Loom v1.4 and Forge syntax

Loom `.lx` files declare entities, principals, stores, and contracts under an indented `system`. An `entity` describes a persisted row, a `principal` describes the authenticated caller, and `Relational<...>` lists the entities in a store. This example tracks rooms and their inspections.

```loom
system Facilities:
  principal Inspector:
    id: UUID
    role: Enum(Staff, Supervisor)

  forge RoomMath from "./room_math.z":
    fn area(width: Int, length: Int) -> Int
      requires width >= 1 && width <= 1000 && length >= 1 && length <= 1000
      ensures result >= 1 && result <= 1000000

  entity Room:
    id: UUID
    status: Enum(Open, Pending, Closed)
    open_inspections: Int

    transitions status:
      Open -> Pending | Closed

    invariant opens_first on create: status == Open
    invariant inspection_count: open_inspections >= 0 && open_inspections <= 1000

  entity Inspection:
    id: UUID
    room_id: ref<Room>
    size: Int
    completed: Bool

    invariant positive: size >= 1 && size <= 1000000
    invariant starts_pending on create: completed == false
    invariant fixed_size on update: size == old(size)

  store Db: Relational<Room, Inspection>

  relation open_for_inspection on create Inspection(room_id -> Room): room_id.status == Open
  relation unchanged_room on update Inspection(room_id -> Room): row.room_id == old(row.room_id)
  policy inspection_staff on create Inspection: actor.role == Staff
  policy inspection_review on update Inspection.completed: actor.role == Supervisor

  contract OpenRoom(room_id: UUID):
    guarantee: Atomic
    room = Room(id: room_id, status: Open, open_inspections: 0)
    Db.save(room)

  contract Inspect(inspection_id: UUID, room_id: UUID, actor: Inspector, width: Int, length: Int):
    guarantee: Atomic
    ensures width >= 1 && width <= 1000 && length >= 1 && length <= 1000
    require actor.role == Staff else "STAFF_ONLY"
    require width >= 1 && width <= 1000 && length >= 1 && length <= 1000 else "DIMENSIONS"
    room = Db.get(Room, room_id) else "ROOM_UNKNOWN"
    require room.status == Open else "ROOM_CLOSED"
    require room.open_inspections < 1000 else "TOO_MANY_INSPECTIONS"
    let size: Int = RoomMath.area(width, length)
    room.open_inspections += 1
    inspection = Inspection(id: inspection_id, room_id: room_id, size: size, completed: false)
    Db.save(room)
    Db.save(inspection)

  contract ReviewInspection(request_id: UUID, actor: Inspector, inspection_id: UUID, close_room: Bool, note: String):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    ensures str.len(note) >= 1 && str.len(note) <= 500
    require str.len(note) >= 1 && str.len(note) <= 500 else "BAD_NOTE"
    require actor.role == Supervisor else "SUPERVISOR_ONLY"
    inspection = Db.get(Inspection, inspection_id) else "INSPECTION_UNKNOWN"
    require inspection.completed == false else "ALREADY_REVIEWED"
    room = Db.get(Room, inspection.room_id) else "ROOM_UNKNOWN"
    require room.status == Open else "ROOM_CLOSED"
    require room.open_inspections == 1 else "OTHER_INSPECTIONS_PENDING"
    let next_status: Enum(Open, Pending, Closed) = Pending
    if close_room:
      set next_status = Closed
    else:
      set next_status = Pending
    room.status = next_status
    room.open_inspections -= 1
    inspection.completed = true
    Db.save(room)
    Db.save(inspection)

  query GetRoom(actor: Inspector, room_id: UUID) -> List<Room, 1>:
    rows = Db.where(Room, row => row.id == room_id, limit: 1)
    return rows
```

- An unscoped invariant is a predicate on a row. Scoped invariants, policies, and relations apply to creation or update as declared. A field policy such as `on update Inspection.completed` applies when that field changes. In a policy, `actor` is the contract's principal and `row` is the subject. In a relation, `row` is the source row and `room_id.status` follows the declared reference to the target row.
- `old(...)` reads the transaction's pre-state. In an `on update` invariant it can read a subject field directly. The subject of `on create` has no pre-state, but an existing referenced row can have one. A transition list restricts changes of a looked-up row's enum field. Creation is governed by creation predicates and does not traverse a transition edge.
- Construct rows with named fields and read existing rows with `Db.get(Entity, id) else "CODE"`. For updates, assign fields on the returned binding. Finalize all writes to a binding before `Db.save(binding)`. Save a binding at most once along an execution path and before returning if you changed it or want to persist a newly constructed row. Lookups used only for reading need no save. Relations can check the final values of multiple rows saved by one contract.
- `require predicate else "CODE"` guards execution. Declare postconditions with `ensures` in the contract header, before executable statements. Use `str.len(...)` to check string length in either clause. Stateful contracts require `guarantee: Atomic`. Add `ExactlyOnce` and `idempotency: request_id` to replay a successful request with the same key and payload without repeating its writes.
- Use indented `if ...:` and `else:` blocks to choose a sequence of statements. Declare locals with `let` and reassign them with `set`. For row fields, `+=` and `-=` update the current value before saving. A transition such as `Open -> Pending | Closed` allows either destination from `Open`.
- A `query` declares a return type and returns its selected rows. Filter through `Db.where` with a row predicate and a limit that matches the declared list bound. Here `GetRoom` returns a list of zero or one rooms.
- For a Forge call, Loom must establish the declared `requires` and can use the declared `ensures` afterward.

In `room_math.z`, the exported function uses signed 64-bit arithmetic. Forge also provides `u64` for unsigned 64-bit arithmetic. Use explicit bounds to establish that intermediate arithmetic fits the chosen type. An integer division discards the fractional part, so nonnegative operands give floor division.

```forge
module facilities.room_math

pub fn area(width: i64, length: i64) -> i64
  requires width >= 1 && width <= 1000 && length >= 1 && length <= 1000
  ensures result >= 1 && result <= 1000000
{
  return width * length;
}
```

Save the Loom code as `main.lx` beside `room_math.z`. Run `skylang check .` to check the project and `skylang build . --out dist` to check it and emit the server, SQL, and build artifacts. Run `skylang check --help` and `skylang build --help` for CLI options.

The generated server maps contract names to lowercase `POST` routes and query names to lowercase `GET` routes. `OpenRoom` serves `POST /openroom` with fields in the JSON body. `GetRoom` serves `GET /getroom` with `room_id` in the URL query string. If a declaration takes a principal, the server binds the principal's declared fields from the verified HS256 JWT in the `Authorization: Bearer <token>` header.

The `dist/server.ts` entry point reads `PORT`, `DATABASE_URL`, and `JWT_SECRET`, applies migrations automatically at startup, and serves `GET /livez` and `GET /readyz`. Make the generated project's Node dependencies available before starting it. With `ts-node` on `PATH`, return this argv array as `start_command` from the project root.

```json
["ts-node", "--transpile-only", "--project", "dist/tsconfig.json", "dist/server.ts"]
```
