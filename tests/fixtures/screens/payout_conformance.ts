import { createElement as h, useState } from "react";
import { createRoot } from "react-dom/client";
import { createClient } from "./client";
import { bindHistory, createScreen, type ScreenEvent } from "./screens/PayoutConsole";
import { useScreen } from "./screens/react";

declare const MUTANT: boolean;
const screen = createScreen(createClient({ baseUrl: location.origin }));
bindHistory(screen, window);

function PayoutConsole() {
  const { state, derived, dispatch } = useScreen(screen);
  const [draft, setDraft] = useState(0);
  if (MUTANT) {
    // This draft is local to the rendering and gets discarded on browser navigation.
    window.onpopstate = window.onhashchange = () => setDraft(0);
  }
  const amount = MUTANT ? draft : state.amount;
  const canConfirm = MUTANT ? state.vendor_set && amount >= 1 && amount <= 10000 : derived.can_confirm;
  const action = (event: ScreenEvent) => {
    const { type, ...args } = event;
    return h("button", {
      key: JSON.stringify(event),
      "data-lx-action": type,
      "data-lx-args": JSON.stringify(args),
      onClick: () => {
        if (MUTANT && type === "EnterAmount") {
          setDraft(event.cents);
          return;
        }
        if (MUTANT && type === "Next" && state.step === "Amount") {
          dispatch({ type: "EnterAmount", cents: draft });
        }
        dispatch(event);
        if (MUTANT && !screen.lastRefusal && (type === "OpenNew" || type === "SwitchTenant")) setDraft(0);
      },
    }, type);
  };
  const observations = Object.entries({ ...state, amount }).map(([key, value]) =>
    h("output", { key, "data-lx-state": key }, String(value)));
  const controls: ScreenEvent[] = [
    { type: "Cancel" }, { type: "Next" }, { type: "SwitchTenant", tenant: "other" },
  ];
  if (state.step === "List") controls.push(
    { type: "OpenNew" }, { type: "Pay", payout: "00000000-0000-4000-8000-000000000001" },
  );
  if (state.step === "Vendor") controls.push({ type: "SelectVendor", mode: 2 }, { type: "SelectVendor", mode: 3 });
  if (state.step === "Amount") controls.push(
    { type: "EnterAmount", cents: 0 }, { type: "EnterAmount", cents: 2499 }, { type: "EnterAmount", cents: 9000 },
  );
  if (state.step === "Confirm") controls.push({ type: "Create" });
  return h("main", null, ...observations, h("output", { "data-lx-derive": "can_confirm" }, String(canConfirm)),
    ...controls.map(action));
}

createRoot(document.getElementById("root")!).render(h(PayoutConsole));
