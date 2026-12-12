import React from "react";
import type { Lesson } from "../types";

interface SyllabusDrawerProps {
  open: boolean;
  onClose: () => void;
  lessons: Lesson[];
  currentLessonId: string;
  completedIds: Set<string>;
  onSelectLesson: (id: string) => void;
  onResetProgress: () => void;
}

export function SyllabusDrawer({
  open,
  onClose,
  lessons,
  currentLessonId,
  completedIds,
  onSelectLesson,
  onResetProgress,
}: SyllabusDrawerProps) {
  if (!open) return null;

  const tracks = Array.from(new Set(lessons.map((l) => l.track))).map((trackNum) => {
    const items = lessons.filter((l) => l.track === trackNum);
    return {
      track: trackNum,
      title: items[0].trackTitle,
      items,
    };
  });

  return (
    <div className="drawer-backdrop" onClick={onClose} role="presentation">
      <aside
        className="syllabus-drawer"
        role="dialog"
        aria-label="Curriculum Syllabus"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-header">
          <div>
            <h2>Curriculum Syllabus</h2>
            <p className="muted-sm">
              {completedIds.size} of {lessons.length} lessons completed
            </p>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close syllabus">
            ✕
          </button>
        </div>

        <div className="drawer-body">
          {tracks.map((tr) => {
            const doneInTrack = tr.items.filter((i) => completedIds.has(i.id)).length;
            return (
              <section key={tr.track} className="track-group">
                <div className="track-header">
                  <span>
                    Track {tr.track}: {tr.title}
                  </span>
                  <span className="muted-sm">
                    {doneInTrack}/{tr.items.length}
                  </span>
                </div>
                <ul className="track-list">
                  {tr.items.map((l) => {
                    const isDone = completedIds.has(l.id);
                    const isCurrent = l.id === currentLessonId;
                    return (
                      <li key={l.id}>
                        <button
                          type="button"
                          className={`lesson-nav-item ${isCurrent ? "current" : ""}`}
                          onClick={() => {
                            onSelectLesson(l.id);
                            onClose();
                          }}
                        >
                          <span className={`check-circle ${isDone ? "done" : ""}`}>
                            {isDone ? "✓" : l.number}
                          </span>
                          <span className="lesson-nav-text">
                            <strong>{l.title}</strong>
                            <small>{l.durationMin} min</small>
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}
        </div>

        <div className="drawer-footer">
          <button type="button" className="btn-secondary" onClick={onResetProgress}>
            Reset Progress
          </button>
        </div>
      </aside>
    </div>
  );
}
