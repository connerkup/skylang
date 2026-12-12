import knex from "knex";

// Hand-written craftsman module. Language X emits routers against this
// boundary; it never generates or owns connection wiring.
export const db = knex({ client: "pg", connection: process.env.DATABASE_URL });

export interface EventQueue {
  send(message: Record<string, unknown>): Promise<void>;
}

export const eventQueue: EventQueue = {
  async send() {
    throw new Error("bind a broker client before dispatching");
  },
};
