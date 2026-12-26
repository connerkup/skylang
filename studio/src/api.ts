import type { RuntimeState, StudioProjectPayload } from "./types";

async function jsonReq<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || data.code || `HTTP ${res.status}`);
  }
  return data as T;
}

export const studioApi = {
  getProject: () => jsonReq<StudioProjectPayload>("/api/project"),
  saveFile: (path: string, content: string) =>
    jsonReq<StudioProjectPayload>("/api/file", {
      method: "PUT",
      body: JSON.stringify({ path, content }),
    }),
  applyScenario: (id: string) =>
    jsonReq<StudioProjectPayload>("/api/scenario", {
      method: "POST",
      body: JSON.stringify({ id }),
    }),
  resetProject: () =>
    jsonReq<StudioProjectPayload>("/api/reset", {
      method: "POST",
      body: JSON.stringify({}),
    }),
  applyMigration: () =>
    jsonReq<{ ok: boolean; migration_name: string; migration_sql: string; project: StudioProjectPayload }>(
      "/api/migrate",
      {
        method: "POST",
        body: JSON.stringify({ apply: true }),
      }
    ),
  evalWasm: (joint: string, fn: string, args: number[]) =>
    jsonReq<{ ok: boolean; result?: number; raw?: string; wasm_bytes?: number; elapsed_ms?: number; error?: string }>(
      "/api/wasm-eval",
      {
        method: "POST",
        body: JSON.stringify({ joint, fn, args }),
      }
    ),
  getRuntimeState: () => jsonReq<RuntimeState>("/api/runtime/state"),
  seedRuntime: () =>
    jsonReq<RuntimeState>("/api/runtime/seed", {
      method: "POST",
      body: JSON.stringify({}),
    }),
  executeRuntime: (operation: string, payload: Record<string, any>) =>
    jsonReq<RuntimeState>("/api/runtime/execute", {
      method: "POST",
      body: JSON.stringify({ operation, payload }),
    }),
  collapse: (mode: "plan" | "defaults") =>
    jsonReq<Record<string, any>>("/api/collapse", {
      method: "POST",
      body: JSON.stringify({ mode }),
    }),
};
