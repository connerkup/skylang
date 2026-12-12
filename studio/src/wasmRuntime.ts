import type { ForgeJointMeta, RecordMeta } from "./types";

function decodeBase64(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function toI64(v: unknown): bigint {
  if (typeof v === "boolean") return v ? 1n : 0n;
  return BigInt(Math.trunc(Number(v ?? 0)));
}

function unwrapListType(typeName: string): { elemType: string; bound: number } | null {
  const m = /^List<(.+),\s*(\d+)>$/.exec(typeName.trim());
  if (!m) return null;
  return { elemType: m[1].trim(), bound: Number(m[2]) };
}

export interface BrowserWasmEvalResult {
  ok: boolean;
  runtime: "browser-wasm";
  fn: string;
  result?: unknown;
  elapsed_ms?: number;
  error?: string;
}

export function evalForgeWasmInBrowser(
  joint: ForgeJointMeta,
  fnName: string,
  parsedArgs: unknown[],
  records: RecordMeta[]
): BrowserWasmEvalResult {
  if (!joint.wasm_b64) {
    return {
      ok: false,
      runtime: "browser-wasm",
      fn: fnName,
      error: "No .wasm binary available (compilation halted).",
    };
  }
  const fnMeta = joint.functions.find((f) => f.name === fnName);
  if (!fnMeta) {
    return {
      ok: false,
      runtime: "browser-wasm",
      fn: fnName,
      error: `Function ${fnName} not found on joint ${joint.name}.`,
    };
  }
  if (parsedArgs.length !== fnMeta.params.length) {
    return {
      ok: false,
      runtime: "browser-wasm",
      fn: fnName,
      error: `Expected ${fnMeta.params.length} args, got ${parsedArgs.length}.`,
    };
  }

  const recordMap = new Map<string, RecordMeta>(records.map((r) => [r.name, r]));
  const bytes = decodeBase64(joint.wasm_b64);
  const mod = new WebAssembly.Module(bytes as unknown as BufferSource);
  const inst = new WebAssembly.Instance(mod);
  const exports = inst.exports as unknown as Record<string, (...args: bigint[]) => bigint>;
  const memory = inst.exports.memory as WebAssembly.Memory;

  const t0 = performance.now();
  try {
    if (typeof exports.reset_heap === "function") {
      exports.reset_heap();
    }
    const wasmArgs: bigint[] = [];
    for (let i = 0; i < fnMeta.params.length; i++) {
      const p = fnMeta.params[i];
      const val = parsedArgs[i];
      const rec = recordMap.get(p.type);
      const listInfo = unwrapListType(p.type);
      if (rec) {
        const obj = (val ?? {}) as Record<string, unknown>;
        const ptr = exports.alloc(BigInt(rec.fields.length * 8));
        const view = new BigInt64Array(memory.buffer);
        const base = Number(ptr >> 3n);
        for (let fi = 0; fi < rec.fields.length; fi++) {
          view[base + fi] = toI64(obj[rec.fields[fi].name]);
        }
        wasmArgs.push(ptr);
      } else if (listInfo) {
        const arr = Array.isArray(val) ? val : [];
        const elemRec = recordMap.get(listInfo.elemType);
        const len = BigInt(arr.length);
        let ptr = 0n;
        if (elemRec) {
          const stride = elemRec.fields.length;
          ptr = arr.length > 0 ? exports.alloc(BigInt(arr.length * stride * 8)) : 0n;
          const view = new BigInt64Array(memory.buffer);
          for (let ai = 0; ai < arr.length; ai++) {
            const obj = (arr[ai] ?? {}) as Record<string, unknown>;
            const base = Number(ptr >> 3n) + ai * stride;
            for (let fi = 0; fi < elemRec.fields.length; fi++) {
              view[base + fi] = toI64(obj[elemRec.fields[fi].name]);
            }
          }
        } else {
          ptr = arr.length > 0 ? exports.alloc(BigInt(arr.length * 8)) : 0n;
          const view = new BigInt64Array(memory.buffer);
          const base = Number(ptr >> 3n);
          for (let ai = 0; ai < arr.length; ai++) {
            view[base + ai] = toI64(arr[ai]);
          }
        }
        wasmArgs.push(ptr, len);
      } else {
        wasmArgs.push(toI64(val));
      }
    }

    const raw = exports[fnName](...wasmArgs);
    const retRec = recordMap.get(fnMeta.return_type);
    let decoded: unknown;
    if (retRec) {
      const view = new BigInt64Array(memory.buffer);
      const base = Number(raw >> 3n);
      const out: Record<string, unknown> = {};
      for (let fi = 0; fi < retRec.fields.length; fi++) {
        const f = retRec.fields[fi];
        out[f.name] = f.type === "Bool" ? view[base + fi] !== 0n : Number(view[base + fi]);
      }
      decoded = out;
    } else if (fnMeta.return_type === "Bool") {
      decoded = raw !== 0n;
    } else {
      decoded = Number(raw);
    }

    return {
      ok: true,
      runtime: "browser-wasm",
      fn: fnName,
      result: decoded,
      elapsed_ms: Number((performance.now() - t0).toFixed(3)),
    };
  } catch (err: any) {
    return {
      ok: false,
      runtime: "browser-wasm",
      fn: fnName,
      error: err?.message ? String(err.message) : "FORGE_FUEL_EXHAUSTED",
    };
  }
}
