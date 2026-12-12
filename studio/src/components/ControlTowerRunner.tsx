import { useEffect, useState } from "react";
import type { RuntimeState, StudioProjectPayload } from "../types";

interface ControlTowerRunnerProps {
  project: StudioProjectPayload;
  runtime: RuntimeState | null;
  busy: boolean;
  onSeed: () => void;
  onExecute: (operation: string, payload: Record<string, any>) => void;
}

const PERSONAS = [
  {
    id: "CommercialDesk",
    label: "CommercialDesk (Org A)",
    actor: {
      userId: "90000000-0000-4000-8000-000000000004",
      orgId: "10000000-0000-4000-8000-000000000001",
      role: "CommercialDesk",
    },
  },
  {
    id: "QCInspector",
    label: "QCInspector (Org A)",
    actor: {
      userId: "90000000-0000-4000-8000-000000000003",
      orgId: "10000000-0000-4000-8000-000000000001",
      role: "QCInspector",
    },
  },
  {
    id: "WarehouseOp",
    label: "WarehouseOp (Org A)",
    actor: {
      userId: "90000000-0000-4000-8000-000000000002",
      orgId: "10000000-0000-4000-8000-000000000001",
      role: "WarehouseOp",
    },
  },
  {
    id: "Admin",
    label: "Admin (Global)",
    actor: {
      userId: "90000000-0000-4000-8000-000000000001",
      orgId: "10000000-0000-4000-8000-000000000001",
      role: "Admin",
    },
  },
  {
    id: "ForeignDesk",
    label: "Foreign Desk (Org B)",
    actor: {
      userId: "90000000-0000-4000-8000-000000000005",
      orgId: "10000000-0000-4000-8000-000000000002",
      role: "CommercialDesk",
    },
  },
];

function randomUuid() {
  return "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function defaultPayloadFor(op: string, actor: Record<string, any>): Record<string, any> {
  const orgA = "10000000-0000-4000-8000-000000000001";
  const sku1 = "20000000-0000-4000-8000-000000000001";
  const acct1 = "30000000-0000-4000-8000-000000000001";
  const lot1 = "40000000-0000-4000-8000-000000000001";
  const lot2 = "40000000-0000-4000-8000-000000000002";
  const order1 = "50000000-0000-4000-8000-000000000001";

  switch (op) {
    case "CreateGridOrder":
      return {
        requestId: randomUuid(),
        actor,
        orderId: randomUuid(),
        accountId: acct1,
        lotId: lot1,
        qty: 7,
      };
    case "PassDielectricQC":
      return { requestId: randomUuid(), actor, lotId: lot2 };
    case "FailDielectricQC":
      return { requestId: randomUuid(), actor, lotId: lot2 };
    case "ShipOrderBatch":
      return { requestId: randomUuid(), actor, batchId: randomUuid(), orderId: order1, shipQty: 4 };
    case "CancelGridOrder":
      return { requestId: randomUuid(), actor, orderId: order1 };
    case "RecordPayment":
      return { requestId: randomUuid(), actor, accountId: acct1, amount: 500000 };
    case "ReceiveDepotLot":
      return {
        requestId: randomUuid(),
        actor,
        lotId: randomUuid(),
        orgId: orgA,
        skuId: sku1,
        depotCode: "PHX-01",
        lotCode: `LOT-${Math.floor(Math.random() * 900 + 100)}`,
        qty: 25,
      };
    case "ListClearedLots":
    case "ListOrgOrders":
      return { actor, targetOrgId: orgA };
    default:
      return { requestId: randomUuid(), actor };
  }
}

