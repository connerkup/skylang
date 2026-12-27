import React, { useCallback, useEffect, useState } from "react";
import { CodeEditor } from "./components/CodeEditor";
import { DemoWorkspace } from "./components/DemoWorkspace";
import { ForgeClayInspector } from "./components/ForgeClayInspector";
import { ImportWorkspace } from "./components/ImportWorkspace";
import { InspectorPane } from "./components/InspectorPane";
import { LessonPane } from "./components/LessonPane";
import { SyllabusDrawer } from "./components/SyllabusDrawer";
import { TopBar } from "./components/TopBar";
import { LESSONS, SANDBOX_TEMPLATES } from "./curriculum";
import { CLAY_TEMPLATES, FORGE_TEMPLATES } from "./forgeClayTemplates";
import type {
  ClayAnalysisResult,
  ForgeAnalysisResult,
  HoverResult,
  SandboxLang,
  WasmAnalysisResult,
} from "./types";
import { analyzeClay, analyzeForge, analyzeLoom, hoverLoom, preloadWasm } from "./wasmEngine";

const LS_PROGRESS_KEY = "skylang.academy.completed.v1";
const LS_THEME_KEY = "skylang.academy.theme.v1";

const EMPTY_LOOM_ANALYSIS: WasmAnalysisResult = {
  passed: false,
  halted: false,
  obligations_count: 0,
  diagnostics: [],
  symbols: [],
  emitted_sql: "",
  emitted_ts: "",
  elapsed_ms: 0,
};

