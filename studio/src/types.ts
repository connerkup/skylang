export interface VerifyObligation {
  contract: string;
  entity: string;
  invariant: string;
  formula: string;
  status: "unsat" | "sat" | "unknown" | "unsupported";
  proof_tier?: string;
  counterexample: Record<string, string>;
}

export interface DiagnosticItem {
  stage?: string;
  code?: string;
  message?: string;
  entity?: string;
  counterexample?: Record<string, string>;
  span?: { line?: number; column?: number };
}

export interface ScenarioSpec {
  id: string;
  title: string;
  description: string;
  expected_status: "pass" | "halt" | "migration_blocked" | "migration_verified";
  expected_code: string | null;
  files: Record<string, string>;
  delete_files: string[];
}

export interface ParamSpec {
  name: string;
  type: string;
  args?: string[];
}

export interface ContractMeta {
  name: string;
  guarantees: string[];
  idempotency: string | null;
  outcomes?: string[];
  dof_spec?: number | string | null;
  params: ParamSpec[];
  lock_order: string[];
}

export interface QueryMeta {
  name: string;
  return_type: string;
  params: ParamSpec[];
}

export interface PolicyMeta {
  name: string;
  entity: string;
  field: string | null;
  expr: string;
}

export interface RecordMeta {
  name: string;
  fields: Array<{ name: string; type: string }>;
}

export interface RelationMeta {
  name: string;
  entity: string;
  bindings: Array<{ fk: string; target: string }>;
  expr: string;
}

export interface TransitionMeta {
  field: string;
  rules: Array<{ from: string; to: string[] }>;
}

export interface ForgeJointMeta {
  name: string;
  path: string;
  z_source: string;
  clay_source: string;
  wasm_bytes: number;
  wasm_b64?: string;
  wasm_hex_preview: string;
  functions: Array<{
    name: string;
    params: Array<{ name: string; type: string }>;
    return_type: string;
    is_unbounded?: boolean;
    requires: string[];
    ensures: string[];
  }>;
}

export interface LockDiffReport {
  has_lock: boolean;
  lock_revision: number;
  compile_halted: boolean;
  world_diff: {
    results?: Record<
      string,
      {
        adjudicable: boolean;
        relation: string | null;
        signature_delta?: { added: string[]; removed: string[] };
        witnesses?: Array<{ region: string; assignment?: unknown; notes?: string }>;
        failures?: Array<{ code: string; message: string }>;
      }
    >;
  };
  entity_diffs: Array<{
    entity: string;
    change: string;
    added_fields?: string[];
    added_non_null?: string[];
    invariants_entailed?: boolean;
    trivial?: boolean;
    counterexample?: Record<string, string>;
  }>;
  migration_safe: boolean;
  migration_name: string;
  migration_sql: string;
  migration_diagnostics: DiagnosticItem[];
}

export interface StudioProjectPayload {
  project_dir: string;
  system: string;
  db_mode: "memory" | "postgres";
  files: Record<string, string>;
  scenarios: ScenarioSpec[];
  compile: {
    halted: boolean;
    diagnostics: DiagnosticItem[];
    verify: {
      passed: boolean;
      obligations: VerifyObligation[];
      cache_hits?: number;
      cache_misses?: number;
      solve_ms?: number;
      semantic_dof?: Record<
        string,
        {
          status: string;
          cardinality?: number | null;
          dimensions?: string[];
          notes?: string;
        }
      >;
      waivers?: Array<Record<string, any>>;
      proof_tiers?: Record<string, string>;
      proof_certificate?: {
        schema: string;
        summary?: Record<string, number>;
      } | null;
    };
    notes: string;
  };
  worlds_summary?: {
    scopes?: Array<{
      scope: string;
      status: string;
      enumerated_count?: number;
      dof_spec?: number | string | null;
    }>;
  };
  lock_diff: LockDiffReport;
  metadata: {
    dof_spec?: number | string | null;
    refines?: string | null;
    entities: Array<{
      name: string;
      fields: ParamSpec[];
      uniques: string[][];
      indexes?: string[][];
      transitions?: TransitionMeta[];
      invariants: Array<{ name: string; expr: string }>;
    }>;
    records?: RecordMeta[];
    principals: Array<{ name: string; fields: ParamSpec[] }>;
    policies: PolicyMeta[];
    relations?: RelationMeta[];
    refinements?: Array<{ name: string; base_type: string; predicate: string }>;
    contracts: ContractMeta[];
    abstract_contracts?: Array<{
      name: string;
      params: ParamSpec[];
      requires: string[];
      ensures: string[];
      dof_spec?: number | string | null;
    }>;
    queries: QueryMeta[];
    forge_joints: ForgeJointMeta[];
    fabrics?: Array<{
      name: string;
      lang: string;
      path: string;
      timeout_ms: number;
      persistent?: boolean;
      functions: Array<{
        name: string;
        params: Array<{ name: string; type: string }>;
        return_type: string;
      }>;
    }>;
    workflows?: Array<{ name: string; steps: number; compensations: number }>;
    views?: Array<{ name: string; entity: string }>;
  };
  emissions: Record<string, any>;
}

export interface RuntimeState {
  ok: boolean;
  status: number;
  code: string | null;
  error: string | null;
  body: any;
  tables: Record<string, Array<Record<string, any>>>;
  outbox: Array<Record<string, any>>;
  mode: "memory" | "postgres";
  seededIds?: Record<string, any>;
}
