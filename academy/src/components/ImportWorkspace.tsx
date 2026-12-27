import React, { useCallback, useEffect, useState } from "react";
import { IMPORT_PRESETS } from "../importPresets";
import type { ImportKind, WasmImportResult } from "../types";
import { importSourceWasm } from "../wasmEngine";

interface ImportWorkspaceProps {
  onOpenInSandbox: (sourceLx: string, systemName: string) => void;
  onElapsedMsChange: (ms: number | null) => void;
  onWasmReadyChange: (ready: boolean) => void;
}

type ImportTab = "lx" | "plan";

function formatLiftPlan(res: WasmImportResult): string {
  const tasks = res.lift_plan ?? [];
  const invs = res.invariants_inferred ?? [];
  const lines = [
    `schema: ${res.schema ?? "skylang.lift_plan.v1"}`,
    `system: ${res.system_name ?? "unknown"}`,
    `verified_e3: ${res.verified_e3} (${res.check_obligations ?? 0} obligations)`,
    `invariants_inferred: ${invs.length}`,
    "",
  ];
  for (const inv of invs) {
    lines.push(`  invariant ${inv.entity}.${inv.name}: ${inv.expr}`);
  }
  if (invs.length > 0) lines.push("");
  if (tasks.length === 0) {
    lines.push("No follow-up lift tasks needed.");
  } else {
    lines.push(`lift_plan (${tasks.length} tasks for human or coding agent):`);
    for (const t of tasks) {
      lines.push(`  [${t.id}] ${t.priority}/${t.category} ${t.target}: ${t.reason}`);
      if (t.suggested_lx) {
        lines.push(`      suggested: ${t.suggested_lx}`);
      }
    }
  }
  return lines.join("\n");
}

export function ImportWorkspace({
  onOpenInSandbox,
  onElapsedMsChange,
  onWasmReadyChange,
}: ImportWorkspaceProps) {
  const [kind, setKind] = useState<ImportKind>("sql");
  const [source, setSource] = useState<string>(IMPORT_PRESETS[0].source);
  const [systemName, setSystemName] = useState<string>(IMPORT_PRESETS[0].systemName);
  const [tab, setTab] = useState<ImportTab>("lx");
  const [result, setResult] = useState<WasmImportResult | null>(null);

  const runImport = useCallback(
    async (k: ImportKind, src: string, name: string) => {
      try {
        const res = await importSourceWasm(k, src, name);
        onWasmReadyChange(true);
        onElapsedMsChange(res.elapsed_ms);
        setResult(res);
      } catch (err) {
        onWasmReadyChange(false);
        setResult({
          ok: false,
          error: String(err),
          lift_plan: [],
          source_lx: "",
          verified_e3: false,
          elapsed_ms: 0,
        });
      }
    },
    [onElapsedMsChange, onWasmReadyChange]
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      void runImport(kind, source, systemName);
    }, 100);
    return () => clearTimeout(timer);
  }, [kind, source, systemName, runImport]);

  function selectPreset(id: ImportKind) {
    const preset = IMPORT_PRESETS.find((p) => p.id === id) ?? IMPORT_PRESETS[0];
    setKind(preset.id);
    setSource(preset.source);
    setSystemName(preset.systemName);
  }

  const activePreset = IMPORT_PRESETS.find((p) => p.id === kind) ?? IMPORT_PRESETS[0];
  const ok = Boolean(result?.ok && result?.verified_e3);

  return (
    <div className="demo-shell">
      <div className="demo-banner">
        <div className="demo-banner-left">
          <div className="demo-scenario-pills" role="tablist" aria-label="Import Source Kind">
            {IMPORT_PRESETS.map((p, idx) => (
              <button
                key={p.id}
                type="button"
                role="tab"
                aria-selected={kind === p.id}
                className={`demo-pill ${kind === p.id ? "active" : ""}`}
                onClick={() => selectPreset(p.id)}
              >
                <span className="demo-pill-num">0{idx + 1}</span>
                <span>{p.label}</span>
              </button>
            ))}
          </div>
          <p className="demo-explain">
            {activePreset.summary} Runs 100% locally in <code>skylang_wasm.wasm</code> with zero server calls.
          </p>
        </div>

        <div className="demo-actions">
          <input
            aria-label="Imported system name"
            className="sandbox-select"
            value={systemName}
            onChange={(e) => setSystemName(e.target.value)}
            placeholder="System name"
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={!result?.ok || !result?.source_lx}
            onClick={() => {
              if (result?.ok && result.source_lx) {
                onOpenInSandbox(result.source_lx, result.system_name || systemName || "ImportedSystem");
              }
            }}
          >
            Open in Sandbox
          </button>
        </div>
      </div>

      <div className="demo-grid">
        <div className="editor-pane">
          <div className="editor-header">
            <span className="editor-filename">
              {kind === "sql" ? "schema.sql" : kind === "prisma" ? "schema.prisma" : "routes.js"}
            </span>
            <button
              type="button"
              className="btn-xs"
              onClick={() => void runImport(kind, source, systemName)}
            >
              Re-import
            </button>
          </div>
          <textarea
            aria-label="Brownfield source input"
            className="import-textarea"
            spellCheck={false}
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
        </div>

        <aside className="inspector-pane" aria-label="Import Output Inspector">
          <div className="tab-bar" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "lx"}
              className={`tab-btn ${tab === "lx" ? "active" : ""}`}
              onClick={() => setTab("lx")}
            >
              Generated .lx
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "plan"}
              className={`tab-btn ${tab === "plan" ? "active" : ""}`}
              onClick={() => setTab("plan")}
            >
              Agent Lift Plan ({result?.lift_plan?.length ?? 0})
            </button>
          </div>

          <div className="inspector-body">
            <div className={`verdict-banner ${ok ? "pass" : "fail"}`}>
              <div>
                <strong>
                  {result === null
                    ? "Running skylang_wasm.wasm importer..."
                    : ok
                      ? `Imported ${result.system_name}: E3 VERIFIED`
                      : result.ok
                        ? `Imported ${result.system_name}: CHECK DIAGNOSTICS`
                        : "Import Failed"}
                </strong>
                <p>
                  {result?.ok
                    ? `${result.entities_imported ?? 0} entities · ${result.contracts_imported ?? 0} contracts · ${result.check_obligations ?? 0} obligations · ${result.elapsed_ms.toFixed(2)} ms`
                    : result?.error ?? ""}
                </p>
              </div>
            </div>

            <pre className="code-output" style={{ marginTop: 12 }}>
              {result === null
                ? "Waiting for skylang_wasm.wasm..."
                : !result.ok
                  ? `Error: ${result.error}`
                  : tab === "plan"
                    ? formatLiftPlan(result)
                    : result.source_lx}
            </pre>
          </div>
        </aside>
      </div>

      <footer className="demo-footer">
        <span>
          Cli equivalent: <code>skylang import {kind} &lt;file&gt; --out ./lifted.lx</code> or{" "}
          <code>skylang import project ./repo</code>
        </span>
        <div className="demo-footer-links">
          <a href="https://github.com/connerkup/skylang/releases/tag/v1.8.0" target="_blank" rel="noreferrer">
            Download v1.8.0 Binary
          </a>
        </div>
      </footer>
    </div>
  );
}
