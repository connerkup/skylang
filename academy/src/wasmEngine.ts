import type {
  CertVerifyResult,
  ClayAnalysisResult,
  ClayExecuteResult,
  ExecuteRequest,
  ExecuteResult,
  ForgeAnalysisResult,
  ForgeExecuteResult,
  HoverResult,
  ImportKind,
  SeedStateResult,
  WasmAnalysisResult,
  WasmImportResult,
} from "./types";

interface SkyLangWasmExports extends WebAssembly.Exports {
  memory: WebAssembly.Memory;
  wasm_alloc: (len: number) => number;
  wasm_dealloc: (ptr: number, len: number) => void;
  wasm_analyze: (ptr: number, len: number) => bigint;
  wasm_analyze_project: (ptr: number, len: number) => bigint;
  wasm_verify_cert: (ptr: number, len: number, strictNoOracle: number) => bigint;
  wasm_hover: (ptr: number, len: number, line: number, col: number) => bigint;
  wasm_hover_project: (ptr: number, len: number) => bigint;
  wasm_seed_state: (ptr: number, len: number) => bigint;
  wasm_seed_project: (ptr: number, len: number) => bigint;
  wasm_execute: (ptr: number, len: number) => bigint;
  wasm_analyze_forge: (ptr: number, len: number) => bigint;
  wasm_execute_forge: (ptr: number, len: number) => bigint;
  wasm_analyze_clay: (ptr: number, len: number) => bigint;
  wasm_execute_clay: (ptr: number, len: number) => bigint;
  wasm_import: (ptr: number, len: number) => bigint;
}

const enc = new TextEncoder();
const dec = new TextDecoder();

let wasmPromise: Promise<SkyLangWasmExports> | null = null;

async function getWasm(): Promise<SkyLangWasmExports> {
  if (!wasmPromise) {
    wasmPromise = (async () => {
      const resp = await fetch("/skylang_wasm.wasm");
      if (!resp.ok) {
        throw new Error(`Failed to fetch /skylang_wasm.wasm (${resp.status})`);
      }
      let mod: WebAssembly.WebAssemblyInstantiatedSource;
      if (typeof WebAssembly.instantiateStreaming === "function") {
        try {
          mod = await WebAssembly.instantiateStreaming(resp.clone(), {});
        } catch {
          const buf = await resp.arrayBuffer();
          mod = await WebAssembly.instantiate(buf, {});
        }
      } else {
        const buf = await resp.arrayBuffer();
        mod = await WebAssembly.instantiate(buf, {});
      }
      return mod.instance.exports as SkyLangWasmExports;
    })();
  }
  return wasmPromise;
}

function readPacked(exp: SkyLangWasmExports, u64: bigint): unknown {
  const ptr = Number(u64 >> 32n);
  const len = Number(u64 & 0xffffffffn);
  const view = new Uint8Array(exp.memory.buffer);
  const text = dec.decode(view.slice(ptr, ptr + len));
  exp.wasm_dealloc(ptr, len);
  return JSON.parse(text);
}

export async function preloadWasm(): Promise<void> {
  await getWasm();
}

