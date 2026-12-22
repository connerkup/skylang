import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createInterface } from "node:readline";
import { setTimeout as tick } from "node:timers/promises";
import { JSDOM, VirtualConsole } from "jsdom";

const bundle = await readFile(process.argv[2], "utf8");
const tabs = new Map();

function seededUUID(seed, tab) {
  let count = 0;
  return () => {
    const hex = createHash("sha256").update(`uiverify:${seed}:${tab}:${count++}`).digest("hex");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-8${hex.slice(17, 20)}-${hex.slice(20, 32)}`;
  };
}

function role(element) {
  return element.getAttribute("role") ?? {
    BUTTON: "button", INPUT: element.type === "number" ? "spinbutton" : "textbox",
    SELECT: "combobox", OUTPUT: "status", TABLE: "table", TR: "row", TD: "cell",
    A: "link", H1: "heading", H2: "heading", H3: "heading",
    H4: "heading", H5: "heading", H6: "heading",
  }[element.tagName];
}

class Tab {
  constructor({ backend, seed, tab, config }) {
    this.pending = new Set();
    this.mutations = [];
    this.errors = [];
    const virtualConsole = new VirtualConsole();
    virtualConsole.on("jsdomError", error => this.errors.push(error.message));
    const { window } = new JSDOM("<!doctype html><html><body><div id='root'></div></body></html>", {
      url: new URL("/#/payouts", backend).href,
      runScripts: "outside-only",
      pretendToBeVisual: true,
      virtualConsole,
    });
    this.window = window;
    window.UIVERIFY = window.JSON.parse(JSON.stringify(config));
    Object.defineProperty(window.crypto, "randomUUID", { value: seededUUID(seed, tab) });
    window.fetch = (input, init) => {
      const url = new URL(input instanceof Request ? input.url : String(input), window.location.href);
      if (url.origin !== window.location.origin) {
        return Promise.reject(new TypeError("UIVerify fetch requires the backend origin"));
      }
      const request = input instanceof Request ? input : url;
      const signal = init?.signal ?? (request instanceof Request ? request.signal : null);
      const deadline = AbortSignal.timeout(20_000);
      const response = fetch(request, {
        ...init,
        signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
        redirect: "error",
      }).then(async result => {
        // Keep the request pending through body delivery as well as headers.
        await result.clone().arrayBuffer();
        return result;
      });
      this.pending.add(response);
      response.then(() => this.pending.delete(response), () => this.pending.delete(response));
      return response;
    };
    window.Request = class extends Request {
      constructor(input, init) {
        super(input instanceof Request ? input : new URL(input, window.location.href), init);
      }
    };
    window.AbortController = AbortController;
    window.AbortSignal = AbortSignal;
    window.Response = Response;
    window.Headers = Headers;
    this.last = JSON.stringify(this.snapshot());
    this.observer = new window.MutationObserver(() => {
      const state = this.snapshot();
      const encoded = JSON.stringify(state);
      if (encoded !== this.last) {
        this.mutations.push(state);
        this.last = encoded;
      }
    });
    this.observer.observe(window.document.body, {
      subtree: true, childList: true, characterData: true, attributes: true,
    });
    try {
      window.eval(bundle);
    } catch (error) {
      this.close();
      throw error;
    }
  }

  snapshot() {
    const { document, location } = this.window;
    const elements = [];
    for (const element of document.querySelectorAll("[data-testid]")) {
      if (element.closest("[hidden], [aria-hidden='true']")) continue;
      elements.push({
        testid: element.dataset.testid,
        role: role(element),
        text: element.textContent.replace(/\s+/g, " ").trim(),
        value: element.matches("input, select") ? element.value : undefined,
        disabled: element.matches(":disabled") || element.getAttribute("aria-disabled") === "true",
      });
    }
    return { hash: location.hash, elements };
  }

  element(testid) {
    const matches = [...this.window.document.querySelectorAll("[data-testid]")]
      .filter(element => element.dataset.testid === testid);
    if (matches.length !== 1) throw new Error(`Expected one element with data-testid ${testid}`);
    return matches[0];
  }

  async settle() {
    // Allow jsdom history traversal and React work to run before sampling.
    for (let idle = 0; idle < 3;) {
      await tick(0);
      if (this.pending.size) {
        await Promise.allSettled(this.pending);
        idle = 0;
      } else {
        idle++;
      }
    }
    if (this.errors.length) throw new Error(this.errors.join("\n"));
    const snapshot = this.snapshot();
    this.last = JSON.stringify(snapshot);
    return { snapshot, mutations: this.mutations.splice(0) };
  }

  async run({ op, testid, value, hash }) {
    const { window } = this;
    switch (op) {
      case "click":
        this.element(testid).click();
        break;
      case "type": {
        const element = this.element(testid);
        const proto = element instanceof window.HTMLSelectElement ? window.HTMLSelectElement.prototype
          : window.HTMLInputElement.prototype;
        if (!element.matches("input, select")) throw new Error(`Cannot type into ${testid}`);
        if (element.disabled) break;
        // The native setter bypasses React's value tracker so the event sees the edit.
        Object.getOwnPropertyDescriptor(proto, "value").set.call(element, String(value));
        element.dispatchEvent(new window.Event("input", { bubbles: true }));
        element.dispatchEvent(new window.Event("change", { bubbles: true }));
        break;
      }
      case "navigate":
        if (typeof hash !== "string" || !hash.startsWith("#/")) throw new Error("Expected a hash route");
        window.location.hash = hash;
        break;
      case "back":
        window.history.back();
        break;
      case "forward":
        window.history.forward();
        break;
      case "snapshot":
        break;
      default:
        throw new Error(`Unknown operation: ${op}`);
    }
    return this.settle();
  }

  close() {
    this.observer.disconnect();
    this.window.close();
  }
}

try {
  for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    try {
      const command = JSON.parse(line);
      const { op, tab = "main" } = command;
      if (op === "open") {
        if (tabs.has(tab)) throw new Error(`Tab already open: ${tab}`);
        const opened = new Tab({ ...command, tab });
        tabs.set(tab, opened);
        process.stdout.write(JSON.stringify(await opened.settle()) + "\n");
      } else {
        if (!tabs.has(tab)) throw new Error(`Unknown tab: ${tab}`);
        process.stdout.write(JSON.stringify(await tabs.get(tab).run(command)) + "\n");
      }
    } catch (error) {
      process.stdout.write(JSON.stringify({ error: error.message }) + "\n");
    }
  }
} finally {
  for (const tab of tabs.values()) tab.close();
}
