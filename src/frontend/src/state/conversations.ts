// Conversations live in this browser only (localStorage "eg.conversations.v1", frontend-contract 3.3). Every access
// is guarded: without storage (private mode, blocked, full) the app still works, it just forgets on reload.
import type { ErrorBody, JobEvent, JobStatus, Schemas } from "../api/client";

type JobOptions = NonNullable<Schemas["JobCreate"]["options"]>;
import type { PollEnd } from "../api/jobs";

export interface Turn {
  client_msg_id: string;
  text: string;
  job_id: string | null;
  status: JobStatus | "sending" | "unsent";
  last_seq: number;
  events: JobEvent[];
  end: PollEnd | null; // why polling stopped, when the user has to act (timeout, network, expired)
  send_error: ErrorBody | null; // POST /jobs was refused (422, 429, 503)
  refused_at: number | null; // when (ms), so a 429's retry_after_s counts down from there
  options?: JobOptions; // sent with the message (more places, other regions)
}

export interface Conversation {
  id: string;
  title: string;
  updated_at: string;
  turns: Turn[];
}

const STORAGE = "eg.conversations.v1";
const DRAFT = "eg.draft.v1";
const KEEP = 20; // conversations kept; the oldest go first, also when storage is full
const FULL = 4; // searches per conversation stored with their events; older ones are fetched again when shown

function storage(): Storage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

export function loadAll(s: Storage | null = storage()): Conversation[] {
  try {
    const raw = s?.getItem(STORAGE);
    const list = raw ? (JSON.parse(raw) as Conversation[]) : [];
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}

/** A search for all of a kind can carry a thousand sites, so only the last FULL searches of a conversation keep
 * their events in storage; the others keep their question and job and are fetched again when shown (the server keeps
 * a job's events for 24 hours). */
export function compact(c: Conversation): Conversation {
  const first = c.turns.length - FULL;
  return { ...c, turns: c.turns.map((t, i) => (i < first && t.job_id ? { ...t, events: [], last_seq: 0 } : t)) };
}

export function saveAll(list: Conversation[], s: Storage | null = storage()): void {
  let keep = list
    .filter((c) => c.turns.length)
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
    .slice(0, KEEP)
    .map(compact);
  for (;;) {
    try {
      s?.setItem(STORAGE, JSON.stringify(keep));
      return;
    } catch {
      if (!keep.length) return;
      keep = keep.slice(0, -1); // full: drop the oldest and try again
    }
  }
}

export function upsert(c: Conversation, s: Storage | null = storage()): void {
  saveAll([c, ...loadAll(s).filter((x) => x.id !== c.id)], s);
}

export function newConversation(): Conversation {
  return { id: crypto.randomUUID(), title: "New chat", updated_at: new Date().toISOString(), turns: [] };
}

export function newTurn(text: string): Turn {
  return {
    client_msg_id: crypto.randomUUID(),
    text,
    job_id: null,
    status: "sending",
    last_seq: 0,
    events: [],
    end: null,
    send_error: null,
    refused_at: null,
  };
}

const CURRENT = "eg.current.v1";

/** This browser's conversation: every search goes into it, so the past ones stay at hand. */
export function currentId(s: Storage | null = storage()): string {
  try {
    const known = s?.getItem(CURRENT);
    if (known) return known;
    const id = crypto.randomUUID();
    s?.setItem(CURRENT, id);
    return id;
  } catch {
    return crypto.randomUUID();
  }
}

/** The typed draft survives a trip to /try (session expired) and reloads. */
export const draft = {
  get(s: Storage | null = storage()): string {
    try {
      return s?.getItem(DRAFT) ?? "";
    } catch {
      return "";
    }
  },
  set(text: string, s: Storage | null = storage()): void {
    try {
      if (text) s?.setItem(DRAFT, text);
      else s?.removeItem(DRAFT);
    } catch {
      // no storage: the draft lives in memory only
    }
  },
};
