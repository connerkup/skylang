/**
 * Transactional in-memory Knex + Outbox runtime for verifying emitted TypeScript
 * contracts without an external PostgreSQL server.
 *
 * Implements atomic snapshot/rollback transactions, row-level where/update/insert
 * with ON CONFLICT IGNORE + RETURNING, NUMERIC string-boundary semantics, JSONB
 * object hydration, and eventQueue capture for dispatchOutboxBatch.
 */

type Row = Record<string, any>;
type TableStore = Record<string, Row[]>;

const store: TableStore = {};
export const sentMessages: Array<Record<string, any>> = [];

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value));
}

function normalizeJsonColumn(table: string, row: Row): void {
  if (table === "lx_outbox" && typeof row.payload === "string") {
    row.payload = JSON.parse(row.payload);
  }
  if (table === "lx_contract_executions" && typeof row.response === "string") {
    row.response = JSON.parse(row.response);
  }
  if (table === "lx_workflow_runs") {
    if (typeof row.input_json === "string") row.input_json = JSON.parse(row.input_json);
    if (typeof row.completed_steps === "string") row.completed_steps = JSON.parse(row.completed_steps);
    if (typeof row.outcomes === "string") row.outcomes = JSON.parse(row.outcomes);
  }
}

export function resetMemoryDb(): void {
  for (const key of Object.keys(store)) {
    delete store[key];
  }
  sentMessages.length = 0;
}

export function seedTable(table: string, rows: Row[]): void {
  if (!store[table]) store[table] = [];
  for (const row of rows) {
    const copy = clone(row);
    normalizeJsonColumn(table, copy);
    store[table].push(copy);
  }
}

export function dumpTable(table: string): Row[] {
  return clone(store[table] ?? []);
}

export function listMemoryTables(): TableStore {
  return clone(store);
}

export function snapshotMemoryDb(): { tables: TableStore; sentMessages: Array<Record<string, any>> } {
  return { tables: clone(store), sentMessages: clone(sentMessages) };
}

export function loadMemoryDb(snap: { tables?: TableStore; sentMessages?: Array<Record<string, any>> }): void {
  resetMemoryDb();
  if (snap.tables) {
    for (const [k, rows] of Object.entries(snap.tables)) {
      store[k] = clone(rows);
    }
  }
  if (snap.sentMessages) {
    for (const msg of snap.sentMessages) {
      sentMessages.push(clone(msg));
    }
  }
}

export const eventQueue = {
  async send(message: Record<string, any>): Promise<void> {
    sentMessages.push(clone(message));
  },
};

type Predicate = (row: Row) => boolean;

class PredicateBuilder {
  public predicates: Predicate[] = [];
  private orMode = false;

  whereNull(col: string): this {
    return this._push((r) => r[col] === null || r[col] === undefined);
  }

  whereNotNull(col: string): this {
    return this._push((r) => r[col] !== null && r[col] !== undefined);
  }

  where(col: string, op: string, val?: any): this {
    if (val === undefined) {
      return this._push((r) => r[col] === op);
    }
    return this._push((r) => {
      const cur = r[col];
      if (op === "=" || op === "===") return cur === val;
      if (op === "<>" || op === "!==" || op === "!=") return cur !== val;
      if (cur === null || cur === undefined) return false;
      if (op === "<") return Number(cur) < Number(val);
      if (op === "<=") return Number(cur) <= Number(val);
      if (op === ">") return Number(cur) > Number(val);
      if (op === ">=") return Number(cur) >= Number(val);
      return false;
    });
  }

  orWhere(col: string, op: string, val: any): this {
    const resolved = val && typeof val === "object" && val.__raw ? evalRaw(val.__raw, {}) : val;
    const pred: Predicate = (r) => {
      const cur = r[col];
      if (cur === null || cur === undefined) return false;
      if (op === "<") return String(cur) < String(resolved);
      if (op === "<=") return String(cur) <= String(resolved);
      if (op === ">") return String(cur) > String(resolved);
      if (op === ">=") return String(cur) >= String(resolved);
      if (op === "=" || op === "===") return cur === resolved;
      return false;
    };
    const prev = this.predicates.pop();
    if (prev) {
      this.predicates.push((r) => prev(r) || pred(r));
    } else {
      this.predicates.push(pred);
    }
    return this;
  }

