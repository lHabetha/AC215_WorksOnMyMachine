// Polling (frontend-contract 4.5 and 11.1) with a fake clock: no real time passes.
import { describe, expect, it, vi } from "vitest";
import { ApiError, NetworkError, SessionExpired, type Job } from "./client";
import { pollJob, sendMessage, TIMING, type Clock } from "./jobs";

function fakeClock() {
  const c = {
    t: 0,
    sleeps: [] as number[],
    hiddenNow: false,
    waitedForVisible: 0,
    now: () => c.t,
    sleep: async (ms: number) => {
      c.sleeps.push(ms);
      c.t += ms;
    },
    hidden: () => c.hiddenNow,
    whenVisible: async () => {
      c.waitedForVisible++;
      c.hiddenNow = false;
    },
  };
  return c satisfies Clock;
}

const job = (status: Job["status"], last_seq: number): Job => ({
  job_id: "j1",
  conversation_id: "c1",
  client_msg_id: "m1",
  text: "golf courses in Massachusetts",
  status,
  created_at: "2026-10-20T14:03:11Z",
  updated_at: "2026-10-20T14:03:11Z",
  last_seq,
  events: [],
});

const signal = () => new AbortController().signal;

describe("pollJob", () => {
  it("polls every 500 ms for the first 10 s, then every 2 s, until the job ends", async () => {
    const clock = fakeClock();
    const afters: number[] = [];
    let calls = 0;
    const fetchJob = vi.fn(async (_id: string, after: number) => {
      afters.push(after);
      return ++calls < 30 ? job("running", calls) : job("done", calls);
    });
    const end = await pollJob("j1", 0, () => undefined, signal(), { clock, fetchJob });
    expect(end).toBe("done");
    expect(clock.sleeps.slice(0, 20).every((ms) => ms === TIMING.fastMs)).toBe(true);
    expect(clock.sleeps.slice(20).every((ms) => ms === TIMING.slowMs)).toBe(true);
    expect(afters.slice(0, 3)).toEqual([0, 1, 2]); // each poll asks only for what is new
  });

  it("hands every answer to onJob and stops on failed", async () => {
    const seen: string[] = [];
    const answers = [job("queued", 1), job("running", 2), job("failed", 4)];
    const end = await pollJob("j1", 0, (j) => seen.push(j.status), signal(), {
      clock: fakeClock(),
      fetchJob: async () => answers.shift()!,
    });
    expect(end).toBe("failed");
    expect(seen).toEqual(["queued", "running", "failed"]);
  });

  it("gives up after 10 minutes, so the user can keep waiting", async () => {
    const clock = fakeClock();
    const end = await pollJob("j1", 0, () => undefined, signal(), {
      clock,
      fetchJob: async () => job("running", 1),
    });
    expect(end).toBe("timeout");
    expect(clock.t).toBeGreaterThanOrEqual(TIMING.giveUpMs);
    expect(clock.t).toBeLessThan(TIMING.giveUpMs + TIMING.slowMs + 1);
  });

  it("retries network errors and 5xx with backoff, and stops after the fourth failure in a row", async () => {
    const clock = fakeClock();
    const failures = [new NetworkError("offline"), new ApiError(502, "internal", "bad gateway")];
    let n = 0;
    const end = await pollJob("j1", 0, () => undefined, signal(), {
      clock,
      fetchJob: async () => {
        throw failures[n++ % 2];
      },
    });
    expect(end).toBe("network");
    expect(clock.sleeps).toEqual(TIMING.retryMs);
  });

  it("a success resets the backoff", async () => {
    const clock = fakeClock();
    const script = [
      () => Promise.reject(new NetworkError("x")),
      () => Promise.resolve(job("running", 1)),
      () => Promise.reject(new NetworkError("x")),
      () => Promise.resolve(job("done", 2)),
    ];
    const end = await pollJob("j1", 0, () => undefined, signal(), { clock, fetchJob: () => script.shift()!() });
    expect(end).toBe("done");
    expect(clock.sleeps).toEqual([TIMING.retryMs[0], TIMING.fastMs, TIMING.retryMs[0]]);
  });

  it("maps 404 to expired and a lost session to session", async () => {
    const notFound = async () => {
      throw new ApiError(404, "not_found", "gone");
    };
    const noSession = async () => {
      throw new SessionExpired();
    };
    expect(await pollJob("j1", 0, () => undefined, signal(), { clock: fakeClock(), fetchJob: notFound })).toBe(
      "expired",
    );
    expect(await pollJob("j1", 0, () => undefined, signal(), { clock: fakeClock(), fetchJob: noSession })).toBe(
      "session",
    );
  });

  it("lets other API errors through", async () => {
    const bad = async () => {
      throw new ApiError(422, "validation_error", "bad");
    };
    await expect(pollJob("j1", 0, () => undefined, signal(), { clock: fakeClock(), fetchJob: bad })).rejects.toThrow(
      "bad",
    );
  });

  it("pauses while the tab has been hidden for 60 s and resumes when it is visible", async () => {
    const clock = fakeClock();
    clock.hiddenNow = true;
    let calls = 0;
    const end = await pollJob("j1", 0, () => undefined, signal(), {
      clock,
      fetchJob: async () => (++calls < 200 ? job("running", calls) : job("done", calls)),
    });
    expect(end).toBe("done");
    expect(clock.waitedForVisible).toBe(1);
  });

  it("stops when aborted and makes no further request", async () => {
    const ctrl = new AbortController();
    const fetchJob = vi.fn(async () => {
      ctrl.abort();
      return job("running", 1);
    });
    const onJob = vi.fn();
    expect(await pollJob("j1", 0, onJob, ctrl.signal, { clock: fakeClock(), fetchJob })).toBe("stopped");
    expect(fetchJob).toHaveBeenCalledTimes(1);
    expect(onJob).not.toHaveBeenCalled();
  });
});

describe("sendMessage", () => {
  const body = { text: "golf courses", conversation_id: "c1", client_msg_id: "m1" };
  const created = {
    job_id: "j1",
    status: "queued" as const,
    conversation_id: "c1",
    client_msg_id: "m1",
    created_at: "",
  };

  it("retries a send that did not arrive with the same client_msg_id", async () => {
    const clock = fakeClock();
    const sent: unknown[] = [];
    let n = 0;
    const send = async (b: typeof body) => {
      sent.push(b);
      if (n++ < 2) throw new NetworkError("offline");
      return created;
    };
    expect(await sendMessage(body, { clock, send })).toEqual(created);
    expect(sent).toEqual([body, body, body]);
    expect(clock.sleeps).toEqual(TIMING.retryMs.slice(0, 2));
  });

  it("gives API refusals straight to the caller", async () => {
    const send = vi.fn(async () => {
      throw new ApiError(429, "rate_limited", "Too many", 20);
    });
    await expect(sendMessage(body, { clock: fakeClock(), send })).rejects.toMatchObject({ retryAfterS: 20 });
    expect(send).toHaveBeenCalledTimes(1);
  });
});
