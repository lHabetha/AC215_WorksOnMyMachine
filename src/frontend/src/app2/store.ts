// What /app2's panes share, outside React so any pane reads and writes it: the turn whose results the map and the
// results sidebar show, the place picked in either, the results filter, the session's features and the chats list's
// version. The active chat is the URL (/app2/c/:chatId), not this store.
import { useSyncExternalStore } from "react";
import type { SessionFeatures, UserInfo } from "../api/client";
import type { TurnView } from "./turn";

export type Filter = "default" | "all" | "sure";

export interface App2State {
  /** The turn the map and the results show (set by the chat pane: the latest turn, or the one clicked). */
  view: TurnView | null;
  /** The place picked in the results or on the map (a place_id). */
  selected: string | null;
  /** The user's results filter; null follows the agent's show filter. */
  filter: Filter | null;
  user: UserInfo | null;
  features: SessionFeatures | null;
  /** The user's own switch for the cost lines (only when features.show_cost allows them). */
  showCost: boolean;
  /** Bumped when the chats list should load again (a new chat was written, a title changed). */
  chatsVersion: number;
  /** The chat column is closed (wide screens), by "See all" or by its own fold button; not saved, a reload brings it
   * back. */
  chatClosed: false | "results" | "user";
  /** Bumped to bring the results into view (the pane opens; on phones the Results tab). */
  reveal: number;
  /** Text a "Dig deeper" button put in the composer; `n` tells two equal drafts apart. */
  draft: { text: string; n: number } | null;
  /** Bumped to fly the map to the picked place again ("Show on the map"). */
  zoom: number;
  /** Bumped to fit every listed place into the map again ("Show all places"). */
  fitAll: number;
}

const COST_KEY = "eg.app2.showCost";
const readCost = () => {
  try {
    return localStorage.getItem(COST_KEY) !== "0";
  } catch {
    return true;
  }
};

const INITIAL: App2State = {
  view: null,
  selected: null,
  filter: null,
  user: null,
  features: null,
  showCost: readCost(),
  chatsVersion: 0,
  chatClosed: false,
  reveal: 0,
  draft: null,
  zoom: 0,
  fitAll: 0,
};
let state: App2State = INITIAL;
const listeners = new Set<() => void>();

export const getApp2 = () => state;

export function setApp2(patch: Partial<App2State> | ((s: App2State) => Partial<App2State>)) {
  const p = typeof patch === "function" ? patch(state) : patch;
  // A new turn shown: the old pick and filter no longer apply.
  const newView = "view" in p && p.view?.show?.round_id !== state.view?.show?.round_id;
  state = { ...state, ...(newView ? { selected: null, filter: null } : {}), ...p };
  if ("showCost" in p) {
    try {
      localStorage.setItem(COST_KEY, p.showCost ? "1" : "0");
    } catch {
      // private window: the switch lasts for this page only
    }
  }
  for (const l of listeners) l();
}

/** Bring the results into view, optionally on one place (its own page in the results pane). */
export const revealResults = (placeId?: string) =>
  setApp2((s) => ({ reveal: s.reveal + 1, ...(placeId ? { selected: placeId } : {}) }));

/** Close the chat to look at all the results (phones: the Results tab). */
export const closeChat = () => {
  setApp2({ chatClosed: "results" });
  revealResults();
};

/** The chat's own fold button: close the chat column, the map takes the room (wide screens). */
export const foldChat = () => setApp2({ chatClosed: "user" });

/** Put a message in the composer for the user to finish and send. */
export const draftMessage = (text: string) => setApp2((s) => ({ draft: { text, n: (s.draft?.n ?? 0) + 1 } }));

/** Fit every listed place (or the area, before any) into the map again. */
export const showAllPlaces = () => setApp2((s) => ({ fitAll: s.fitAll + 1 }));

/** Fly the map to the picked place again. */
export const zoomToSelected = () => setApp2((s) => ({ zoom: s.zoom + 1 }));

/** Ask the chats sidebar to load the list again. */
export const chatsChanged = () => setApp2((s) => ({ chatsVersion: s.chatsVersion + 1 }));

/** Whether cost lines are drawn: the server allows it and the user has not switched it off. */
export const costShown = (s: App2State) => !!s.features?.show_cost && s.showCost;

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useApp2<T>(pick: (s: App2State) => T): T {
  return useSyncExternalStore(subscribe, () => pick(state));
}

/** Tests: back to the start. */
export const resetApp2 = () => {
  state = { ...INITIAL };
  for (const l of listeners) l();
};