export function ControlTowerRunner({
  project,
  runtime,
  busy,
  onSeed,
  onExecute,
}: ControlTowerRunnerProps) {
  const operations = [
    ...project.metadata.contracts.map((c) => c.name),
    ...project.metadata.queries.map((q) => q.name),
  ];
  const [personaId, setPersonaId] = useState<string>("CommercialDesk");
  const [selectedOp, setSelectedOp] = useState<string>("CreateGridOrder");
  const [payloadText, setPayloadText] = useState<string>("");
  const [activeTable, setActiveTable] = useState<string>("depotlots");

  const activePersona = PERSONAS.find((p) => p.id === personaId) ?? PERSONAS[0];

  useEffect(() => {
    setPayloadText(JSON.stringify(defaultPayloadFor(selectedOp, activePersona.actor), null, 2));
  }, [selectedOp, personaId]);

  const tableNames = Object.keys(runtime?.tables ?? {}).sort();
  useEffect(() => {
    if (tableNames.length > 0 && !tableNames.includes(activeTable) && activeTable !== "__outbox__") {
      setActiveTable(tableNames[0]);
    }
  }, [tableNames.join(","), activeTable]);

  function handleRun() {
    try {
      const parsed = JSON.parse(payloadText);
      onExecute(selectedOp, parsed);
    } catch {
      alert("Invalid JSON payload");
    }
  }

  const rows =
    activeTable === "__outbox__"
      ? runtime?.outbox ?? []
      : runtime?.tables?.[activeTable] ?? [];
  const cols = rows.length > 0 ? Object.keys(rows[0]) : [];

  return (
    <section className="pane" aria-label="Control Tower Runtime">
      <div className="pane-header">
        <span>Control Tower Runtime</span>
        <button className="btn btn-primary" disabled={busy || project.compile.halted} onClick={onSeed}>
          Seed Demo Data
        </button>
      </div>

      <div className="pane-body">
        <div className="card">
          <div className="field-grid">
            <label style={{ fontSize: 11, color: "var(--text-secondary)" }}>Actor Persona</label>
            <select
              className="select"
              value={personaId}
              onChange={(e) => setPersonaId(e.target.value)}
            >
              {PERSONAS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>

            <label style={{ fontSize: 11, color: "var(--text-secondary)" }}>Operation</label>
            <select
              className="select input-mono"
              value={selectedOp}
              onChange={(e) => setSelectedOp(e.target.value)}
            >
              {operations.map((op) => (
                <option key={op} value={op}>
                  {op}
                </option>
              ))}
            </select>
          </div>

          <textarea
            className="mono-block"
            style={{ width: "100%", minHeight: 130, marginBottom: 8 }}
            value={payloadText}
            onChange={(e) => setPayloadText(e.target.value)}
          />

          <div style={{ display: "flex", gap: 8, alignItems: "center", justifyContent: "space-between" }}>
            <button
              className="btn btn-primary"
              disabled={busy || project.compile.halted}
              onClick={handleRun}
            >
              Execute {selectedOp}
            </button>
            {runtime && (
              <span className={`pill ${runtime.ok ? "pill-pass" : "pill-halt"}`}>
                HTTP {runtime.status} {runtime.code ?? "OK"}
              </span>
            )}
          </div>

          {runtime && (runtime.error || runtime.body) && (
            <pre className="mono-block" style={{ marginTop: 8, maxHeight: 130 }}>
              {runtime.error
                ? `${runtime.code ?? "ERROR"}: ${runtime.error}`
                : JSON.stringify(runtime.body, null, 2)}
            </pre>
          )}
        </div>

        <div className="card">
          <div className="card-title">
            <span>Live Database & Outbox ({runtime?.mode ?? project.db_mode})</span>
          </div>
          <div className="file-tabs" style={{ padding: "0 0 6px", background: "transparent" }}>
            {tableNames.map((t) => (
              <button
                key={t}
                className={`file-tab ${activeTable === t ? "active" : ""}`}
                onClick={() => setActiveTable(t)}
              >
                {t} ({runtime?.tables?.[t]?.length ?? 0})
              </button>
            ))}
            <button
              className={`file-tab ${activeTable === "__outbox__" ? "active" : ""}`}
              onClick={() => setActiveTable("__outbox__")}
            >
              lx_outbox ({runtime?.outbox?.length ?? 0})
            </button>
          </div>

          {rows.length === 0 ? (
            <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              No rows yet. Click "Seed Demo Data" to execute verified seed contracts.
            </div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    {cols.map((c) => (
                      <th key={c}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, idx) => (
                    <tr key={idx}>
                      {cols.map((c) => (
                        <td key={c}>
                          {typeof row[c] === "object" && row[c] !== null
                            ? JSON.stringify(row[c])
                            : String(row[c] ?? "")}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
