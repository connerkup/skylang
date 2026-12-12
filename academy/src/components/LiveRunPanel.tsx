import React, { useEffect, useMemo, useState } from "react";
import type {
  ContractSchema,
  ExecuteResult,
  FieldSchema,
  ParamSchema,
  SystemSchema,
  WasmAnalysisResult,
} from "../types";
import { executeLoomContract, seedLoomState } from "../wasmEngine";

interface LiveRunPanelProps {
  source: string;
  analysis: WasmAnalysisResult;
  visible: boolean;
  onJumpToLine: (line: number) => void;
  onLiveRunTested?: () => void;
}

interface RunHistoryItem {
  id: number;
  contract: string;
  ok: boolean;
  label: string;
  result: ExecuteResult;
}

function baseHead(ty: string): string {
  return ty.split(/[< (]/)[0].trim();
}

function isCurrencyParam(ty: string, refBase: string | null): boolean {
  const h = baseHead(refBase ?? ty);
  return h === "Currency" || h === "Money";
}

function isIntParam(ty: string, refBase: string | null): boolean {
  const h = baseHead(refBase ?? ty);
  return h === "Int" || h === "Integer" || h === "Quantity" || h === "Timestamp";
}

function isBoolParam(ty: string, refBase: string | null): boolean {
  const h = baseHead(refBase ?? ty);
  return h === "Boolean" || h === "Bool";
}

function findMatchingRowIds(
  paramName: string,
  paramType: string,
  tables: Record<string, Record<string, unknown>[]>
): string[] {
  const refMatch = /^[Rr]ef<\s*([^>]+)\s*>$/.exec(paramType.trim());
  if (refMatch && tables[refMatch[1]]) {
    return tables[refMatch[1]]
      .map((r) => String(r.id ?? ""))
      .filter(Boolean);
  }
  const entNames = Object.keys(tables);
  for (const en of entNames) {
    if (
      paramName.toLowerCase().includes(en.toLowerCase()) ||
      (paramName === "id" && entNames.length === 1)
    ) {
      return tables[en].map((r) => String(r.id ?? "")).filter(Boolean);
    }
  }
  if (paramName === "id") {
    return entNames.flatMap((en) => tables[en].map((r) => String(r.id ?? ""))).filter(Boolean);
  }
  return [];
}

function defaultPrincipalVal(
  typeName: string,
  schema: SystemSchema,
  defaultActor: Record<string, unknown> | null
): Record<string, unknown> {
  const pr = schema.principals.find((p) => p.name === typeName);
  if (!pr) return defaultActor ? { ...defaultActor } : {};
  const out: Record<string, unknown> = {};
  for (const f of pr.fields) {
    if (defaultActor && f.name in defaultActor) {
      out[f.name] = defaultActor[f.name];
    } else if (f.enum_values && f.enum_values.length > 0) {
      out[f.name] = f.enum_values.includes("Admin") ? "Admin" : f.enum_values[0];
    } else if (f.name === "id") {
      out[f.name] = "actor-1";
    } else if (f.name === "orgId" || f.name === "tenantId") {
      out[f.name] = "org-1";
    } else if (isCurrencyParam(f.type_name, f.refinement_base)) {
      out[f.name] = "10.00";
    } else if (isIntParam(f.type_name, f.refinement_base)) {
      out[f.name] = "1";
    } else if (isBoolParam(f.type_name, f.refinement_base)) {
      out[f.name] = "false";
    } else {
      out[f.name] = `${f.name}-1`;
    }
  }
  return out;
}

function defaultArgsForContract(
  con: ContractSchema,
  schema: SystemSchema,
  tables: Record<string, Record<string, unknown>[]>,
  defaultActor: Record<string, unknown> | null
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const p of con.params) {
    if (p.is_principal) {
      out[p.name] = defaultPrincipalVal(p.type_name, schema, defaultActor);
    } else if (p.enum_values && p.enum_values.length > 0) {
      out[p.name] = p.enum_values[0];
    } else if (isCurrencyParam(p.type_name, p.refinement_base)) {
      out[p.name] = "10.00";
    } else if (isIntParam(p.type_name, p.refinement_base)) {
      out[p.name] = p.name === "mode" ? "0" : "10";
    } else if (isBoolParam(p.type_name, p.refinement_base)) {
      out[p.name] = "false";
    } else {
      const ids = findMatchingRowIds(p.name, p.type_name, tables);
      if (ids.length > 0) {
        out[p.name] = ids[0];
      } else if (baseHead(p.type_name) === "UUID") {
        out[p.name] = `${p.name}-1`;
      } else {
        out[p.name] = `${p.name}-1`;
      }
    }
  }
  return out;
}

