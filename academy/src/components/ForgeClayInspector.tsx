import { useEffect, useState } from "react";
import type {
  ClayAnalysisResult,
  ClayExecuteResult,
  ForgeAnalysisResult,
  ForgeExecuteResult,
} from "../types";
import { executeClay, executeForge } from "../wasmEngine";

type ForgeTab = "run" | "clay";
type ClayTab = "run" | "isa" | "outline";

interface ForgeClayInspectorProps {
  lang: "forge" | "clay";
  source: string;
  forgeAnalysis: ForgeAnalysisResult | null;
  clayAnalysis: ClayAnalysisResult | null;
  onJumpToLine: (line: number) => void;
  onOpenClay: (clayCode: string) => void;
  onLiveRunTested?: () => void;
}

function defaultForgeArg(paramName: string): string {
  switch (paramName) {
    case "amount":
      return "10000";
    case "bps":
      return "250";
    case "units":
      return "25";
    case "unit_weight_kg":
      return "10";
    case "max_crate_kg":
      return "100";
    case "unit_price_minor":
      return "500";
    case "discount_bps":
      return "1000";
    case "a":
      return "20";
    case "b":
      return "2";
    default:
      return "10";
  }
}

export function ForgeClayInspector({
  lang,
  source,
  forgeAnalysis,
  clayAnalysis,
  onJumpToLine,
  onOpenClay,
  onLiveRunTested,
}: ForgeClayInspectorProps) {
  const [forgeTab, setForgeTab] = useState<ForgeTab>("run");
  const [clayTab, setClayTab] = useState<ClayTab>("run");

  // Forge run state
  const [selectedForgeFn, setSelectedForgeFn] = useState<string>("");
  const [forgeArgs, setForgeArgs] = useState<Record<string, string>>({});
  const [forgeFuel, setForgeFuel] = useState<string>("10000");
  const [forgeRunBusy, setForgeRunBusy] = useState(false);
  const [forgeRunResult, setForgeRunResult] = useState<ForgeExecuteResult | null>(null);

  // Clay run state
  const [selectedClayFn, setSelectedClayFn] = useState<string>("main");
  const [clayArgs, setClayArgs] = useState<Record<string, string>>({});
  const [clayFuel, setClayFuel] = useState<string>("10000");
  const [clayRunBusy, setClayRunBusy] = useState(false);
  const [clayRunResult, setClayRunResult] = useState<ClayExecuteResult | null>(null);

  // Clear stale run results when source changes
  useEffect(() => {
    setForgeRunResult(null);
    setClayRunResult(null);
  }, [source]);

  // Keep selected Forge function valid
  const forgeFns = forgeAnalysis?.functions ?? [];
  const activeForgeFn =
    forgeFns.find((f) => f.name === selectedForgeFn) ?? forgeFns[0] ?? null;

  useEffect(() => {
    if (activeForgeFn && activeForgeFn.name !== selectedForgeFn) {
      setSelectedForgeFn(activeForgeFn.name);
    }
    if (activeForgeFn) {
      setForgeArgs((prev) => {
        const next: Record<string, string> = {};
        for (const p of activeForgeFn.params) {
          next[p.name] = prev[p.name] ?? defaultForgeArg(p.name);
        }
        return next;
      });
    }
  }, [activeForgeFn?.name, forgeFns.length]);

  // Keep selected Clay function valid, preferring "main"
  const clayFns = clayAnalysis?.functions ?? [];
  const activeClayFn =
    clayFns.find((f) => f.name === selectedClayFn) ??
    clayFns.find((f) => f.name === "main") ??
    clayFns[0] ??
    null;

  useEffect(() => {
    if (activeClayFn && activeClayFn.name !== selectedClayFn) {
      setSelectedClayFn(activeClayFn.name);
    }
    if (activeClayFn) {
      setClayArgs((prev) => {
        const next: Record<string, string> = {};
        for (const p of activeClayFn.params) {
          next[p.name] = prev[p.name] ?? defaultForgeArg(p.name);
        }
        return next;
      });
    }
  }, [activeClayFn?.name, clayFns.length]);

  async function handleRunForge() {
    if (!activeForgeFn) return;
    setForgeRunBusy(true);
    try {
      const parsedArgs: Record<string, number | string> = {};
      for (const p of activeForgeFn.params) {
        const raw = (forgeArgs[p.name] ?? "0").trim();
        const num = Number(raw);
        parsedArgs[p.name] = Number.isFinite(num) && raw !== "" ? Math.trunc(num) : raw;
      }
      const fuelNum = Math.max(1, Math.trunc(Number(forgeFuel) || 10000));
      const res = await executeForge({
        source,
        function: activeForgeFn.name,
        args: parsedArgs,
        fuel: fuelNum,
      });
      onLiveRunTested?.();
      setForgeRunResult(res);
    } finally {
      setForgeRunBusy(false);
    }
  }

  async function handleRunClay() {
    if (!activeClayFn) return;
    setClayRunBusy(true);
    try {
      const argsList: (number | string)[] = activeClayFn.params.map((p) => {
        const raw = (clayArgs[p.name] ?? "0").trim();
        const num = Number(raw);
        return Number.isFinite(num) && raw !== "" ? Math.trunc(num) : raw;
      });
      const fuelNum = Math.max(1, Math.trunc(Number(clayFuel) || 10000));
      const res = await executeClay({
        source,
        function: activeClayFn.name,
        args: argsList,
        fuel: fuelNum,
      });
      onLiveRunTested?.();
      setClayRunResult(res);
    } finally {
      setClayRunBusy(false);
    }
  }

  if (lang === "forge") {
    return (
      <section className="inspector-pane" aria-label="Forge Verification Inspector">
        <div className="tab-bar" role="tablist">
          <button
            role="tab"
            aria-selected={forgeTab === "run"}
            className={forgeTab === "run" ? "tab-btn active" : "tab-btn"}
            onClick={() => setForgeTab("run")}
          >
            Live Run
          </button>
          <button
            role="tab"
            aria-selected={forgeTab === "clay"}
            className={forgeTab === "clay" ? "tab-btn active" : "tab-btn"}
            onClick={() => setForgeTab("clay")}
          >
            Clay + VM
          </button>
        </div>

        <div className="inspector-body">
          {!forgeAnalysis && <p className="muted">Waiting for Forge Wasm verifier...</p>}

          {forgeAnalysis && forgeTab === "run" && (
            <div className="stack">
              <div className={`verdict-banner ${forgeAnalysis.passed ? "pass" : "fail"}`}>
                <div>
                  <strong>
                    {forgeAnalysis.passed ? "VERIFIED" : "FAIL-CLOSED"} ·{" "}
                    {forgeAnalysis.module ?? "Forge .z"}
                  </strong>
                  <p>
                    {forgeAnalysis.obligations_count} obligations evaluated ·{" "}
                    {forgeAnalysis.elapsed_ms.toFixed(1)} ms
                  </p>
                </div>
                <span className="tier-badge">
                  {forgeAnalysis.halted ? "HALTED" : `${forgeAnalysis.functions.length} fn`}
                </span>
              </div>

              {forgeAnalysis.diagnostics.length > 0 && (
                <div className="stack-sm">
                  <h4>Diagnostics</h4>
                  {forgeAnalysis.diagnostics.map((d, idx) => (
                    <button
                      key={`${d.code}-${d.line}-${idx}`}
                      className="diag-card"
                      onClick={() => onJumpToLine(d.line)}
                    >
                      <div className="diag-head">
                        <span className="diag-code">{d.code}</span>
                        <span className="muted">
                          line {d.line}:{d.col}
                        </span>
                      </div>
                      <p>{d.message}</p>
                    </button>
                  ))}
                </div>
              )}

              {forgeFns.length === 0 ? (
                <p className="muted">No functions parsed in this Forge module.</p>
              ) : (
                <div className="run-card">
                  <div className="run-card-head">
                    <div className="run-contract-picker">
                      <label htmlFor="forge-fn-select" className="muted">
                        Function
                      </label>
                      <select
                        id="forge-fn-select"
                        value={activeForgeFn?.name ?? ""}
                        onChange={(e) => setSelectedForgeFn(e.target.value)}
                      >
                        {forgeFns.map((f) => (
                          <option key={f.name} value={f.name}>
                            {f.name}({f.params.map((p) => p.name).join(", ")})
                          </option>
                        ))}
                      </select>
                    </div>
                    <button
                      className="btn-primary"
                      onClick={() => void handleRunForge()}
                      disabled={forgeRunBusy || !activeForgeFn}
                    >
                      {forgeRunBusy ? "Running..." : "Run"}
                    </button>
                  </div>

                  {activeForgeFn && (
                    <div className="run-form">
                      {activeForgeFn.params.map((p) => (
                        <div key={p.name} className="run-field">
                          <div className="run-field-head">
                            <label htmlFor={`forge-arg-${p.name}`}>{p.name}</label>
                            <code>{p.type_name}</code>
                          </div>
                          <div className="run-input-row">
                            <input
                              id={`forge-arg-${p.name}`}
                              type="text"
                              value={forgeArgs[p.name] ?? ""}
                              onChange={(e) =>
                                setForgeArgs((prev) => ({ ...prev, [p.name]: e.target.value }))
                              }
                            />
                          </div>
                        </div>
                      ))}

                      <div className="run-field">
                        <div className="run-field-head">
                          <label htmlFor="forge-fuel-input">fuel limit</label>
                          <code>{activeForgeFn.fuel ? `fn cap ${activeForgeFn.fuel}` : "bounded"}</code>
                        </div>
                        <div className="run-input-row">
                          <input
                            id="forge-fuel-input"
                            type="text"
                            value={forgeFuel}
                            onChange={(e) => setForgeFuel(e.target.value)}
                          />
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {forgeRunResult && (
                <div className="stack-sm">
                  <div className={`verdict-banner ${forgeRunResult.ok ? "pass" : "fail"}`}>
                    <div>
                      <strong>
                        {forgeRunResult.ok
                          ? `Result: ${String(forgeRunResult.result)}`
                          : `Halted (${forgeRunResult.error_kind ?? "error"})`}
                      </strong>
                      <p>
                        {forgeRunResult.ok
                          ? `${forgeRunResult.function} returned cleanly`
                          : forgeRunResult.error ?? "Execution rejected"}
                      </p>
                    </div>
                    <span className="tier-badge">{forgeRunResult.fuel_used} fuel</span>
                  </div>

                  {forgeRunResult.trace.length > 0 && (
                    <div className="stack-xs">
                      <h4>Execution Trace</h4>
                      <div className="trace-list">
                        {forgeRunResult.trace.map((t, idx) => (
                          <button
                            key={`${t.line}-${idx}`}
                            className={`trace-step ${t.kind === "error" ? "err" : ""}`}
                            onClick={() => onJumpToLine(t.line)}
                          >
                            <span className="trace-ln">L{t.line}</span>
                            <span className="trace-kind">{t.kind}</span>
                            <span className="trace-detail">{t.detail}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {forgeAnalysis && forgeTab === "clay" && (
            <div className="stack">
              <div className="stack-sm">
                <div className="run-card-head">
                  <h4>Lowered Clay (.ly)</h4>
                  <button
                    className="btn-secondary"
                    disabled={!forgeAnalysis.emitted_clay}
                    onClick={() => onOpenClay(forgeAnalysis.emitted_clay)}
                  >
                    Open Lowered Clay →
                  </button>
                </div>
                <pre className="code-preview">
                  {forgeAnalysis.emitted_clay || "// Fix Forge diagnostics to emit Clay."}
                </pre>
              </div>

              {forgeAnalysis.structs.length > 0 && (
                <div className="stack-sm">
                  <h4>Struct & Joint Layouts</h4>
                  {forgeAnalysis.structs.map((st) => (
                    <div key={st.name} className="run-table-wrap">
                      <div className="run-table-title">
                        <strong>{st.name}</strong>
                        <span className="tier-pill">
                          {st.size_bytes}B · {st.packed ? "@packed" : `align ${st.align ?? 8}`}
                        </span>
                      </div>
                      <div className="run-table-scroll">
                        <table className="run-table">
                          <thead>
                            <tr>
                              <th>Offset</th>
                              <th>Field</th>
                              <th>Type</th>
                            </tr>
                          </thead>
                          <tbody>
                            {st.fields.map((f) => (
                              <tr key={`${st.name}-${f.name}`}>
                                <td>+{f.offset}</td>
                                <td>{f.name}</td>
                                <td>{f.type_name}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div className="stack-sm">
                <h4>SkyLang VM Disassembly (16-reg ISA)</h4>
                <pre className="code-preview">
                  {forgeAnalysis.emitted_vm_asm || "; No VM instructions emitted."}
                </pre>
              </div>

              {forgeAnalysis.obligations.length > 0 && (
                <div className="stack-sm">
                  <h4>Proof Obligations ({forgeAnalysis.obligations.length})</h4>
                  {forgeAnalysis.obligations.map((ob, idx) => (
                    <div key={`${ob.function}-${ob.kind}-${idx}`} className="ob-card">
                      <div className="ob-head">
                        <strong>
                          {ob.function} · {ob.kind}
                        </strong>
                        <span className="tier-pill">
                          {ob.status} · {ob.proof_tier}
                        </span>
                      </div>
                      <div className="ob-formula">{ob.formula}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </section>
    );
  }

  // Clay inspector
  return (
    <section className="inspector-pane" aria-label="Clay VM Inspector">
      <div className="tab-bar" role="tablist">
        <button
          role="tab"
          aria-selected={clayTab === "run"}
          className={clayTab === "run" ? "tab-btn active" : "tab-btn"}
          onClick={() => setClayTab("run")}
        >
          Live Run
        </button>
        <button
          role="tab"
          aria-selected={clayTab === "isa"}
          className={clayTab === "isa" ? "tab-btn active" : "tab-btn"}
          onClick={() => setClayTab("isa")}
        >
          VM ISA
        </button>
        <button
          role="tab"
          aria-selected={clayTab === "outline"}
          className={clayTab === "outline" ? "tab-btn active" : "tab-btn"}
          onClick={() => setClayTab("outline")}
        >
          Outline
        </button>
      </div>

      <div className="inspector-body">
        {!clayAnalysis && <p className="muted">Waiting for Clay Wasm VM...</p>}

        {clayAnalysis && clayTab === "run" && (
          <div className="stack">
            {clayAnalysis.diagnostics.length > 0 && (
              <div className="stack-sm">
                {clayAnalysis.diagnostics.map((d, idx) => (
                  <button
                    key={`${d.code}-${d.line}-${idx}`}
                    className="diag-card"
                    onClick={() => onJumpToLine(d.line)}
                  >
                    <div className="diag-head">
                      <span className="diag-code">{d.code}</span>
                      <span className="muted">
                        line {d.line}:{d.col}
                      </span>
                    </div>
                    <p>{d.message}</p>
                  </button>
                ))}
              </div>
            )}

            {clayFns.length === 0 ? (
              <p className="muted">No functions parsed in this Clay module.</p>
            ) : (
              <div className="run-card">
                <div className="run-card-head">
                  <div className="run-contract-picker">
                    <label htmlFor="clay-fn-select" className="muted">
                      Function
                    </label>
                    <select
                      id="clay-fn-select"
                      value={activeClayFn?.name ?? ""}
                      onChange={(e) => setSelectedClayFn(e.target.value)}
                    >
                      {clayFns.map((f) => (
                        <option key={f.name} value={f.name}>
                          {f.name}({f.params.map((p) => p.name).join(", ")})
                        </option>
                      ))}
                    </select>
                  </div>
                  <button
                    className="btn-primary"
                    onClick={() => void handleRunClay()}
                    disabled={clayRunBusy || !activeClayFn}
                  >
                    {clayRunBusy ? "Running..." : "Run"}
                  </button>
                </div>

                {activeClayFn && (
                  <div className="run-form">
                    {activeClayFn.params.map((p) => (
                      <div key={p.name} className="run-field">
                        <div className="run-field-head">
                          <label htmlFor={`clay-arg-${p.name}`}>{p.name}</label>
                          <code>{p.type_name}</code>
                        </div>
                        <div className="run-input-row">
                          <input
                            id={`clay-arg-${p.name}`}
                            type="text"
                            value={clayArgs[p.name] ?? ""}
                            onChange={(e) =>
                              setClayArgs((prev) => ({ ...prev, [p.name]: e.target.value }))
                            }
                          />
                        </div>
                      </div>
                    ))}

                    <div className="run-field">
                      <div className="run-field-head">
                        <label htmlFor="clay-fuel-input">fuel limit</label>
                        <code>steps</code>
                      </div>
                      <div className="run-input-row">
                        <input
                          id="clay-fuel-input"
                          type="text"
                          value={clayFuel}
                          onChange={(e) => setClayFuel(e.target.value)}
                        />
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}

            {clayRunResult && (
              <div className="stack-sm">
                <div className={`verdict-banner ${clayRunResult.ok ? "pass" : "fail"}`}>
                  <div>
                    <strong>
                      {clayRunResult.ok
                        ? `Result: ${String(clayRunResult.result)}`
                        : `Halted (${clayRunResult.error_kind ?? "error"})`}
                    </strong>
                    <p>
                      {clayRunResult.ok
                        ? `${clayRunResult.function} · ${clayRunResult.heap_words} heap words`
                        : clayRunResult.error ?? "VM halted"}
                    </p>
                  </div>
                  <span className="tier-badge">{clayRunResult.fuel_used} fuel</span>
                </div>

                {clayRunResult.stdout.length > 0 && (
                  <div className="stack-xs">
                    <h4>Stdout</h4>
                    <pre className="code-preview">{clayRunResult.stdout.join("\n")}</pre>
                  </div>
                )}

                {clayRunResult.trace.length > 0 && (
                  <div className="stack-xs">
                    <h4>VM Trace</h4>
                    <div className="trace-list">
                      {clayRunResult.trace.map((t, idx) => (
                        <button
                          key={`${t.line}-${idx}`}
                          className={`trace-step ${t.kind === "error" ? "err" : ""}`}
                          onClick={() => onJumpToLine(t.line)}
                        >
                          <span className="trace-ln">L{t.line}</span>
                          <span className="trace-kind">{t.kind}</span>
                          <span className="trace-detail">{t.detail}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {clayAnalysis && clayTab === "isa" && (
          <div className="stack">
            <div className={`verdict-banner ${clayAnalysis.passed ? "pass" : "fail"}`}>
              <div>
                <strong>{clayAnalysis.passed ? "LOWERED · READY" : "SYNTAX ERROR"}</strong>
                <p>
                  {clayAnalysis.functions.length} functions ·{" "}
                  {clayAnalysis.elapsed_ms.toFixed(1)} ms
                </p>
              </div>
              <span className="tier-badge">16-reg VM</span>
            </div>
            <pre className="code-preview">
              {clayAnalysis.emitted_vm_asm || "; No instructions disassembled."}
            </pre>
          </div>
        )}

        {clayAnalysis && clayTab === "outline" && (
          <div className="stack-sm">
            <h4>Functions</h4>
            {clayFns.map((f) => (
              <button
                key={f.name}
                className="sym-btn"
                onClick={() => onJumpToLine(f.line)}
              >
                <strong>{f.name}</strong>
                <span className="muted">
                  ({f.params.map((p) => `${p.name}: ${p.type_name}`).join(", ")})
                  {f.return_type ? ` -> ${f.return_type}` : ""}
                </span>
                <span className="tier-pill">
                  {f.thin_frame_ok ? "thin-frame ok" : "spill/alloc"}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
