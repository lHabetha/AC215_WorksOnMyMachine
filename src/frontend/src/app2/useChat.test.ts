import { describe, expect, it } from "vitest";
import type { ChatMessage } from "../api/client";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import question from "../mocks/fixtures/v2/question.json";
import { shownView, turnsOf, type Turn } from "./useChat";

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
});
