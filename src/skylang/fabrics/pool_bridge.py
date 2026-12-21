"""Shared asynchronous bridge for persistent and one-shot polyglot fabrics."""

from __future__ import annotations

# Share the source with the eval worker so it runs without transpiler helpers.
_FABRIC_STDERR_CAPTURE = r'''(stderr, emit) => {
  const lineLimit = 2048;
  let line = "";
  let windowStart = -Infinity;
  let count = 0;

  function flush() {
    const message = line.trimEnd();
    line = "";
    if (!message) return;
    const now = performance.now();
    if (now - windowStart >= 1000) {
      windowStart = now;
      count = 0;
    }
    if (count++ < 10) emit(message);
  }

  stderr.setEncoding("utf8");
  stderr.on("data", (chunk) => {
    let start = 0;
    let end;
    while ((end = chunk.indexOf("\n", start)) !== -1) {
      line += chunk.slice(start, Math.min(end, start + lineLimit - line.length));
      flush();
      start = end + 1;
    }
    line += chunk.slice(start, start + lineLimit - line.length);
  });
  stderr.on("end", flush);
}'''

FABRIC_POOL_HELPER = '''
import { Worker as _FabricWorker } from "node:worker_threads";
import { spawn as _fabricSpawn } from "node:child_process";

type _FabricOutcome = "ok" | "timeout" | "error" | "precondition" | "postcondition" | "type" | "payload" | "circuit_open";

interface _FabricTransportOptions {
  name: string;
  maxPayloadBytes: number;
}

interface _FabricOptions extends _FabricTransportOptions {
  breakerFailures: number;
  breakerCooldownMs: number;
}

interface _FabricCallState {
  calls: Record<_FabricOutcome, number>;
  durationSum: number;
  durationCount: number;
  failures: number;
  generation: number;
  openUntil?: number;
  probing: boolean;
}

const _FABRIC_CALLS = new Map<string, _FabricCallState>();

function _fabricOutcome(error: unknown): _FabricOutcome {
  if (!(error instanceof HttpError)) return "error";
  switch (error.code) {
    case "FABRIC_TIMEOUT": return "timeout";
    case "FABRIC_PRECONDITION_FAILED": return "precondition";
    case "FABRIC_POSTCONDITION_FAILED": return "postcondition";
    case "FABRIC_ARGUMENT_TYPE_MISMATCH":
    case "FABRIC_RETURN_TYPE_MISMATCH": return "type";
    case "FABRIC_PAYLOAD_TOO_LARGE": return "payload";
    case "FABRIC_CIRCUIT_OPEN": return "circuit_open";
    default: return "error";
  }
}

async function _runFabricCall<T>(options: _FabricOptions, fn: string, call: () => Promise<T>): Promise<T> {
  const labels = `fabric=${JSON.stringify(options.name)},function=${JSON.stringify(fn)}`;
  let state = _FABRIC_CALLS.get(labels);
  if (!state) {
    state = {
      calls: { ok: 0, timeout: 0, error: 0, precondition: 0, postcondition: 0, type: 0, payload: 0, circuit_open: 0 },
      durationSum: 0, durationCount: 0, failures: 0, generation: 0, probing: false,
    };
    _FABRIC_CALLS.set(labels, state);
  }
  const start = performance.now();
  const generation = state.generation;
  let outcome: _FabricOutcome = "ok";
  try {
    if (state.openUntil !== undefined) {
      if (start < state.openUntil || state.probing) throw new HttpError(503, "FABRIC_CIRCUIT_OPEN");
      state.probing = true;
    }
    const value = await call();
    if (generation === state.generation) {
      state.failures = 0;
      state.openUntil = undefined;
      state.probing = false;
    }
    return value;
  } catch (error) {
    outcome = _fabricOutcome(error);
    // Calls already in flight when the breaker opened cannot change its new state.
    if (outcome !== "circuit_open" && generation === state.generation) {
      state.probing = false;
      const clientRejected = error instanceof HttpError &&
        (outcome === "precondition" || error.code === "FABRIC_ARGUMENT_TYPE_MISMATCH" ||
          (outcome === "payload" && error.status === 413));
      if (!clientRejected && (state.openUntil !== undefined || ++state.failures >= options.breakerFailures)) {
        state.openUntil = performance.now() + options.breakerCooldownMs;
        state.generation++;
      }
    }
    throw error;
  } finally {
    state.calls[outcome]++;
    state.durationCount++;
    state.durationSum += performance.now() - start;
  }
}

export function getFabricMetrics(): string {
  const lines = [
    "# TYPE skylang_fabric_calls_total counter",
    "# TYPE skylang_fabric_duration_ms_sum counter",
    "# TYPE skylang_fabric_duration_ms_count counter",
  ];
  for (const [labels, state] of _FABRIC_CALLS) {
    for (const [outcome, count] of Object.entries(state.calls)) {
      lines.push(`skylang_fabric_calls_total{${labels},outcome="${outcome}"} ${count}`);
    }
    lines.push(`skylang_fabric_duration_ms_sum{${labels}} ${state.durationSum}`, `skylang_fabric_duration_ms_count{${labels}} ${state.durationCount}`);
  }
  return lines.join("\\n") + "\\n";
}

const _DEFAULT_FABRIC_TRANSPORT = { name: "unknown", maxPayloadBytes: 1024 * 1024 };

function _checkFabricPayload(payload: string, options: _FabricTransportOptions, status: 413 | 502): void {
  if (Buffer.byteLength(payload) > options.maxPayloadBytes) {
    throw new HttpError(status, "FABRIC_PAYLOAD_TOO_LARGE");
  }
}

const _FABRIC_LOG_WINDOWS = new Map<string, { start: number; count: number }>();

function _logFabricStderr(name: string, line: string): void {
  const now = performance.now();
  let window = _FABRIC_LOG_WINDOWS.get(name);
  if (!window || now - window.start >= 1000) {
    window = { start: now, count: 0 };
    _FABRIC_LOG_WINDOWS.set(name, window);
  }
  if (window.count++ < 10) console.error(`[fabric:${name}] ${line}`);
}

const _captureFabricStderr: (
  stderr: import("node:stream").Readable, emit: (line: string) => void,
) => void = _FABRIC_STDERR_CAPTURE_SOURCE;

const _FABRIC_WORKER_JS = String.raw`
const { parentPort, workerData } = require("node:worker_threads");
const { spawn } = require("node:child_process");

const child = spawn(workerData.cmd, workerData.cmdArgs, {
  stdio: ["pipe", "pipe", "pipe"],
  windowsHide: true,
  env: {
    ...process.env,
    SKYLANG_FABRIC_MEMORY_MB: String(workerData.memoryMb || 256),
  },
});
parentPort.postMessage({ type: "pid", pid: child.pid });
const captureStderr = _FABRIC_STDERR_CAPTURE_SOURCE;
captureStderr(child.stderr, (line) => parentPort.postMessage({ type: "stderr", line }));

let parts = [];
let outputBytes = 0;
let failed = false;

function fail(type = "error") {
  if (failed) return;
  failed = true;
  child.stdout.pause();
  parentPort.postMessage({ type });
}

child.stdout.on("data", (chunk) => {
  if (failed) return;
  for (let start = 0; start < chunk.length;) {
    const end = chunk.indexOf(10, start);
    const part = chunk.subarray(start, end === -1 ? chunk.length : end);
    outputBytes += part.length;
    if (outputBytes > workerData.outputLimit) {
      fail("payload");
      return;
    }
    parts.push(part);
    if (end === -1) return;
    const line = Buffer.concat(parts, outputBytes).toString("utf8").trim();
    parts = [];
    outputBytes = 0;
    start = end + 1;
    if (!line) continue;
    try {
      const msg = JSON.parse(line);
      if (msg && msg.ready === true) {
        if (workerData.waitForReady) parentPort.postMessage({ type: "ready" });
      } else {
        parentPort.postMessage({ type: "response", result: msg });
      }
    } catch {
      fail();
      return;
    }
  }
});

child.on("error", () => fail());
child.on("exit", () => parentPort.postMessage({ type: "pid", pid: undefined }));
child.on("close", () => fail());
child.stdin.on("error", () => fail());

parentPort.on("message", (msg) => {
  if (msg.type === "shutdown") {
    child.kill("SIGKILL");
    parentPort.close();
  } else {
    child.stdin.write(msg.payload);
  }
});
`;

interface _FabricRequest {
  type: "ready" | "response";
  resolve: (result: any) => void;
  reject: (error: HttpError) => void;
  timer: ReturnType<typeof setTimeout>;
}

interface _FabricPoolEntry {
  worker: _FabricWorker;
  pid?: number;
  pending?: _FabricRequest;
}

interface _FabricPoolSlot {
  tail: Promise<void>;
  entry?: _FabricPoolEntry;
}

const _FABRIC_POOLS = new Map<string, _FabricPoolSlot>();
const _FABRIC_RR = new Map<string, number>();

function _destroyFabricWorker(
  slot: _FabricPoolSlot,
  entry: _FabricPoolEntry,
  error = new HttpError(502, "FABRIC_RUNTIME_ERROR")
): void {
  if (slot.entry !== entry) return;
  slot.entry = undefined;
  if (entry.pending) {
    clearTimeout(entry.pending.timer);
    entry.pending.reject(error);
    entry.pending = undefined;
  }
  if (entry.pid) {
    try { process.kill(entry.pid, "SIGKILL"); } catch {}
    void entry.worker.terminate();
  } else {
    // The worker may still be starting. Let it kill its child before exiting.
    entry.worker.ref();
    entry.worker.postMessage({ type: "shutdown" });
  }
}

export function shutdownFabricPools(): void {
  for (const slot of _FABRIC_POOLS.values()) {
    if (slot.entry) _destroyFabricWorker(slot, slot.entry);
  }
  _FABRIC_POOLS.clear();
  _FABRIC_RR.clear();
}

process.once("exit", shutdownFabricPools);

function _spawnFabricWorker(
  slot: _FabricPoolSlot,
  cmd: string,
  cmdArgs: string[],
  waitForReady: boolean,
  memoryMb: number,
  options: _FabricTransportOptions
): _FabricPoolEntry {
  const worker = new _FabricWorker(_FABRIC_WORKER_JS, {
    eval: true,
    workerData: { cmd, cmdArgs, waitForReady, memoryMb, outputLimit: options.maxPayloadBytes },
  });
  const entry: _FabricPoolEntry = { worker };
  slot.entry = entry;
  const fail = () => _destroyFabricWorker(slot, entry);
  worker.on("error", fail);
  worker.on("exit", fail);
  worker.on("message", (msg) => {
    if (msg.type === "pid") {
      entry.pid = msg.pid;
    } else if (msg.type === "stderr") {
      _logFabricStderr(options.name, msg.line);
    } else if (msg.type === "payload") {
      _destroyFabricWorker(slot, entry, new HttpError(502, "FABRIC_PAYLOAD_TOO_LARGE"));
    } else if (msg.type === "error") {
      fail();
    } else if (entry.pending) {
      const pending = entry.pending;
      if (msg.type !== pending.type) {
        fail();
        return;
      }
      entry.pending = undefined;
      clearTimeout(pending.timer);
      pending.resolve(msg.result);
    }
  });
  worker.unref();
  return entry;
}

function _waitForFabricWorker(
  slot: _FabricPoolSlot,
  entry: _FabricPoolEntry,
  timeoutMs: number,
  payload?: string
): Promise<any> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      _destroyFabricWorker(slot, entry, new HttpError(504, "FABRIC_TIMEOUT"));
    }, timeoutMs);
    entry.pending = { type: payload === undefined ? "ready" : "response", resolve, reject, timer };
    if (payload !== undefined) {
      try {
        entry.worker.postMessage({ type: "call", payload });
      } catch {
        _destroyFabricWorker(slot, entry);
      }
    }
  });
}

async function _invokePooledFabric(
  poolKey: string,
  cmd: string | (() => Promise<string>),
  cmdArgs: string[],
  reqObj: Record<string, unknown>,
  timeoutMs: number,
  waitForReady = true,
  poolSize = 1,
  memoryMb = 256,
  options = _DEFAULT_FABRIC_TRANSPORT
): Promise<any> {
  const input = JSON.stringify(reqObj);
  _checkFabricPayload(input, options, 413);
  const payload = input + "\\n";
  const executable = typeof cmd === "string" ? cmd : await cmd();
  const capped = Math.max(1, Math.min(8, Math.floor(poolSize || 1)));
  const index = (_FABRIC_RR.get(poolKey) ?? 0) % capped;
  _FABRIC_RR.set(poolKey, index + 1);
  const slotKey = `${poolKey}#${index}`;
  let slot = _FABRIC_POOLS.get(slotKey);
  if (!slot) {
    slot = { tail: Promise.resolve() };
    _FABRIC_POOLS.set(slotKey, slot);
  }

  // Only the head of each slot's queue can use its child's line protocol.
  const call = slot.tail.then(async () => {
    if (_FABRIC_POOLS.get(slotKey) !== slot) throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
    let entry = slot.entry;
    if (!entry) {
      entry = _spawnFabricWorker(slot, executable, cmdArgs, waitForReady, memoryMb, options);
      if (waitForReady) {
        await _waitForFabricWorker(slot, entry, Math.max(timeoutMs, 10000));
      }
    }
    const result = await _waitForFabricWorker(slot, entry, timeoutMs, payload);
    if (reqObj.idempotency_key !== undefined && result?.code === "FABRIC_RETURN_TYPE_MISMATCH") {
      throw new HttpError(502, "FABRIC_RETURN_TYPE_MISMATCH");
    }
    if (!result || result.ok !== true) throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
    return result.value;
  });
  slot.tail = call.then(() => {}, () => {});
  return call;
}

function _invokeOneShotFabric(
  binPath: string, fnName: string, args: unknown[], timeoutMs: number, idempotencyKey?: string,
  options = _DEFAULT_FABRIC_TRANSPORT,
): Promise<any> {
  return new Promise((resolve, reject) => {
    const input = JSON.stringify({ idempotency_key: idempotencyKey, fn: fnName, args });
    _checkFabricPayload(input, options, 413);
    const child = _fabricSpawn(binPath, [fnName], { windowsHide: true });
    const stdout: Buffer[] = [];
    let stdoutBytes = 0;
    let stdinFailed = false;

    function fail(error = new HttpError(502, "FABRIC_RUNTIME_ERROR")) {
      clearTimeout(timer);
      reject(error);
      child.kill("SIGKILL");
    }

    const timer = setTimeout(() => fail(new HttpError(504, "FABRIC_TIMEOUT")), timeoutMs);
    child.on("error", () => fail());
    // Let close map a child exit even if it closed stdin before reading the request.
    child.stdin.on("error", () => { stdinFailed = true; });
    child.stdout.on("data", (chunk: Buffer) => {
      stdoutBytes += chunk.length;
      if (stdoutBytes > options.maxPayloadBytes) fail(new HttpError(502, "FABRIC_PAYLOAD_TOO_LARGE"));
      else stdout.push(chunk);
    });
    _captureFabricStderr(child.stderr, (line) => _logFabricStderr(options.name, line));
    child.on("close", (code, signal) => {
      clearTimeout(timer);
      if (signal === "SIGTERM" || signal === "SIGKILL") {
        reject(new HttpError(504, "FABRIC_TIMEOUT"));
        return;
      }
      if (code === 0 && !stdinFailed) {
        try {
          const result = JSON.parse(Buffer.concat(stdout).toString("utf8").trim());
          if (result && result.ok === true) {
            resolve(result.value);
            return;
          }
        } catch {}
      }
      reject(new HttpError(502, "FABRIC_RUNTIME_ERROR"));
    });
    child.stdin.end(input);
  });
}
'''.replace("_FABRIC_STDERR_CAPTURE_SOURCE", _FABRIC_STDERR_CAPTURE)