export async function analyzeLoom(source: string): Promise<WasmAnalysisResult> {
  const exp = await getWasm();
  const t0 = performance.now();
  const bytes = enc.encode(source);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_analyze(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  const parsed = readPacked(exp, u64) as Omit<WasmAnalysisResult, "elapsed_ms">;
  const elapsed_ms = Math.round((performance.now() - t0) * 1000) / 1000;
  return { ...parsed, elapsed_ms };
}

export async function analyzeLoomProject(
  files: Record<string, string>,
  entry?: string
): Promise<WasmAnalysisResult> {
  const exp = await getWasm();
  const t0 = performance.now();
  const payload = JSON.stringify(entry !== undefined ? { entry, files } : { files });
  const bytes = enc.encode(payload);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_analyze_project(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  const parsed = readPacked(exp, u64) as Omit<WasmAnalysisResult, "elapsed_ms">;
  const elapsed_ms = Math.round((performance.now() - t0) * 1000) / 1000;
  return { ...parsed, elapsed_ms };
}

export async function hoverLoomProject(
  files: Record<string, string>,
  file: string,
  line: number,
  col: number,
  entry?: string
): Promise<HoverResult | null> {
  const exp = await getWasm();
  const payload = JSON.stringify(
    entry !== undefined ? { entry, file, line, col, files } : { file, line, col, files }
  );
  const bytes = enc.encode(payload);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_hover_project(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as HoverResult | null;
}

export async function seedLoomProject(
  files: Record<string, string>,
  entry?: string
): Promise<SeedStateResult> {
  const exp = await getWasm();
  const payload = JSON.stringify(entry !== undefined ? { entry, files } : { files });
  const bytes = enc.encode(payload);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_seed_project(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as SeedStateResult;
}

export async function verifyCertWasm(
  certJson: string,
  strictNoOracle = true
): Promise<CertVerifyResult> {
  const exp = await getWasm();
  const bytes = enc.encode(certJson);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_verify_cert(ptr, bytes.length, strictNoOracle ? 1 : 0);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as CertVerifyResult;
}

export async function hoverLoom(
  source: string,
  line: number,
  col: number
): Promise<HoverResult | null> {
  const exp = await getWasm();
  const bytes = enc.encode(source);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_hover(ptr, bytes.length, line, col);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as HoverResult | null;
}

export async function seedLoomState(source: string): Promise<SeedStateResult> {
  const exp = await getWasm();
  const bytes = enc.encode(source);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_seed_state(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as SeedStateResult;
}

export async function importSourceWasm(
  kind: ImportKind,
  source: string,
  name?: string
): Promise<WasmImportResult> {
  const exp = await getWasm();
  const t0 = performance.now();
  const payload = JSON.stringify(name ? { kind, source, name } : { kind, source });
  const bytes = enc.encode(payload);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_import(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  const parsed = readPacked(exp, u64) as Omit<WasmImportResult, "elapsed_ms">;
  const elapsed_ms = Math.round((performance.now() - t0) * 1000) / 1000;
  return { ...parsed, elapsed_ms };
}

export async function executeLoomContract(req: ExecuteRequest): Promise<ExecuteResult> {
  const exp = await getWasm();
  const bytes = enc.encode(JSON.stringify(req));
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) {
    new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  }
  const u64 = exp.wasm_execute(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as ExecuteResult;
}

export async function analyzeForge(source: string): Promise<ForgeAnalysisResult> {
  const exp = await getWasm();
  const t0 = performance.now();
  const bytes = enc.encode(source);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  const u64 = exp.wasm_analyze_forge(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  const parsed = readPacked(exp, u64) as Omit<ForgeAnalysisResult, "elapsed_ms">;
  return { ...parsed, elapsed_ms: Math.round((performance.now() - t0) * 1000) / 1000 };
}

export async function executeForge(req: {
  source: string;
  function?: string;
  args: Record<string, number | string>;
  fuel?: number;
}): Promise<ForgeExecuteResult> {
  const exp = await getWasm();
  const bytes = enc.encode(JSON.stringify(req));
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  const u64 = exp.wasm_execute_forge(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as ForgeExecuteResult;
}

export async function analyzeClay(source: string): Promise<ClayAnalysisResult> {
  const exp = await getWasm();
  const t0 = performance.now();
  const bytes = enc.encode(source);
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  const u64 = exp.wasm_analyze_clay(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  const parsed = readPacked(exp, u64) as Omit<ClayAnalysisResult, "elapsed_ms">;
  return { ...parsed, elapsed_ms: Math.round((performance.now() - t0) * 1000) / 1000 };
}

export async function executeClay(req: {
  source: string;
  function?: string;
  args: (number | string)[];
  fuel?: number;
}): Promise<ClayExecuteResult> {
  const exp = await getWasm();
  const bytes = enc.encode(JSON.stringify(req));
  const ptr = exp.wasm_alloc(bytes.length);
  if (bytes.length > 0) new Uint8Array(exp.memory.buffer).set(bytes, ptr);
  const u64 = exp.wasm_execute_clay(ptr, bytes.length);
  exp.wasm_dealloc(ptr, bytes.length);
  return readPacked(exp, u64) as ClayExecuteResult;
}
