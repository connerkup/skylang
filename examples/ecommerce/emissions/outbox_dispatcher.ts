import { db, eventQueue } from "./infrastructure";

// Delivery is at-least-once: a crash after send and before mark can redeliver.
// Every consumer must persistently deduplicate by the stable message eventId.
export async function dispatchOutboxBatch(limit = 100): Promise<number> {
  const rows = await db.transaction(async (trx) => {
    const selected = await trx("lx_outbox")
      .whereNull("dispatched_at")
      .andWhere(builder => builder.whereNull("dispatching_at")
        .orWhere("dispatching_at", "<", trx.raw("now() - interval '5 minutes'")))
      .orderBy("created_at")
      .forUpdate()
      .skipLocked()
      .limit(limit);
    if (selected.length) {
      await trx("lx_outbox").whereIn("event_id", selected.map(row => row.event_id))
        .update({
          dispatching_at: trx.fn.now(),
          attempts: trx.raw("attempts + 1")
        });
    }
    return selected;
  });

  for (const row of rows) {
    await eventQueue.send({ ...row.payload, eventId: row.event_id });
    await db("lx_outbox").where({ event_id: row.event_id }).whereNull("dispatched_at")
      .update({ dispatched_at: db.fn.now(), dispatching_at: null });
  }
  return rows.length;
}
