// One conversation: sending messages as jobs, polling their events, resuming after a reload, and what to do when
// polling has to stop (frontend-contract 3.2-3.3, 4.5, 11).
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ApiError, SessionExpired, type Schemas } from "../api/client";
import { pollJob, sendMessage } from "../api/jobs";
import { draft, loadAll, newConversation, newTurn, upsert, type Conversation, type Turn } from "./conversations";

const active = (t: Turn) => t.status === "sending" || ((t.status === "queued" || t.status === "running") && !t.end);

export function useConversation(id: string) {
  const navigate = useNavigate();
  const [conv, setConv] = useState<Conversation>(
    () => loadAll().find((c) => c.id === id) ?? { ...newConversation(), id },
  );
  const polls = useRef(new Map<string, AbortController>());

  const update = useCallback((fn: (c: Conversation) => Conversation) => {
    setConv((prev) => {
      const next = { ...fn(prev), updated_at: new Date().toISOString() };
      upsert(next);
      return next;
    });
  }, []);

  const patchTurn = useCallback(
    (cmid: string, fn: (t: Turn) => Partial<Turn>) =>
      update((c) => ({ ...c, turns: c.turns.map((t) => (t.client_msg_id === cmid ? { ...t, ...fn(t) } : t)) })),
    [update],
  );

  /** The session is gone: sign in again and come back to this page; the search box's text is kept as the draft. */
  const toSignIn = useCallback(
    () => navigate("/try", { state: { next: location.pathname + location.search } }),
    [navigate],
  );

  const poll = useCallback(
    (cmid: string, jobId: string, after: number) => {
      polls.current.get(cmid)?.abort();
      const ctrl = new AbortController();
      polls.current.set(cmid, ctrl);
      pollJob(
        jobId,
        after,
        (job) =>
          patchTurn(cmid, (t) => {
            const fresh = job.events.filter((e) => e.seq > t.last_seq);
            return {
              status: job.status,
              last_seq: Math.max(t.last_seq, job.last_seq),
              events: fresh.length ? [...t.events, ...fresh] : t.events,
            };
          }),
        ctrl.signal,
      )
        .then((end) => {
          if (end === "session") toSignIn();
          else if (end !== "done" && end !== "failed" && end !== "stopped") patchTurn(cmid, () => ({ end }));
        })
        .catch(() => patchTurn(cmid, () => ({ end: "network" })))
        .finally(() => polls.current.get(cmid) === ctrl && polls.current.delete(cmid));
    },
    [patchTurn, toSignIn],
  );

  const deliver = useCallback(
    (turn: Turn) => {
      const cmid = turn.client_msg_id;
      const body = { text: turn.text, conversation_id: conv.id, client_msg_id: cmid };
      sendMessage(turn.options ? { ...body, options: turn.options } : body).then(
        (job) => {
          patchTurn(cmid, () => ({ job_id: job.job_id, status: job.status }));
          poll(cmid, job.job_id, turn.last_seq);
        },
        (e: unknown) => {
          if (e instanceof SessionExpired) {
            // Never accepted: take the message back into the composer for after the sign-in.
            update((c) => ({ ...c, turns: c.turns.filter((t) => t.client_msg_id !== cmid) }));
            draft.set(turn.text);
            toSignIn();
          } else if (e instanceof ApiError) {
            const send_error = { code: e.code, message: e.message, retry_after_s: e.retryAfterS, details: e.details };
            patchTurn(cmid, () => ({ status: "unsent", send_error, refused_at: Date.now() }));
          } else patchTurn(cmid, () => ({ status: "unsent", end: "network" }));
        },
      );
    },
    [conv.id, patchTurn, poll, toSignIn, update],
  );

  const send = useCallback(
    (text: string, options?: Schemas["JobCreate"]["options"]) => {
      const turn = { ...newTurn(text.trim()), ...(options ? { options } : {}) };
      if (!turn.text) return;
      update((c) => ({ ...c, title: c.turns.length ? c.title : turn.text.slice(0, 60), turns: [...c.turns, turn] }));
      draft.set("");
      deliver(turn);
    },
    [update, deliver],
  );

  /** A finished search stored without its events (see compact): fetch them again, once. */
  const refetch = useCallback(
    (cmid: string) => {
      const t = conv.turns.find((x) => x.client_msg_id === cmid);
      if (t?.job_id && !t.events.length && !polls.current.has(cmid)) poll(cmid, t.job_id, 0);
    },
    [conv.turns, poll],
  );

  /** Stop waiting for a job (it may still finish on the server; Keep waiting picks it up again). */
  const stop = useCallback(
    (cmid: string) => {
      polls.current.get(cmid)?.abort();
      polls.current.delete(cmid);
      patchTurn(cmid, () => ({ end: "stopped" }));
    },
    [patchTurn],
  );

  /** After a timeout, a network failure or a refused send: carry on with the same job, or send it again. */
  const resume = useCallback(
    (cmid: string) => {
      const t = conv.turns.find((x) => x.client_msg_id === cmid);
      if (!t) return;
      if (t.job_id) {
        patchTurn(cmid, () => ({ end: null }));
        poll(cmid, t.job_id, t.last_seq);
      } else {
        patchTurn(cmid, () => ({ status: "sending", send_error: null, refused_at: null, end: null }));
        deliver(t);
      }
    },
    [conv.turns, patchTurn, poll, deliver],
  );

  // Jobs that were still running when the page was left: pick them up where they were. A message left while it was
  // being sent goes again; the same client_msg_id returns the same job if it had arrived.
  useEffect(() => {
    for (const t of conv.turns)
      if (t.job_id && (t.status === "queued" || t.status === "running") && !t.end)
        poll(t.client_msg_id, t.job_id, t.last_seq);
      else if (!t.job_id && t.status === "sending") deliver(t);
    const current = polls.current;
    return () => {
      for (const c of current.values()) c.abort();
      current.clear();
    };
    // Only when the conversation changes: polls started later are tracked in `polls`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conv.id]);

  return { conv, send, resume, stop, refetch, busy: conv.turns.some(active) };
}
