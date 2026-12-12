import { useState } from "react";
import { studioApi } from "../api";
import { evalForgeWasmInBrowser } from "../wasmRuntime";
import type { StudioProjectPayload } from "../types";

type TabId = "proofs" | "worlddiff" | "triad" | "emissions";

interface InspectorPaneProps {
  project: StudioProjectPayload;
  busy: boolean;
  onApplyMigration: () => void;
}

export function InspectorPane({ project, busy, onApplyMigration }: InspectorPaneProps) {
  const [tab, setTab] = useState<TabId>("proofs");
  const [onlyFailed, setOnlyFailed] = useState(false);

  // Interactive .wasm evaluator state
  const firstJoint = project.metadata.forge_joints[0];
  const [wasmFn, setWasmFn] = useState<string>("pack_crates");
  const [wasmArgsText, setWasmArgsText] = useState<string>("[15, 120, 500]");
  const [wasmResult, setWasmResult] = useState<string>("");

  // Emissions tab selector
  const [emitKey, setEmitKey] = useState<"sql" | "typescript" | "openapi" | "dispatcher">("sql");
  const [collapseOut, setCollapseOut] = useState<string>("");

  async function runCollapse(mode: "plan" | "defaults") {
    try {
      const resp = await fetch("/api/collapse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      setCollapseOut(JSON.stringify(await resp.json(), null, 2));
    } catch (err: any) {
      setCollapseOut(JSON.stringify({ ok: false, error: err.message }, null, 2));
    }
  }

  const obligations = project.compile.verify.obligations.filter((o) =>
    onlyFailed ? o.status !== "unsat" : true
  );
  const wdResults = Object.entries(project.lock_diff.world_diff?.results ?? {});

  function parseWasmArgs(): unknown[] {
    const trimmed = wasmArgsText.trim();
    if (trimmed.startsWith("[")) {
      const parsed = JSON.parse(trimmed);
      return Array.isArray(parsed) ? parsed : [parsed];
    }
    return trimmed
      .split(",")
      .map((s) => Number(s.trim()))
      .filter((n) => Number.isFinite(n));
  }

  function runBrowserWasmEval() {
    if (!firstJoint) return;
    try {
      const args = parseWasmArgs();
      const res = evalForgeWasmInBrowser(
        firstJoint,
        wasmFn,
        args,
        project.metadata.records ?? []
      );
      setWasmResult(JSON.stringify(res, null, 2));
    } catch (err: any) {
      setWasmResult(
        JSON.stringify({ ok: false, runtime: "browser-wasm", error: err.message }, null, 2)
      );
    }
  }

  async function runWasmEval() {
    if (!firstJoint) return;
    try {
      const args = parseWasmArgs().filter((x): x is number => typeof x === "number");
      const res = await studioApi.evalWasm(firstJoint.name, wasmFn, args);
      setWasmResult(JSON.stringify(res, null, 2));
    } catch (err: any) {
      setWasmResult(JSON.stringify({ ok: false, error: err.message }, null, 2));
    }
  }

  return (
    <section className="pane" aria-label="Verification and Triad Inspector">
      <div className="pane-header">
        <span>Formal Inspector</span>
        <span className="pill">
          {project.metadata.contracts.length} contracts / {project.metadata.policies.length} policies
        </span>
      </div>

      <div className="tablist" role="tablist" aria-label="Inspector sections">
        {(
          [
            ["proofs", "Proofs & Policies"],
            ["worlddiff", "WorldDiff & Migrations"],
            ["triad", "Triad Spine (Z -> Y -> Wasm)"],
            ["emissions", "Emitted Artifacts"],
          ] as Array<[TabId, string]>
        ).map(([id, label]) => (
          <button
            key={id}
            role="tab"
            aria-selected={tab === id}
            className="tab-btn"
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="pane-body">
        {tab === "proofs" && (
          <div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                Canonical Lock Orders & Z3 Obligations ({obligations.length})
              </span>
              <label style={{ fontSize: 11, display: "flex", alignItems: "center", gap: 4 }}>
                <input
                  type="checkbox"
                  checked={onlyFailed}
                  onChange={(e) => setOnlyFailed(e.target.checked)}
                />
                Failed only
              </label>
            </div>

            <div className="card">
              <div className="card-title">
                <span>Canonical Entity Lock Orders & Policies</span>
              </div>
              {project.metadata.contracts
                .filter((c) => c.lock_order.length > 0)
                .map((c) => (
                  <div key={c.name} style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginBottom: 3 }}>
                    <strong>{c.name}</strong>: {c.lock_order.join(" -> ")}
                  </div>
                ))}
              {project.metadata.policies.map((p) => (
                <div key={p.name} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 4 }}>
                  policy {p.name} on {p.entity}{p.field ? `.${p.field}` : ""}: {p.expr}
                </div>
              ))}
              {(project.metadata.relations ?? []).map((r) => (
                <div key={r.name} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 4 }}>
                  relation {r.name} on {r.entity}({r.bindings.map((b) => `${b.fk} -> ${b.target}`).join(", ")}): {r.expr}
                </div>
              ))}
              {project.metadata.entities.flatMap((e) => [
                ...(e.indexes ?? []).map((idxCols, i) => (
                  <div key={`${e.name}-idx-${i}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 4 }}>
                    {e.name}.index({idxCols.join(", ")})
                  </div>
                )),
                ...(e.transitions ?? []).map((tr, i) => (
                  <div key={`${e.name}-tr-${i}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 4 }}>
                    {e.name}.transitions {tr.field} &#123; {tr.rules.map((rl) => `${rl.from} -> ${rl.to.join(" | ")}`).join("; ")} &#125;
                  </div>
                )),
              ])}
            </div>

            <div className="card">
              <div className="card-title">
                <span>DoF Envelope, Refinements, Waivers & Polyglot Fabrics</span>
                <span className="pill">DoF: {project.metadata.dof_spec ?? 1}</span>
              </div>
              {project.metadata.refines && (
                <div style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginBottom: 4 }}>
                  refines: <strong>{project.metadata.refines}</strong>
                </div>
              )}
              {(project.metadata.refinements ?? []).map((rf) => (
                <div key={rf.name} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 3 }}>
                  refine {rf.name}: {rf.base_type} where {rf.predicate}
                </div>
              ))}
              {Object.entries(project.compile.verify.semantic_dof ?? {}).map(([name, info]) => (
                <div key={`sdof-${name}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginTop: 3 }}>
                  <strong>{name}</strong>: {info.status}
                  {info.cardinality != null ? ` (card=${info.cardinality})` : ""}
                  {info.notes ? ` — ${info.notes}` : ""}
                </div>
              ))}
              {(project.compile.verify.waivers ?? []).map((w, i) => (
                <div key={`waiver-${i}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--warn, #f59e0b)", marginTop: 3 }}>
                  waiver: {JSON.stringify(w)}
                </div>
              ))}
              {(project.metadata.fabrics ?? []).map((fb) => (
                <div key={`fabric-${fb.name}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 4 }}>
                  fabric {fb.name} ({fb.lang}{fb.persistent ? ", persistent" : ""}) from "{fb.path}" timeout {fb.timeout_ms}ms [
                  {fb.functions.map((f) => `${f.name}(${f.params.map((p) => `${p.name}: ${p.type}`).join(", ")}) -> ${f.return_type}`).join("; ")}]
                </div>
              ))}
              {project.metadata.contracts
                .filter((c) => (c.outcomes?.length ?? 0) > 0)
                .map((c) => (
                  <div key={`out-${c.name}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginTop: 4 }}>
                    outcomes {c.name}: [{c.outcomes!.join(", ")}]
                  </div>
                ))}
              {(project.metadata.workflows ?? []).map((wf) => (
                <div key={`wf-${wf.name}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginTop: 4 }}>
                  workflow {wf.name} ({wf.steps} steps, {wf.compensations} compensations)
                </div>
              ))}
              {(project.metadata.views ?? []).map((vw) => (
                <div key={`vw-${vw.name}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginTop: 4 }}>
                  view {vw.name} ({vw.entity})
                </div>
              ))}
              {(project.worlds_summary?.scopes ?? []).map((ws) => (
                <div key={`ws-${ws.scope}`} style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--text-secondary)", marginTop: 4 }}>
                  world {ws.scope}: {ws.status} (enumerated={ws.enumerated_count ?? 0})
                </div>
              ))}
              <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                <button className="btn" disabled={busy} onClick={() => runCollapse("plan")}>Collapse Plan</button>
                <button className="btn" disabled={busy} onClick={() => runCollapse("defaults")}>Synthesize Defaults</button>
              </div>
              {collapseOut && <pre className="mono-block" style={{ marginTop: 6 }}>{collapseOut}</pre>}
            </div>

            {obligations.map((o, idx) => (
              <div
                key={idx}
                className="card"
                style={{
                  borderColor: o.status === "unsat" ? "var(--border)" : "rgba(239,68,68,0.45)",
                }}
              >
                <div className="card-title">
                  <span>
                    {o.contract} / {o.entity}.{o.invariant}
                  </span>
                  <span style={{ display: "flex", gap: 4 }}>
                    {o.proof_tier && <span className="pill">{o.proof_tier}</span>}
                    <span className={`pill ${o.status === "unsat" ? "pill-pass" : "pill-halt"}`}>
                      {o.status.toUpperCase()}
                    </span>
                  </span>
                </div>
                <pre className="mono-block">{o.formula}</pre>
                {o.status !== "unsat" && Object.keys(o.counterexample || {}).length > 0 && (
                  <pre className="mono-block" style={{ marginTop: 6, borderColor: "rgba(239,68,68,0.4)" }}>
                    {JSON.stringify(o.counterexample, null, 2)}
                  </pre>
                )}
              </div>
            ))}
          </div>
        )}

        {tab === "worlddiff" && (
          <div>
            {project.lock_diff.migration_diagnostics.map((d, i) => (
              <div key={i} className="card" style={{ borderColor: "rgba(245,158,11,0.5)" }}>
                <div className="card-title">
                  <span className="pill pill-warn">{d.code || "LXM001"}</span>
                  <span>{d.entity || "Schema Migration"}</span>
                </div>
                <div style={{ fontSize: 12, marginBottom: 6 }}>{d.message}</div>
                {d.counterexample && Object.keys(d.counterexample).length > 0 && (
                  <pre className="mono-block">{JSON.stringify(d.counterexample, null, 2)}</pre>
                )}
              </div>
            ))}

            {project.lock_diff.migration_sql && (
              <div className="card" style={{ borderColor: "rgba(34,197,94,0.4)" }}>
                <div className="card-title">
                  <span>Verified Migration ({project.lock_diff.migration_name})</span>
                  <button className="btn btn-primary" disabled={busy} onClick={onApplyMigration}>
                    Apply to Lockfile & DB
                  </button>
                </div>
                <pre className="mono-block">{project.lock_diff.migration_sql}</pre>
              </div>
            )}

            <div className="card">
              <div className="card-title">
                <span>Contract WorldDiff vs skylang.lock.json (rev {project.lock_diff.lock_revision})</span>
              </div>
              {wdResults.length === 0 ? (
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  No WorldDiff results available (compile halted or lockfile missing).
                </div>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Contract</th>
                        <th>Adjudicable</th>
                        <th>Relation</th>
                      </tr>
                    </thead>
                    <tbody>
                      {wdResults.map(([name, info]) => (
                        <tr key={name}>
                          <td>{name}</td>
                          <td>{info.adjudicable ? "yes" : "no"}</td>
                          <td>
                            <span
                              className={`pill ${
                                info.relation === "equivalent"
                                  ? "pill-pass"
                                  : info.relation === "narrowed"
                                  ? "pill-warn"
                                  : "pill-accent"
                              }`}
                            >
                              {info.relation ?? "n/a"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}

        {tab === "triad" && (
          <div>
            <div className="triad-spine">
              <span className="triad-node">Loom (.lx)</span>
              <span>-&gt;</span>
              <span className="triad-node">Forge (.z + Z3)</span>
              <span>-&gt;</span>
              <span className="triad-node">Clay (.ly)</span>
              <span>-&gt;</span>
              <span className="triad-node">
                Wasm 1.0 ({firstJoint ? `${firstJoint.wasm_bytes} B` : "0 B"})
              </span>
            </div>

            {firstJoint && (
              <>
                <div className="card">
                  <div className="card-title">
                    <span>Live .wasm Binary Evaluator ({firstJoint.name})</span>
                    <span className="pill pill-accent">{firstJoint.wasm_bytes} bytes</span>
                  </div>
                  <div className="field-grid">
                    <label style={{ fontSize: 11, color: "var(--text-secondary)" }}>Function</label>
                    <select
                      className="select input-mono"
                      value={wasmFn}
                      onChange={(e) => {
                        const next = e.target.value;
                        setWasmFn(next);
                        if (next === "pack_crates") {
                          setWasmArgsText("[15, 120, 500]");
                        } else if (next === "tier_quote_minor") {
                          setWasmArgsText("[15, 250000, 1000]");
                        } else if (next === "plan_multi_line") {
                          setWasmArgsText('[[{"units": 10, "unit_weight_kg": 60}, {"units": 8, "unit_weight_kg": 120}], 500]');
                        } else if (next === "bin_pack_crates") {
                          setWasmArgsText('[[{"units": 4, "unit_weight_kg": 60}, {"units": 4, "unit_weight_kg": 60}, {"units": 3, "unit_weight_kg": 100}], 500]');
                        } else {
                          setWasmArgsText("[]");
                        }
                      }}
                    >
                      {firstJoint.functions.map((f) => (
                        <option key={f.name} value={f.name}>
                          {f.name} {f.is_unbounded ? "[UNBOUNDED FUEL]" : "[Z3 VERIFIED]"}
                        </option>
                      ))}
                    </select>
                    <label style={{ fontSize: 11, color: "var(--text-secondary)" }}>JSON Args</label>
                    <input
                      className="input input-mono"
                      value={wasmArgsText}
                      onChange={(e) => setWasmArgsText(e.target.value)}
                    />
                  </div>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    <button className="btn btn-primary" onClick={runBrowserWasmEval}>
                      Run Directly in Browser (.wasm)
                    </button>
                    <button className="btn" onClick={runWasmEval}>
                      Verify in Node (.wasm)
                    </button>
                  </div>
                  {wasmResult && (
                    <pre className="mono-block" style={{ marginTop: 8 }}>
                      {wasmResult}
                    </pre>
                  )}
                </div>

                <div className="card">
                  <div className="card-title">
                    <span>Lowered Clay (.ly)</span>
                    <span className="pill">{firstJoint.wasm_hex_preview}</span>
                  </div>
                  <pre className="mono-block">{firstJoint.clay_source || "(Halted — no Clay emitted)"}</pre>
                </div>
              </>
            )}
          </div>
        )}

        {tab === "emissions" && (
          <div>
            <div style={{ display: "flex", gap: 6, marginBottom: 8 }}>
              {(["sql", "typescript", "openapi", "dispatcher"] as const).map((k) => (
                <button
                  key={k}
                  className={`btn ${emitKey === k ? "btn-primary" : ""}`}
                  onClick={() => setEmitKey(k)}
                >
                  {k}
                </button>
              ))}
            </div>
            <pre className="mono-block">
              {String(project.emissions[emitKey] ?? "(No output emitted while compile halted)")}
            </pre>
          </div>
        )}
      </div>
    </section>
  );
}