  private _push(p: Predicate): this {
    this.predicates.push(p);
    return this;
  }

  test(row: Row): boolean {
    return this.predicates.every((p) => p(row));
  }
}

function evalRaw(rawSql: string, row: Row): any {
  const trimmed = rawSql.trim().toLowerCase();
  if (trimmed === "now() - interval '5 minutes'") {
    return new Date(Date.now() - 5 * 60 * 1000).toISOString();
  }
  if (trimmed === "attempts + 1") {
    return Number(row.attempts ?? 0) + 1;
  }
  throw new Error(`Unsupported raw SQL expression in memory_runtime: ${rawSql}`);
}

class QueryBuilder implements PromiseLike<Row[]> {
  private predicates: Predicate[] = [];
  private orderByCol: string | null = null;
  private limitCount: number | null = null;
  private pendingInsert: Row | null = null;
  private conflictCols: string[] | null = null;
  private conflictIgnore = false;
  private returnStar = false;

  constructor(private readonly table: string) {
    if (!store[table]) store[table] = [];
  }

  where(cond: string | Record<string, any> | ((b: PredicateBuilder) => void), op?: string, val?: any): this {
    if (typeof cond === "function") {
      const builder = new PredicateBuilder();
      cond(builder);
      this.predicates.push((row) => builder.test(row));
      return this;
    }
    if (typeof cond === "string") {
      if (val === undefined) {
        this.predicates.push((row) => row[cond] === op);
      } else {
        this.predicates.push((row) => {
          const cur = row[cond];
          if (op === "=" || op === "===") return cur === val;
          if (op === "<>" || op === "!==" || op === "!=") return cur !== val;
          if (cur === null || cur === undefined) return false;
          if (op === "<") return Number(cur) < Number(val);
          if (op === "<=") return Number(cur) <= Number(val);
          if (op === ">") return Number(cur) > Number(val);
          if (op === ">=") return Number(cur) >= Number(val);
          return false;
        });
      }
      return this;
    }
    this.predicates.push((row) =>
      Object.entries(cond).every(([k, v]) => row[k] === v),
    );
    return this;
  }

  whereNotNull(col: string): this {
    this.predicates.push((row) => row[col] !== null && row[col] !== undefined);
    return this;
  }

  whereNull(col: string): this {
    this.predicates.push((row) => row[col] === null || row[col] === undefined);
    return this;
  }

  whereIn(col: string, values: any[]): this {
    const allowed = new Set(values);
    this.predicates.push((row) => allowed.has(row[col]));
    return this;
  }

  andWhere(fn: (b: PredicateBuilder) => void): this {
    const builder = new PredicateBuilder();
    fn(builder);
    this.predicates.push((row) => builder.test(row));
    return this;
  }

  orderBy(col: string): this {
    this.orderByCol = col;
    return this;
  }

  limit(n: number): this {
    this.limitCount = n;
    return this;
  }

  forUpdate(): this {
    return this;
  }

  skipLocked(): this {
    return this;
  }

  insert(row: Row): this {
    this.pendingInsert = clone(row);
    return this;
  }

  onConflict(cols: string | string[]): this {
    this.conflictCols = Array.isArray(cols) ? cols : [cols];
    return this;
  }

  ignore(): this {
    this.conflictIgnore = true;
    return this;
  }

  returning(_cols: string | string[]): this {
    this.returnStar = true;
    return this;
  }

