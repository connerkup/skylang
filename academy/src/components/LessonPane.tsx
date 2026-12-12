import React, { useState } from "react";
import type {
  ClayAnalysisResult,
  ForgeAnalysisResult,
  Lesson,
  WasmAnalysisResult,
} from "../types";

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

interface LessonPaneProps {
  lesson: Lesson;
  analysis: WasmAnalysisResult | null;
  forgeAnalysis: ForgeAnalysisResult | null;
  clayAnalysis: ClayAnalysisResult | null;
  source: string;
  tamperTested: boolean;
  liveRunTested: boolean;
  isCompleted: boolean;
  hasPrev: boolean;
  hasNext: boolean;
  onPrev: () => void;
  onNext: () => void;
  onLoadSolution: () => void;
  onResetLesson: () => void;
}

export function LessonPane({
  lesson,
  analysis,
  forgeAnalysis,
  clayAnalysis,
  source,
  tamperTested,
  liveRunTested,
  isCompleted,
  hasPrev,
  hasNext,
  onPrev,
  onNext,
  onLoadSolution,
  onResetLesson,
}: LessonPaneProps) {
  const [hintsShown, setHintsShown] = useState(0);

  // Reset hint drawer when changing lessons via key in parent, or keep safe bounds
  const lessonLang = lesson.lang ?? "loom";
  const hasAnalysis =
    lessonLang === "forge"
      ? Boolean(forgeAnalysis)
      : lessonLang === "clay"
        ? Boolean(clayAnalysis)
        : Boolean(analysis);
  const ctx = {
    tamperTested,
    liveRunTested,
    forge: forgeAnalysis,
    clay: clayAnalysis,
  };
  const checkResults = lesson.checks.map((chk) => ({
    ...chk,
    ok: hasAnalysis ? chk.evaluate(analysis ?? EMPTY_LOOM_ANALYSIS, source, ctx) : false,
  }));
  const allPassing = checkResults.length > 0 && checkResults.every((c) => c.ok);

  return (
    <section className="lesson-pane" aria-label="Lesson Instructions">
      <div className="lesson-scroll">
        <div className="lesson-meta">
          <span className="track-chip">
            Track {lesson.track} · {lesson.trackTitle}
          </span>
          {lessonLang !== "loom" && (
            <span className="tier-pill">{lessonLang === "forge" ? "Forge .z" : "Clay .ly"}</span>
          )}
          <span className="muted-sm">{lesson.durationMin} min</span>
        </div>

        <h1 className="lesson-title">
          {lesson.number} {lesson.title}
        </h1>
        <p className="lesson-tagline">{lesson.tagline}</p>

        <div className="lesson-card">
          <h3>Core Concept</h3>
          <p>{lesson.conceptSummary}</p>
        </div>

        <div className="lesson-card">
          <h3>Why It Matters</h3>
          <p>{lesson.whyItMatters}</p>
        </div>

        <div className="lesson-card">
          <h3>Syntax Pattern</h3>
          <pre className="syntax-box">
            <code>{lesson.syntaxSnippet}</code>
          </pre>
        </div>

        {lesson.codeBreakdown && lesson.codeBreakdown.length > 0 && (
          <div className="lesson-card">
            <h3>Line-by-Line Cheat Sheet</h3>
            <dl className="breakdown-list">
              {lesson.codeBreakdown.map((item) => (
                <div key={item.token} className="breakdown-row">
                  <dt className="breakdown-tok">{item.token}</dt>
                  <dd className="breakdown-desc">{item.meaning}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        <div className="mission-box">
          <h3>Mission Checklist</h3>
          <ul className="mission-list">
            {checkResults.map((c) => (
              <li key={c.id} className={`mission-item ${c.ok ? "ok" : ""}`}>
                <span className="mission-icon">{c.ok ? "✓" : "○"}</span>
                <span>{c.label}</span>
              </li>
            ))}
          </ul>
        </div>

        {(allPassing || isCompleted) && (
          <div className="complete-banner" role="status">
            <div>
              <strong>Lesson Verified!</strong>
              <p>All verification and mission checks passed.</p>
            </div>
            {hasNext && (
              <button type="button" className="btn-primary" onClick={onNext}>
                Next Lesson →
              </button>
            )}
          </div>
        )}

        <div className="hints-row">
          <button
            type="button"
            className="btn-secondary"
            onClick={() => setHintsShown((n) => Math.min(lesson.hints.length, n + 1))}
            disabled={hintsShown >= lesson.hints.length}
          >
            {hintsShown === 0 ? "Show Hint" : `Next Hint (${hintsShown}/${lesson.hints.length})`}
          </button>
          <button type="button" className="btn-secondary" onClick={onLoadSolution}>
            Load Solution
          </button>
          <button type="button" className="btn-ghost" onClick={onResetLesson}>
            Reset
          </button>
        </div>

        {hintsShown > 0 && (
          <div className="hints-list">
            {lesson.hints.slice(0, hintsShown).map((h, i) => (
              <div key={i} className="hint-card">
                <strong>Hint {i + 1}:</strong> {h}
              </div>
            ))}
          </div>
        )}
      </div>

      <footer className="lesson-footer">
        <button type="button" className="btn-secondary" onClick={onPrev} disabled={!hasPrev}>
          ← Previous
        </button>
        <button type="button" className="btn-primary" onClick={onNext} disabled={!hasNext}>
          Next →
        </button>
      </footer>
    </section>
  );
}
