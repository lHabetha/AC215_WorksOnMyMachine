// The user's own Yes / No on a result. A search's labels are Haiku's scores plus these marks (a mark beats Haiku's
// label; LR counts it double). Marked here at once (optimistic), saved with PUT /searches/{id}/places/{id}/mark, and
// read back from GET /chats/{id} (the searches' labels with source "user"), so they survive a reload.
import { useEffect } from "react";
import { getChat, type ChatDetail } from "../api/client";
import { getApp2, setApp2, useApp2 } from "./store";

export type Mark = "yes" | "no";
/** search id -> place id -> mark */
export type Marks = Record<string, Record<string, Mark>>;

/** The user's marks in a chat's detail: the latest user label of each place, sure_yes = yes, sure_no = no. */
export function marksOf(detail: Pick<ChatDetail, "searches">): Marks {
  const out: Marks = {};
  for (const s of detail.searches) {
    const labels = (s.labels ?? []).filter((l) => l.source === "user");
    labels.sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
    const m: Record<string, Mark> = {};
    for (const l of labels) {
      if (l.label === "sure_yes" || l.label === "likely_yes") m[l.place_id] = "yes";
      else if (l.label === "sure_no" || l.label === "likely_no") m[l.place_id] = "no";
      else delete m[l.place_id]; // a cleared mark
    }
    out[s.search.id] = m;
  }
  return out;
}

/** The marks with one place's mark set (or cleared with null). */
export function withMark(marks: Marks, searchId: string, placeId: string, mark: Mark | null): Marks {
  const m = { ...marks[searchId] };
  if (mark) m[placeId] = mark;
  else delete m[placeId];
  return { ...marks, [searchId]: m };
}

/** PUT the mark; "clear" takes it away. */
export async function putMark(searchId: string, placeId: string, mark: Mark | null): Promise<void> {
  const url = `/api/v1/searches/${encodeURIComponent(searchId)}/places/${encodeURIComponent(placeId)}/mark`;
  const r = await fetch(url, {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Earthgrep-Client": "web/1" },
    body: JSON.stringify({ mark: mark ?? "clear" }),
  });
  if (!r.ok) throw new Error(`The server answered ${r.status}.`);
}

/** Marks a place at once and saves it; a failed save puts the old mark back and says so. */
export async function markPlace(searchId: string, placeId: string, mark: Mark | null) {
  const before = getApp2().marks[searchId]?.[placeId] ?? null;
  setApp2((s) => ({ marks: withMark(s.marks, searchId, placeId, mark), markError: null }));
  try {
    await putMark(searchId, placeId, mark);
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
