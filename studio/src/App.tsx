import { useEffect, useState } from "react";
import { studioApi } from "./api";
import { CommandBar } from "./components/CommandBar";
import { ControlTowerRunner } from "./components/ControlTowerRunner";
import { FileExplorerEditor } from "./components/FileExplorerEditor";
import { InspectorPane } from "./components/InspectorPane";
import { WorkbenchScreen, useScreen } from "./generated/screens";
import type { RuntimeState, StudioProjectPayload } from "./types";

const workbenchStore = WorkbenchScreen.createScreen({});

export default function App() {
  const [project, setProject] = useState<StudioProjectPayload | null>(null);
  const [runtime, setRuntime] = useState<RuntimeState | null>(null);
  const { state: ui, dispatch } = useScreen(workbenchStore);
  const activeScenario = ui.activeScenario;
  const sseConnected = ui.sseConnected;
  const busy = ui.busy;
  const bannerError = ui.bannerError;

  useEffect(() => {
    studioApi
      .getProject()
      .then((p) => {
        setProject(p);
        if (p.scenarios.length > 0) {
          dispatch({ type: "SelectScenario", scenarioId: p.scenarios[0].id });
        }
      })
      .catch((err) => dispatch({ type: "SetBannerError", msg: err.message }));

    studioApi
      .getRuntimeState()
      .then((r) => setRuntime(r))
      .catch(() => {});

    const es = new EventSource("/api/events");
    es.onopen = () => dispatch({ type: "SetSseConnected", connected: true });
    es.onerror = () => dispatch({ type: "SetSseConnected", connected: false });
    es.addEventListener("state_update", (ev: MessageEvent) => {
      try {
        const next = JSON.parse(ev.data) as StudioProjectPayload;
        setProject(next);
      } catch {
        // ignore malformed SSE payload
      }
    });
    return () => es.close();
  }, [dispatch]);

  async function handleSaveFile(path: string, content: string) {
    dispatch({ type: "SetBusy", isBusy: true });
    dispatch({ type: "ClearBannerError" });
    try {
      const next = await studioApi.saveFile(path, content);
      setProject(next);
    } catch (err: any) {
      dispatch({ type: "SetBannerError", msg: err.message });
    } finally {
      dispatch({ type: "SetBusy", isBusy: false });
    }
  }

  async function handleSelectScenario(id: string) {
    dispatch({ type: "SetBusy", isBusy: true });
    dispatch({ type: "ClearBannerError" });
    dispatch({ type: "SelectScenario", scenarioId: id });
    try {
      const next = await studioApi.applyScenario(id);
      setProject(next);
    } catch (err: any) {
      dispatch({ type: "SetBannerError", msg: err.message });
    } finally {
      dispatch({ type: "SetBusy", isBusy: false });
    }
  }

  async function handleReset() {
    dispatch({ type: "SetBusy", isBusy: true });
    dispatch({ type: "ClearBannerError" });
    try {
      const next = await studioApi.resetProject();
      setProject(next);
      dispatch({ type: "SelectScenario", scenarioId: next.scenarios[0]?.id ?? "01_baseline" });
      const rt = await studioApi.getRuntimeState();
      setRuntime(rt);
    } catch (err: any) {
      dispatch({ type: "SetBannerError", msg: err.message });
    } finally {
      dispatch({ type: "SetBusy", isBusy: false });
    }
  }

  async function handleApplyMigration() {
    dispatch({ type: "SetBusy", isBusy: true });
    dispatch({ type: "ClearBannerError" });
    try {
      const res = await studioApi.applyMigration();
      setProject(res.project);
    } catch (err: any) {
      dispatch({ type: "SetBannerError", msg: err.message });
    } finally {
      dispatch({ type: "SetBusy", isBusy: false });
    }
  }

  async function handleSeed() {
    dispatch({ type: "SetBusy", isBusy: true });
    dispatch({ type: "ClearBannerError" });
    try {
      const rt = await studioApi.seedRuntime();
      setRuntime(rt);
    } catch (err: any) {
      dispatch({ type: "SetBannerError", msg: err.message });
    } finally {
      dispatch({ type: "SetBusy", isBusy: false });
    }
  }

  async function handleExecute(operation: string, payload: Record<string, any>) {
    dispatch({ type: "SetBusy", isBusy: true });
    dispatch({ type: "ClearBannerError" });
    try {
      const rt = await studioApi.executeRuntime(operation, payload);
      setRuntime(rt);
    } catch (err: any) {
      dispatch({ type: "SetBannerError", msg: err.message });
    } finally {
      dispatch({ type: "SetBusy", isBusy: false });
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
