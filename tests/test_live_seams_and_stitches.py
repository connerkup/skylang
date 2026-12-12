"""Tests for v0.5 PR D: Live stitch consumption, LXS001 exhaustiveness, SeamRunner, SSE ingress, and WorldDiff membrane keys."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.worlds import compare_membrane

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def test_stitch_match_exhaustiveness_and_variant_checks_lxs001() -> None:
    # 1. Missing variant -> LXS001
    non_exhaustive = """
    system S {
      entity Order { id: UUID qty: Int }
      store Db: Relational<Order>
      contract Place(id: UUID, qty: Int) {
        guarantee: Atomic
        onExecute {
          ensure qty > 0 else reject("BAD")
          o = Order(id: id, qty: qty)
          Db.save(o)
        }
      }
      stitch Orders {
        OrderPlaced(id: UUID, qty: Int)
        Ping()
      }
      seam Worker binds Orders {
        on stitch (ev) {
          match ev {
            OrderPlaced(oid, q) => {
              invoke Place(id: oid, qty: q)
            }
          }
        }
      }
    }
    """
    res_ne = compile_source(non_exhaustive, run_surfaces=False)
    assert res_ne.halted
    assert any(d["code"] == "LXS001" for d in res_ne.diagnostics)

    # 2. Unknown variant -> LXS001
    unknown_var = non_exhaustive.replace("OrderPlaced(oid, q)", "Bogus(oid, q)")
    res_unk = compile_source(unknown_var, run_surfaces=False)
    assert res_unk.halted
    assert any(d["code"] == "LXS001" for d in res_unk.diagnostics)

    # 3. Arity mismatch -> LXS001
    bad_arity = non_exhaustive.replace("OrderPlaced(oid, q)", "OrderPlaced(oid)")
    res_ar = compile_source(bad_arity, run_surfaces=False)
    assert res_ar.halted
    assert any(d["code"] == "LXS001" for d in res_ar.diagnostics)


def test_direct_store_mutation_inside_seam_rejected() -> None:
    bad_seam = """
    system S {
      entity Item { id: UUID }
      store Db: Relational<Item>
      seam Bad {
        onRun {
          Db.save(id)
        }
      }
    }
    """
    res = compile_source(bad_seam, run_surfaces=False)
    assert res.halted


def test_nested_while_inside_stitch_match_triggers_lxv003() -> None:
    nested_loop = """
    system S {
      entity Item { id: UUID qty: Int }
      store Db: Relational<Item>
      contract Ping(id: UUID) {
        onExecute { }
      }
      stitch Feed {
        Tick(id: UUID, count: Int)
      }
      seam Pump binds Feed {
        on stitch (ev) {
          match ev {
            Tick(tid, cnt) => {
              while cnt > 0 {
                invoke Ping(id: tid)
              }
            }
          }
        }
      }
    }
    """
    res = compile_source(nested_loop, run_surfaces=False)
    assert res.halted
    assert any(d["code"] == "LXV003" for d in res.diagnostics)


def test_worlddiff_compare_membrane_keys() -> None:
    v1 = parse_source("""
    system S {
      entity Item { id: UUID }
      store Db: Relational<Item>
      contract A(id: UUID) { onExecute { } }
      contract B(id: UUID) { onExecute { } }
      stitch Ev {
        Go(id: UUID)
        Stop()
      }
      seam Runner binds Ev {
        on stitch (ev) {
          match ev {
            Go(i) => { invoke A(id: i) }
            Stop() => { }
          }
        }
      }
    }
    """)
    v2_expanded = parse_source("""
    system S {
      entity Item { id: UUID }
      store Db: Relational<Item>
      contract A(id: UUID) { onExecute { } }
      contract B(id: UUID) { onExecute { } }
      stitch Ev {
        Go(id: UUID)
        Stop()
        Pause()
      }
      seam Runner binds Ev {
        on stitch (ev) {
          match ev {
            Go(i) => { invoke A(id: i) }
            Stop() => { }
            Pause() => { invoke B(id: "00000000-0000-4000-8000-000000000000") }
          }
        }
      }
    }
    """)
    assert compare_membrane(v1, v1)["relation"] == "equivalent"
    exp = compare_membrane(v1, v2_expanded)
    assert exp["relation"] == "expanded"
    assert any("Pause" in k for k in exp["added"])
    nar = compare_membrane(v2_expanded, v1)
    assert nar["relation"] == "narrowed"
    assert any("Pause" in k for k in nar["removed"])


@pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)
def test_live_seam_runner_fabric_and_express_sse_end_to_end(tmp_path: Path) -> None:
    py_file = tmp_path / "scorer.py"
    py_file.write_text(
        "def double_qty(q: int) -> int:\n    return q * 2\n",
        encoding="utf-8",
    )
    lx_file = tmp_path / "live_seam.lx"
    lx_file.write_text(
        f"""
