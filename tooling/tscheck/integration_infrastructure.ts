/**
 * Craftsman-owned boundary used by the PostgreSQL integration harness.
 * The broker client is an in-memory double so dispatch can be observed.
 */

import knex from "knex";

export const db = knex({
  client: "pg",
  connection: process.env.DATABASE_URL,
  pool: { min: 0, max: 16 },
});

export const sentMessages: Array<Record<string, any>> = [];

export const eventQueue = {
  async send(message: Record<string, any>): Promise<void> {
    sentMessages.push(message);
  },
};
