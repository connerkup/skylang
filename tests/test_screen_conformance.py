"""Compare browser renderings and monitor the generated screen core in Node."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "screens"
TSCHECK = ROOT / "tooling" / "tscheck"
NODE = shutil.which("node")
ESBUILD = ROOT / "studio" / "node_modules" / "esbuild"
pytestmark = pytest.mark.skipif(
    NODE is None or not (TSCHECK / "node_modules" / "jsdom").is_dir() or not ESBUILD.is_dir(),
    reason="Node and the tooling/tscheck and studio npm dependencies are required",
)


@pytest.fixture(scope="module")
def build():
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="screen-conformance-", dir=generated) as path:
        workdir = Path(path)
        result = build_project(FIXTURES / "payout_console.lx", workdir, use_cache=False)
        assert not result.halted, result.diagnostics
        shutil.copyfile(FIXTURES / "payout_conformance.ts", workdir / "app.ts")
        yield workdir


def _bundle(build, *, mutant):
    result = subprocess.run(
        [NODE, "-e", """
const [esbuild, mutant] = process.argv.slice(1);
require(esbuild).buildSync({
  entryPoints: ["app.ts"], bundle: true, outfile: "app.js",
  define: { MUTANT: mutant, "process.env.NODE_ENV": '"production"' },
});
""", str(ESBUILD), json.dumps(mutant)],
        cwd=build, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return build / "app.js"


def _conformance(build, bundle, *, sequences=200):
    return subprocess.run(
        [sys.executable, "-m", "skylang", "ui-conformance", str(build), "--bundle", str(bundle),
         "--seed", "90", "--sequences", str(sequences), "--windows", "2"],
        capture_output=True, text=True, encoding="utf-8", timeout=150,
    )


def test_correct_react_screen_passes_seeded_sequences(build):
    hooks = json.loads((build / "screens" / "PayoutConsole.hooks.json").read_text(encoding="utf-8"))
    assert hooks == {
        "data-lx-state": ["step", "vendor_set", "mode", "amount", "creating", "paying", "pay_attempt", "tenant", "error"],
        "data-lx-derive": ["can_confirm"],
        "data-lx-action": {
            "OpenNew": [], "SelectVendor": ["mode"], "EnterAmount": ["cents"], "Next": [],
            "Cancel": [], "Create": [], "Pay": ["payout"], "SwitchTenant": ["tenant"],
        },
    }
    result = _conformance(build, _bundle(build, mutant=False))
    assert result.returncode == 0, result.stderr
    assert "200/200 sequences passed (seed 90, 2 windows)" in result.stdout


def test_local_draft_mutant_diverges_on_navigation(build):
    result = _conformance(build, _bundle(build, mutant=True))
    assert result.returncode == 1, result.stderr + result.stdout
    message, trace_json = result.stderr.split("Event trace:\n", 1)
    assert 'data-lx-state="amount"' in message
    trace = json.loads(trace_json)
    assert trace[-1]["op"] in {"back", "forward", "deep-link"}
    assert any(
        event.get("event", {}).get("type") == "EnterAmount" and event["window"] == trace[-1]["window"]
        for event in trace
    )


def test_monitor_checks_reducer_steps_and_reports_full_trace(build):
    result = subprocess.run(
        [NODE, "-e", r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const vm = require("node:vm");
const source = fs.readFileSync("screens/PayoutConsole.ts", "utf8").replace(/\r\n/g, "\n");
// Introduce faults downstream of the verifier to exercise both reducer entry points.
const injected = source
  .replace('draft["error"] = "";\n      break;', 'draft["error"] = ""; draft["step"] = "Confirm";\n      break;')
  .replace(/(case "accept CreatePayout": \{[^}]+)draft\["step"\] = "List";/, '$1draft["amount"] = 0;');
assert.notEqual(source, injected);
const exports = {};
vm.runInNewContext(ts.transpileModule(injected, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { exports, crypto: require("node:crypto").webcrypto });
const { createScreen } = exports;
const screen = createScreen({}, { monitor: true });
const attempted = { type: "SwitchTenant", tenant: "test" };
const refused = { type: "Next" };
screen.dispatch(refused);
assert.throws(() => screen.dispatch(attempted), error => {
  const [name, trace] = error.message.split("Event trace: ");
  assert.match(name, /PayoutConsole invariant ValidConfirmation violated/);
  assert.deepEqual(JSON.parse(trace), [refused, attempted]);
  return true;
});
assert.equal(screen.getState().step, "List");
assert.doesNotThrow(() => createScreen({}).dispatch(attempted));

const completion = createScreen({ createPayout: async () => ({ result: null }) }, { monitor: true });
const events = [
  { type: "OpenNew" }, { type: "SelectVendor", mode: 2 }, { type: "Next" },
  { type: "EnterAmount", cents: 3000 }, { type: "Next" }, { type: "Create" },
];
let completionError;
process.once("unhandledRejection", error => { completionError = error; });
for (const event of events) completion.dispatch(event);
setImmediate(() => {
  const [name, trace] = completionError.message.split("Event trace: ");
  assert.match(name, /PayoutConsole invariant ValidConfirmation violated/);
  assert.deepEqual(JSON.parse(trace), [...events, { type: "accept CreatePayout", value: { result: null } }]);
  assert.equal(completion.getState().amount, 3000);
});
"""],
        cwd=build, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
