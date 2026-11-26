// One chat of /app2, kept on the server (API 1.3): its turns (a user message and the agent's job, with the job's
// events), sending a message with the active search, polling the running job, and Stop. A new chat gets its id here;
// POST /jobs creates it on the server.
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  cancelJob,
  getChat,
  replayJob,
  SessionExpired,
  type AgentName,
  type ChatMessage,
  type JobEvent,
} from "../api/client";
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
  lastAt: number; // ms: when it was sent or last got an event (a long silence shows "taking longer than usual")
  retried?: boolean; // the user sent it again (Retry); this one is over
  replay?: Replay; // "Show results again" on an old answer
}

/** Loading an old answer's results again: waiting for them, done but nothing was saved, or it failed. */
export type Replay = "loading" | "empty" | "failed";

/** An answer older than 24 h: the server rebuilt only its text and area (status detail "history"), the results can
 * be loaded again (POST /jobs/{id}/replay). */
export const isHistory = (t: Turn) =>
  t.events.some((e) => e.type === "status" && (e.data as { detail?: string } | null)?.detail === "history");

/** A turn still waiting for the agent: sending, or polling a job that has not ended (or sent its final). Stop, an
 * end of polling or a final event make it idle, which re-enables the composer and stops the status words. */
export function isRunning(t: Turn): boolean {
  if (t.error || t.end !== null) return false;
  return t.sending || (!!t.jobId && !t.events.some((e) => e.type === "final"));
}

/** How long a running turn may stay silent before the app offers a retry. */
export const STALL_MS = 45_000;
export const isStalled = (t: Turn, now: number) => isRunning(t) && now - t.lastAt > STALL_MS;

/** POST /jobs/{id}/cancel, never in the way: resolves within `ms` whatever happens (404, 500, network, no answer). */
export function cancelQuietly(cancel: (jobId: string) => Promise<unknown>, jobId: string, ms = 3000): Promise<boolean> {
  return new Promise((resolve) => {
    const t = setTimeout(() => resolve(false), ms);
    cancel(jobId).then(
      () => (clearTimeout(t), resolve(true)),
      () => (clearTimeout(t), resolve(false)),
    );
  });
}

// A v2 message may run 20 min (G7); poll a little longer before giving up.
const V2_TIMING = { ...TIMING, giveUpMs: 22 * 60_000 };

/** A search the user clicked (a result, on the map, "Show on the map"): the next message is about it, and only that
 * one. Without a click the agent routes the message itself (new search, follow-up, or a question back). */
export interface Pick {
  id: string;
  handle: string | null; // "s1"
  title: string | null;
}

/** The send options for the next message: the click's search once, then nothing (the pick is used up). */
export function takePick(pick: { current: Pick | null }): { search_id: string } | null {
  const p = pick.current;
  pick.current = null;
  return p ? { search_id: p.id } : null;
}

/** The handle and title of a search, from the searches events the chat has seen. */
export function describeSearch(turns: Turn[], id: string): Pick {
  for (const t of [...turns].reverse())
    for (const e of t.events)
      if (e.type === "searches") {
        const s = (e.data as { searches?: { id: string; handle: string; title: string }[] }).searches?.find(
          (x) => x.id === id,
        );
        if (s) return { id, handle: s.handle, title: s.title };
      }
  return { id, handle: null, title: null };
}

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
      lastAt: Date.now(),
    }));
}

/** Something for the map: a round, or a scope with an outline (drawn as soon as set_scope answers). */
const hasMapContent = (t: Turn) =>
  t.events.some(
    (e) => e.type === "round" || (e.type === "scope" && !!(e.data as { scope?: { polygon?: unknown } }).scope?.polygon),
  );

/** The turn the map and the results show by default: the latest with a round (shown, or coming in) or an outline. */
export function shownTurnKey(turns: Turn[]): string | null {
  return turns.findLast(hasMapContent)?.key ?? null;
}

/** A turn that ended without opening a search of its own (a file, a reply about the results): the earlier results stay
 * on the map. A question back to the user keeps them cleared, since the answer usually starts a new search. */
const endedOnEarlierResults = (t: Turn) =>
  t.events.some((e) => e.type === "final" && (e.data as { kind?: string }).kind !== "question");

