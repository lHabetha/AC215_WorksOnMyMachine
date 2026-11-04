import { describe, expect, it } from "vitest";
import type { ChatMessage } from "../api/client";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import question from "../mocks/fixtures/v2/question.json";
import report from "../mocks/fixtures/v2/report.json";
import { describeSearch, shownKeyFor, shownView, takePick, turnsOf, type Pick, type Turn } from "./useChat";

const msg = (m: Partial<ChatMessage>): ChatMessage =>
  ({ chat_id: "c", text: "", status: "done", created_at: "2026-10-29T18:00:00Z", ...m }) as ChatMessage;
const turn = (key: string, events: unknown[]): Turn => ({
  key,
  text: key,
  jobId: key,
  events: events as Turn["events"],
  sending: false,
  end: "done",
  error: null,
  agent: null,
  lastAt: 0,
});

describe("useChat helpers", () => {
  it("pairs a chat's user and agent messages by job", () => {
    const ts = turnsOf([
      msg({ id: "u1", role: "user", text: "golf", job_id: "j1" }),
      msg({ id: "a1", role: "agent", text: "54 found", job_id: "j1", kind: "results" }),
      msg({ id: "u2", role: "user", text: "again", job_id: "j2" }),
    ]);
    expect(ts.map((t) => [t.key, t.jobId, t.agent?.id ?? null])).toEqual([
      ["u1", "j1", "a1"],
      ["u2", "j2", null],
    ]);
  });

  it("shows the latest turn with a round, not a later question", () => {
    expect(shownView([])).toBeNull();
    const v = shownView([turn("a", golf.events), turn("b", question.events)]);
    expect(v?.show?.place_ids.length).toBeGreaterThan(0);
  });

  it("sends a search id only with the one message after a click", () => {
    const pick: { current: Pick | null } = { current: null };
    expect(takePick(pick)).toBeNull(); // a follow-up without a click: the agent routes it
    expect(takePick(pick)).toBeNull();
    pick.current = { id: "8de128f5-8c3b-450b-8bd6-137ec446987c", handle: "s1", title: "Golf courses" };
    expect(takePick(pick)).toEqual({ search_id: "8de128f5-8c3b-450b-8bd6-137ec446987c" }); // the next message
    expect(takePick(pick)).toBeNull(); // and only that one
  });

  it("names a clicked search from the chat's searches events", () => {
    const ts = [turn("a", golf.events)];
    expect(describeSearch(ts, "8de128f5-8c3b-450b-8bd6-137ec446987c")).toMatchObject({
      handle: "s1",
      title: "Golf courses",
    });
    expect(describeSearch(ts, "nope")).toEqual({ id: "nope", handle: null, title: null });
  });

  it("clears the map and results when a message is sent, until its turn has an area or a round", () => {
    const old = turn("a", golf.events);
    const fresh = { ...turn("b", []), sending: true };
    expect(shownKeyFor([old], null, null)).toBe("a");
    expect(shownKeyFor([old, fresh], null, "b")).toBeNull(); // just sent: nothing shown
    expect(shownKeyFor([old, { ...fresh, events: question.events as Turn["events"] }], null, "b")).toBeNull();
    expect(shownKeyFor([old, turn("b", golf.events)], null, "b")).toBe("b"); // its round came in
    const scoped = golf.events.slice(0, golf.events.findIndex((e) => e.type === "scope") + 1);
    expect(shownKeyFor([old, turn("b", scoped as Turn["events"])], null, "b")).toBe("b"); // its area, before a round
    expect(shownKeyFor([old, fresh], "a", "b")).toBe("a"); // "Show on the map" on the earlier turn
    const upToScope = golf.events.slice(0, golf.events.findIndex((e) => e.type === "scope") + 1);
    expect(shownKeyFor([old, turn("b", upToScope)], null, "b")).toBe("b"); // its outline, before any round
  });

  it("keeps the earlier results on the map after a turn that only wrote a file", () => {
    const old = turn("a", golf.events);
    const running = report.events.slice(
      0,
      report.events.findIndex((e) => e.type === "final"),
    );
    expect(shownKeyFor([old, { ...turn("b", running), sending: true }], null, "b")).toBeNull(); // still working
    expect(shownKeyFor([old, turn("b", report.events)], null, "b")).toBe("a"); // done: the golf round again
  });
});
