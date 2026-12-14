// /app2 never waits silently: Stop always idles the turn (whatever the cancel endpoint does), a silent turn is
// offered a retry after 2 min, and a newer server version is noticed.
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, NetworkError } from "../api/client";
import { cancelQuietly, isRunning, isStalled, STALL_MS, type Turn } from "./useChat";
import { isNewVersion } from "./version";

const turn = (over: Partial<Turn> = {}): Turn => ({
  key: "k",
  text: "golf courses in Massachusetts",
  jobId: "j1",
  events: [],
  sending: false,
  end: null,
  error: null,
  agent: null,
  lastAt: 0,
  ...over,
});

afterEach(() => vi.useRealTimers());

describe("Stop", () => {
  it.each([
    ["404", () => Promise.reject(new ApiError(404, "not_found", "gone"))],
    ["500", () => Promise.reject(new ApiError(500, "internal", "boom"))],
    ["network", () => Promise.reject(new NetworkError("offline"))],
    ["ok", () => Promise.resolve({ job_id: "j1", status: "cancelled" })],
  ])("cancel answering %s resolves at once and never throws", async (_, cancel) => {
    await expect(cancelQuietly(cancel, "j1")).resolves.toBeTypeOf("boolean");
  });

  it("a cancel that never answers gives up after 3 s", async () => {
    vi.useFakeTimers();
    const p = cancelQuietly(() => new Promise(() => undefined), "j1");
    vi.advanceTimersByTime(3000);
    await expect(p).resolves.toBe(false);
  });

  it("a turn ended here is idle: composer free, no status words", () => {
    expect(isRunning(turn())).toBe(true);
    expect(isRunning(turn({ sending: true, jobId: null }))).toBe(true);
    expect(isRunning(turn({ end: "cancelled" }))).toBe(false); // what Stop sets, before any server answer
    expect(isRunning(turn({ sending: false, end: "cancelled", jobId: null }))).toBe(false); // stopped while sending
    expect(isRunning(turn({ end: "failed" }))).toBe(false);
    expect(isRunning(turn({ events: [{ seq: 1, type: "final", at: "", data: { kind: "error", text: "x" } }] }))).toBe(
      false,
    );
  });
});

describe("silence", () => {
  it("offers a retry after 2 min without news", () => {
    const t = turn({ lastAt: 1000 });
    expect(isStalled(t, 1000 + STALL_MS - 1)).toBe(false);
    expect(isStalled(t, 1000 + STALL_MS + 1)).toBe(true);
    expect(isStalled(turn({ lastAt: 0, end: "done" }), 10 * STALL_MS)).toBe(false);
  });
});

describe("new version", () => {
  it("shows only when both versions are known and differ", () => {
    expect(isNewVersion("abc1234", "def5678")).toBe(true);
    expect(isNewVersion("abc1234", "abc1234")).toBe(false);
    expect(isNewVersion("dev", "abc1234")).toBe(false);
    expect(isNewVersion(undefined, "abc1234")).toBe(false);
    expect(isNewVersion("abc1234", "mock")).toBe(false);
  });
});
