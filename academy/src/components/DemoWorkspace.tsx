import React, { useCallback, useEffect, useState } from "react";
import { CHEAT_VACUOUS_SOURCE, DEMO_SCENARIOS, type DemoScenario } from "../demoScenarios";
import type {
  CertVerifyResult,
  ExecuteResult,
  ForgeAnalysisResult,
  ForgeExecuteResult,
  HoverResult,
  WasmAnalysisResult,
} from "../types";
import {
  analyzeForge,
  analyzeLoomProject,
  executeForge,
  executeLoomContract,
  hoverLoomProject,
  verifyCertWasm,
} from "../wasmEngine";
import { CodeEditor } from "./CodeEditor";

interface DemoWorkspaceProps {
  onOpenGuidedPath: () => void;
  onOpenSandbox: () => void;
  onElapsedMsChange: (ms: number | null) => void;
  onWasmReadyChange: (ready: boolean) => void;
}

type DemoTab = "proof" | "sql" | "ts" | "rust" | "go" | "forge";

export function DemoWorkspace({
  onOpenGuidedPath,
  onOpenSandbox,
  onElapsedMsChange,
  onWasmReadyChange,
}: DemoWorkspaceProps) {
  const [scenarioIdx, setScenarioIdx] = useState(0);
  const scenario: DemoScenario = DEMO_SCENARIOS[scenarioIdx];

  const [files, setFiles] = useState<Record<string, string>>(() => ({ ...scenario.buggyFiles }));
  const [activeFile, setActiveFile] = useState<string>(scenario.entryFile);
  const [forgeSource, setForgeSource] = useState<string>(scenario.forge?.buggyCode ?? "");
  const [isFixed, setIsFixed] = useState(false);
  const [isCheatMode, setIsCheatMode] = useState(false);

  const [loomAnalysis, setLoomAnalysis] = useState<WasmAnalysisResult | null>(null);
  const [forgeAnalysis, setForgeAnalysis] = useState<ForgeAnalysisResult | null>(null);
  const [unitTestResult, setUnitTestResult] = useState<ExecuteResult | null>(null);
  const [forgeExecResult, setForgeExecResult] = useState<ForgeExecuteResult | null>(null);

  const [tab, setTab] = useState<DemoTab>("proof");
  const [tamperMode, setTamperMode] = useState<"valid" | "root_hash" | "oracle">("valid");
  const [tamperResult, setTamperResult] = useState<CertVerifyResult | null>(null);
  const [focusLine, setFocusLine] = useState<number | null>(null);
  const [hoverInfo, setHoverInfo] = useState<HoverResult | null>(null);
  const [copied, setCopied] = useState(false);

  const isForgeTab = activeFile.endsWith(".z") && Boolean(scenario.forge);

  const loadScenario = useCallback((idx: number, fixed = false) => {
    const sc = DEMO_SCENARIOS[idx];
    setScenarioIdx(idx);
    setFiles({ ...(fixed ? sc.fixedFiles : sc.buggyFiles) });
    setActiveFile(sc.entryFile);
    setForgeSource(sc.forge ? (fixed ? sc.forge.fixedCode : sc.forge.buggyCode) : "");
    setIsFixed(fixed);
    setIsCheatMode(false);
    setUnitTestResult(null);
    setForgeExecResult(null);
    setTamperMode("valid");
    setFocusLine(null);
    setHoverInfo(null);
    setTab("proof");
  }, []);

  const runAnalyze = useCallback(async () => {
    try {
      const res = await analyzeLoomProject(files, scenario.entryFile);
      onWasmReadyChange(true);
      setLoomAnalysis(res);
      setTamperMode("valid");
      setTamperResult(res.cert_verification ?? null);
      if (!isForgeTab) {
        onElapsedMsChange(res.elapsed_ms);
      }
    } catch {
      onWasmReadyChange(false);
    }

    if (scenario.forge) {
      try {
        const fres = await analyzeForge(forgeSource);
        setForgeAnalysis(fres);
        if (isForgeTab) {
          onElapsedMsChange(fres.elapsed_ms);
        }
      } catch {
        // keep last forge analysis
      }
    } else {
      setForgeAnalysis(null);
    }
  }, [files, forgeSource, isForgeTab, onElapsedMsChange, onWasmReadyChange, scenario.entryFile, scenario.forge]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void runAnalyze();
    }, 60);
    return () => clearTimeout(timer);
  }, [runAnalyze]);

  async function handleRunUnitTest() {
    setUnitTestResult(null);
    const res = await executeLoomContract({
      entry: scenario.entryFile,
      files,
      contract: scenario.unitTest.contract,
      state: scenario.unitTest.state,
      args: scenario.unitTest.args,
      allow_unverified: true,
    });
    setUnitTestResult(res);
  }

  async function handleRunForge() {
    if (!scenario.forge) return;
    const res = await executeForge({
      source: forgeSource,
      function: scenario.forge.fnName,
      args: scenario.forge.args,
    });
    setForgeExecResult(res);
  }

  async function handleTamper(mode: "valid" | "root_hash" | "oracle") {
    if (!loomAnalysis?.proof_certificate) return;
    setTamperMode(mode);
    const cloned = structuredClone(loomAnalysis.proof_certificate) as any;
    if (mode === "root_hash") {
      cloned.certificate_sha256 = "sha256:" + "0".repeat(64);
    } else if (mode === "oracle" && cloned.obligations?.length) {
      cloned.obligations[0].proof_tier = "proved_by_z3_oracle";
      cloned.obligations[0].witness = { kind: "z3_oracle" };
    }
    const res = await verifyCertWasm(JSON.stringify(cloned), true);
    setTamperResult(res);
  }

  function handleToggleFix() {
    const nextFixed = !isFixed;
    setIsFixed(nextFixed);
    setIsCheatMode(false);
    setFiles({ ...(nextFixed ? scenario.fixedFiles : scenario.buggyFiles) });
    if (scenario.forge) {
      setForgeSource(nextFixed ? scenario.forge.fixedCode : scenario.forge.buggyCode);
    }
    setUnitTestResult(null);
    setForgeExecResult(null);
  }

  function handleLoadCheatVacuous() {
    setIsCheatMode(true);
    setIsFixed(false);
    setFiles({ [scenario.entryFile]: CHEAT_VACUOUS_SOURCE });
    setActiveFile(scenario.entryFile);
    setUnitTestResult(null);
  }

  async function handleCursorMove(line: number, col: number) {
    if (isForgeTab) {
      setHoverInfo(null);
      return;
    }
    try {
      const h = await hoverLoomProject(files, activeFile, line, col, scenario.entryFile);
      setHoverInfo(h);
    } catch {
      setHoverInfo(null);
    }
  }

  const editorValue = isForgeTab ? forgeSource : (files[activeFile] ?? "");
  const editorDiags = isForgeTab
    ? (forgeAnalysis?.diagnostics ?? [])
    : (loomAnalysis?.diagnostics ?? []).filter((d) => !d.file || d.file === activeFile);

  const fileNames = [
    ...Object.keys(files),
    ...(scenario.forge ? ["fee.z"] : []),
  ];

  const overallPassed = Boolean(loomAnalysis?.passed) && (!scenario.forge || Boolean(forgeAnalysis?.passed));

  return (
    <div className="demo-shell">
      <div className="demo-banner">
        <div className="demo-banner-left">
          <div className="demo-scenario-pills" role="tablist" aria-label="Demo Scenarios">
            {DEMO_SCENARIOS.map((sc, idx) => (
              <button
                key={sc.id}
                type="button"
                role="tab"
                aria-selected={scenarioIdx === idx}
                className={`demo-pill ${scenarioIdx === idx ? "active" : ""}`}
                onClick={() => loadScenario(idx, false)}
              >
                <span className="demo-pill-num">{sc.number}</span>
                <span>{sc.title}</span>
              </button>
            ))}
          </div>
          <p className="demo-explain">
            {isCheatMode
              ? "Vacuous Trap (DoF = 0): Impossible constraints (`balance >= 100 && balance <= 50`) are rejected fail-closed (`LXD002`) so nobody can cheat by making an entity unreachable."
              : scenario.whyTestsMissIt}
          </p>
        </div>

        <div className="demo-actions">
          <button type="button" className="btn btn-secondary" onClick={() => void handleRunUnitTest()}>
            Run Unit Test (Happy Path)
          </button>
          <button
            type="button"
            className={`btn ${isFixed ? "btn-secondary" : "btn-primary"}`}
            onClick={handleToggleFix}
          >
            {isFixed ? "Restore Bug" : "Apply 1-Line Fix"}
          </button>
          <button type="button" className="btn btn-ghost" onClick={handleLoadCheatVacuous}>
            Try to Cheat: Vacuous Spec
          </button>
        </div>
      </div>

      {unitTestResult && (
        <div className={`unit-test-strip ${unitTestResult.ok ? "ok" : "fail"}`}>
          <div>
            <strong>
              Unit Test ({scenario.unitTest.label}):{" "}
              {unitTestResult.ok ? "PASSED (exit 0)" : `FAILED (${unitTestResult.code ?? unitTestResult.error})`}
            </strong>
            {unitTestResult.diff.length > 0 && (
              <span className="muted-xs" style={{ marginLeft: 10 }}>
                {JSON.stringify(unitTestResult.diff[0].before)} {"->"} {JSON.stringify(unitTestResult.diff[0].after)}
              </span>
            )}
          </div>
          {!overallPassed && unitTestResult.ok && (
            <span className="trap-badge">
              Unit test passed, yet E3 proof halted fail-closed!
            </span>
          )}
        </div>
      )}

      <div className="demo-grid">
        <CodeEditor
          value={editorValue}
          onChange={(next) => {
            if (isForgeTab) {
              setForgeSource(next);
            } else {
              setFiles((prev) => ({ ...prev, [activeFile]: next }));
            }
          }}
          diagnostics={editorDiags}
          filename={activeFile}
          focusLine={focusLine}
          hoverInfo={hoverInfo}
          onCursorMove={handleCursorMove}
          onRunVerify={() => void runAnalyze()}
          onCopy={() => {
            navigator.clipboard?.writeText(editorValue).catch(() => {});
            setCopied(true);
            setTimeout(() => setCopied(false), 1200);
          }}
          copied={copied}
          sandboxHeader={
            fileNames.length > 1 ? (
              <div className="lang-switch" role="tablist" aria-label="Project Files">
                {fileNames.map((fn) => (
                  <button
                    key={fn}
                    type="button"
                    className={`lang-pill ${activeFile === fn ? "active" : ""}`}
                    onClick={() => setActiveFile(fn)}
                  >
                    {fn}
                  </button>
                ))}
              </div>
            ) : undefined
          }
        />

        <aside className="inspector-pane" aria-label="Demo Verification Inspector">
          <div className="tab-bar" role="tablist">
            {(
              [
                ["proof", "Proof & Tamper Lab"],
                ["sql", "PostgreSQL 16 DDL"],
                ["ts", "TypeScript Router"],
                ["rust", "Rust (Axum)"],
                ["go", "Go (pgx/v5)"],
                ...(scenario.forge ? ([["forge", "Forge -> Clay VM"]] as [DemoTab, string][]) : []),
              ] as [DemoTab, string][]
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
            <div className={`verdict-banner ${overallPassed ? "pass" : "fail"}`}>
              <div>
                <strong>
                  {overallPassed
                    ? "E3 v2 Rust/Wasm Prover: VERIFIED"
                    : "E3 v2 Rust/Wasm Prover: HALTED FAIL-CLOSED"}
                </strong>
                <p>
                  {loomAnalysis
                    ? `${loomAnalysis.obligations_count} obligations · ${loomAnalysis.elapsed_ms.toFixed(2)} ms · zero Z3`
                    : "Analyzing in WebAssembly..."}
                  {overallPassed && loomAnalysis?.cert_verification?.oracle_count === 0
                    ? " · 0 oracle fallbacks"
                    : ""}
                </p>
              </div>
            </div>

            {tab === "proof" && (
              <div className="stack" style={{ marginTop: 12 }}>
                {((loomAnalysis?.diagnostics.length ?? 0) > 0 ||
                  (forgeAnalysis?.diagnostics.length ?? 0) > 0) && (
                  <div className="diag-list">
                    {[...(loomAnalysis?.diagnostics ?? []), ...(forgeAnalysis?.diagnostics ?? [])].map((d, i) => (
                      <button
                        key={`${d.code}-${i}`}
                        type="button"
                        className="diag-item"
                        onClick={() => {
                          if (d.file && files[d.file]) setActiveFile(d.file);
                          setFocusLine(d.line);
                        }}
                      >
                        <span className="diag-code">{d.code}</span>
                        <span className="diag-msg">
                          {d.file ? `${d.file}:${d.line}` : `L${d.line}`} — {d.message}
                        </span>
                      </button>
                    ))}
                  </div>
                )}

                {loomAnalysis?.proof_certificate ? (
                  <>
                    <div className={`verdict-banner ${tamperResult?.ok ? "pass" : "fail"}`}>
                      <div>
                        <strong>
                          {tamperResult?.ok
                            ? "skylang-e3 Certificate Check: VALID"
                            : "skylang-e3 Certificate Check: REJECTED"}
                        </strong>
                        <p>
                          reason: <code>{tamperResult?.reason}</code> · checked:{" "}
                          {tamperResult?.checked_count ?? 0} · oracle: {tamperResult?.oracle_count ?? 0}
                        </p>
                      </div>
                    </div>

                    <div className="tamper-controls">
                      <span className="muted-xs">Try to Cheat the Prover (--strict-no-oracle):</span>
                      <div className="tamper-btns">
                        <button
                          type="button"
                          className={`tamper-btn ${tamperMode === "valid" ? "active" : ""}`}
                          onClick={() => void handleTamper("valid")}
                        >
                          Valid Cert
                        </button>
                        <button
                          type="button"
                          className={`tamper-btn ${tamperMode === "root_hash" ? "active" : ""}`}
                          onClick={() => void handleTamper("root_hash")}
                        >
                          Tamper 1 Byte
                        </button>
                        <button
                          type="button"
                          className={`tamper-btn ${tamperMode === "oracle" ? "active" : ""}`}
                          onClick={() => void handleTamper("oracle")}
                        >
                          Oracle Downgrade
                        </button>
                      </div>
                    </div>

                    <pre className="code-output">
                      {JSON.stringify(loomAnalysis.proof_certificate.summary, null, 2)}
                      {"\n\nsha256: "}
                      {loomAnalysis.proof_certificate.certificate_sha256}
                    </pre>
                  </>
                ) : (
                  <div className="empty-state">
                    <p>
                      Fail-closed: zero application SQL, TypeScript, or proof certificate is emitted while any
                      obligation is unproved. Click <strong>Apply 1-Line Fix</strong> above to discharge all proofs.
                    </p>
                  </div>
                )}
              </div>
            )}

            {tab === "sql" && (
              <div style={{ marginTop: 12 }}>
                {overallPassed && loomAnalysis?.emitted_sql ? (
                  <pre className="code-output">{loomAnalysis.emitted_sql}</pre>
                ) : (
                  <div className="empty-state">
                    <p>Blocked by fail-closed verification. Fix the invariant/policy bug to emit PostgreSQL 16 DDL.</p>
                  </div>
                )}
              </div>
            )}

            {tab === "ts" && (
              <div style={{ marginTop: 12 }}>
                {overallPassed && loomAnalysis?.emitted_ts ? (
                  <pre className="code-output">{loomAnalysis.emitted_ts}</pre>
                ) : (
                  <div className="empty-state">
                    <p>Blocked by fail-closed verification. Fix the invariant/policy bug to emit TypeScript routers.</p>
                  </div>
                )}
              </div>
            )}

            {tab === "rust" && (
              <div style={{ marginTop: 12 }}>
                {overallPassed && loomAnalysis?.emitted_rust ? (
                  <pre className="code-output">{loomAnalysis.emitted_rust}</pre>
                ) : (
                  <div className="empty-state">
                    <p>Blocked by fail-closed verification. Fix the invariant/policy bug to emit Rust Axum code.</p>
                  </div>
                )}
              </div>
            )}

            {tab === "go" && (
              <div style={{ marginTop: 12 }}>
                {overallPassed && loomAnalysis?.emitted_go ? (
                  <pre className="code-output">{loomAnalysis.emitted_go}</pre>
                ) : (
                  <div className="empty-state">
                    <p>Blocked by fail-closed verification. Fix the invariant/policy bug to emit Go pgx/v5 code.</p>
                  </div>
                )}
              </div>
            )}

            {tab === "forge" && scenario.forge && (
              <div className="stack" style={{ marginTop: 12 }}>
                <div className="tamper-controls">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={!forgeAnalysis?.passed}
                    onClick={() => void handleRunForge()}
                  >
                    Execute {scenario.forge.fnName}({JSON.stringify(scenario.forge.args)}) in Browser VM
                  </button>
                </div>
                {forgeExecResult && (
                  <pre className="code-output">{JSON.stringify(forgeExecResult, null, 2)}</pre>
                )}
                {forgeAnalysis?.emitted_clay && (
                  <pre className="code-output">{forgeAnalysis.emitted_clay}</pre>
                )}
              </div>
            )}
          </div>
        </aside>
      </div>

      <footer className="demo-footer">
        <span>
          100% client-side <code>skylang_wasm.wasm</code> (zero external crates, zero server round-trips).
        </span>
        <div className="demo-footer-links">
          <button type="button" className="link-btn" onClick={onOpenGuidedPath}>
            22-Lesson Guided Path
          </button>
          <button type="button" className="link-btn" onClick={onOpenSandbox}>
            Loom / Forge / Clay Sandbox
          </button>
          <a href="https://github.com/connerkup/skylang" target="_blank" rel="noreferrer">
            GitHub Repository
          </a>
        </div>
      </footer>
    </div>
  );
}