function coerceFieldValue(raw: unknown, typeName: string, refBase: string | null): unknown {
  if (isCurrencyParam(typeName, refBase)) {
    return String(raw ?? "0.00").trim();
  }
  if (isIntParam(typeName, refBase)) {
    const s = String(raw ?? "0").trim();
    const n = Number(s);
    return Number.isSafeInteger(n) ? n : s;
  }
  if (isBoolParam(typeName, refBase)) {
    return raw === true || raw === "true";
  }
  return raw;
}

export function LiveRunPanel({
  source,
  analysis,
  visible,
  onJumpToLine,
  onLiveRunTested,
}: LiveRunPanelProps) {
  const schema = analysis.schema ?? null;
  const [tables, setTables] = useState<Record<string, Record<string, unknown>[]>>({});
  const [defaultActor, setDefaultActor] = useState<Record<string, unknown> | null>(null);
  const [selectedContract, setSelectedContract] = useState<string>("");
  const [args, setArgs] = useState<Record<string, unknown>>({});
  const [running, setRunning] = useState(false);
  const [lastResult, setLastResult] = useState<ExecuteResult | null>(null);
  const [history, setHistory] = useState<RunHistoryItem[]>([]);
  const [seedErr, setSeedErr] = useState<string | null>(null);

  const schemaSig = useMemo(() => {
    if (!schema) return "";
    return JSON.stringify({
      system: schema.system,
      entities: schema.entities.map((e) => [
        e.name,
        e.fields.map((f) => [f.name, f.type_name]),
      ]),
      principals: schema.principals.map((p) => [
        p.name,
        p.fields.map((f) => [f.name, f.type_name]),
      ]),
    });
  }, [schema]);

  async function doSeed(currentSource: string, activeSchema: SystemSchema | null) {
    try {
      const res = await seedLoomState(currentSource);
      if (!res.ok || !res.tables) {
        setSeedErr(res.error ?? "Failed to seed store");
        return;
      }
      setSeedErr(null);
      setTables(res.tables);
      setDefaultActor(res.default_actor ?? null);
      setLastResult(null);
      setHistory([]);
      if (activeSchema && activeSchema.contracts.length > 0) {
        const firstCon =
          activeSchema.contracts.find((c) => c.name === selectedContract) ??
          activeSchema.contracts[0];
        setSelectedContract(firstCon.name);
        setArgs(
          defaultArgsForContract(firstCon, activeSchema, res.tables, res.default_actor ?? null)
        );
      }
    } catch (err) {
      setSeedErr(err instanceof Error ? err.message : String(err));
    }
  }

  useEffect(() => {
    if (!schema || !schemaSig) return;
    void doSeed(source, schema);
    // Intentionally keyed on structural entity/principal signature so contract edits do not wipe rows.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [schemaSig]);

  const activeContract = useMemo(
    () =>
      schema?.contracts.find((c) => c.name === selectedContract) ??
      schema?.contracts[0] ??
      null,
    [schema, selectedContract]
  );

  useEffect(() => {
    if (!schema || !activeContract) return;
    if (selectedContract !== activeContract.name) {
      setSelectedContract(activeContract.name);
    }
    setArgs((prev) => {
      const defaults = defaultArgsForContract(activeContract, schema, tables, defaultActor);
      const merged: Record<string, unknown> = {};
      for (const p of activeContract.params) {
        merged[p.name] = p.name in prev ? prev[p.name] : defaults[p.name];
      }
      return merged;
    });
  }, [activeContract, schema, tables, defaultActor, selectedContract]);

  const changedKeys = useMemo(() => {
    const s = new Set<string>();
    if (!lastResult?.diff) return s;
    for (const d of lastResult.diff) {
      s.add(`${d.entity}:${String(d.id)}`);
    }
    return s;
  }, [lastResult]);

  async function handleRun(e: React.FormEvent) {
    e.preventDefault();
    if (!schema || !activeContract || running) return;
    setRunning(true);
    try {
      const wireArgs: Record<string, unknown> = {};
      for (const p of activeContract.params) {
        if (p.is_principal) {
          const pr = schema.principals.find((x) => x.name === p.type_name);
          const cur = (args[p.name] as Record<string, unknown>) ?? {};
          const sub: Record<string, unknown> = {};
          for (const f of pr?.fields ?? []) {
            sub[f.name] = coerceFieldValue(cur[f.name], f.type_name, f.refinement_base);
          }
          wireArgs[p.name] = sub;
        } else {
          wireArgs[p.name] = coerceFieldValue(args[p.name], p.type_name, p.refinement_base);
        }
      }
      const res = await executeLoomContract({
        source,
        contract: activeContract.name,
        state: tables,
        args: wireArgs,
        allow_unverified: true,
      });
      onLiveRunTested?.();
      setTables(res.state);
      setLastResult(res);
      const label = res.ok
        ? `COMMITTED (${res.diff.length} change${res.diff.length === 1 ? "" : "s"})`
        : `ROLLBACK (${res.error_kind ?? "error"}${res.code ? `: ${res.code}` : ""})`;
      setHistory((prev) => [
        { id: Date.now() + prev.length, contract: activeContract.name, ok: res.ok, label, result: res },
        ...prev.slice(0, 9),
      ]);
    } finally {
      setRunning(false);
    }
  }

  function renderParamInput(p: ParamSchema) {
    if (p.is_principal && schema) {
      const pr = schema.principals.find((x) => x.name === p.type_name);
      const valObj = (args[p.name] as Record<string, unknown>) ?? {};
      return (
        <div key={p.name} className="run-principal-box">
          <div className="run-field-head">
            <span>{p.name}</span>
            <code>{p.type_name}</code>
          </div>
          <div className="run-principal-grid">
            {(pr?.fields ?? []).map((f: FieldSchema) => (
              <label key={f.name} className="run-subfield">
                <span>{f.name}</span>
                {f.enum_values ? (
                  <select
                    value={String(valObj[f.name] ?? f.enum_values[0])}
                    onChange={(ev) =>
                      setArgs((prev) => ({
                        ...prev,
                        [p.name]: { ...valObj, [f.name]: ev.target.value },
                      }))
                    }
                  >
                    {f.enum_values.map((v) => (
                      <option key={v} value={v}>
                        {v}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type="text"
                    value={String(valObj[f.name] ?? "")}
                    onChange={(ev) =>
                      setArgs((prev) => ({
                        ...prev,
                        [p.name]: { ...valObj, [f.name]: ev.target.value },
                      }))
                    }
                  />
                )}
              </label>
            ))}
          </div>
        </div>
      );
    }

    if (p.enum_values && p.enum_values.length > 0) {
      return (
        <label key={p.name} className="run-field">
          <div className="run-field-head">
            <span>{p.name}</span>
            <code>{p.type_name}</code>
          </div>
          <select
            value={String(args[p.name] ?? p.enum_values[0])}
            onChange={(ev) => setArgs((prev) => ({ ...prev, [p.name]: ev.target.value }))}
          >
            {p.enum_values.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
      );
    }

    if (isBoolParam(p.type_name, p.refinement_base)) {
      return (
        <label key={p.name} className="run-field">
          <div className="run-field-head">
            <span>{p.name}</span>
            <code>{p.type_name}</code>
          </div>
          <select
            value={String(args[p.name] ?? "false")}
            onChange={(ev) => setArgs((prev) => ({ ...prev, [p.name]: ev.target.value }))}
          >
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
        </label>
      );
    }

    const rowIds = findMatchingRowIds(p.name, p.type_name, tables);
    return (
      <label key={p.name} className="run-field">
        <div className="run-field-head">
          <span>{p.name}</span>
          <code>{p.type_name}</code>
        </div>
        <div className="run-input-row">
          <input
            type="text"
            value={String(args[p.name] ?? "")}
            onChange={(ev) => setArgs((prev) => ({ ...prev, [p.name]: ev.target.value }))}
          />
          {rowIds.length > 0 && (
            <select
              aria-label={`Pick row for ${p.name}`}
              value={rowIds.includes(String(args[p.name] ?? "")) ? String(args[p.name]) : ""}
              onChange={(ev) => {
                if (ev.target.value) {
                  setArgs((prev) => ({ ...prev, [p.name]: ev.target.value }));
                }
              }}
            >
              <option value="">pick…</option>
              {rowIds.map((id) => (
                <option key={id} value={id}>
                  {id}
                </option>
              ))}
            </select>
          )}
        </div>
      </label>
    );
  }

  return (
    <div className="stack" style={{ display: visible ? undefined : "none" }}>
      {analysis.diagnostics.length > 0 && (
        <div className="stack-sm">
          <h4>Diagnostics ({analysis.diagnostics.length})</h4>
          {analysis.diagnostics.map((d, i) => (
            <button
              key={i}
              type="button"
              className="diag-card"
              onClick={() => onJumpToLine(d.line)}
            >
              <div className="diag-head">
                <span className="diag-code">{d.code}</span>
                <span className="muted-sm">
                  Ln {d.line}:{d.col}
                </span>
              </div>
              <p>{d.message}</p>
            </button>
          ))}
        </div>
      )}

      {!schema ? (
        <div className="empty-state">
          <p>Fix parse errors so Live Run can inspect your system schema and seed the store.</p>
        </div>
      ) : (
        <>
          <div className={`verdict-banner ${analysis.passed ? "pass" : "warn"}`}>
            <div>
              <strong>
                {analysis.passed
                  ? "E3 VERIFIED · LIVE RUNTIME"
                  : "E3 HALTED · DIAGNOSTIC SANDBOX"}
              </strong>
              <p>
                {analysis.passed
                  ? `${analysis.obligations_count} obligation(s) proved · runs atomically via skylang-wasm.`
                  : "Static proof failed — fix diagnostics above or execute anyway to test rollbacks."}
              </p>
            </div>
            <button
              type="button"
              className="btn-xs"
              onClick={() => void doSeed(source, schema)}
            >
              Reset Store
            </button>
          </div>

          {seedErr && <p className="muted-sm">{seedErr}</p>}

          {schema.contracts.length === 0 ? (
            <div className="empty-state">
              <p>Declare a `contract` in your system to execute it interactively.</p>
            </div>
          ) : (
            <form className="run-card" onSubmit={handleRun}>
              <div className="run-card-head">
                <label className="run-contract-picker">
                  <span className="muted-xs">Contract</span>
                  <select
                    aria-label="Contract to execute"
                    value={activeContract?.name ?? ""}
                    onChange={(ev) => {
                      const nextName = ev.target.value;
                      setSelectedContract(nextName);
                      const nextCon = schema.contracts.find((c) => c.name === nextName);
                      if (nextCon) {
                        setArgs(defaultArgsForContract(nextCon, schema, tables, defaultActor));
                      }
                    }}
                  >
                    {schema.contracts.map((c) => (
                      <option key={c.name} value={c.name}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </label>
                <button type="submit" className="btn-primary btn-sm" disabled={running}>
                  {running ? "Running…" : "Run Contract"}
                </button>
              </div>

              <div className="run-form">
                {activeContract?.params.map(renderParamInput)}
              </div>
            </form>
          )}

          {lastResult && (
            <div className="stack-sm">
              <div className={`verdict-banner ${lastResult.ok ? "pass" : "fail"}`}>
                <div>
                  <strong>
                    {lastResult.ok
                      ? "TRANSACTION COMMITTED"
                      : `ROLLED BACK (${lastResult.error_kind ?? "error"}${lastResult.code ? `: ${lastResult.code}` : ""})`}
                  </strong>
                  <p>
                    {lastResult.ok
                      ? `${lastResult.diff.length} row(s) updated · ${lastResult.trace.length} trace step(s)`
                      : lastResult.error}
                  </p>
                </div>
              </div>

              {lastResult.diff.length > 0 && (
                <div className="stack-xs">
                  <h4>State Diff</h4>
                  {lastResult.diff.map((d, idx) => (
                    <div key={idx} className="ob-card">
                      <div className="ob-head">
                        <strong>
                          {d.entity}({String(d.id)})
                        </strong>
                        <span className="tier-pill">{d.kind}</span>
                      </div>
                      <code className="ob-formula">{JSON.stringify(d.after)}</code>
                    </div>
                  ))}
                </div>
              )}

              {lastResult.trace.length > 0 && (
                <div className="stack-xs">
                  <h4>Execution Trace</h4>
                  <div className="trace-list">
                    {lastResult.trace.map((st, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className={`trace-step ${st.status === "ok" ? "ok" : "err"}`}
                        onClick={() => onJumpToLine(st.line)}
                      >
                        <span className="trace-ln">Ln {st.line}</span>
                        <span className="trace-kind">{st.kind}</span>
                        <span className="trace-detail">{st.detail || st.label}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="stack-sm">
            <h4>Live Relational Store</h4>
            {schema.entities.map((ent) => {
              const rows = tables[ent.name] ?? [];
              const cols = ent.fields.map((f) => f.name);
              return (
                <div key={ent.name} className="run-table-wrap">
                  <div className="run-table-title">
                    <strong>{ent.name}</strong>
                    <span className="muted-xs">{rows.length} row(s)</span>
                  </div>
                  <div className="run-table-scroll">
                    <table className="run-table">
                      <thead>
                        <tr>
                          {cols.map((c) => (
                            <th key={c}>{c}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r, ri) => {
                          const changed = changedKeys.has(`${ent.name}:${String(r.id)}`);
                          return (
                            <tr key={ri} className={changed ? "row-changed" : ""}>
                              {cols.map((c) => (
                                <td key={c}>
                                  {r[c] === null || r[c] === undefined ? "none" : String(r[c])}
                                </td>
                              ))}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              );
            })}
          </div>

          {history.length > 0 && (
            <div className="stack-sm">
              <h4>Run Log</h4>
              <div className="trace-list">
                {history.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={`trace-step ${item.ok ? "ok" : "err"}`}
                    onClick={() => setLastResult(item.result)}
                  >
                    <span className="trace-kind">{item.contract}</span>
                    <span className="trace-detail">{item.label}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
