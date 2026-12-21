"""Validate and execute TypeScript fabrics in the generated Node service."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project
from skylang.project import compile_project


TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"
NODE = shutil.which("node")
NPM = shutil.which("npm")

LOOM = """\
system TypeScriptFabricApp {
  entity Job {
    id: UUID
    value: Int
  }
  store Db: Relational<Job>

  fabric Worker (typescript) from "./worker.ts" timeout 250 __MANIFEST__ {
    fn evaluate(x: Int) -> Int
      ensures result == x
  }

  contract Run(id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      let value = Worker.evaluate(x)
      job = Job(id: id, value: value)
      Db.save(job)
    }
  }
}
"""


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (None, "missing module"),
        ("// export function evaluate(x: number) {}\nfunction evaluate(x: number) { return x; }", "missing named export"),
        ("export default function evaluate(x: number) { return x; }", "missing named export"),
        ("export function evaluate() { return 0; }", "arity mismatch"),
        ("export function evaluate(x: number, extra: number) { return x + extra; }", "arity mismatch"),
        ("export async function evaluate(y: number) { return y; }", "parameter name mismatch"),
    ],
)
def test_typescript_fabric_validation(tmp_path, source, message):
    entry = tmp_path / "main.lx"
    entry.write_text(LOOM.replace("__MANIFEST__", ""), encoding="utf-8")
    if source is not None:
        (tmp_path / "worker.ts").write_text(source, encoding="utf-8")

    result, _ = compile_project(entry, use_cache=False)
    assert result.halted
    assert any(
        diag["code"] == "LXF001" and message in diag["message"]
        for diag in result.diagnostics
    ), result.diagnostics


@pytest.fixture
def node_build_dir():
    if not NODE or not NPM or not (TSCHECK / "node_modules" / "typescript").is_dir():
        pytest.skip("Node, npm and tooling/tscheck dependencies are required")
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="ts_fabric_", dir=generated) as directory:
        yield Path(directory)


def _run(cwd, *command):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


def _build_node(dist, driver):
    shutil.copyfile(TSCHECK / "memory_runtime.ts", dist / "infrastructure.ts")
    _run(dist, NPM, "run", "build")
    (dist / "driver.cjs").write_text(driver, encoding="utf-8")
    _run(dist, NODE, "driver.cjs")


def test_typescript_fabric_contract_and_manifest(tmp_path, node_build_dir):
    entry = tmp_path / "main.lx"
    entry.write_text(LOOM.replace("__MANIFEST__", 'manifest "./package.json" max_payload_kb 1'), encoding="utf-8")
    source = tmp_path / "worker.ts"
    source.write_text(
        """import { identity } from "fabric-test-sdk";
import { setTimeout as delay } from "node:timers/promises";
process.env.TS_FABRIC_LOADED = "yes";

export async function evaluate(/* Loom argument */ x: number): Promise<number> {
  if (x === 2) return x + 1;
  if (x === 3) await delay(600);
  if (x === 4) throw new Error("SDK failed");
  if (x === 6) return "x".repeat(1024) as unknown as number;
  return identity(x);
}
""",
        encoding="utf-8",
    )
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    (sdk / "package.json").write_text(
        '{"name":"fabric-test-sdk","version":"1.0.0","type":"module","exports":"./index.js"}',
        encoding="utf-8",
    )
    (sdk / "index.js").write_text("export const identity = (x) => x;\n", encoding="utf-8")
    manifest = tmp_path / "package.json"
    manifest.write_text(
        json.dumps({"type": "module", "dependencies": {"fabric-test-sdk": f"file:{sdk.as_posix()}"}}),
        encoding="utf-8",
    )

    dist = node_build_dir
    build = build_project(entry, dist, use_cache=False)
    assert not build.halted, build.diagnostics
    assert (dist / "fabrics" / "Worker" / "worker.ts").read_bytes() == source.read_bytes()
    assert (dist / "fabrics" / "Worker" / "package.json").read_bytes() == manifest.read_bytes()
    fabric, = build.manifest["fabrics"]
    assert fabric["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert fabric["manifest_sha256"] == "sha256:" + hashlib.sha256(manifest.read_bytes()).hexdigest()
    dockerfile = (dist / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.index("COPY fabrics/Worker/package.json ./fabrics/Worker/") < dockerfile.index("RUN npm install")
    assert "RUN npm run build" in dockerfile
    assert "COPY --from=build /app/fabrics ./fabrics" in dockerfile
    _run(dist, NPM, "--offline", "run", "postinstall")
    _build_node(
        dist,
        """const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { db } = require("./dist/infrastructure");
const { createApp } = require("./dist/server");

async function main() {
  assert.equal(process.env.TS_FABRIC_LOADED, undefined);
  const server = createApp().listen(0);
  try {
    const url = "http://127.0.0.1:" + server.address().port + "/run";
    for (const [x, status, error] of [
      [1, 200],
      [2, 500, "FABRIC_POSTCONDITION_FAILED"],
      [3, 504, "FABRIC_TIMEOUT"],
      [4, 502, "FABRIC_RUNTIME_ERROR"],
      [5, 200],
      [6, 502, "FABRIC_PAYLOAD_TOO_LARGE"],
    ]) {
      const id = randomUUID();
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id, x }),
      });
      const body = await response.json();
      assert.equal(response.status, status, JSON.stringify(body));
      const job = await db("jobs").where({ id }).first();
      if (error) {
        assert.equal(body.error, error);
        assert.equal(job, undefined);
      } else {
        assert.equal(job.value, x);
      }
    }
    assert.equal(process.env.TS_FABRIC_LOADED, "yes");
  } finally {
    server.closeAllConnections();
    server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
""",
    )


def test_workflow_effect_typescript_fabric_receives_idempotency_key(tmp_path, node_build_dir):
    entry = tmp_path / "main.lx"
    entry.write_text(
        """\
system Payouts:
  fabric Payments (ts) from "./payments.ts":
    effect fn charge(payoutId: UUID, amount: Currency(USD)) -> String

  workflow Pay(payoutId: UUID, amount: Currency(USD)):
    charge: call Payments.charge(payoutId: payoutId, amount: amount) -> receipt timeout 2000
""",
        encoding="utf-8",
    )
    (tmp_path / "payments.ts").write_text(
        """\
export function charge(
  payoutId: string, amount: number, context?: { idempotencyKey: string },
): string {
  return [payoutId, amount, context?.idempotencyKey].join(":");
}
""",
        encoding="utf-8",
    )
    dist = node_build_dir
    build = build_project(entry, dist, use_cache=False)
    assert not build.halted, build.diagnostics
    _build_node(
        dist,
        """const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { db } = require("./dist/infrastructure");
const { runPayWorkflow } = require("./dist/routers");

async function main() {
  const runId = randomUUID();
  const payoutId = randomUUID();
  const result = await runPayWorkflow({ payoutId, amount: 100 }, { runId });
  assert.equal(result.status, "completed");
  const run = await db("lx_workflow_runs").where({ run_id: runId }).first();
  const results = typeof run.step_results === "string" ? JSON.parse(run.step_results) : run.step_results;
  assert.equal(results.charge, `${payoutId}:100:${runId}:charge`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
""",
    )
