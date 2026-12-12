import type { ScenarioSpec, StudioProjectPayload } from "../types";

interface CommandBarProps {
  project: StudioProjectPayload;
  activeScenario: string;
  sseConnected: boolean;
  busy: boolean;
  onSelectScenario: (id: string) => void;
  onReset: () => void;
  onApplyMigration: () => void;
}

export function CommandBar({
  project,
  activeScenario,
  sseConnected,
  busy,
  onSelectScenario,
  onReset,
  onApplyMigration,
}: CommandBarProps) {
  const { compile, lock_diff: lockDiff } = project;
  const obl = compile.verify.obligations;
  const passedCount = obl.filter((o) => o.status === "unsat").length;
  const totalCount = obl.length;

  const canMigrate =
    !compile.halted &&
    lockDiff.migration_safe &&
    Boolean(lockDiff.migration_sql && lockDiff.migration_sql.trim());

  return (
    <header className="command-bar">
      <div className="brand-cluster">
        <span className="brand-title">SkyLang Studio</span>
        <span className="pill">{project.system}</span>
        {compile.halted ? (
          <span className="pill pill-halt">HALTED</span>
        ) : lockDiff.has_lock && !lockDiff.migration_safe ? (
          <span className="pill pill-warn">MIGRATION BLOCKED (LXM001)</span>
        ) : (
          <span className="pill pill-pass">VERIFIED</span>
        )}
      </div>

      <div className="telemetry-cluster">
        <span className="pill">
          Z3 {passedCount}/{totalCount}
        </span>
        {compile.verify.proof_certificate?.summary && (
          <span className="pill pill-pass">
            E3 {compile.verify.proof_certificate.summary.proved_by_construction ?? 0}c /{" "}
            {compile.verify.proof_certificate.summary.proved_by_certificate ?? 0}f /{" "}
            {compile.verify.proof_certificate.summary.proved_by_z3_oracle ?? 0}z
          </span>
        )}
        <span className="pill">
          DoF: {project.metadata.dof_spec ?? 1}
        </span>
        {(compile.verify.waivers?.length ?? 0) > 0 && (
          <span className="pill pill-warn">
            {compile.verify.waivers!.length} waivers
          </span>
        )}
        <span className="pill">
          cache {compile.verify.cache_hits ?? 0}h / {compile.verify.cache_misses ?? 0}m
        </span>
        <span className="pill">
          {Math.round(compile.verify.solve_ms ?? 0)} ms
        </span>
        <span className="pill">lock rev {lockDiff.lock_revision}</span>
        <span className="pill pill-accent">{project.db_mode.toUpperCase()}</span>
        <span className={`pill ${sseConnected ? "pill-pass" : "pill-warn"}`}>
          {sseConnected ? "DISK SYNC LIVE" : "SYNC RECONNECTING"}
        </span>
      </div>

      <div className="action-cluster">
        <label htmlFor="scenario-select" style={{ fontSize: 11, color: "var(--text-secondary)" }}>
          Scenario
        </label>
        <select
          id="scenario-select"
          className="select"
          value={activeScenario}
          disabled={busy}
          onChange={(e) => onSelectScenario(e.target.value)}
        >
          {project.scenarios.map((s: ScenarioSpec) => (
            <option key={s.id} value={s.id}>
              {s.title}
            </option>
          ))}
        </select>
        <button className="btn" disabled={busy} onClick={onReset}>
          Reset Baseline
        </button>
        {canMigrate && (
          <button className="btn btn-primary" disabled={busy} onClick={onApplyMigration}>
            Apply Verified Migration ({lockDiff.migration_name})
          </button>
        )}
      </div>
    </header>
  );
}
