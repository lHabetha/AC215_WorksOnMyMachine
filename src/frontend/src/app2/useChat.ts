// One chat of /app2, kept on the server (API 1.3): its turns (a user message and the agent's job, with the job's
// events), sending a message with the active search, polling the running job, and Stop. A new chat gets its id here;
// POST /jobs creates it on the server.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, cancelJob, getChat, SessionExpired, type ChatMessage, type JobEvent } from "../api/client";
import { pollJob, sendMessage, TIMING, type PollEnd } from "../api/jobs";
import { foldTurn, type JobEvent as TurnEvent, type TurnView } from "./turn";

export interface Turn {
  key: string; // the user message's client_msg_id (or the server message id)
  text: string;
  jobId: string | null;
  events: JobEvent[];
  sending: boolean;
  end: PollEnd | null; // why polling stopped
  error: string | null; // a send that failed
  agent: ChatMessage | null; // the server's agent message: the fallback when the job's events have expired
}

// A v2 message may run 20 min (G7); poll a little longer before giving up.
const V2_TIMING = { ...TIMING, giveUpMs: 22 * 60_000 };
const searchesIn = (t: Turn) => t.events.filter((e) => e.type === "searches");

/** The turns of the messages a chat already has: user and agent messages paired by job. */
export function turnsOf(messages: ChatMessage[]): Turn[] {
  const agents = new Map(messages.filter((m) => m.role === "agent" && m.job_id).map((m) => [m.job_id!, m]));
  return messages
    .filter((m) => m.role === "user")
    .map((m) => ({
      key: m.id,
      text: m.text,
      jobId: m.job_id ?? null,
      events: [],
      sending: false,
      end: null,
      error: null,
      agent: (m.job_id && agents.get(m.job_id)) || null,
    }));
}

/** The turn the map and the results show by default: the latest one that has a round (shown, or coming in). */
export function shownTurnKey(turns: Turn[]): string | null {
  return turns.findLast((t) => t.events.some((e) => e.type === "round"))?.key ?? null;
}

/** That turn (or the one with `key`), folded. */
export function shownView(turns: Turn[], key: string | null = shownTurnKey(turns)): TurnView | null {
  const t = key ? turns.find((x) => x.key === key) : undefined;
  return t ? foldTurn(t.events as TurnEvent[]) : null;
}

export function useChat(
  chatId: string | null,
  { onCreated, onSessionLost }: { onCreated: (id: string) => void; onSessionLost: () => void },
) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loading, setLoading] = useState(!!chatId);
  const [missing, setMissing] = useState(false);
  const [picked, setPicked] = useState<string | null>(null); // a search the user clicked
  const [serverActive, setServerActive] = useState<string | null>(null);
  const own = useRef<string | null>(null); // the chat this page created: no reload when the URL catches up
  const polls = useRef(new Map<string, AbortController>());
  const cb = useRef({ onCreated, onSessionLost });
  useEffect(() => {
    cb.current = { onCreated, onSessionLost };
  });

  const patch = useCallback(
    (key: string, f: (t: Turn) => Partial<Turn>) =>
      setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, ...f(t) } : t))),
    [],
  );

  const poll = useCallback(
    (key: string, jobId: string) => {
      polls.current.get(key)?.abort();
      const ctrl = new AbortController();
      polls.current.set(key, ctrl);
      let seen = 0;
      pollJob(
        jobId,
        0,
        (job) => {
          const fresh = job.events.filter((e) => e.seq > seen);
          seen = job.last_seq;
          if (fresh.length) patch(key, (t) => ({ events: [...t.events, ...fresh] }));
        },
        ctrl.signal,
        { timing: V2_TIMING },
      )
        .then((end) => {
          if (end === "session") cb.current.onSessionLost();
          if (end !== "stopped") patch(key, () => ({ end }));
        })
        .catch(() => patch(key, () => ({ end: "network" })));
    },
    [patch],
  );

  // Open a chat: its messages, then each job's events (finished jobs answer once; a running one keeps polling).
  useEffect(() => {
    if (chatId && chatId === own.current) return; // the URL caught up with the chat this page just created
    own.current = null;
    for (const c of polls.current.values()) c.abort();
    polls.current.clear();
    setTurns([]);
    setMissing(false);
    setPicked(null);
    setServerActive(null);
    setLoading(!!chatId);
    if (!chatId) return; // a new chat
    const ctrl = new AbortController();
    getChat(chatId, ctrl.signal)
      .then((d) => {
        const ts = turnsOf(d.messages);
        setTurns(ts);
        setServerActive(d.chat.active_search_id ?? null);
        for (const t of ts) if (t.jobId) poll(t.key, t.jobId);
      })
      .catch((e: unknown) => {
        if (e instanceof SessionExpired) cb.current.onSessionLost();
        else if (e instanceof ApiError && e.status === 404) setMissing(true);
      })
      .finally(() => !ctrl.signal.aborted && setLoading(false));
    return () => ctrl.abort();
  }, [chatId, poll]);
  useEffect(() => {
    const all = polls.current;
    return () => all.forEach((c) => c.abort());
  }, []);

  // The active search: the one the user clicked, else the last one a turn worked on, else the chat's.
  const lastSearches = turns.flatMap(searchesIn).at(-1)?.data as { active_search_id?: string | null } | undefined;
  const activeSearchId = picked ?? lastSearches?.active_search_id ?? serverActive;
  const running = turns.find((t) => t.sending || (t.jobId && t.end === null && !t.error));

  const send = useCallback(
    (text: string) => {
      const id = chatId ?? own.current ?? crypto.randomUUID();
      const key = crypto.randomUUID();
      const turn: Turn = { key, text, jobId: null, events: [], sending: true, end: null, error: null, agent: null };
      setTurns((ts) => [...ts, turn]);
      setPicked(null);
      sendMessage({
        text,
        conversation_id: id,
        client_msg_id: key,
        options: activeSearchId ? { search_id: activeSearchId } : null,
      })
        .then((job) => {
          patch(key, () => ({ jobId: job.job_id, sending: false }));
          if (!chatId) {
            own.current = id;
            cb.current.onCreated(id);
          }
          poll(key, job.job_id);
        })
        .catch((e: unknown) => {
          if (e instanceof SessionExpired) cb.current.onSessionLost();
          const msg = e instanceof ApiError ? e.message : "The message did not reach Earthgrep. Check the connection.";
          patch(key, () => ({ sending: false, error: msg }));
        });
    },
    [chatId, activeSearchId, patch, poll],
  );

  /** Stop: the agent finishes its current step, then ends with "cancelled"; polling picks that up. */
  const stop = useCallback(() => {
    if (running?.jobId) void cancelJob(running.jobId).catch(() => undefined);
  }, [running]);

  return { turns, loading, missing, busy: !!running, send, stop, activeSearchId, pickSearch: setPicked };
}
