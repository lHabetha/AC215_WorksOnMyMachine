// The user's own Yes / No on a result. A search's labels are Haiku's scores plus these marks (a mark beats Haiku's
// label; LR counts it double). Marked here at once (optimistic), saved with PUT /searches/{id}/places/{id}/mark
// (API 1.3.2, which answers with the place's tier after the mark), and read back from GET /chats/{id}
// (SearchDetail.marks), so they survive a reload.
import { useEffect } from "react";
import { getChat, markPlace as putMark, type ChatDetail, type PlaceMark } from "../api/client";
import { getApp2, setApp2, useApp2 } from "./store";
import type { Tier } from "./turn";

export type Mark = "yes" | "no";
/** A marked place: the mark and the tier it now has (a mark beats Haiku's label). */
export interface Marked {
  mark: Mark;
  tier: Tier;
}
/** search id -> place id -> mark */
export type Marks = Record<string, Record<string, Marked>>;

const marked = (m: PlaceMark): Marked | null => (m.mark ? { mark: m.mark, tier: m.tier } : null);

/** The user's marks in a chat's detail (SearchDetail.marks). */
export function marksOf(detail: Pick<ChatDetail, "searches">): Marks {
  const out: Marks = {};
  for (const s of detail.searches) {
    const m: Record<string, Marked> = {};
    for (const pm of s.marks ?? []) {
      const x = marked(pm);
      if (x) m[pm.place_id] = x;
    }
    out[s.search.id] = m;
  }
  return out;
}

/** The marks with one place's mark set (or cleared with null). */
export function withMark(marks: Marks, searchId: string, placeId: string, mark: Marked | null): Marks {
  const m = { ...marks[searchId] };
  if (mark) m[placeId] = mark;
  else delete m[placeId];
  return { ...marks, [searchId]: m };
}

/** Marks a place at once (its tier guessed until the server answers) and saves it; a failed save puts the old mark
 * back and says so. */
export async function markPlace(searchId: string, placeId: string, mark: Mark | null) {
  const before = getApp2().marks[searchId]?.[placeId] ?? null;
  const guess: Marked | null = mark && { mark, tier: mark === "yes" ? "sure_yes" : "sure_no" };
  setApp2((s) => ({ marks: withMark(s.marks, searchId, placeId, guess), markError: null }));
  try {
    const saved = await putMark(searchId, placeId, mark ?? "clear");
    setApp2((s) => ({ marks: withMark(s.marks, searchId, placeId, marked(saved)) }));
  } catch {
    setApp2((s) => ({
      marks: withMark(s.marks, searchId, placeId, before),
      markError: "Couldn't save your mark. Try again.",
    }));
  }
}

/** Loads the open chat's marks (on opening it, and again when a turn ends). */
export function useMarksLoader(chatId: string | null) {
  const version = useApp2((s) => s.chatsVersion);
  useEffect(() => {
    if (!chatId) {
      setApp2({ marks: {} });
      return;
    }
    const ctrl = new AbortController();
    getChat(chatId, ctrl.signal)
      .then((d) => setApp2((s) => ({ marks: { ...s.marks, ...marksOf(d) } })))
      .catch(() => undefined); // the chat pane reports a chat that can't load
    return () => ctrl.abort();
  }, [chatId, version]);
}