/** The turn the map and results show: the clicked one; else nothing while a just-sent turn (`cleared`) has neither a
 * round nor an outline yet (unless it ended without one, see above); else the latest that has one. */
export function shownKeyFor(turns: Turn[], picked: string | null, cleared: string | null): string | null {
  if (picked) return picked;
  const sent = cleared ? turns.find((t) => t.key === cleared) : undefined;
  const waiting = cleared && !(sent && (hasMapContent(sent) || endedOnEarlierResults(sent)));
  return waiting ? null : shownTurnKey(turns);
}

/** That turn (or the one with `key`), folded. */
export function shownView(turns: Turn[], key: string | null = shownTurnKey(turns)): TurnView | null {
  const t = key ? turns.find((x) => x.key === key) : undefined;
  return t ? foldTurn(t.events as TurnEvent[]) : null;
}

const AGENT_KEY = "eg.agent"; // the agent picked for new chats, per browser (a convenience; the chat keeps its own)

function rememberedAgent(): AgentName {
  try {
    return localStorage.getItem(AGENT_KEY) === "massachusetts" ? "massachusetts" : "default";
  } catch {
    return "default";
  }
}

export function useChat(
  chatId: string | null,
  { onCreated, onSessionLost }: { onCreated: (id: string) => void; onSessionLost: () => void },
) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loading, setLoading] = useState(!!chatId);
  const [missing, setMissing] = useState(false);
  const [picked, setPickedState] = useState<Pick | null>(null); // shown as a chip in the composer
  const [newAgent, setNewAgent] = useState<AgentName>(rememberedAgent); // the picker's choice for a new chat
  const [loadedAgent, setLoadedAgent] = useState<{ id: string; agent: AgentName } | null>(null); // an opened chat's
  const agent = loadedAgent && loadedAgent.id === chatId ? loadedAgent.agent : newAgent;
  const pickRef = useRef<Pick | null>(null); // what the next send takes
  const setPicked = useCallback((p: Pick | null) => {
    pickRef.current = p;
    setPickedState(p);
  }, []);
  const turnsRef = useRef(turns);
  useEffect(() => {
    turnsRef.current = turns;
  });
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
          if (fresh.length) patch(key, (t) => ({ events: [...t.events, ...fresh], lastAt: Date.now() }));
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
    setLoading(!!chatId);
    if (!chatId) return; // a new chat
    const ctrl = new AbortController();
    getChat(chatId, ctrl.signal)
      .then((d) => {
        const ts = turnsOf(d.messages);
        setTurns(ts);
        setLoadedAgent({ id: chatId, agent: d.chat.agent ?? "default" });
        for (const t of ts) if (t.jobId) poll(t.key, t.jobId);
      })
      .catch((e: unknown) => {
        if (e instanceof SessionExpired) cb.current.onSessionLost();
        else if (e instanceof ApiError && e.status === 404) setMissing(true);
      })
      .finally(() => !ctrl.signal.aborted && setLoading(false));
    return () => ctrl.abort();
  }, [chatId, poll, setPicked]);
  useEffect(() => {
    const all = polls.current;
    return () => all.forEach((c) => c.abort());
  }, []);

  const running = turns.find(isRunning);
  const stopped = useRef(new Set<string>()); // turns ended locally: a late answer to their POST /jobs is ignored

  const send = useCallback(
    (text: string) => {
      const id = chatId ?? own.current ?? crypto.randomUUID();
      const key = crypto.randomUUID();
      const turn: Turn = {
        key,
        text,
        jobId: null,
        events: [],
        sending: true,
        end: null,
        error: null,
        agent: null,
        lastAt: Date.now(),
      };
      setTurns((ts) => [...ts, turn]);
      const options = takePick(pickRef); // a click counts for this message only
      setPickedState(null);
      sendMessage({ text, conversation_id: id, client_msg_id: key, options, agent })
        .then((job) => {
          if (stopped.current.has(key)) {
            void cancelQuietly(cancelJob, job.job_id); // stopped before the job was made: stop it there too
            return;
          }
          patch(key, () => ({ jobId: job.job_id, sending: false, lastAt: Date.now() }));
          if (!chatId) {
            own.current = id;
            cb.current.onCreated(id);
          }
          poll(key, job.job_id);
        })
        .catch((e: unknown) => {
          if (stopped.current.has(key)) return;
          if (e instanceof SessionExpired) cb.current.onSessionLost();
          const msg = e instanceof ApiError ? e.message : "The message did not reach Earthgrep. Check the connection.";
          patch(key, () => ({ sending: false, error: msg }));
        });
    },
    [chatId, patch, poll, agent],
  );

  /** Pick the agent of a new chat (a chat with messages keeps its own). */
  const chooseAgent = useCallback((a: AgentName) => {
    setNewAgent(a);
    try {
      localStorage.setItem(AGENT_KEY, a);
    } catch {
      // private window or blocked storage: the pick holds for this page only
    }
  }, []);

  /** End a turn here at once: no more polling, the composer is free again. The server is asked to cancel the job, and
   * whatever it answers (or if it never does) does not matter to the app. */
  const endHere = useCallback(
    (t: Turn, extra: Partial<Turn> = {}) => {
      stopped.current.add(t.key);
      polls.current.get(t.key)?.abort();
      polls.current.delete(t.key);
      patch(t.key, () => ({ sending: false, end: "cancelled", ...extra }));
      if (t.jobId) void cancelQuietly(cancelJob, t.jobId);
    },
    [patch],
  );

  /** Stop: always back to idle at once (the agent, if it is still there, finishes its current step and stops). */
  const stop = useCallback(() => {
    if (running) endHere(running);
  }, [running, endHere]);

  /** Retry: give up on this turn (it stalled, lost its connection or failed) and send the same message again. */
  const retry = useCallback(
    (key: string) => {
      const t = turnsRef.current.find((x) => x.key === key);
      if (!t) return;
      if (isRunning(t)) endHere(t, { retried: true });
      else patch(key, () => ({ retried: true }));
      send(t.text);
    },
    [endHere, patch, send],
  );

  /** "Show results again": an old answer's round, list, labels and fresh images, from the saved chat (a replay job,
   * ~1 s for the list, up to ~20 s for every image). Its events replace the turn's once the answer is back, so the
   * text never blinks; the images fill in as they come. */
  const reload = useCallback(
    (key: string) => {
      const t = turnsRef.current.find((x) => x.key === key);
      if (!t?.jobId || t.replay === "loading") return;
      patch(key, () => ({ replay: "loading" }));
      const ctrl = new AbortController();
      let buf: JobEvent[] = [];
      let seen = 0;
      const failed = () => patch(key, () => ({ replay: "failed" }));
      replayJob(t.jobId)
        .then((job) => {
          polls.current.get(key)?.abort();
          polls.current.set(key, ctrl);
          return pollJob(
            job.job_id,
            0,
            (j) => {
              buf = [...buf, ...j.events.filter((e) => e.seq > seen)];
              seen = j.last_seq;
              if (buf.some((e) => e.type === "final")) patch(key, () => ({ events: buf, lastAt: Date.now() }));
            },
            ctrl.signal,
          );
        })
        .then((end) => {
          if (end === "session") cb.current.onSessionLost();
          if (end === "stopped") return;
          const ok = end === "done" && buf.some((e) => e.type === "final");
          if (!ok) return failed();
          patch(key, () => ({ events: buf, replay: buf.some((e) => e.type === "round") ? undefined : "empty" }));
        })
        .catch((e: unknown) => {
          if (e instanceof SessionExpired) cb.current.onSessionLost();
          failed();
        });
    },
    [patch],
  );

  /** A real click on a search (a result row, a place on the map, "Show on the map"); null removes it. */
  const pickSearch = useCallback(
    (id: string | null) => setPicked(id ? describeSearch(turnsRef.current, id) : null),
    [setPicked],
  );
  const agentLocked = turns.length > 0 || loading;
  return {
    turns,
    loading,
    missing,
    busy: !!running,
    send,
    stop,
    retry,
    reload,
    picked,
    pickSearch,
    agent,
    agentLocked,
    chooseAgent,
  };
}