system LiveDispatch {{
  entity Job {{
    id: UUID
    qty: Quantity
    invariant non_neg: qty >= 0
  }}

  store Db: Relational<Job>

  fabric Scorer (python) from "{py_file.as_posix()}" timeout 3000 {{
    fn double_qty(q: Quantity) -> Quantity
      requires q >= 0
      ensures result >= 0
  }}

  contract RecordJob(jobId: UUID, qty: Quantity) {{
    guarantee: Atomic
    onExecute {{
      ensure qty >= 0 else reject("BAD_QTY")
      j = Job(id: jobId, qty: qty)
      Db.save(j)
    }}
  }}

  stitch IntakeQueue {{
    JobArrived(jobId: UUID, rawQty: Quantity)
    Heartbeat()
  }}

  seam IntakeSeam binds IntakeQueue {{
    on stitch (ev) {{
      match ev {{
        JobArrived(jid, rq) => {{
          if rq > 0 {{
            let scaled = Scorer.double_qty(rq)
            invoke RecordJob(jobId: jid, qty: scaled)
          }}
        }}
        Heartbeat() => {{
          let noop = 1
        }}
      }}
    }}
  }}
}}
""",
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    brep = build_project(lx_file, dist_dir)
    assert not brep.halted, brep.diagnostics
    manifest = json.loads((dist_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert "IntakeSeam" in manifest["seams"]

    workdir = TSCHECK / "generated" / "live_seam_e2e"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
        (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
    (workdir / "infrastructure.ts").write_text(
        'export * from "../../memory_runtime";\n'
        'import * as mem from "../../memory_runtime";\n'
        "export const db = mem.db;\n"
        "export const eventQueue = mem.eventQueue;\n",
        encoding="utf-8",
    )
    (workdir / "tsconfig.json").write_text(
        '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
    assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

    driver = workdir / "run_live_seam.ts"
    driver.write_text(
        """import http from "node:http";
import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const baseUrl = `http://127.0.0.1:${addr.port}`;

  // Subscribe to SSE /api/seams/intakeSeam/events
  const sseChunks: string[] = [];
  const sseReq = http.get(`${baseUrl}/api/seams/intakeSeam/events`, (res) => {
    res.on("data", (chunk) => sseChunks.push(chunk.toString("utf8")));
  });
  await new Promise((r) => setTimeout(r, 150));

  const client = createClient({ baseUrl });
  const r1 = await client.sendIntakeSeam({
    type: "JobArrived",
    jobId: "44444444-4444-4444-8444-444444444444",
    rawQty: 7,
  });
  if (!r1.ok || r1.eventType !== "JobArrived") {
    throw new Error("Bad seam response: " + JSON.stringify(r1));
  }
  await client.sendIntakeSeam({ type: "Heartbeat" });
  await new Promise((r) => setTimeout(r, 150));

  const rows = await db("jobs");
  if (rows.length !== 1 || Number(rows[0].qty) !== 14) {
    throw new Error("Unexpected jobs row: " + JSON.stringify(rows));
  }
  const sseText = sseChunks.join("");
  if (!sseText.includes("JobArrived") || !sseText.includes("Heartbeat")) {
    throw new Error("Missing SSE frames: " + sseText);
  }

  sseReq.destroy();
  srv.close();
  console.log("LIVE_SEAM_SSE_OK");
}
main().catch((e) => { console.error(e); process.exit(1); });
""",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["SKYLANG_PYTHON_BIN"] = sys.executable
    run_res = subprocess.run(
        [npx_bin, "tsx", "run_live_seam.ts"],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run_res.returncode == 0, run_res.stdout + run_res.stderr
    assert "LIVE_SEAM_SSE_OK" in run_res.stdout
