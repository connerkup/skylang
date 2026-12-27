import React from "react";

interface TopBarProps {
  mode: "demo" | "import" | "learn" | "sandbox";
  onModeChange: (m: "demo" | "import" | "learn" | "sandbox") => void;
  completedCount: number;
  totalLessons: number;
  currentLessonLabel: string;
  onToggleSyllabus: () => void;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  elapsedMs: number | null;
  wasmReady: boolean;
}

export function TopBar({
  mode,
  onModeChange,
  completedCount,
  totalLessons,
  currentLessonLabel,
  onToggleSyllabus,
  theme,
  onToggleTheme,
  elapsedMs,
  wasmReady,
}: TopBarProps) {
  return (
    <header className="topbar">
      <div className="topbar-left">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            ◈
          </span>
          <span className="brand-name">SkyLang Academy</span>
          <span className="brand-badge">v1.8 · E3 v2 Wasm</span>
        </div>

        <nav className="mode-switch" aria-label="Workspace mode">
          <button
            type="button"
            className={`mode-btn ${mode === "demo" ? "active" : ""}`}
            onClick={() => onModeChange("demo")}
          >
            60s Demo
          </button>
          <button
            type="button"
            className={`mode-btn ${mode === "import" ? "active" : ""}`}
            onClick={() => onModeChange("import")}
          >
            Import App
          </button>
          <button
            type="button"
            className={`mode-btn ${mode === "learn" ? "active" : ""}`}
            onClick={() => onModeChange("learn")}
          >
            Guided Path
          </button>
          <button
            type="button"
            className={`mode-btn ${mode === "sandbox" ? "active" : ""}`}
            onClick={() => onModeChange("sandbox")}
          >
            Sandbox
          </button>
        </nav>

        {mode === "learn" && (
          <button
            type="button"
            className="syllabus-trigger"
            onClick={onToggleSyllabus}
            aria-label="Open curriculum syllabus"
          >
            <span className="syllabus-label">{currentLessonLabel}</span>
            <span className="progress-pill">
              {completedCount}/{totalLessons}
            </span>
          </button>
        )}
      </div>

      <div className="topbar-right">
        <div className="wasm-pill" title="Zero-dependency Rust compiler running in browser WebAssembly">
          <span className={`dot ${wasmReady ? "dot-ok" : "dot-warn"}`} />
          <span>
            {wasmReady
              ? `skylang-wasm · ${elapsedMs !== null ? `${elapsedMs.toFixed(2)} ms` : "ready"}`
              : "loading wasm…"}
          </span>
        </div>

        <button
          type="button"
          className="icon-btn"
          onClick={onToggleTheme}
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
        >
          {theme === "dark" ? "☀" : "☾"}
        </button>
      </div>
    </header>
  );
}
