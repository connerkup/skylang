"""Exercise generated screen stores through the compiler, Node, and the DOM."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source


FIXTURE = Path(__file__).parent / "fixtures" / "screens" / "payout_console.lx"
TSCHECK = FIXTURE.parents[3] / "tooling" / "tscheck"
TSC = TSCHECK / "node_modules" / "typescript" / "bin" / "tsc"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(
    NODE is None or not (TSCHECK / "node_modules" / "jsdom").is_dir(),
    reason="Node and tooling/tscheck dependencies are required",
)


def _node(workdir, *args, script=None):
    result = subprocess.run(
        [NODE, *map(str, args)], cwd=workdir, input=script,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _tsc(workdir, *flags):
    _node(workdir, TSC, "--strict", "--target", "ES2022", "--module", "commonjs",
          "--moduleResolution", "node", *flags, "screens/index.ts")


@pytest.fixture(scope="module")
def build():
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="screen-emitter-", dir=generated) as path:
        workdir = Path(path)
        result = build_project(FIXTURE, workdir, use_cache=False)
        assert not result.halted, result.diagnostics
        assert {name for name in result.files if name.startswith("screens/")} == {
            "screens/PayoutConsole.ts", "screens/PayoutConsole.hooks.json", "screens/index.ts", "screens/react.ts",
        }
        yield workdir


@pytest.fixture(scope="module")
def compiled(build):
    _tsc(build, "--outDir", "compiled")
    return build / "compiled"


def test_screen_files_typecheck(build):
    probe = build / "screens" / "typecheck.ts"
    probe.write_text("""
import { PayoutConsole, useScreen } from "./index";

export function useCanPay(screen: PayoutConsole.Screen, payout: string): boolean {
  const { canDispatch } = useScreen(screen);
  // @ts-expect-error Completion events are internal.
  canDispatch({ type: "accept PayPayout" });
  return canDispatch({ type: "Pay", payout });
}
""", encoding="utf-8")
    _tsc(build, "--noEmit", "--types", "react", "screens/typecheck.ts")


def test_can_dispatch_is_a_pure_preview(compiled):
    _node(compiled, "-", script=r"""
const assert = require("node:assert/strict");
const { createScreen } = require("./screens/PayoutConsole");

