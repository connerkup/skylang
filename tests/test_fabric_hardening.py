"""Exercise fabric hardening through the generated Node service."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project

TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"
NODE = shutil.which("node")
TS_NODE = TSCHECK / "node_modules" / "ts-node" / "register"

LOOM = """\
system HardenedFabrics {
  entity Job { id: UUID value: String }
  store Db: Relational<Job>

  fabric Worker (python) from "./worker.py" timeout 650 max_payload_kb 1
      breaker_failures 2 breaker_cooldown_ms 1000 {
    fn evaluate(x: Int) -> String
    fn echo(value: String) -> String
  }
  fabric DefaultWorker (python) from "./worker.py" {
    fn large() -> String
  }

  contract Evaluate(id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      let value = Worker.evaluate(x)
      row = Job(id: id, value: value)
      Db.save(row)
    }
  }
  contract Echo(id: UUID, text: String) {
    guarantee: Atomic
    onExecute {
      let value = Worker.echo(text)
      row = Job(id: id, value: value)
      Db.save(row)
    }
  }
  contract Large(id: UUID) {
    guarantee: Atomic
    onExecute {
      let value = DefaultWorker.large()
      row = Job(id: id, value: value)
      Db.save(row)
    }
  }
}
"""


@pytest.mark.parametrize("value", ['1', '"fast"'])
def test_unknown_fabric_option(tmp_path: Path, value: str) -> None:
    entry = tmp_path / "main.lx"
    entry.write_text(
        f'system Bad {{ fabric Worker (python) from "./worker.py" unknown {value} {{}} }}',
        encoding="utf-8",
    )
    result = build_project(entry, tmp_path / "dist", use_cache=False)
    assert result.halted
    diagnostic, = result.diagnostics
    assert diagnostic["code"] == "LXF001"
    assert "unknown fabric option 'unknown'" in diagnostic["message"]


@pytest.mark.skipif(not NODE or not TS_NODE.is_dir(), reason="Node and tooling/tscheck dependencies are required")
def test_service_fabric_limits_logs_metrics_and_breaker(tmp_path: Path) -> None:
    entry = tmp_path / "main.lx"
    entry.write_text(LOOM, encoding="utf-8")
    (tmp_path / "worker.py").write_text(
        """import os
from pathlib import Path
import sys
import time

def evaluate(x: int) -> str:
    if x == 0:
        print("fabric diagnostic", file=sys.stderr)
        print("x" * 4096, file=sys.stderr)
        for _ in range(100):
            print("fabric burst", file=sys.stderr)
    if x == 1:
        time.sleep(2)
    if x == 2:
        raise RuntimeError("dependency failed")
    if x == 3:
        Path(os.environ["FABRIC_PROBE_FILE"]).touch()
        time.sleep(0.3)
    return str(x)

def echo(value: str) -> str:
    if value == "large":
        return "x" * 1024
    return value

def large() -> str:
    return "x" * (1024 * 1024 + 1)
""",
        encoding="utf-8",
    )
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="fabric_hardening_", dir=generated) as directory:
        dist = Path(directory)
        result = build_project(entry, dist, use_cache=False)
        assert not result.halted, result.diagnostics
        shutil.copyfile(TSCHECK / "memory_runtime.ts", dist / "infrastructure.ts")
        (dist / "driver.ts").write_text(DRIVER, encoding="utf-8")
        run = subprocess.run(
            [NODE, "-r", str(TS_NODE), "driver.ts"],
            cwd=dist,
            env={
                **os.environ,
                "SKYLANG_PYTHON_BIN": sys.executable,
                "FABRIC_PROBE_FILE": str(tmp_path / "probe"),
            },
            capture_output=True,
            text=True,
            timeout=90,
        )
    assert run.returncode == 0, run.stdout + run.stderr
    lines = [line for line in run.stderr.splitlines() if line.startswith("[fabric:Worker] ")]
    assert lines[:2] == ["[fabric:Worker] fabric diagnostic", "[fabric:Worker] " + "x" * 2048]
    assert 2 <= len(lines) <= 10


DRIVER = """\
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import { AddressInfo } from "node:net";
import { setTimeout as delay } from "node:timers/promises";
import { createApp } from "./server";
import { shutdownFabricPools } from "./routers";

async function main() {
  const server = createApp().listen(0);
  const url = "http://127.0.0.1:" + (server.address() as AddressInfo).port;

  async function call(path: string, args: object, status: number, code?: string) {
    const response = await fetch(url + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: randomUUID(), ...args }),
    });
    const body = await response.json();
    assert.equal(response.status, status, JSON.stringify(body));
    if (code) assert.equal(body.error, code);
  }

  const evaluate = (x: number, status = 200, code?: string) => call("/evaluate", { x }, status, code);

  try {
    await evaluate(0);
    await call("/echo", { text: "é".repeat(600) }, 413, "FABRIC_PAYLOAD_TOO_LARGE");
    await call("/echo", { text: "é".repeat(600) }, 413, "FABRIC_PAYLOAD_TOO_LARGE");
    await call("/echo", { text: "large" }, 502, "FABRIC_PAYLOAD_TOO_LARGE");
    await call("/large", {}, 502, "FABRIC_PAYLOAD_TOO_LARGE");
    await evaluate(2, 502, "FABRIC_RUNTIME_ERROR");
    await evaluate(5);
    await evaluate(1, 504, "FABRIC_TIMEOUT");
    await evaluate(2, 502, "FABRIC_RUNTIME_ERROR");
    await evaluate(5, 503, "FABRIC_CIRCUIT_OPEN");
    await call("/echo", { text: "ok" }, 200);

    await delay(1100);
    const probe = evaluate(3);
    const deadline = performance.now() + 5000;
    while (!existsSync(process.env.FABRIC_PROBE_FILE!)) {
      assert.ok(performance.now() < deadline, "half-open probe did not reach the fabric");
      await delay(10);
    }
    await evaluate(5, 503, "FABRIC_CIRCUIT_OPEN");
    await probe;
    await evaluate(5);

    const response = await fetch(url + "/metrics");
    assert.match(response.headers.get("content-type")!, /text\\/plain; version=0\\.0\\.4/);
    const metrics = await response.text();
    const samples = new Map(metrics.trim().split("\\n").filter((line) => !line.startsWith("#"))
      .map((line) => [line.slice(0, line.lastIndexOf(" ")), Number(line.slice(line.lastIndexOf(" ") + 1))]));
    const count = (fabric: string, fn: string, outcome: string) =>
      samples.get('skylang_fabric_calls_total{fabric="' + fabric + '",function="' + fn + '",outcome="' + outcome + '"}');
    for (const [outcome, expected] of Object.entries({ ok: 4, timeout: 1, error: 2, circuit_open: 2 })) {
      assert.equal(count("Worker", "evaluate", outcome), expected);
    }
    assert.equal(count("Worker", "echo", "payload"), 3);
    assert.equal(count("Worker", "echo", "ok"), 1);
    assert.equal(count("DefaultWorker", "large", "payload"), 1);
    assert.equal(samples.get('skylang_fabric_duration_ms_count{fabric="Worker",function="evaluate"}'), 9);
    assert.ok(samples.get('skylang_fabric_duration_ms_sum{fabric="Worker",function="evaluate"}')! >= 650);
  } finally {
    shutdownFabricPools();
    server.closeAllConnections();
    server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
"""
