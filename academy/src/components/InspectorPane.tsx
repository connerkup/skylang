import React, { useEffect, useState } from "react";
import type { CertVerifyResult, SymbolNode, WasmAnalysisResult } from "../types";
import { verifyCertWasm } from "../wasmEngine";
import { LiveRunPanel } from "./LiveRunPanel";

interface InspectorPaneProps {
  source: string;
  analysis: WasmAnalysisResult | null;
  onJumpToLine: (line: number) => void;
  onTamperTested: () => void;
  onLiveRunTested?: () => void;
}

type Tab = "run" | "emit" | "certificate" | "outline";
type EmitTarget = "sql" | "ts" | "rust" | "go";

export function InspectorPane({
  source,
  analysis,
  onJumpToLine,
  onTamperTested,
  onLiveRunTested,
}: InspectorPaneProps) {
  const [tab, setTab] = useState<Tab>("run");
  const [emitTarget, setEmitTarget] = useState<EmitTarget>("sql");
  const [tamperMode, setTamperMode] = useState<"valid" | "root_hash" | "witness" | "oracle">("valid");
  const [tamperResult, setTamperResult] = useState<CertVerifyResult | null>(null);
  const [tamperJson, setTamperJson] = useState<string>("");

  useEffect(() => {
    setTamperMode("valid");
    setTamperResult(analysis?.cert_verification ?? null);
    setTamperJson(
      analysis?.proof_certificate ? JSON.stringify(analysis.proof_certificate, null, 2) : ""
    );
  }, [analysis]);

  async function applyTamper(mode: "valid" | "root_hash" | "witness" | "oracle") {
    if (!analysis?.proof_certificate) return;
    setTamperMode(mode);
    const cloned = structuredClone(analysis.proof_certificate) as any;
    if (mode === "root_hash") {
      cloned.certificate_sha256 = "sha256:" + "0".repeat(64);
    } else if (mode === "witness" && cloned.obligations?.length) {
      cloned.obligations[0].witness = { kind: "interval_bound", derived: { lo: -99, hi: 0 }, goal: { lo: 0 } };
    } else if (mode === "oracle" && cloned.obligations?.length) {
      cloned.obligations[0].proof_tier = "proved_by_z3_oracle";
      cloned.obligations[0].witness = { kind: "z3_oracle" };
    }
    const raw = JSON.stringify(cloned, null, 2);
    setTamperJson(raw);
    const res = await verifyCertWasm(raw, true);
    setTamperResult(res);
    if (mode !== "valid") {
      onTamperTested();
    }
  }

  return (
    <aside className="inspector-pane" aria-label="Verification Inspector">
      <div className="tab-bar" role="tablist">
        {(
          [
            ["run", "Live Run"],
            ["emit", "Emit Targets"],
            ["certificate", "Certificate"],
            ["outline", "Outline"],
          ] as [Tab, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`tab-btn ${tab === id ? "active" : ""}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="inspector-body">
        {!analysis && <p className="muted-sm">Waiting for Wasm analyzer…</p>}

        {analysis && (
          <LiveRunPanel
            source={source}
            analysis={analysis}
            visible={tab === "run"}
            onJumpToLine={onJumpToLine}
            onLiveRunTested={onLiveRunTested}
          />
        )}

        {analysis && tab === "certificate" && (
          <div className="stack">
            {!analysis.proof_certificate ? (
              <div className="empty-state">
                <p>Fix the verification errors to emit a signed `skylang.proof_cert.v2`.</p>
              </div>
            ) : (
              <>
                <div className={`verdict-banner ${tamperResult?.ok ? "pass" : "fail"}`}>
                  <div>
                    <strong>
                      {tamperResult?.ok
                        ? "skylang-e3 Wasm Verifier: VALID"
                        : "skylang-e3 Wasm Verifier: REJECTED"}
                    </strong>
                    <p>
                      reason: <code>{tamperResult?.reason}</code> · checked:{" "}
                      {tamperResult?.checked_count ?? 0}
                    </p>
                  </div>
                </div>

                <div className="tamper-controls">
                  <span className="muted-xs">Tamper Lab (--strict-no-oracle):</span>
                  <div className="tamper-btns">
                    <button
                      type="button"
                      className={`btn-xs ${tamperMode === "valid" ? "active" : ""}`}
                      onClick={() => applyTamper("valid")}
                    >
                      Restore Valid
                    </button>
                    <button
                      type="button"
                      className={`btn-xs ${tamperMode === "root_hash" ? "active" : ""}`}
                      onClick={() => applyTamper("root_hash")}
                    >
                      Tamper Root Hash
                    </button>
                    <button
                      type="button"
                      className={`btn-xs ${tamperMode === "witness" ? "active" : ""}`}
                      onClick={() => applyTamper("witness")}
                    >
                      Forge Witness
                    </button>
                    <button
                      type="button"
                      className={`btn-xs ${tamperMode === "oracle" ? "active" : ""}`}
                      onClick={() => applyTamper("oracle")}
                    >
                      Inject Z3 Oracle
                    </button>
                  </div>
                </div>

                {analysis.proof_certificate.obligations.length > 0 && (
                  <div className="stack-sm">
                    <h4>Constructive E3 Obligations ({analysis.proof_certificate.obligations.length})</h4>
                    {analysis.proof_certificate.obligations.map((ob, idx) => (
                      <div key={idx} className="ob-card">
                        <div className="ob-head">
                          <strong>
                            {ob.contract} · {ob.entity}.{ob.invariant}
                          </strong>
                          <span className="tier-pill">{ob.proof_tier}</span>
                        </div>
                        <code className="ob-formula">{ob.formula}</code>
                        <div className="muted-xs">
                          witness: {String((ob.witness as any)?.kind ?? "unknown")} ·{" "}
                          {ob.sha256.slice(0, 18)}…
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                <pre className="code-preview">
                  <code>{tamperJson}</code>
                </pre>
              </>
            )}
          </div>
        )}

        {analysis && tab === "emit" && (
          <div className="stack">
            <div className="emit-switch" role="group" aria-label="Emit Target">
              {(
                [
                  ["sql", "PostgreSQL"],
                  ["ts", "TypeScript"],
                  ["rust", "Rust Axum"],
                  ["go", "Go pgx/v5"],
                ] as [EmitTarget, string][]
              ).map(([tid, label]) => (
                <button
                  key={tid}
                  type="button"
                  className={`btn-xs ${emitTarget === tid ? "active" : ""}`}
                  onClick={() => setEmitTarget(tid)}
                >
                  {label}
                </button>
              ))}
            </div>
            {emitTarget === "sql" && (
              <div className="stack-sm">
                <h4>PostgreSQL 16 DDL Preview (schema.sql)</h4>
                <pre className="code-preview">
                  <code>{analysis.emitted_sql || "-- Fix parse errors to emit SQL"}</code>
                </pre>
              </div>
            )}
            {emitTarget === "ts" && (
              <div className="stack-sm">
                <h4>TypeScript Express/Knex Preview (routers.ts)</h4>
                <pre className="code-preview">
                  <code>{analysis.emitted_ts || "// Fix parse errors to emit TypeScript"}</code>
                </pre>
              </div>
            )}
            {emitTarget === "rust" && (
              <div className="stack-sm">
                <h4>Rust Axum + SQLx Preview (src/lib.rs)</h4>
                <pre className="code-preview">
                  <code>
                    {analysis.passed && analysis.emitted_rust
                      ? analysis.emitted_rust
                      : "// Blocked by fail-closed verification until all obligations pass."}
                  </code>
                </pre>
              </div>
            )}
            {emitTarget === "go" && (
              <div className="stack-sm">
                <h4>Go net/http + pgx/v5 Preview (main.go)</h4>
                <pre className="code-preview">
                  <code>
                    {analysis.passed && analysis.emitted_go
                      ? analysis.emitted_go
                      : "// Blocked by fail-closed verification until all obligations pass."}
                  </code>
                </pre>
              </div>
            )}
          </div>
        )}

        {analysis && tab === "outline" && (
          <div className="stack-sm">
            <h4>AST Symbol Outline</h4>
            {analysis.symbols.length === 0 ? (
              <p className="muted-sm">No symbols parsed yet.</p>
            ) : (
              analysis.symbols.map((sys, idx) => (
                <SymbolTreeNode key={idx} node={sys} onJump={onJumpToLine} />
              ))
            )}
          </div>
        )}
      </div>
    </aside>
  );
}

function SymbolTreeNode({
  node,
  onJump,
}: {
  node: SymbolNode;
  onJump: (line: number) => void;
}) {
  return (
    <div className="sym-node">
      <button type="button" className="sym-btn" onClick={() => onJump(node.line)}>
        <span className="sym-kind">{node.kind}</span>
        <strong>{node.name}</strong>
        <span className="muted-xs">Ln {node.line}</span>
      </button>
      {node.children && node.children.length > 0 && (
        <div className="sym-children">
          {node.children.map((ch, idx) => (
            <SymbolTreeNode key={idx} node={ch} onJump={onJump} />
          ))}
        </div>
      )}
    </div>
  );
}