async function main() {
  let requests = 0;
  let notifications = 0;
  let finish;
  const screen = createScreen({
    payPayout: () => {
      requests++;
      return new Promise(resolve => { finish = resolve; });
    },
  }, { monitor: true });
  screen.subscribe(() => { notifications++; });

  const before = screen.getState();
  const pay = { type: "Pay", payout: before.pay_attempt };
  const randomUUID = crypto.randomUUID;
  crypto.randomUUID = () => { throw new Error("preview generated a UUID"); };
  try {
    assert.equal(screen.canDispatch(pay), true);
    assert.equal(screen.canDispatch({ type: "OpenNew" }), true);
    assert.equal(screen.canDispatch({ type: "Next" }), false);
    assert.equal(screen.canDispatch({ type: "navigate", target: "Confirm" }), false);
    assert.equal(screen.canDispatch({ type: "accept PayPayout", value: null }), false);
    assert.equal(screen.canDispatch({ type: "Unknown" }), false);
  } finally {
    crypto.randomUUID = randomUUID;
  }
  assert.strictEqual(screen.getState(), before);
  assert.equal(screen.lastRefusal, null);
  assert.equal(notifications, 0);
  assert.equal(requests, 0);

  screen.dispatch(pay);
  const sending = screen.getState();
  assert.equal(sending.paying, true);
  assert.equal(screen.canDispatch(pay), false);
  await new Promise(setImmediate);
  assert.equal(requests, 1);
  assert.equal(screen.canDispatch({ type: "Cancel" }), false);
  assert.strictEqual(screen.getState(), sending);
  assert.equal(screen.lastRefusal, null);
  assert.equal(notifications, 1);

  finish();
  await new Promise(setImmediate);
  assert.equal(screen.canDispatch(pay), true);
  assert.equal(requests, 1);
  assert.equal(notifications, 2);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
""")


def test_scoped_collections_and_history(tmp_path):
    source = tmp_path / "scoped.lx"
    source.write_text(FIXTURE.read_text(encoding="utf-8").replace(
        "    state amount: Int = 0",
        "    scope tenant\n    scoped state amount: Int = 0\n"
        "    collection rows: Payout\n    collection recent: Payout",
    ).replace(
        "      tenant = next_tenant",
        '      tenant = next_tenant\n      ensure tenant != "blocked" else reject("BLOCKED")',
    ), encoding="utf-8")
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="screen-scoped-", dir=generated) as path:
        workdir = Path(path)
        result = build_project(source, workdir, use_cache=False)
        assert not result.halted, result.diagnostics
        probe = workdir / "screens" / "typecheck.ts"
        probe.write_text("""
import type { Payout } from "../client";
import { PayoutConsole } from "./index";

export function project(screen: PayoutConsole.Screen, item: Payout) {
  screen.setCollection("rows", "", [item]);
  // @ts-expect-error Only declared collections can be updated.
  screen.setCollection("tenant", "", []);
  // @ts-expect-error The scope value must match the declared scope type.
  screen.setCollection("rows", 4, [item]);
  // @ts-expect-error Collection items must match the SDK item type.
  screen.setCollection("rows", "", [4]);
  // @ts-expect-error Collections cannot be assigned.
  screen.getState().rows = [];
  // @ts-expect-error Collection arrays are readonly.
  screen.getState().rows.push(item);
}
""", encoding="utf-8")
        _tsc(workdir, "--outDir", "compiled", "screens/typecheck.ts")
        _node(workdir / "compiled", "-", script=r"""
const assert = require("node:assert/strict");
const { JSDOM } = require("jsdom");
const { createScreen, bindHistory } = require("./screens/PayoutConsole");
const url = "https://payouts.test/#/payouts";
const client = {};

async function main() {
  const { window } = new JSDOM("", { url });
  const screen = createScreen(client);
  const unbind = bindHistory(screen, window);
  const snapshots = [];
  screen.subscribe(() => snapshots.push(screen.getState()));
  const oldRow = { id: "old", amount: 1, mode: 1, paid: false, available_funds: 100 };
  const newRow = { ...oldRow, id: "new" };
  assert.deepEqual(screen.getState().rows, []);
  assert.deepEqual(screen.getState().recent, []);

  const rows = [oldRow];
  screen.setCollection("rows", "", rows);
  screen.setCollection("recent", "", [oldRow]);
  rows.pop();
  assert.deepEqual(screen.getState().rows, [oldRow]);
  const prior = screen.getState();
  const notifications = snapshots.length;
  screen.setCollection("rows", "next", [newRow]);
  assert.strictEqual(screen.getState(), prior);
  assert.equal(snapshots.length, notifications);

  screen.dispatch({ type: "SwitchTenant", tenant: "blocked" });
  assert.equal(screen.lastRefusal, "BLOCKED");
  assert.strictEqual(screen.getState(), prior);
  screen.dispatch({ type: "SwitchTenant", tenant: "" });
  assert.deepEqual(screen.getState().rows, [oldRow]);
  assert.equal(window.history.length, 1);

  screen.dispatch({ type: "OpenNew" });
  assert.equal(window.location.hash, "#/payouts/new/vendor");
  screen.dispatch({ type: "SwitchTenant", tenant: "next" });
  const committed = snapshots.at(-1);
  assert.equal(committed.tenant, "next");
  assert.deepEqual(committed.rows, []);
  assert.deepEqual(committed.recent, []);
  assert.equal(window.location.hash, "#/payouts");
  assert.equal(window.history.length, 3);

  screen.setCollection("rows", "next", [newRow]);
  const active = screen.getState();
  screen.setCollection("rows", "", [oldRow]);
  assert.strictEqual(screen.getState(), active);
  const popped = new Promise(resolve => window.addEventListener("popstate", resolve, { once: true }));
  window.history.back();
  await popped;
  assert.strictEqual(screen.getState(), active);
  assert.equal(screen.getState().step, "List");
  assert.deepEqual(screen.getState().rows, [newRow]);
  assert.equal(window.location.hash, "#/payouts");
  unbind();
  window.close();

  const normal = new JSDOM("", { url }).window;
  const defaults = createScreen(client);
  bindHistory(defaults, normal);
  defaults.dispatch({ type: "SwitchTenant", tenant: "next" });
  assert.equal(normal.history.length, 2);
  normal.close();

  const custom = new JSDOM("", { url }).window;
  const explicit = createScreen(client);
  bindHistory(explicit, custom, () => "same-history-key");
  explicit.dispatch({ type: "SwitchTenant", tenant: "next" });
  assert.equal(custom.history.length, 1);
  custom.close();
}

main().catch(error => { console.error(error); process.exitCode = 1; });
""")


def test_refusal_rolls_back_writes_and_sends(tmp_path):
    source = tmp_path / "rollback.lx"
    source.write_text("""
    system Rollback {
      query ReadValue(value: Int) -> Int { return value }
      stitch Actions { Read() Abort() }
      stitch Nothing {}
      screen Empty via Nothing {}
      screen Console via Actions {
        state value: Int = 1
        state busy: Bool = false
        state previous: Optional<Int> = none
        derive next: Int = doubled + unwrapOr(previous, 0)
        derive doubled: Int = value + value
        on Read() {
          ensure !busy else reject("BUSY")
          busy = true
          send ReadValue(value: next)
        }
        on Abort() {
          ensure !busy else reject("BUSY")
          busy = true
          previous = some(value)
          send ReadValue(value: 5)
          ensure false else reject("ABORTED")
        }
        on accept ReadValue(received) {
          busy = false
          value = received
        }
        on reject ReadValue(code) { busy = false }
      }
    }
    """, encoding="utf-8")
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="screen-rollback-", dir=generated) as path:
        workdir = Path(path)
        result = build_project(source, workdir, use_cache=False)
        assert not result.halted, result.diagnostics
        _tsc(workdir, "--outDir", "compiled")
        _node(workdir / "compiled", "-", script=r"""
const assert = require("node:assert/strict");
const { Console, Empty } = require("./screens");
const { createClient } = require("./client");
let requests = 0;
const screen = Console.createScreen(createClient({
  baseUrl: "https://example.test",
  fetchImpl: async (url, init) => {
    requests++;
    assert.equal(new URL(url).search, "?value=2");
    assert.equal(init.method, "GET");
    assert.ok(init.headers["Idempotency-Key"]);
    return Response.json(9);
  },
}));
const before = screen.getState();
assert.equal(Empty.createScreen({}).route(), null);
assert.equal(Empty.createScreen({}).canDispatch({ type: "Unknown" }), false);
assert.equal(screen.canDispatch({ type: "Abort" }), false);
assert.strictEqual(screen.getState(), before);
screen.dispatch({ type: "Abort" });
assert.strictEqual(screen.getState(), before);
assert.equal(screen.lastRefusal, "ABORTED");
assert.equal(screen.canDispatch({ type: "Read" }), true);
assert.equal(screen.lastRefusal, "ABORTED");
screen.dispatch({ type: "Read" });
assert.equal(screen.getState().busy, true);
setImmediate(() => {
  assert.equal(requests, 1);
  assert.deepEqual(screen.getState(), { value: 9, busy: false, previous: null });
  assert.deepEqual(screen.derived(), { next: 18, doubled: 18 });
  assert.equal(screen.lastRefusal, null);
});
""")


def test_valid_core_replays_verifier_mutant_traces(compiled):
    source = FIXTURE.read_text(encoding="utf-8")
    mutants = [
        ("doubleCreate", "LXU206", " && can_confirm && !creating", " && can_confirm"),
        ("deepLink", "LXU201", '      ensure t != Confirm || can_confirm else reject("NOT_READY")\n', ""),
        ("badSend", "LXU203", "send CreatePayout(amount: amount", "send CreatePayout(amount: amount + 10000"),
        ("badCreateReject", "LXU205", "on reject CreatePayout(code) {\n      creating = false",
         'on reject CreatePayout(code) {\n      if code != "BAD_MODE" { creating = false }\n      step = List'),
        ("badPayReject", "LXU205", "on reject PayPayout(code) {",
         'on reject PayPayout(code) { ensure code != "NOT_FOUND" else reject("UNHANDLED")'),
    ]
    traces = {}
    for name, code, old, new in mutants:
        assert old in source
        result = compile_source(source.replace(old, new, 1), use_cache=False)
        assert result.halted
        traces[name] = next(d["trace"] for d in result.diagnostics if d["code"] == code)
    (compiled / "traces.json").write_text(json.dumps(traces), encoding="utf-8")

    _node(compiled, "-", script=r"""
const assert = require("node:assert/strict");
const { createScreen } = require("./screens/PayoutConsole");
const { createClient } = require("./client");
const traces = require("./traces.json");
const flush = () => new Promise(setImmediate);

async function replay(trace) {
  let settle;
  const requests = [];
  const refusals = [];
  const screen = createScreen(createClient({
    baseUrl: "https://payouts.test",
    fetchImpl: (url, init) => {
      const path = new URL(url).pathname;
      assert.equal(path === "/createpayout" ? screen.getState().creating : screen.getState().paying, true);
      requests.push({ path, body: JSON.parse(init.body), key: init.headers["Idempotency-Key"] });
      return new Promise(resolve => { settle = resolve; });
    },
  }));
  for (const { event, kind, args } of trace) {
    if (kind === "reject") {
      settle(Response.json({ error: args.code }, { status: 400 }));
      await flush();
      continue;
    }
    const before = screen.getState();
    const type = event;
    const aliases = {
      SelectVendor: { mode: args.selected },
      navigate: { target: args.t },
    };
    screen.dispatch({ type, ...(aliases[type] ?? args) });
    if (screen.lastRefusal) {
      assert.strictEqual(screen.getState(), before);
      refusals.push(screen.lastRefusal);
    }
    await flush();
  }
  return { screen, requests, refusals, settle };
}

async function main() {
  const double = await replay(traces.doubleCreate);
  assert.deepEqual(double.refusals, ["NOT_READY"]);
  assert.equal(double.requests.length, 1);
  assert.equal(double.screen.getState().creating, true);
  // Responses are reserved for the client, including for plain JS callers.
  double.screen.dispatch({ type: "accept CreatePayout", value: null });
  assert.equal(double.screen.getState().creating, true);
  double.settle(Response.json({}));
  await flush();
  assert.equal(double.screen.getState().creating, false);
  assert.equal(double.screen.route(), "#/payouts");

  const direct = await replay(traces.deepLink);
  assert.deepEqual(direct.refusals, ["NOT_READY"]);
  assert.equal(direct.screen.getState().step, "List");
  assert.equal(direct.requests.length, 0);

  const send = await replay(traces.badSend);
  assert.deepEqual(send.requests[0].body, {
    amount: send.screen.getState().amount, mode: send.screen.getState().mode,
  });
  const retry = await replay([...traces.badCreateReject, { event: "Create", kind: "stitch", args: {} }]);
  assert.equal(retry.screen.getState().error, "BAD_MODE");
  assert.equal(retry.screen.getState().step, "Confirm");
  assert.equal(retry.requests.length, 2);
  for (const { key } of retry.requests) {
    assert.match(key, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  }
  assert.notEqual(retry.requests[0].key, retry.requests[1].key);

  const pay = await replay(traces.badPayReject);
  assert.equal(pay.screen.getState().paying, false);
  assert.equal(pay.screen.getState().error, "NOT_FOUND");
  assert.equal(pay.requests[0].body.attempt, pay.screen.getState().pay_attempt);
  assert.notEqual(pay.requests[0].key, pay.requests[0].body.attempt);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
""")


def test_history_restores_route_and_draft_and_guards_deep_links(compiled):
    _node(compiled, "-", script=r"""
const assert = require("node:assert/strict");
const { JSDOM } = require("jsdom");
const { PayoutConsole, useScreen } = require("./screens");
const { createScreen, bindHistory } = PayoutConsole;
const { createElement, act } = require("react");
const { createRoot } = require("react-dom/client");

const client = {
  createPayout: async () => { throw new Error("unexpected send"); },
  payPayout: async () => { throw new Error("unexpected send"); },
};
const prefix = "#/payouts/new/";
const move = (window, direction) => new Promise(resolve => {
  window.addEventListener("popstate", resolve, { once: true });
  window.history[direction]();
});

async function main() {
  const dom = new JSDOM('<div id="root"></div>', { url: "https://payouts.test/#/payouts" });
  const { window } = dom;
  const screen = createScreen(client);
  const unbind = bindHistory(screen, window);
  global.window = window;
  global.document = window.document;
  global.IS_REACT_ACT_ENVIRONMENT = true;

  const root = createRoot(window.document.getElementById("root"));
  function App() {
    const { state, derived, lastRefusal, canDispatch } = useScreen(screen);
    return createElement("span", { "data-can-next": canDispatch({ type: "Next" }) },
      [state.step, state.amount, derived.can_confirm, lastRefusal].join(":"));
  }
  await act(() => root.render(createElement(App)));
  await act(() => screen.dispatch({ type: "OpenNew" }));
  await act(() => screen.dispatch({ type: "Next" }));
  assert.equal(window.document.querySelector("span").textContent, "Vendor:0:false:MISSING_VENDOR");
  assert.equal(window.document.querySelector("span").dataset.canNext, "false");
  await act(() => {
    screen.dispatch({ type: "SelectVendor", mode: 2 });
    screen.dispatch({ type: "Next" });
    screen.dispatch({ type: "EnterAmount", cents: 2499 });
    screen.dispatch({ type: "Next" });
  });
  assert.equal(window.location.hash, prefix + "confirm");
  assert.equal(window.history.length, 4);
  await act(() => move(window, "back"));
  assert.equal(window.location.hash, prefix + "amount");
  assert.equal(window.document.querySelector("span").textContent, "Amount:2499:true:");
  assert.equal(window.document.querySelector("span").dataset.canNext, "true");
  assert.equal(screen.getState().mode, 2);
  await act(() => move(window, "forward"));
  assert.equal(screen.route(), prefix + "confirm");
  assert.equal(screen.getState().amount, 2499);
  assert.equal(window.history.length, 4);
  await act(() => root.unmount());
  unbind();
  screen.dispatch({ type: "Cancel" });
  assert.equal(window.location.hash, prefix + "confirm");
  window.close();

  const deep = new JSDOM("", { url: "https://payouts.test/" + prefix + "confirm" });
  const fresh = createScreen(client);
  bindHistory(fresh, deep.window);
  assert.equal(fresh.getState().step, "Vendor");
  assert.equal(deep.window.location.hash, prefix + "vendor");
  assert.equal(deep.window.history.length, 1);
  fresh.dispatch({ type: "SelectVendor", mode: 3 });
  const hashChange = new Promise(resolve => deep.window.addEventListener("hashchange", resolve, { once: true }));
  deep.window.location.hash = prefix + "confirm";
  await hashChange;
  assert.equal(fresh.getState().step, "Amount");
  assert.equal(fresh.getState().mode, 3);
  assert.equal(deep.window.location.hash, prefix + "amount");
  deep.window.close();
}

main().catch(error => { console.error(error); process.exitCode = 1; });
""")


def test_scoped_state_auto_resets_and_strict_unused_opts():
    from skylang.loom.ir.transition import lower_program
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.loom.semantics.resolution import resolve_system
    from skylang.screen_emitter import emit_screen_files

    source = """
    system ScopedAutoReset {
      stitch Events {
        Switch(wsId: String)
        SetDraft(step: Int, note: Optional<String>)
      }
      screen Wizard via Events {
        state workspaceId: String = ""
        scope workspaceId
        scoped state step: Int = 1
        scoped state note: Optional<String> = none
        derive hasNote: Bool = note.isSome
        on Switch(wsId) {
          ensure wsId != "blocked" else reject("BLOCKED")
          workspaceId = wsId
        }
        on SetDraft(nextStep, nextNote) {
          step = nextStep
          note = nextNote
        }
      }
    }
    """
    prog = parse_source(source)
    desugar_ergonomics(prog)
    resolved = resolve_system(prog.systems[0])
    emitted = emit_screen_files(resolved, lower_program(prog))
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="screen-scoped-reset-", dir=generated) as path:
        workdir = Path(path)
        (workdir / "client.ts").write_text("export function createClient() { return {}; }\n", encoding="utf-8")
        for rel_path, content in emitted.items():
            dest = workdir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        _tsc(workdir, "--noUnusedLocals", "--noUnusedParameters", "--outDir", "compiled")
        _node(workdir / "compiled", "-", script=r"""
const assert = require("node:assert/strict");
const { createScreen } = require("./screens/Wizard");

const s = createScreen({});
s.dispatch({ type: "Switch", wsId: "ws-1" });
s.dispatch({ type: "SetDraft", step: 4, note: "hello" });
assert.equal(s.getState().step, 4);
assert.equal(s.getState().note, "hello");

// Re-dispatching same scope preserves scoped state.
s.dispatch({ type: "Switch", wsId: "ws-1" });
assert.equal(s.getState().step, 4);
assert.equal(s.getState().note, "hello");

// Refused scope switch preserves scoped state.
s.dispatch({ type: "Switch", wsId: "blocked" });
assert.equal(s.lastRefusal, "BLOCKED");
assert.equal(s.getState().workspaceId, "ws-1");
assert.equal(s.getState().step, 4);
assert.equal(s.getState().note, "hello");

// Switching to a new scope auto-resets every scoped state field.
s.dispatch({ type: "Switch", wsId: "ws-2" });
assert.equal(s.lastRefusal, null);
assert.equal(s.getState().workspaceId, "ws-2");
assert.equal(s.getState().step, 1);
assert.equal(s.getState().note, null);
""")
