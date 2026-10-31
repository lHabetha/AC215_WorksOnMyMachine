// /app2's pane widths (03-long-version "The app"): chats | chat | map | results. Pure functions, so they are
// unit-tested; Shell.tsx draws them. The user's widths and folds are kept in localStorage; what is drawn is that
// layout fitted to the window, so the map always keeps at least MAP_MIN px.

export type PaneId = "chats" | "chat" | "results";
export interface PaneSpec {
  def: number;
  min: number;
  max: number;
  rail: number; // width when folded; 0 = does not fold
}

export const PANES: Record<PaneId, PaneSpec> = {
  chats: { def: 260, min: 200, max: 400, rail: 52 },
  chat: { def: 420, min: 360, max: 720, rail: 0 },
  results: { def: 320, min: 280, max: 520, rail: 44 },
};
export const MAP_MIN = 400;
export const CHATS_OPEN_FROM = 1400; // narrower laptops start with the chats folded
export const PHONE_BELOW = 768; // bottom tabs: Chat, Map, Results

export interface Layout {
  chats: number;
  chat: number;
  results: number;
  chatsOpen: boolean;
  resultsOpen: boolean;
}

const clamp = (v: number, lo: number, hi: number) => Math.round(Math.max(lo, Math.min(hi, v)));

export function initialLayout(viewport: number): Layout {
  return {
    chats: PANES.chats.def,
    chat: PANES.chat.def,
    results: PANES.results.def,
    chatsOpen: viewport >= CHATS_OPEN_FROM,
    resultsOpen: false, // the map gets the room; the rail opens the results
  };
}

/** Width a pane takes on screen (its rail when folded). */
export function shown(l: Layout, id: PaneId): number {
  if (id === "chats") return l.chatsOpen ? l.chats : PANES.chats.rail;
  if (id === "results") return l.resultsOpen ? l.results : PANES.results.rail;
  return l.chat;
}

export const mapWidth = (l: Layout, viewport: number) =>
  viewport - shown(l, "chats") - shown(l, "chat") - shown(l, "results");

/** The layout as drawn in this window: panes shrink to their minimum (results, then chat, then chats), then the chats
 * and then the results fold, until the map has MAP_MIN px. The saved layout is not changed. */
export function fit(saved: Layout, viewport: number): Layout {
  const l = { ...saved };
  const order: PaneId[] = ["results", "chat", "chats"];
  for (const id of order) {
    const short = MAP_MIN - mapWidth(l, viewport);
    if (short <= 0) return l;
    const open = id === "chats" ? l.chatsOpen : id === "results" ? l.resultsOpen : true;
    if (open) l[id] = Math.max(PANES[id].min, l[id] - short);
  }
  if (mapWidth(l, viewport) < MAP_MIN) l.chatsOpen = false;
  if (mapWidth(l, viewport) < MAP_MIN) l.resultsOpen = false;
  return l;
}

/** The layout as drawn while the chat is closed ("See all"): no chat column, the chats sidebar always open (it holds
 * the way back); the results give way first in a narrow window. The saved layout is not changed. */
export function fitClosed(saved: Layout, viewport: number): Layout {
  const l = { ...saved, chat: 0, chatsOpen: true };
  for (const id of ["results", "chats"] as const) {
    const short = MAP_MIN - mapWidth(l, viewport);
    if (short > 0 && (id === "chats" || l.resultsOpen)) l[id] = Math.max(PANES[id].min, l[id] - short);
  }
  if (mapWidth(l, viewport) < MAP_MIN) l.resultsOpen = false;
  return l;
}

/** A pane dragged to `width`: within its min and max, and never so wide that the map drops under MAP_MIN. */
export function resize(l: Layout, id: PaneId, width: number, viewport: number): Layout {
  const others = mapWidth(l, viewport) + shown(l, id) - MAP_MIN; // room this pane may take
  const hi = Math.max(PANES[id].min, Math.min(PANES[id].max, others));
  return { ...l, [id]: clamp(width, PANES[id].min, hi) };
}

export function toggle(l: Layout, id: "chats" | "results", open?: boolean): Layout {
  return id === "chats" ? { ...l, chatsOpen: open ?? !l.chatsOpen } : { ...l, resultsOpen: open ?? !l.resultsOpen };
}

const KEY = "eg.app2.layout.v2"; // v2: results start folded, also for browsers that saved the old default

/** The saved layout, checked; a missing or broken one gives the default for this window. */
export function loadLayout(viewport: number, storage: Pick<Storage, "getItem"> | null = safeStorage()): Layout {
  const base = initialLayout(viewport);
  try {
    const raw = JSON.parse(storage?.getItem(KEY) ?? "null") as Partial<Layout> | null;
    if (!raw || typeof raw !== "object") return base;
    const num = (id: PaneId) =>
      typeof raw[id] === "number" && Number.isFinite(raw[id]) ? clamp(raw[id], PANES[id].min, PANES[id].max) : base[id];
    return {
      chats: num("chats"),
      chat: num("chat"),
      results: num("results"),
      chatsOpen: typeof raw.chatsOpen === "boolean" ? raw.chatsOpen : base.chatsOpen,
      resultsOpen: typeof raw.resultsOpen === "boolean" ? raw.resultsOpen : base.resultsOpen,
    };
  } catch {
    return base;
  }
}

export function saveLayout(l: Layout, storage: Pick<Storage, "setItem"> | null = safeStorage()) {
  try {
    storage?.setItem(KEY, JSON.stringify(l));
  } catch {
    // private mode or full: the layout lasts for this page only
  }
}

function safeStorage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}
