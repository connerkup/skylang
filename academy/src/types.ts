export interface WasmDiagnostic {
  code: string;
  message: string;
  line: number;
  col: number;
  file?: string;
}

export interface SymbolNode {
  name: string;
  kind: string;
  line: number;
  col: number;
  children?: SymbolNode[];
}

export interface CertVerifyResult {
  ok: boolean;
  reason: string;
  checked_count: number;
  oracle_count: number;
}

export interface ProofObligation {
  contract: string;
  entity: string;
  invariant: string;
  formula: string;
  status: string;
  proof_tier: string;
  witness: Record<string, unknown>;
  sha256: string;
}

export interface ProofCertificate {
  schema: string;
  system: string;
  summary: {
    total: number;
    proved_by_construction: number;
    proved_by_certificate: number;
    proved_by_z3_oracle: number;
  };
  obligations: ProofObligation[];
  certificate_sha256: string;
}

export interface FieldSchema {
  name: string;
  type_name: string;
  enum_values: string[] | null;
  refinement_base: string | null;
}

export interface EntitySchema {
  name: string;
  fields: FieldSchema[];
  invariants: { name: string; formula: string }[];
  transitions: { field: string; rules: { from: string; to: string[] }[] }[];
}

export interface PrincipalSchema {
  name: string;
  fields: FieldSchema[];
}

export interface RefinementSchema {
  name: string;
  base_type: string;
  formula: string;
}

export interface PolicySchema {
  name: string;
  entity: string;
  field: string | null;
  formula: string;
}

export interface ParamSchema {
  name: string;
  type_name: string;
  enum_values: string[] | null;
  refinement_base: string | null;
  is_principal: boolean;
}

export interface ContractSchema {
  name: string;
  params: ParamSchema[];
  guarantees: string[];
}

export interface SystemSchema {
  system: string;
  entities: EntitySchema[];
  principals: PrincipalSchema[];
  refinements: RefinementSchema[];
  policies: PolicySchema[];
  contracts: ContractSchema[];
}

export interface SeedStateResult {
  ok: boolean;
  error?: string;
  system?: string;
  tables?: Record<string, Record<string, unknown>[]>;
  default_actor?: Record<string, unknown> | null;
}

export interface TraceStep {
  line: number;
  kind: string;
  label: string;
  detail: string;
  status: string;
}

export interface RowDiff {
  entity: string;
  id: unknown;
  kind: "created" | "updated";
  before: Record<string, unknown> | null;
  after: Record<string, unknown>;
}

export interface ExecuteRequest {
  source?: string;
  entry?: string;
  files?: Record<string, string>;
  contract: string;
  state: Record<string, Record<string, unknown>[]>;
  args: Record<string, unknown>;
  allow_unverified?: boolean;
}

export interface ExecuteResult {
  ok: boolean;
  verified: boolean;
  error_kind?: string;
  code?: string | null;
  error?: string;
  state: Record<string, Record<string, unknown>[]>;
  diff: RowDiff[];
  trace: TraceStep[];
  return_value?: unknown;
}

export interface WasmAnalysisResult {
  passed: boolean;
  halted: boolean;
  obligations_count: number;
  diagnostics: WasmDiagnostic[];
  proof_certificate?: ProofCertificate;
  cert_verification?: CertVerifyResult;
  symbols: SymbolNode[];
  schema?: SystemSchema | null;
  emitted_sql: string;
  emitted_ts: string;
  emitted_rust?: string;
  emitted_go?: string;
  modules?: string[];
  origin_file?: Record<string, string>;
  elapsed_ms: number;
}

export type ImportKind = "sql" | "prisma" | "express";

export interface InferredInvariant {
  entity: string;
  name: string;
  expr: string;
}

export interface LiftTask {
  id: string;
  category: string;
  priority: string;
  target: string;
  reason: string;
  suggested_lx: string;
}

export interface WasmImportResult {
  ok: boolean;
  error?: string;
  schema?: string;
  kind?: string;
  system_name?: string;
  entities_imported?: number;
  contracts_imported?: number;
  invariants_inferred?: InferredInvariant[];
  lift_plan: LiftTask[];
  warnings?: string[];
  source_lx: string;
  verified_e3: boolean;
  check_obligations?: number;
  check_diagnostics?: string[];
  elapsed_ms: number;
}

export interface HoverResult {
  markdown: string;
}

export interface LessonCheckContext {
  tamperTested: boolean;
  liveRunTested?: boolean;
  forge?: ForgeAnalysisResult | null;
  clay?: ClayAnalysisResult | null;
}

export interface LessonCheck {
  id: string;
  label: string;
  evaluate: (res: WasmAnalysisResult, source: string, ctx: LessonCheckContext) => boolean;
}

export interface Lesson {
  id: string;
  lang?: SandboxLang;
  track: number;
  trackTitle: string;
  number: string;
  title: string;
  tagline: string;
  durationMin: number;
  conceptSummary: string;
  whyItMatters: string;
  syntaxSnippet: string;
  codeBreakdown?: { token: string; meaning: string }[];
  starterCode: string;
  solutionCode: string;
  hints: [string, string];
  checks: LessonCheck[];
  expectStarterFail?: boolean;
}

export interface SandboxTemplate {
  id: string;
  name: string;
  description: string;
  code: string;
}

export type SandboxLang = "loom" | "forge" | "clay";

export interface LangTemplate {
  id: string;
  name: string;
  description: string;
  code: string;
}

export interface ForgeObligation {
  function: string;
  kind: string;
  formula: string;
  status: string;
  proof_tier: string;
}

export interface ForgeStructSchema {
  name: string;
  align: number | null;
  packed: boolean;
  size_bytes: number;
  fields: { name: string; type_name: string; offset: number }[];
  line: number;
}

export interface ForgeFnSchema {
  name: string;
  params: { name: string; type_name: string }[];
  return_type: string | null;
  requires: string[];
  ensures: string[];
  fuel: number | null;
  line: number;
}

export interface ForgeAnalysisResult {
  passed: boolean;
  halted: boolean;
  module: string | null;
  obligations_count: number;
  obligations: ForgeObligation[];
  diagnostics: WasmDiagnostic[];
  functions: ForgeFnSchema[];
  structs: ForgeStructSchema[];
  symbols: SymbolNode[];
  emitted_clay: string;
  emitted_vm_asm: string;
  elapsed_ms: number;
}

export interface ForgeExecuteResult {
  ok: boolean;
  function: string;
  result: number | null;
  fuel_used: number;
  trace: { line: number; kind: string; detail: string }[];
  error_kind?: string | null;
  error?: string | null;
}

export interface ClayFnSchema {
  name: string;
  params: { name: string; type_name: string }[];
  return_type: string | null;
  line: number;
  thin_frame_ok: boolean;
}

export interface ClayAnalysisResult {
  passed: boolean;
  halted: boolean;
  diagnostics: WasmDiagnostic[];
  functions: ClayFnSchema[];
  symbols: SymbolNode[];
  emitted_vm_asm: string;
  elapsed_ms: number;
}

export interface ClayExecuteResult {
  ok: boolean;
  function: string;
  result: number | null;
  stdout: string[];
  fuel_used: number;
  heap_words: number;
  trace: { line: number; kind: string; detail: string }[];
  error_kind?: string | null;
  code?: string | null;
  error?: string | null;
}
