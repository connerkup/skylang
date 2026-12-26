import { useSyncExternalStore } from "react";

export function useScreen<State, Derived, Event, Route>(screen: {
  subscribe: (listener: () => void) => () => void;
  getState: () => State;
  derived: () => Derived;
  dispatch: (event: Event) => void;
  canDispatch: (event: Event) => boolean;
  route: () => Route;
  readonly lastRefusal: string | null;
}) {
  const state = useSyncExternalStore(screen.subscribe, screen.getState, screen.getState);
  const getRefusal = () => screen.lastRefusal;
  const lastRefusal = useSyncExternalStore(screen.subscribe, getRefusal, getRefusal);
  return { state, derived: screen.derived(), dispatch: screen.dispatch, canDispatch: screen.canDispatch,
           route: screen.route(), lastRefusal };
}