export function App() {
  const [completedIds, setCompletedIds] = useState<Set<string>>(() => {
    try {
      const raw = localStorage.getItem(LS_PROGRESS_KEY);
      return raw ? new Set(JSON.parse(raw) as string[]) : new Set();
    } catch {
      return new Set();
    }
  });

  const [mode, setMode] = useState<"demo" | "import" | "learn" | "sandbox">(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const q = params.get("mode");
      if (q === "learn" || q === "sandbox" || q === "demo" || q === "import") return q;
      if (window.location.pathname.startsWith("/demo")) return "demo";
      if (window.location.pathname.startsWith("/import")) return "import";
    }
    return completedIds.size === 0 ? "demo" : "learn";
  });
  const [demoElapsedMs, setDemoElapsedMs] = useState<number | null>(null);
  const [importElapsedMs, setImportElapsedMs] = useState<number | null>(null);
  const [importedName, setImportedName] = useState<string>("ImportedSystem");
  const [sandboxLang, setSandboxLang] = useState<SandboxLang>("loom");
  const [lessonIdx, setLessonIdx] = useState(0);
  const [sandboxId, setSandboxId] = useState(SANDBOX_TEMPLATES[0].id);
  const [source, setSource] = useState(LESSONS[0].starterCode);
  const [analysis, setAnalysis] = useState<WasmAnalysisResult | null>(null);
  const [forgeAnalysis, setForgeAnalysis] = useState<ForgeAnalysisResult | null>(null);
  const [clayAnalysis, setClayAnalysis] = useState<ClayAnalysisResult | null>(null);
  const [hoverInfo, setHoverInfo] = useState<HoverResult | null>(null);
  const [wasmReady, setWasmReady] = useState(false);
  const [syllabusOpen, setSyllabusOpen] = useState(false);
  const [tamperTested, setTamperTested] = useState(false);
  const [liveRunTested, setLiveRunTested] = useState(false);
  const [focusLine, setFocusLine] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);

  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try {
      return localStorage.getItem(LS_THEME_KEY) === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem(LS_THEME_KEY, theme);
    } catch {}
  }, [theme]);

  useEffect(() => {
    preloadWasm().then(() => setWasmReady(true)).catch(() => setWasmReady(false));
  }, []);

  const currentLesson = LESSONS[lessonIdx];
  const lessonLang: SandboxLang = currentLesson.lang ?? "loom";
  const activeLang: SandboxLang = mode === "learn" ? lessonLang : sandboxLang;

  const runVerify = useCallback(
    async (text: string, lang: SandboxLang = activeLang) => {
      try {
        if (lang === "forge") {
          const res = await analyzeForge(text);
          setWasmReady(true);
          setForgeAnalysis(res);
        } else if (lang === "clay") {
          const res = await analyzeClay(text);
          setWasmReady(true);
          setClayAnalysis(res);
        } else {
          const res = await analyzeLoom(text);
          setWasmReady(true);
          setAnalysis(res);
        }
      } catch {
        setWasmReady(false);
      }
    },
    [activeLang]
  );

  // Debounced live verification on edit
  useEffect(() => {
    if (mode === "demo" || mode === "import") return;
    const timer = setTimeout(() => {
      void runVerify(source, activeLang);
    }, 90);
    return () => clearTimeout(timer);
  }, [mode, source, activeLang, runVerify]);

  // Mark lesson complete automatically when all checks pass
  useEffect(() => {
    if (mode !== "learn") return;
    const hasLangAnalysis =
      lessonLang === "forge"
        ? Boolean(forgeAnalysis)
        : lessonLang === "clay"
          ? Boolean(clayAnalysis)
          : Boolean(analysis);
    if (!hasLangAnalysis) return;
    const ctx = {
      tamperTested,
      liveRunTested,
      forge: forgeAnalysis,
      clay: clayAnalysis,
    };
    const allOk = currentLesson.checks.every((c) =>
      c.evaluate(analysis ?? EMPTY_LOOM_ANALYSIS, source, ctx)
    );
    if (allOk && !completedIds.has(currentLesson.id)) {
      const next = new Set(completedIds);
      next.add(currentLesson.id);
      setCompletedIds(next);
      try {
        localStorage.setItem(LS_PROGRESS_KEY, JSON.stringify(Array.from(next)));
      } catch {}
    }
  }, [
    mode,
    lessonLang,
    analysis,
    forgeAnalysis,
    clayAnalysis,
    source,
    tamperTested,
    liveRunTested,
    currentLesson,
    completedIds,
  ]);

  function selectLessonById(id: string) {
    const idx = LESSONS.findIndex((l) => l.id === id);
    if (idx >= 0) {
      setMode("learn");
      setLessonIdx(idx);
      setSource(LESSONS[idx].starterCode);
      setTamperTested(false);
      setLiveRunTested(false);
      setFocusLine(null);
      setHoverInfo(null);
    }
  }

  function templatesFor(lang: SandboxLang) {
    if (lang === "forge") return FORGE_TEMPLATES;
    if (lang === "clay") return CLAY_TEMPLATES;
    return SANDBOX_TEMPLATES;
  }

  function handleModeChange(next: "demo" | "import" | "learn" | "sandbox") {
    setMode(next);
    setFocusLine(null);
    setHoverInfo(null);
    if (next === "learn") {
      setSource(currentLesson.starterCode);
      setTamperTested(false);
      setLiveRunTested(false);
    } else if (next === "sandbox") {
      const list = templatesFor(sandboxLang);
      const tpl = list.find((t) => t.id === sandboxId) ?? list[0];
      setSandboxId(tpl.id);
      setSource(tpl.code);
    }
  }

  function handleSandboxLangChange(nextLang: SandboxLang) {
    setSandboxLang(nextLang);
    setFocusLine(null);
    setHoverInfo(null);
    const list = templatesFor(nextLang);
    setSandboxId(list[0].id);
    setSource(list[0].code);
  }

  function handleSandboxChange(id: string) {
    setSandboxId(id);
    const tpl = templatesFor(sandboxLang).find((t) => t.id === id);
    if (tpl) setSource(tpl.code);
  }

  async function handleCursorMove(line: number, col: number) {
    if (activeLang !== "loom") {
      setHoverInfo(null);
      return;
    }
    try {
      const h = await hoverLoom(source, line, col);
      setHoverInfo(h);
    } catch {
      setHoverInfo(null);
    }
  }

  function handleCopy() {
    navigator.clipboard?.writeText(source).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  }

  const activeElapsedMs =
    mode === "demo"
      ? demoElapsedMs
      : mode === "import"
        ? importElapsedMs
        : activeLang === "forge"
          ? (forgeAnalysis?.elapsed_ms ?? null)
          : activeLang === "clay"
            ? (clayAnalysis?.elapsed_ms ?? null)
            : (analysis?.elapsed_ms ?? null);

  return (
    <div className="app-shell">
      <TopBar
        mode={mode}
        onModeChange={handleModeChange}
        completedCount={completedIds.size}
        totalLessons={LESSONS.length}
        currentLessonLabel={`${currentLesson.number} ${currentLesson.title}`}
        onToggleSyllabus={() => setSyllabusOpen(true)}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
        elapsedMs={activeElapsedMs}
        wasmReady={wasmReady}
      />

      {mode === "demo" ? (
        <DemoWorkspace
          onOpenGuidedPath={() => handleModeChange("learn")}
          onOpenSandbox={() => handleModeChange("sandbox")}
          onElapsedMsChange={setDemoElapsedMs}
          onWasmReadyChange={setWasmReady}
        />
      ) : mode === "import" ? (
        <ImportWorkspace
          onOpenInSandbox={(lx, sysName) => {
            setImportedName(sysName);
            setMode("sandbox");
            setSandboxLang("loom");
            setSandboxId("custom-imported");
            setSource(lx);
          }}
          onElapsedMsChange={setImportElapsedMs}
          onWasmReadyChange={setWasmReady}
        />
      ) : (
      <main className={`workspace ${mode === "sandbox" ? "workspace-sandbox" : ""}`}>
        {mode === "learn" && (
          <LessonPane
            key={currentLesson.id}
            lesson={currentLesson}
            analysis={analysis}
            forgeAnalysis={forgeAnalysis}
            clayAnalysis={clayAnalysis}
            source={source}
            tamperTested={tamperTested}
            liveRunTested={liveRunTested}
            isCompleted={completedIds.has(currentLesson.id)}
            hasPrev={lessonIdx > 0}
            hasNext={lessonIdx + 1 < LESSONS.length}
            onPrev={() => selectLessonById(LESSONS[lessonIdx - 1].id)}
            onNext={() => selectLessonById(LESSONS[lessonIdx + 1].id)}
            onLoadSolution={() => setSource(currentLesson.solutionCode)}
            onResetLesson={() => {
              setSource(currentLesson.starterCode);
              setTamperTested(false);
              setLiveRunTested(false);
            }}
          />
        )}

        <CodeEditor
          value={source}
          onChange={setSource}
          diagnostics={
            activeLang === "forge"
              ? (forgeAnalysis?.diagnostics ?? [])
              : activeLang === "clay"
                ? (clayAnalysis?.diagnostics ?? [])
                : (analysis?.diagnostics ?? [])
          }
          filename={
            activeLang === "forge"
              ? "kernel.z"
              : activeLang === "clay"
                ? "module.ly"
                : "main.lx"
          }
          focusLine={focusLine}
          hoverInfo={activeLang === "loom" ? hoverInfo : null}
          onCursorMove={handleCursorMove}
          onRunVerify={() => void runVerify(source, activeLang)}
          onCopy={handleCopy}
          copied={copied}
          sandboxHeader={
            mode === "sandbox" ? (
              <>
                <div className="lang-switch" role="group" aria-label="Sandbox Language">
                  {(
                    [
                      ["loom", "Loom .lx"],
                      ["forge", "Forge .z"],
                      ["clay", "Clay .ly"],
                    ] as const
                  ).map(([langKey, label]) => (
                    <button
                      key={langKey}
                      type="button"
                      className={sandboxLang === langKey ? "lang-pill active" : "lang-pill"}
                      onClick={() => handleSandboxLangChange(langKey)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <select
                  aria-label="Sandbox Template"
                  className="sandbox-select"
                  value={sandboxId}
                  onChange={(e) => handleSandboxChange(e.target.value)}
                >
                  {sandboxId === "custom-lowered" && (
                    <option value="custom-lowered">Lowered Clay (from Forge)</option>
                  )}
                  {sandboxId === "custom-imported" && (
                    <option value="custom-imported">Imported: {importedName}</option>
                  )}
                  {templatesFor(sandboxLang).map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </>
            ) : undefined
          }
        />

        {activeLang === "loom" ? (
          <InspectorPane
            source={source}
            analysis={analysis}
            onJumpToLine={(ln) => setFocusLine(ln)}
            onTamperTested={() => setTamperTested(true)}
            onLiveRunTested={() => setLiveRunTested(true)}
          />
        ) : (
          <ForgeClayInspector
            lang={activeLang}
            source={source}
            forgeAnalysis={forgeAnalysis}
            clayAnalysis={clayAnalysis}
            onJumpToLine={(ln) => setFocusLine(ln)}
            onLiveRunTested={() => setLiveRunTested(true)}
            onOpenClay={(clayCode) => {
              setMode("sandbox");
              setSandboxLang("clay");
              setSandboxId("custom-lowered");
              setSource(clayCode);
            }}
          />
        )}
      </main>
      )}

      <SyllabusDrawer
        open={syllabusOpen}
        onClose={() => setSyllabusOpen(false)}
        lessons={LESSONS}
        currentLessonId={currentLesson.id}
        completedIds={completedIds}
        onSelectLesson={selectLessonById}
        onResetProgress={() => {
          setCompletedIds(new Set());
          try {
            localStorage.removeItem(LS_PROGRESS_KEY);
          } catch {}
        }}
      />
    </div>
  );
}
