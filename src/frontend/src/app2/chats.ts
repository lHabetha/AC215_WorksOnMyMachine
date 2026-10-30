// The chats sidebar without the DOM: chats grouped by date like ChatGPT (Today, Yesterday, Previous 7 days, ...),
// newest first. Days are the viewer's local days.
import type { ChatSummary } from "../api/client";

export const CHAT_GROUPS = ["Today", "Yesterday", "Previous 7 days", "Previous 30 days", "Older"] as const;
export type ChatGroup = (typeof CHAT_GROUPS)[number];

const DAY = 86_400_000;
const startOfDay = (ms: number) => {
  const d = new Date(ms);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
};

export function groupOf(updatedAt: string, now = Date.now()): ChatGroup {
  const today = startOfDay(now);
  const t = Date.parse(updatedAt);
  if (t >= today) return "Today";
  if (t >= today - DAY) return "Yesterday";
  if (t >= today - 7 * DAY) return "Previous 7 days";
  if (t >= today - 30 * DAY) return "Previous 30 days";
  return "Older";
}

/** Non-empty groups in order, each newest first. */
export function groupChats(chats: readonly ChatSummary[], now = Date.now()) {
  const sorted = [...chats].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
  return CHAT_GROUPS.map((g) => ({ group: g, chats: sorted.filter((c) => groupOf(c.updated_at, now) === g) })).filter(
    (g) => g.chats.length,
  );
}

/** A title the server takes: trimmed, one line, at most 200 characters (ChatRename); null when nothing is left. */
export function cleanTitle(raw: string): string | null {
  const t = raw.replace(/\s+/g, " ").trim().slice(0, 200);
  return t || null;
}
