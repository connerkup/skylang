"""Exercise the generated asynchronous fabric bridges in Node."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

from skylang.build import build_project
from skylang.fabrics.pool_bridge import FABRIC_POOL_HELPER


TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"
NODE = shutil.which("node")
TS_NODE = TSCHECK / "node_modules" / "ts-node" / "register"

pytestmark = pytest.mark.skipif(
    NODE is None or not TS_NODE.is_dir(),
    reason="Node and tooling/tscheck dependencies are required",
)


def _run_driver(workdir: Path, source: str, **env: str) -> None:
    (workdir / "tsconfig.json").write_text(
        '{"compilerOptions":{"target":"ES2022","module":"commonjs","strict":false,'
        '"esModuleInterop":true,"skipLibCheck":true,"types":["node"]}}',
        encoding="utf-8",
    )
    (workdir / "driver.ts").write_text(source, encoding="utf-8")
    result = subprocess.run(
        [NODE, "-r", str(TS_NODE), "driver.ts"],
        cwd=workdir,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_livez_responds_while_python_fabric_is_running(tmp_path: Path) -> None:
    worker = tmp_path / "worker.py"
    worker.write_text(
        """import os
from pathlib import Path
import time

def slow(x: int) -> int:
    Path(os.environ["FABRIC_STARTED"]).touch()
    time.sleep(1.5)
    Path(os.environ["FABRIC_FINISHED"]).touch()
    return x

def echo(x: int) -> int:
    return x
""",
        encoding="utf-8",
    )
    entry = tmp_path / "main.lx"
    entry.write_text(
        """
system AsyncFabricApp {
  entity Job {
    id: UUID
    value: Int
  }
  store Db: Relational<Job>

  fabric Worker (python) from "./worker.py" timeout 4000 {
    fn slow(x: Int) -> Int
    fn echo(x: Int) -> Int
      ensures result == x
  }

  contract RunSlow(id: UUID, x: Int) {
    guarantee: Atomic
    onExecute {
      ensure Worker.echo(x) == x else reject("BAD_ECHO")
      let result = Worker.slow(x)
      j = Job(id: id, value: Worker.echo(result))
      Db.save(j)
    }
  }
}
""",
        encoding="utf-8",
    )
    dist = tmp_path / "dist"
    result = build_project(entry, dist)
    assert not result.halted, result.diagnostics
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="async_fabric_", dir=generated) as directory:
        workdir = Path(directory)
        for name in ("routers.ts", "server.ts", "auth.ts"):
            shutil.copyfile(dist / name, workdir / name)
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n',
            encoding="utf-8",
        )
        _run_driver(
            workdir,
            """import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { db } from "./infrastructure";
import { shutdownFabricPools } from "./routers";
import { createApp } from "./server";

async function main() {
  const server = createApp().listen(0);
  const { port } = server.address() as import("node:net").AddressInfo;
  const url = "http://127.0.0.1:" + port;
  const id = "11111111-1111-4111-8111-111111111111";
  try {
    const slow = fetch(url + "/runslow", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, x: 42 }),
    });
    const deadline = performance.now() + 8000;
    while (!existsSync(process.env.FABRIC_STARTED!)) {
      assert.ok(performance.now() < deadline, "Python fabric never started");
      await delay(10);
    }
    const start = performance.now();
    const live = await fetch(url + "/livez");
    assert.equal(live.status, 200);
    assert.equal((await live.json()).ok, true);
    const elapsed = performance.now() - start;
    assert.ok(elapsed < 300, "livez took " + elapsed + " ms");
    assert.ok(!existsSync(process.env.FABRIC_FINISHED!), "Fabric finished before livez replied");
    const response = await slow;
    assert.equal(response.status, 200, await response.text());
    assert.equal((await db("jobs").where({ id }).first()).value, 42);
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
""",
            SKYLANG_PYTHON_BIN=sys.executable,
            FABRIC_STARTED=str(tmp_path / "started"),
            FABRIC_FINISHED=str(tmp_path / "finished"),
            LX_STATE_FILE=str(tmp_path / "state.json"),
        )


def test_one_shot_fabric_yields_and_maps_timeout_and_exit(tmp_path: Path) -> None:
    worker = tmp_path / "worker.cjs"
    worker.write_text(
        """const fs = require("node:fs");
const { args: [mode] } = JSON.parse(fs.readFileSync(0, "utf8"));
if (mode === "fail") process.exit(1);
setTimeout(() => console.log(JSON.stringify({ ok: true, value: 42 })), 500);
""",
        encoding="utf-8",
    )
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="one_shot_fabric_", dir=generated) as directory:
        _run_driver(
            Path(directory),
            """import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
class HttpError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}
"""
            + FABRIC_POOL_HELPER
            + """
async function main() {
  const call = (mode: string, timeout: number) =>
    _invokeOneShotFabric(process.execPath, process.env.FABRIC_WORKER!, [mode], timeout);
  const slow = call("slow", 3000);
  const first = await Promise.race([slow, delay(50, "timer")]);
  assert.equal(first, "timer");
  assert.equal(await slow, 42);
  await assert.rejects(call("slow", 100), { status: 504, code: "FABRIC_TIMEOUT" });
  await assert.rejects(call("fail", 3000), { status: 502, code: "FABRIC_RUNTIME_ERROR" });
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
""",
            FABRIC_WORKER=str(worker),
        )


def test_pooled_calls_serialize_per_slot_and_recover_after_timeout(tmp_path: Path) -> None:
    worker = tmp_path / "pooled.cjs"
    worker.write_text(
        """const readline = require("node:readline");
let busy = false;
console.log(JSON.stringify({ ready: true }));
readline.createInterface({ input: process.stdin }).on("line", (line) => {
  if (busy) process.exit(1);
  busy = true;
  const { input } = JSON.parse(line);
  setTimeout(() => {
    busy = false;
    console.log(JSON.stringify({ ok: true, value: { input, pid: process.pid } }));
  }, input === "slow" ? 500 : 0);
});
""",
        encoding="utf-8",
    )
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pooled_fabric_", dir=generated) as directory:
        _run_driver(
            Path(directory),
            """import assert from "node:assert/strict";
class HttpError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}
"""
            + FABRIC_POOL_HELPER
            + """
async function main() {
  const call = (input: string, timeout = 3000) =>
    _invokePooledFabric("test", process.execPath, [process.env.FABRIC_WORKER!], { input }, timeout, true, 2);
  try {
    const [a, b] = await Promise.all([call("a"), call("b")]);
    assert.notEqual(a.pid, b.pid);
    const slow = call("slow");
    const fast = call("fast");
    const queued = call("queued");
    assert.deepEqual(await Promise.race([slow, fast, queued]), { input: "fast", pid: b.pid });
    assert.deepEqual(await slow, { input: "slow", pid: a.pid });
    assert.deepEqual(await queued, { input: "queued", pid: a.pid });
    const timeout = assert.rejects(call("slow", 100), { status: 504, code: "FABRIC_TIMEOUT" });
    const other = call("other");
    const retry = call("retry");
    await timeout;
    assert.deepEqual(await other, { input: "other", pid: a.pid });
    const recovered = await retry;
    assert.equal(recovered.input, "retry");
    assert.notEqual(recovered.pid, b.pid);
  } finally {
    shutdownFabricPools();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
""",
            FABRIC_WORKER=str(worker),
        )
