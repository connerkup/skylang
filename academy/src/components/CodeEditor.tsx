import React, { useRef, useState } from "react";
import { computeIndentEdit } from "../editorIndent";
import type { HoverResult, WasmDiagnostic } from "../types";

interface CodeEditorProps {
  value: string;
  onChange: (next: string) => void;
  diagnostics: WasmDiagnostic[];
  focusLine: number | null;
  hoverInfo: HoverResult | null;
  onCursorMove: (line: number, col: number) => void;
  onRunVerify: () => void;
  onCopy: () => void;
  copied: boolean;
  onShare?: () => void;
  sharing?: boolean;
  shareStatus?: string | null;
  filename?: string;
  sandboxHeader?: React.ReactNode;
}

const TOKEN_RE =
  /(#.*$|\/\/.*$|"(?:\\.|[^"])*"|@(?:align|packed|mmio|register)\b|\b(?:system|dof|entity|invariant|unique|index|store|principal|refine|policy|transitions|where|on|contract|guarantee|outcomes|onExecute|require|ensure|else|reject|let|set|if|elif|workflow|view|surface|fabric|forge|stitch|seam|import|return|outcome|module|pub|priv|fn|requires|ensures|fuel|unbounded|struct|joint|register|reg|const|mut|linear|while|for|in|break|continue|region|unsafe|cast|asm!)\b|\b(?:UUID|Quantity|Int|String|Boolean|Bool|Timestamp|Money|Currency|Decimal|Enum|Ref|ref|Optional|JSON|Relational|Atomic|Idempotent|ReadOnly|i64|u64|u32|u16|u8|u256)\b|0x[0-9A-Fa-f]+|\b\d+(?:\.\d+)?\b)/;

function highlightLine(line: string): React.ReactNode {
  if (!line) return "\n";
  const parts: React.ReactNode[] = [];
  let rest = line;
  let key = 0;
  while (rest.length > 0) {
    const m = TOKEN_RE.exec(rest);
    if (!m || m.index === undefined) {
      parts.push(rest);
      break;
    }
    if (m.index > 0) {
      parts.push(rest.slice(0, m.index));
    }
    const tok = m[0];
    let cls = "tok-kw";
    if (tok.startsWith("#") || tok.startsWith("//")) cls = "tok-com";
    else if (tok.startsWith('"')) cls = "tok-str";
    else if (tok.startsWith("@")) cls = "tok-type";
    else if (/^(?:0x[0-9A-Fa-f]+|\d+(?:\.\d+)?)$/.test(tok)) cls = "tok-num";
    else if (/^(UUID|Quantity|Int|String|Boolean|Bool|Timestamp|Money|Currency|Decimal|Enum|Ref|ref|Optional|JSON|Relational|Atomic|Idempotent|ReadOnly|i64|u64|u32|u16|u8|u256)$/.test(tok)) {
      cls = "tok-type";
    }
    parts.push(
      <span key={key++} className={cls}>
        {tok}
      </span>
    );
    rest = rest.slice(m.index + tok.length);
  }
  return parts;
}

export function CodeEditor({
  value,
  onChange,
  diagnostics,
  focusLine,
  hoverInfo,
  onCursorMove,
  onRunVerify,
  onCopy,
  copied,
  onShare,
  sharing,
  shareStatus,
  filename,
  sandboxHeader,
}: CodeEditorProps) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const preRef = useRef<HTMLPreElement>(null);
  const gutterRef = useRef<HTMLDivElement>(null);
  const [cursor, setCursor] = useState({ line: 1, col: 1 });

  const lines = value.split("\n");
  const errorLines = new Set(diagnostics.map((d) => d.line));

  function syncScroll() {
    if (!taRef.current) return;
    if (preRef.current) {
      preRef.current.scrollTop = taRef.current.scrollTop;
      preRef.current.scrollLeft = taRef.current.scrollLeft;
    }
    if (gutterRef.current) {
      gutterRef.current.scrollTop = taRef.current.scrollTop;
    }
  }

  function updateCursorAt(src: string, pos: number) {
    const before = src.slice(0, pos);
    const parts = before.split("\n");
    const line = parts.length;
    const col = parts[parts.length - 1].length + 1;
    setCursor({ line, col });
    onCursorMove(line - 1, col - 1);
  }

  function updateCursor() {
    const ta = taRef.current;
    if (!ta) return;
    updateCursorAt(value, ta.selectionStart);
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      onRunVerify();
      return;
    }
    if (
      !e.ctrlKey &&
      !e.metaKey &&
      !e.altKey &&
      (e.key === "Enter" || e.key === "Tab" || e.key === "Backspace")
    ) {
      const ta = e.currentTarget;
      const edit = computeIndentEdit(value, ta.selectionStart, ta.selectionEnd, e.key, e.shiftKey);
      if (!edit) return;
      e.preventDefault();
      onChange(edit.nextValue);
      requestAnimationFrame(() => {
        if (taRef.current) {
          taRef.current.selectionStart = edit.selectionStart;
          taRef.current.selectionEnd = edit.selectionEnd;
          syncScroll();
        }
        updateCursorAt(edit.nextValue, edit.selectionStart);
      });
    }
  }

  return (
    <section className="editor-pane" aria-label="Loom Source Editor">
      <div className="editor-toolbar">
        <div className="editor-toolbar-left">
          <span className="file-tab">{filename ?? "main.lx"}</span>
          {sandboxHeader}
        </div>
        <div className="editor-toolbar-right">
          <button type="button" className="btn-ghost" onClick={onCopy}>
            {copied ? "Copied" : "Copy"}
          </button>
          {onShare && (
            <button
              type="button"
              className="btn-ghost"
              onClick={onShare}
              disabled={Boolean(sharing)}
              title="Save and copy shareable registry.skylang.dev link"
            >
              {sharing ? "Sharing..." : shareStatus || "Share Link"}
            </button>
          )}
          <button type="button" className="btn-primary btn-sm" onClick={onRunVerify} title="Ctrl+Enter">
            Verify (Ctrl+Enter)
          </button>
        </div>
      </div>

      <div className="editor-surface">
        <div className="editor-gutter" ref={gutterRef} aria-hidden="true">
          {lines.map((_, i) => {
            const ln = i + 1;
            const hasErr = errorLines.has(ln);
            const isFocus = focusLine === ln;
            return (
              <div
                key={ln}
                className={`gutter-ln ${hasErr ? "err" : ""} ${isFocus ? "focus" : ""}`}
              >
                {hasErr ? "●" : ln}
              </div>
            );
          })}
        </div>

        <div className="editor-code-wrap">
          <pre className="editor-highlight" ref={preRef} aria-hidden="true">
            {lines.map((ln, idx) => (
              <div key={idx} className={errorLines.has(idx + 1) ? "hl-err-line" : ""}>
                {highlightLine(ln)}
              </div>
            ))}
          </pre>
          <textarea
            ref={taRef}
            className="editor-textarea"
            value={value}
            onChange={(e) => {
              onChange(e.target.value);
              requestAnimationFrame(updateCursor);
            }}
            onScroll={syncScroll}
            onClick={updateCursor}
            onKeyUp={updateCursor}
            onKeyDown={handleKeyDown}
            spellCheck={false}
            autoCapitalize="off"
            autoComplete="off"
            autoCorrect="off"
            aria-label="Loom code editor"
          />
        </div>
      </div>

      <div className="editor-statusbar">
        <span>
          Ln {cursor.line}, Col {cursor.col}
        </span>
        <span className="hover-readout">
          {hoverInfo?.markdown ? hoverInfo.markdown : "Click any keyword or symbol for a plain-English explanation"}
        </span>
      </div>
    </section>
  );
}
