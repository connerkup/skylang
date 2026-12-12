import { useEffect, useState } from "react";
import type { DiagnosticItem } from "../types";

interface FileExplorerEditorProps {
  files: Record<string, string>;
  diagnostics: DiagnosticItem[];
  busy: boolean;
  onSaveFile: (path: string, content: string) => void;
}

export function FileExplorerEditor({
  files,
  diagnostics,
  busy,
  onSaveFile,
}: FileExplorerEditorProps) {
  const fileList = Object.keys(files).sort();
  const [selectedFile, setSelectedFile] = useState<string>(fileList[0] ?? "main.lx");
  const [draft, setDraft] = useState<string>(files[selectedFile] ?? "");

  useEffect(() => {
    if (!files[selectedFile] && fileList.length > 0) {
      setSelectedFile(fileList[0]);
      setDraft(files[fileList[0]]);
      return;
    }
    setDraft(files[selectedFile] ?? "");
  }, [files, selectedFile]);

  const dirty = (files[selectedFile] ?? "") !== draft;

  return (
    <section className="pane" aria-label="Workspace Editor">
      <div className="pane-header">
        <span>Source Workspace</span>
        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
          {dirty && <span className="pill pill-warn">UNSAVED</span>}
          <button
            className="btn btn-primary"
            disabled={busy || !dirty}
            onClick={() => onSaveFile(selectedFile, draft)}
          >
            Save & Verify (Ctrl+S)
          </button>
        </div>
      </div>

      <div className="file-tabs" role="tablist" aria-label="Project files">
        {fileList.map((fname) => (
          <button
            key={fname}
            role="tab"
            aria-selected={fname === selectedFile}
            className={`file-tab ${fname === selectedFile ? "active" : ""}`}
            onClick={() => {
              setSelectedFile(fname);
              setDraft(files[fname] ?? "");
            }}
          >
            {fname}
          </button>
        ))}
      </div>

      <textarea
        className="code-editor"
        aria-label={`Editor for ${selectedFile}`}
        spellCheck={false}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
            e.preventDefault();
            if (!busy) onSaveFile(selectedFile, draft);
          }
        }}
      />

      <div className="diag-box">
        <div style={{ fontSize: 11, fontWeight: 600, color: "var(--text-secondary)", marginBottom: 4 }}>
          COMPILER & VERIFIER DIAGNOSTICS ({diagnostics.length})
        </div>
        {diagnostics.length === 0 ? (
          <div style={{ color: "var(--pass)", fontSize: 12 }}>
            No blocking diagnostics. All Z3 proofs and Forge contracts discharged.
          </div>
        ) : (
          diagnostics.map((d, idx) => (
            <div key={idx} className="card" style={{ borderColor: "rgba(239,68,68,0.4)", marginBottom: 6 }}>
              <div className="card-title">
                <span className="pill pill-halt">{d.code || d.stage || "ERROR"}</span>
                {d.span?.line ? (
                  <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                    line {d.span.line}:{d.span.column ?? 1}
                  </span>
                ) : null}
              </div>
              <div style={{ fontSize: 12, marginBottom: d.counterexample ? 4 : 0 }}>{d.message}</div>
              {d.counterexample && Object.keys(d.counterexample).length > 0 && (
                <pre className="mono-block">{JSON.stringify(d.counterexample, null, 2)}</pre>
              )}
            </div>
          ))
        )}
      </div>
    </section>
  );
}
