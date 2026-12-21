"""Shared asynchronous bridge for persistent and one-shot polyglot fabrics."""

from __future__ import annotations

FABRIC_POOL_HELPER = '''
import { Worker as _FabricWorker } from "node:worker_threads";
import { spawn as _fabricSpawn } from "node:child_process";

const _FABRIC_OUTPUT_LIMIT = 1024 * 1024;
const _FABRIC_WORKER_JS = `
const { parentPort, workerData } = require("node:worker_threads");
const { spawn } = require("node:child_process");

const child = spawn(workerData.cmd, workerData.cmdArgs, {
  stdio: ["pipe", "pipe", "ignore"],
  windowsHide: true,
  env: {
    ...process.env,
    SKYLANG_FABRIC_MEMORY_MB: String(workerData.memoryMb || 256),
  },
});
parentPort.postMessage({ type: "pid", pid: child.pid });

let buf = "";

function fail() {
  parentPort.postMessage({ type: "error" });
}

child.stdout.setEncoding("utf8");
child.stdout.on("data", (chunk) => {
  buf += chunk;
  let idx;
  while ((idx = buf.indexOf(String.fromCharCode(10))) >= 0) {
    const line = buf.slice(0, idx).trim();
    buf = buf.slice(idx + 1);
    if (!line) continue;
    try {
      if (Buffer.byteLength(line) > workerData.outputLimit) {
        fail();
        return;
      }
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
  if (Buffer.byteLength(buf) > workerData.outputLimit) fail();
});

child.on("error", fail);
child.on("exit", () => parentPort.postMessage({ type: "pid", pid: undefined }));
child.on("close", fail);
child.stdin.on("error", fail);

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
  memoryMb: number
): _FabricPoolEntry {
  const worker = new _FabricWorker(_FABRIC_WORKER_JS, {
    eval: true,
    workerData: { cmd, cmdArgs, waitForReady, memoryMb, outputLimit: _FABRIC_OUTPUT_LIMIT },
  });
  const entry: _FabricPoolEntry = { worker };
  slot.entry = entry;
  const fail = () => _destroyFabricWorker(slot, entry);
  worker.on("error", fail);
  worker.on("exit", fail);
  worker.on("message", (msg) => {
    if (msg.type === "pid") {
      entry.pid = msg.pid;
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

function _invokePooledFabric(
  poolKey: string,
  cmd: string,
  cmdArgs: string[],
  reqObj: Record<string, unknown>,
  timeoutMs: number,
  waitForReady = true,
  poolSize = 1,
  memoryMb = 256
): Promise<any> {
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
    const payload = JSON.stringify(reqObj) + "\\n";
    let entry = slot.entry;
    if (!entry) {
      entry = _spawnFabricWorker(slot, cmd, cmdArgs, waitForReady, memoryMb);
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

function _invokeOneShotFabric(binPath: string, fnName: string, args: unknown[], timeoutMs: number, idempotencyKey?: string): Promise<any> {
  return new Promise((resolve, reject) => {
    const input = JSON.stringify({ idempotency_key: idempotencyKey, fn: fnName, args });
    const child = _fabricSpawn(binPath, [fnName], { windowsHide: true });
    const stdout: Buffer[] = [];
    let stdoutBytes = 0;
    let stderrBytes = 0;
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
      if (stdoutBytes > _FABRIC_OUTPUT_LIMIT) fail();
      else stdout.push(chunk);
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderrBytes += chunk.length;
      if (stderrBytes > _FABRIC_OUTPUT_LIMIT) fail();
    });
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
'''