  private _applyInsert(): Row[] {
    if (!this.pendingInsert) return [];
    const row = clone(this.pendingInsert);
    normalizeJsonColumn(this.table, row);
    const nowIso = new Date().toISOString();
    if (this.table === "lx_contract_executions") {
      if (row.response === undefined) row.response = null;
      if (row.http_status === undefined) row.http_status = null;
      if (row.created_at === undefined) row.created_at = nowIso;
      if (row.completed_at === undefined) row.completed_at = null;
    } else if (this.table === "lx_outbox") {
      if (row.created_at === undefined) row.created_at = nowIso;
      if (row.dispatching_at === undefined) row.dispatching_at = null;
      if (row.dispatched_at === undefined) row.dispatched_at = null;
      if (row.attempts === undefined) row.attempts = 0;
    }

    const tbl = store[this.table];
    if (this.conflictCols && this.conflictIgnore) {
      const exists = tbl.some((existing) =>
        this.conflictCols!.every((c) => existing[c] === row[c]),
      );
      if (exists) {
        return [];
      }
    }
    if (row.id !== undefined) {
      if (tbl.some((existing) => existing.id === row.id)) {
        throw new Error(`UNIQUE constraint failed on ${this.table}.id=${row.id}`);
      }
    }
    if (this.table === "lx_outbox") {
      const dup = tbl.some(
        (existing) =>
          existing.event_id === row.event_id ||
          (existing.contract_name === row.contract_name &&
            existing.idempotency_key === row.idempotency_key &&
            existing.effect_name === row.effect_name),
      );
      if (dup) {
        throw new Error("UNIQUE constraint failed on lx_outbox");
      }
    }
    tbl.push(row);
    return [clone(row)];
  }

  private _matchingRows(): Row[] {
    let matched = store[this.table].filter((r) =>
      this.predicates.every((p) => p(r)),
    );
    if (this.orderByCol) {
      const col = this.orderByCol;
      matched = [...matched].sort((a, b) =>
        String(a[col] ?? "").localeCompare(String(b[col] ?? "")),
      );
    }
    if (this.limitCount !== null) {
      matched = matched.slice(0, this.limitCount);
    }
    return matched;
  }

  async first(): Promise<Row | undefined> {
    const matched = this._matchingRows();
    return matched.length ? clone(matched[0]) : undefined;
  }

  async select(_col: string = "*"): Promise<Row[]> {
    return this._matchingRows().map((r) => clone(r));
  }

  async count(expr: string = "* as count"): Promise<Array<Record<string, string>>> {
    const alias = expr.includes(" as ") ? expr.split(" as ")[1].trim() : "count";
    return [{ [alias]: String(this._matchingRows().length) }];
  }

  async update(patch: Row): Promise<number> {
    const targets = this._matchingRows();
    for (const row of targets) {
      for (const [k, v] of Object.entries(patch)) {
        if (v && typeof v === "object" && "__raw" in v) {
          row[k] = evalRaw(v.__raw, row);
        } else {
          row[k] = clone(v);
        }
      }
      normalizeJsonColumn(this.table, row);
    }
    return targets.length;
  }

  then<TResult1 = Row[], TResult2 = never>(
    onfulfilled?: ((value: Row[]) => TResult1 | PromiseLike<TResult1>) | null,
    onrejected?: ((reason: any) => TResult2 | PromiseLike<TResult2>) | null,
  ): Promise<TResult1 | TResult2> {
    const exec = async (): Promise<Row[]> => {
      if (this.pendingInsert) {
        return this._applyInsert();
      }
      return this._matchingRows().map((r) => clone(r));
    };
    return exec().then(onfulfilled, onrejected);
  }
}

function makeClient() {
  const client: any = (table: string) => new QueryBuilder(table);
  client.fn = {
    now: () => new Date().toISOString(),
  };
  client.raw = (sqlText: string) => ({ __raw: sqlText });
  client.transaction = async <T>(cb: (trx: any) => Promise<T>): Promise<T> => {
    const snapshot = clone(store);
    try {
      return await cb(client);
    } catch (err) {
      for (const k of Object.keys(store)) delete store[k];
      for (const [k, rows] of Object.entries(snapshot)) store[k] = rows;
      throw err;
    }
  };
  client.destroy = async () => {};
  return client;
}

export const db = makeClient();
