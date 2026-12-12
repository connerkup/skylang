"""Shared persistent Worker + SharedArrayBuffer + Atomics.wait pool bridge for polyglot fabrics (`v0.7`)."""

from __future__ import annotations

FABRIC_POOL_HELPER = '''
import { Worker as _FabricWorker } from "node:worker_threads";
import { spawnSync as _fabricOneShotSpawnSync } from "node:child_process";

const _FABRIC_WORKER_JS = `
const { parentPort, workerData } = require("node:worker_threads");
const { spawn } = require("node:child_process");

const sig = new Int32Array(workerData.sab, 0, 4);
const dataView = new Uint8Array(workerData.sab, 16);
const cap = dataView.byteLength;
const child = spawn(workerData.cmd, workerData.cmdArgs, {
  stdio: ["pipe", "pipe", "pipe"],
  windowsHide: true,
  env: {
    ...process.env,
    SKYLANG_FABRIC_MEMORY_MB: String(workerData.memoryMb || 256),
  },
});
Atomics.store(sig, 2, child.pid || 0);

let buf = "";
let exited = false;

function writePayload(status, text) {
  const bytes = Buffer.from(text, "utf8");
  const n = Math.min(bytes.length, cap);
  dataView.set(bytes.subarray(0, n), 0);
  Atomics.store(sig, 1, n);
  Atomics.store(sig, 0, status);
  Atomics.notify(sig, 0);
}

child.stdout.on("data", (chunk) => {
  buf += chunk.toString("utf8");
  let idx;
  while ((idx = buf.indexOf(String.fromCharCode(10))) >= 0) {
    const line = buf.slice(0, idx).trim();
    buf = buf.slice(idx + 1);
    if (!line) continue;
    try {
      const msg = JSON.parse(line);
      if (msg && msg.ready === true) {
        Atomics.store(sig, 0, 3);
        Atomics.notify(sig, 0);
      } else {
        writePayload(1, line);
      }
    } catch {
      writePayload(2, JSON.stringify({ ok: false, error: "INVALID_JSON_FROM_FABRIC" }));
    }
  }
});

child.on("error", (err) => {
  exited = true;
  writePayload(2, JSON.stringify({ ok: false, error: String(err && err.message ? err.message : err) }));
});

child.on("exit", (code) => {
  exited = true;
  if (Atomics.load(sig, 0) === 0) {
    writePayload(2, JSON.stringify({ ok: false, error: "FABRIC_EXITED_" + String(code) }));
  }
});

parentPort.on("message", (m) => {
  if (m && m.type === "shutdown") {
    try { child.kill("SIGKILL"); } catch {}
    process.exit(0);
  }
  if (m && m.type === "call") {
    if (exited || !child.stdin || child.stdin.destroyed) {
      writePayload(2, JSON.stringify({ ok: false, error: "FABRIC_STREAM_CLOSED" }));
      return;
    }
    child.stdin.write(m.payload);
  }
});
`;

interface _FabricPoolEntry {
  worker: _FabricWorker;
  sab: SharedArrayBuffer;
  sig: Int32Array;
  buf: Uint8Array;
  ready: boolean;
}

const _FABRIC_POOLS = new Map<string, _FabricPoolEntry>();
const _FABRIC_RR = new Map<string, number>();

function _destroyFabricPool(poolKey: string): void {
  const entry = _FABRIC_POOLS.get(poolKey);
  if (!entry) return;
  _FABRIC_POOLS.delete(poolKey);
  const pid = Atomics.load(entry.sig, 2);
  if (pid > 0) {
    try { process.kill(pid, "SIGKILL"); } catch {}
  }
  try { entry.worker.terminate(); } catch {}
}

export function shutdownFabricPools(): void {
  for (const key of Array.from(_FABRIC_POOLS.keys())) {
    _destroyFabricPool(key);
  }
}

process.once("exit", () => {
  shutdownFabricPools();
});

function _getOrSpawnPool(
  poolKey: string,
  cmd: string,
  cmdArgs: string[],
  bootTimeoutMs: number,
  waitForReady: boolean,
  memoryMb = 256
): _FabricPoolEntry {
  const existing = _FABRIC_POOLS.get(poolKey);
  if (existing && existing.ready) {
    const pid = Atomics.load(existing.sig, 2);
    if (pid > 0) return existing;
    _destroyFabricPool(poolKey);
  }
  if (existing) _destroyFabricPool(poolKey);

  const sab = new SharedArrayBuffer(1024 * 1024 + 16);
  const sig = new Int32Array(sab, 0, 4);
  const buf = new Uint8Array(sab, 16);
  const worker = new _FabricWorker(_FABRIC_WORKER_JS, {
    eval: true,
    workerData: { sab, cmd, cmdArgs, memoryMb },
  });
  worker.unref();
  const entry: _FabricPoolEntry = { worker, sab, sig, buf, ready: !waitForReady };
  _FABRIC_POOLS.set(poolKey, entry);

  if (waitForReady) {
    Atomics.store(sig, 0, 0);
    const w = Atomics.wait(sig, 0, 0, Math.max(bootTimeoutMs, 10000));
    const st = Atomics.load(sig, 0);
    if (w === "timed-out" || st !== 3) {
      _destroyFabricPool(poolKey);
      throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
    }
    entry.ready = true;
  }
  return entry;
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
): any {
  const capped = Math.max(1, Math.min(8, Math.floor(poolSize || 1)));
  const slot = (_FABRIC_RR.get(poolKey) ?? 0) % capped;
  _FABRIC_RR.set(poolKey, slot + 1);
  const slotKey = `${poolKey}#${slot}`;
  const entry = _getOrSpawnPool(slotKey, cmd, cmdArgs, timeoutMs, waitForReady, memoryMb);
  Atomics.store(entry.sig, 1, 0);
  Atomics.store(entry.sig, 0, 0);
  entry.worker.postMessage({ type: "call", payload: JSON.stringify(reqObj) + "\\n" });
  const waitRes = Atomics.wait(entry.sig, 0, 0, timeoutMs);
  if (waitRes === "timed-out") {
    _destroyFabricPool(slotKey);
    throw new HttpError(504, "FABRIC_TIMEOUT");
  }
  const status = Atomics.load(entry.sig, 0);
  const byteLen = Atomics.load(entry.sig, 1);
  const raw = Buffer.from(entry.sab, 16, byteLen).toString("utf8");
  if (status !== 1) {
    _destroyFabricPool(slotKey);
    throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
  }
  let parsed: any;
  try {
    parsed = JSON.parse(raw || "{}");
  } catch {
    _destroyFabricPool(slotKey);
    throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
  }
  if (!parsed || parsed.ok !== true) {
    throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
  }
  Atomics.add(entry.sig, 3, 1);
  return parsed.value;
}

function _invokeOneShotFabric(binPath: string, fnName: string, args: unknown[], timeoutMs: number): any {
  const res = _fabricOneShotSpawnSync(binPath, [fnName], {
    input: JSON.stringify({ fn: fnName, args }),
    encoding: "utf8",
    timeout: timeoutMs,
    windowsHide: true,
  });
  if ((res.error && (res.error as any).code === "ETIMEDOUT") || res.signal === "SIGTERM" || res.signal === "SIGKILL") {
    throw new HttpError(504, "FABRIC_TIMEOUT");
  }
  if (res.error || res.status !== 0) {
    throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
  }
  try {
    const parsed = JSON.parse((res.stdout || "").trim() || "{}");
    if (!parsed || parsed.ok !== true) throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
    return parsed.value;
  } catch (e) {
    if (e instanceof HttpError) throw e;
    throw new HttpError(502, "FABRIC_RUNTIME_ERROR");
  }
}
'''
