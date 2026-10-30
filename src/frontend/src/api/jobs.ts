// Jobs: sending a message and polling its events (frontend-contract 4.3-4.5 and 11). This is the only module that
// knows events arrive by polling, so a later switch to Server-Sent Events changes this file alone.
import { ApiError, NetworkError, SessionExpired, createJob, getJob, type Job } from "./client";

export const TIMING = {
  fastMs: 500, // poll this often for the first fastForMs
  fastForMs: 10_000,
  slowMs: 2_000,
  giveUpMs: 10 * 60_000, // the agent can take minutes: give up only after 10 minutes (contract 11.1)
  hiddenPauseMs: 60_000, // a tab hidden this long stops polling until it is visible again
  retryMs: [1_000, 2_000, 4_000], // backoff after network errors; the next failure ends the poll
};
export type Timing = typeof TIMING;

/** Why polling stopped: the job ended, or the user has to act (sign in, keep waiting, retry). */
export type PollEnd = "done" | "failed" | "cancelled" | "expired" | "timeout" | "session" | "network" | "stopped";

export interface Clock {
  now(): number;
  sleep(ms: number, signal: AbortSignal): Promise<void>;
  hidden(): boolean;
  whenVisible(signal: AbortSignal): Promise<void>;
}

const browserClock: Clock = {
  now: () => Date.now(),
  sleep: (ms, signal) =>
    new Promise((resolve) => {
      const t = setTimeout(resolve, ms);
      signal.addEventListener("abort", () => (clearTimeout(t), resolve()), { once: true });
    }),
  hidden: () => typeof document !== "undefined" && document.hidden,
  whenVisible: (signal) =>
    new Promise((resolve) => {
      const done = () => {
        if (!document.hidden) {
          document.removeEventListener("visibilitychange", done);
          resolve();
        }
      };
      document.addEventListener("visibilitychange", done);
      signal.addEventListener("abort", () => (document.removeEventListener("visibilitychange", done), resolve()), {
        once: true,
      });
    }),
};

/**
 * Poll one job from `after` until it ends or polling has to stop. `onJob` gets every answer (its events are only the
 * new ones). One request at a time; nothing runs after the signal aborts.
 */
export async function pollJob(
  jobId: string,
  after: number,
  onJob: (job: Job) => void,
  signal: AbortSignal,
  { timing = TIMING, clock = browserClock, fetchJob = getJob } = {},
): Promise<PollEnd> {
  const start = clock.now();
  let failures = 0;
  let hiddenSince: number | null = null;
  while (!signal.aborted) {
    if (clock.hidden()) {
      hiddenSince ??= clock.now();
      if (clock.now() - hiddenSince >= timing.hiddenPauseMs) {
        await clock.whenVisible(signal);
        hiddenSince = null;
        continue;
      }
    } else hiddenSince = null;
    try {
      const job = await fetchJob(jobId, after, signal);
      if (signal.aborted) break;
      failures = 0;
      after = job.last_seq;
      onJob(job);
      if (job.status === "done" || job.status === "failed" || job.status === "cancelled") return job.status;
    } catch (e) {
      if (signal.aborted) break;
      if (e instanceof SessionExpired) return "session";
      if (e instanceof ApiError && e.status === 404) return "expired";
      if (!(e instanceof NetworkError) && !(e instanceof ApiError && e.status >= 500)) throw e;
      if (failures >= timing.retryMs.length) return "network";
      await clock.sleep(timing.retryMs[failures++], signal);
      continue;
    }
    const elapsed = clock.now() - start;
    if (elapsed >= timing.giveUpMs) return "timeout";
    await clock.sleep(elapsed < timing.fastForMs ? timing.fastMs : timing.slowMs, signal);
  }
  return "stopped";
}

/**
 * Send a message: the same client_msg_id on every try, so a retry after a timeout returns the same job (contract 4.3).
 * Network errors are retried with backoff; API errors (401, 422, 429, 503) go to the caller.
 */
export async function sendMessage(
  body: Parameters<typeof createJob>[0],
  { retryMs = TIMING.retryMs, clock = browserClock, send = createJob } = {},
) {
  const never = new AbortController().signal;
  for (let attempt = 0; ; attempt++) {
    try {
      return await send(body);
    } catch (e) {
      if (!(e instanceof NetworkError) || attempt >= retryMs.length) throw e;
      await clock.sleep(retryMs[attempt], never);
    }
  }
}
