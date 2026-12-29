import type * as SDK from "../client";

export interface State {
  "activeScenario": string;
  "sseConnected": boolean;
  "busy": boolean;
  "bannerError": string | null;
}

export interface Derived {
  "hasError": boolean;
}

export type ScreenClient = Pick<ReturnType<typeof SDK.createClient>, never>;

export type StitchEvent =
  | { type: "SelectScenario"; "scenarioId": string; }
  | { type: "SetSseConnected"; "connected": boolean; }
  | { type: "SetBusy"; "isBusy": boolean; }
  | { type: "SetBannerError"; "msg": string | null; }
  | { type: "ClearBannerError"; };

export type ScreenEvent = StitchEvent;

type Completion = never;

type Effect = never;

function unwrapOptional<T>(value: T | null | undefined): T {
  if (value == null) throw new Error("OPTIONAL_UNWRAP");
  return value;
}

function unwrapOr<T>(value: T | null, fallback: T): T {
  return value ?? fallback;
}

function equal(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (left === null || right === null || typeof left !== "object" || typeof right !== "object") return false;
  if (Array.isArray(left) && Array.isArray(right) && left.length !== right.length) return false;
  const other = right as Record<string, unknown>;
  return Object.entries(left).every(([key, value]) => !Object.hasOwn(other, key) || equal(value, other[key]));
}

function rejectCode(error: unknown): string {
  return error !== null && typeof error === "object" && "code" in error && typeof error.code === "string"
    ? error.code : "REQUEST_FAILED";
}
void [unwrapOptional, unwrapOr, equal, rejectCode];

function initialState(): State {
  const draft: State = Object.create(null);
  draft["activeScenario"] = "01_baseline";
  draft["sseConnected"] = false;
  draft["busy"] = false;
  draft["bannerError"] = null;
  return { ...draft };
}

function derive0(draft: State): Derived["hasError"] {
  return (draft["bannerError"] != null);
}

function calculate(draft: State): Readonly<Derived> {
  return { ["hasError"]: derive0(draft) };
}



type Reduction = { refusal: string } | { draft: State; effects: Effect[] };

function* reduce(state: State, event: ScreenEvent | Completion): Generator<void, Reduction, string> {
  const draft = { ...state };
  const effects: Effect[] = [];
  switch (event.type) {
    case "SelectScenario": {
      draft["activeScenario"] = event["scenarioId"];
      break;
    }
    case "SetSseConnected": {
      draft["sseConnected"] = event["connected"];
      break;
    }
    case "SetBusy": {
      draft["busy"] = event["isBusy"];
      break;
    }
    case "SetBannerError": {
      draft["bannerError"] = event["msg"];
      break;
    }
    case "ClearBannerError": {
      draft["bannerError"] = null;
      break;
    }
  }
  return { draft, effects };
}



export interface ScreenOptions {
  /** Check single-flight at runtime. Enabled by default. */
  dev?: boolean;
  /** Check screen invariants and retain the event trace for failures. */
  monitor?: boolean;
}

export function createScreen(client: ScreenClient, opts: ScreenOptions = {}) {
  void client;
  void opts;
  let state = Object.freeze(initialState());

  let lastRefusal: string | null = null;
  const listeners = new Set<() => void>();

  const publicEvents = new Set<string>(["SelectScenario", "SetSseConnected", "SetBusy", "SetBannerError", "ClearBannerError"]);

  function isPublicEvent(event: { type: string }): boolean {
    return publicEvents.has(event.type);
  }

  function notify() {
    for (const listener of [...listeners]) listener();
  }

  function evaluate(event: ScreenEvent | Completion, freshUuid: () => string): Reduction {
    // The reducer yields only when a Loom expression needs a fresh UUID.
    const reducer = reduce(state, event);
    let step = reducer.next();
    while (!step.done) step = reducer.next(freshUuid());
    return step.value;
  }

  function canDispatch(event: ScreenEvent): boolean {
    if (!isPublicEvent(event)) return false;
    // Loom UUIDs can only be compared for equality. A unique token models a fresh UUID.
    return !("refusal" in evaluate(event, () => Symbol() as unknown as string));
  }

  function apply(event: ScreenEvent | Completion) {
    const result = evaluate(event, () => crypto.randomUUID());

    if ("refusal" in result) {
      if (lastRefusal !== result.refusal) {
        lastRefusal = result.refusal;
        notify();
      }
      return;
    }


    const changed = (Object.keys(result.draft) as (keyof State)[]).some(
      (key) => !Object.is(state[key], result.draft[key]),
    );
    const notifyCommit = changed || lastRefusal !== null;
    lastRefusal = null;
    if (changed) state = Object.freeze(result.draft);
    if (notifyCommit) notify();
  }

  return {
    getState: () => state,
    derived: () => calculate(state),
    dispatch: (event: ScreenEvent) => { if (isPublicEvent(event)) apply(event); },
    canDispatch,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    route: () => null,
    get lastRefusal() { return lastRefusal; },
  };
}

export type Screen = ReturnType<typeof createScreen>;

export function bindHistory(_screen: Screen, _window: Window): () => void {
  return () => {};
}
