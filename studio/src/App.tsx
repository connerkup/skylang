import { useEffect, useState } from "react";
import { studioApi } from "./api";
import { CommandBar } from "./components/CommandBar";
import { ControlTowerRunner } from "./components/ControlTowerRunner";
import { FileExplorerEditor } from "./components/FileExplorerEditor";
import { InspectorPane } from "./components/InspectorPane";
import type { RuntimeState, StudioProjectPayload } from "./types";

export default function App() {
  const [project, setProject] = useState<StudioProjectPayload | null>(null);
  const [runtime, setRuntime] = useState<RuntimeState | null>(null);
  const [activeScenario, setActiveScenario] = useState<string>("01_baseline");
  const [sseConnected, setSseConnected] = useState<boolean>(false);
  const [busy, setBusy] = useState<boolean>(false);
  const [bannerError, setBannerError] = useState<string | null>(null);

  useEffect(() => {
    studioApi
      .getProject()
      .then((p) => {
        setProject(p);
        if (p.scenarios.length > 0) setActiveScenario(p.scenarios[0].id);
      })
      .catch((err) => setBannerError(err.message));

    studioApi
      .getRuntimeState()
      .then((r) => setRuntime(r))
      .catch(() => {});

    const es = new EventSource("/api/events");
    es.onopen = () => setSseConnected(true);
    es.onerror = () => setSseConnected(false);
    es.addEventListener("state_update", (ev: MessageEvent) => {
      try {
        const next = JSON.parse(ev.data) as StudioProjectPayload;
        setProject(next);
      } catch {
        // ignore malformed SSE payload
      }
    });
    return () => es.close();
  }, []);

  async function handleSaveFile(path: string, content: string) {
    setBusy(true);
    setBannerError(null);
    try {
      const next = await studioApi.saveFile(path, content);
      setProject(next);
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSelectScenario(id: string) {
    setBusy(true);
    setBannerError(null);
    setActiveScenario(id);
    try {
      const next = await studioApi.applyScenario(id);
      setProject(next);
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleReset() {
    setBusy(true);
    setBannerError(null);
    try {
      const next = await studioApi.resetProject();
      setProject(next);
      setActiveScenario(next.scenarios[0]?.id ?? "01_baseline");
      const rt = await studioApi.getRuntimeState();
      setRuntime(rt);
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleApplyMigration() {
    setBusy(true);
    setBannerError(null);
    try {
      const res = await studioApi.applyMigration();
      setProject(res.project);
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSeed() {
    setBusy(true);
    setBannerError(null);
    try {
      const rt = await studioApi.seedRuntime();
      setRuntime(rt);
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleExecute(operation: string, payload: Record<string, any>) {
    setBusy(true);
    setBannerError(null);
    try {
      const rt = await studioApi.executeRuntime(operation, payload);
      setRuntime(rt);
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (!project) {
    return (
      <div style={{ padding: 24, color: "var(--text-secondary)" }}>
        {bannerError ? `Error loading Studio: ${bannerError}` : "Loading SkyLang Studio..."}
      </div>
    );
  }

  return (
    <div className="studio-shell">
      <CommandBar
        project={project}
        activeScenario={activeScenario}
        sseConnected={sseConnected}
        busy={busy}
        onSelectScenario={handleSelectScenario}
        onReset={handleReset}
        onApplyMigration={handleApplyMigration}
      />
      {bannerError && (
        <div
          style={{
            padding: "6px 14px",
            background: "var(--halt-bg)",
            borderBottom: "1px solid rgba(239,68,68,0.35)",
            color: "var(--halt)",
            fontSize: 12,
          }}
        >
          {bannerError}
        </div>
      )}
      <main className="workbench-grid">
        <FileExplorerEditor
          files={project.files}
          diagnostics={project.compile.diagnostics}
          busy={busy}
          onSaveFile={handleSaveFile}
        />
        <InspectorPane
          project={project}
          busy={busy}
          onApplyMigration={handleApplyMigration}
        />
        <ControlTowerRunner
          project={project}
          runtime={runtime}
          busy={busy}
          onSeed={handleSeed}
          onExecute={handleExecute}
        />
      </main>
    </div>
  );
}
