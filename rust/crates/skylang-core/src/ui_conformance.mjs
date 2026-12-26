import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { setTimeout as tick } from "node:timers/promises";
import { isDeepStrictEqual } from "node:util";
import { Script } from "node:vm";

const origin = "https://skylang.test/";
const stepsPerSequence = 20;

function dependency(name, directories) {
  for (const directory of directories) {
    const require = createRequire(join(directory, "package.json"));
    let path;
    try {
      path = require.resolve(name);
    } catch (error) {
      if (error.code !== "MODULE_NOT_FOUND") throw error;
      continue;
    }
    return require(path);
  }
  throw new Error(`Install ${name} in the app or build directory before running ui-conformance.`);
}

function randomSequence(seed, sequence) {
  let state = createHash("sha256").update(`${seed}:${sequence}`).digest().readUInt32LE() || 1;
  return limit => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return (state >>> 0) % limit;
  };
}

function seededUUID(seed, sequence, tab) {
  let count = 0;
  return () => {
    const hex = createHash("sha256").update(`${seed}:${sequence}:${tab}:${count++}`).digest("hex");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-8${hex.slice(17, 20)}-${hex.slice(20, 32)}`;
  };
}

async function compile(ts, path) {
  const source = await readFile(path, "utf8");
  const { outputText } = ts.transpileModule(source, {
    fileName: path,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  return new Script(`(function (exports) {\n${outputText}\n})`, { filename: path });
}

function load(script, dom) {
  const exports = {};
  script.runInContext(dom.getInternalVMContext())(exports);
  return exports;
}

function hookValue(element) {
  if (element.matches('input[type="checkbox"]')) return String(element.checked);
  if (element.matches("input, select, textarea")) return element.value;
  return element.textContent;
}

function compareHooks(document, attr, names, expected, required) {
  const elements = [...document.querySelectorAll(`[${attr}]`)];
  for (const name of names) {
    const matches = elements.filter(element => element.getAttribute(attr) === name);
    if (required && !matches.length) throw new Error(`Missing ${attr}="${name}"`);
    const value = expected[name];
    for (const element of matches) {
      const actual = hookValue(element);
      let matchesValue = actual === (typeof value === "string" ? value : JSON.stringify(value));
      if (!matchesValue && value !== null && typeof value === "object") {
        try {
          matchesValue = isDeepStrictEqual(JSON.parse(actual), JSON.parse(JSON.stringify(value)));
        } catch (error) {
          if (!(error instanceof SyntaxError)) throw error;
        }
      }
      if (!matchesValue) {
        throw new Error(`${attr}="${name}" expected ${JSON.stringify(value)}, got ${JSON.stringify(actual)}`);
      }
    }
  }
}

function actionElements(window) {
  return [...window.document.querySelectorAll("[data-lx-action]")].filter(element =>
    !element.matches(":disabled") && !element.closest('[hidden], [aria-hidden="true"], [aria-disabled="true"]'));
}

function actionEvent(element, actions) {
  const type = element.getAttribute("data-lx-action");
  if (!Object.hasOwn(actions, type)) throw new Error(`Unknown data-lx-action="${type}"`);
  const args = JSON.parse(element.getAttribute("data-lx-args") ?? "{}");
  const params = actions[type];
  if (!args || typeof args !== "object" || Object.keys(args).length !== params.length ||
      !params.every(name => Object.hasOwn(args, name))) {
    throw new Error(`data-lx-action="${type}" requires data-lx-args with keys ${JSON.stringify(params)}`);
  }
  return { ...args, type };
}

function navigate(window, event) {
  if (event.op === "deep-link") window.location.hash = event.hash;
  else window.history[event.op]();
}

async function settle(pairs) {
  // jsdom queues history traversal across two timers. Rendering can queue another turn.
  for (let turn = 0; turn < 3; turn++) await tick(0);
  for (const { errors } of pairs) {
    if (errors.length) throw new Error(errors.join("\n"));
  }
}

async function run(build, bundlePath, seed, sequences, windows, name) {
  const { screens } = JSON.parse(await readFile(join(build, "ui_ir.json"), "utf8"));
  const { system } = JSON.parse(await readFile(join(build, "build_manifest.json"), "utf8"));
  const choices = screens.filter(screen => screen.system === system);
  const screen = name ? choices.find(screen => screen.name === name) : choices.length === 1 && choices[0];
  if (!screen) throw new Error(`Select a screen with --screen. Available screens: ${choices.map(s => s.name).join(", ")}`);
  const hooks = JSON.parse(await readFile(join(build, "screens", `${screen.name}.hooks.json`), "utf8"));
  const directories = [dirname(bundlePath), build, process.cwd()];
  const { JSDOM, VirtualConsole } = dependency("jsdom", directories);
  const ts = dependency("typescript", directories);
  const [core, sdk, browser] = await Promise.all([
    compile(ts, join(build, "screens", `${screen.name}.ts`)),
    compile(ts, join(build, "client.ts")),
    readFile(bundlePath, "utf8").then(source => new Script(source, { filename: bundlePath })),
  ]);
  const routes = Object.values(screen.route?.arms ?? {});
  const actions = hooks["data-lx-action"];
  let actionCount = 0;
  for (let sequence = 1; sequence <= sequences; sequence++) {
    const pairs = [];
    const trace = [];
    const rejections = [];
    const onRejection = error => rejections.push(String(error));
    process.on("unhandledRejection", onRejection);
    const random = randomSequence(seed, sequence);
    try {
      for (let tab = 0; tab < windows; tab++) {
        const pair = { errors: [] };
        pairs.push(pair);
        const hash = routes.length && (sequence + tab) % 4 === 0 ? routes[random(routes.length)] : "";
        trace.push({ window: tab + 1, op: "open", ...(hash ? { hash } : {}) });
        const open = () => {
          const virtualConsole = new VirtualConsole();
          virtualConsole.on("jsdomError", error => pair.errors.push(error.message));
          const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
            url: new URL(hash, origin).href, runScripts: "outside-only", pretendToBeVisual: true, virtualConsole,
          });
          Object.defineProperty(dom.window.crypto, "randomUUID", { value: seededUUID(seed, sequence, tab) });
          Object.assign(dom.window, {
            fetch: async () => Response.json({ error: "REQUEST_FAILED" }, { status: 400 }),
            Headers, Request, Response,
          });
          return dom;
        };
        pair.rendering = open();
        pair.oracle = open();
        const { createScreen, bindHistory } = load(core, pair.oracle);
        const { createClient } = load(sdk, pair.oracle);
        pair.model = createScreen(createClient({ baseUrl: origin }), { monitor: true });
        bindHistory(pair.model, pair.oracle.window);
        browser.runInContext(pair.rendering.getInternalVMContext());
      }

      async function compare() {
        await settle(pairs);
        if (rejections.length) throw new Error(rejections.join("\n"));
        for (const [index, { rendering, oracle, model }] of pairs.entries()) {
          const { document, location } = rendering.window;
          const hash = oracle.window.location.hash;
          try {
            if (routes.length && location.hash !== hash) {
              throw new Error(`Expected route ${JSON.stringify(hash)}, got ${JSON.stringify(location.hash)}`);
            }
            compareHooks(document, "data-lx-state", hooks["data-lx-state"], model.getState(), true);
            compareHooks(document, "data-lx-derive", hooks["data-lx-derive"], model.derived(), false);
          } catch (error) {
            throw new Error(`Window ${index + 1}: ${error.message}`);
          }
        }
      }

      await compare();
      for (let step = 0; step < stepsPerSequence; step++) {
        const index = random(pairs.length);
        const { rendering, oracle, model } = pairs[index];
        const elements = actionElements(rendering.window);
        if (elements.length && (!routes.length || random(4) !== 0)) {
          const element = elements[random(elements.length)];
          const event = actionEvent(element, actions);
          trace.push({ window: index + 1, op: "action", event });
          model.dispatch(event);
          if (typeof element.click === "function") element.click();
          else element.dispatchEvent(new rendering.window.MouseEvent("click", { bubbles: true, cancelable: true }));
          actionCount++;
        } else if (routes.length) {
          const op = ["back", "forward", "deep-link"][random(3)];
          const event = op === "deep-link" ? { op, hash: routes[random(routes.length)] } : { op };
          trace.push({ window: index + 1, ...event });
          navigate(oracle.window, event);
          navigate(rendering.window, event);
        } else {
          continue;
        }
        await compare();
      }
    } catch (error) {
      console.error(`UI conformance diverged for ${screen.name}, seed ${seed}, sequence ${sequence}/${sequences}: ${error.message}`);
      console.error(`Event trace:\n${JSON.stringify(trace, null, 2)}`);
      return 1;
    } finally {
      for (const pair of pairs) {
        pair.oracle?.window.close();
        pair.rendering?.window.close();
      }
      process.removeListener("unhandledRejection", onRejection);
    }
  }
  if (!actionCount && Object.keys(actions).length) throw new Error("No data-lx-action controls were exercised.");
  console.log(`${screen.name}: ${sequences}/${sequences} sequences passed (seed ${seed}, ${windows} windows).`);
  return 0;
}

try {
  const [build, bundle, seed, sequences, windows, screen] = process.argv.slice(2);
  process.exitCode = await run(build, bundle, seed, Number(sequences), Number(windows), screen);
} catch (error) {
  console.error(`ui-conformance: ${error.message}`);
  process.exitCode = 2;
}
