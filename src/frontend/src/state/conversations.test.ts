import { describe, expect, it } from "vitest";
import { compact, draft, loadAll, newConversation, newTurn, saveAll, upsert, type Conversation } from "./conversations";

/** localStorage with a size limit, or one that refuses everything (private mode, blocked). */
function memory(limit = Infinity, broken = false): Storage {
  const m = new Map<string, string>();
  return {
    get length() {
      return m.size;
    },
    key: (i) => [...m.keys()][i] ?? null,
    clear: () => m.clear(),
    getItem: (k) => {
      if (broken) throw new Error("SecurityError");
      return m.get(k) ?? null;
    },
    setItem: (k, v) => {
      if (broken || v.length > limit) throw new Error("QuotaExceededError");
      m.set(k, v);
    },
    removeItem: (k) => void m.delete(k),
  };
}

function chat(i: number): Conversation {
  return {
    ...newConversation(),
    title: `chat ${i}`,
    updated_at: new Date(Date.UTC(2026, 9, 20, 0, i)).toISOString(),
    turns: [newTurn(`message ${i}`)],
  };
}

describe("conversations", () => {
  it("round-trips through storage, newest first", () => {
    const s = memory();
    saveAll([chat(1), chat(2)], s);
    expect(loadAll(s).map((c) => c.title)).toEqual(["chat 2", "chat 1"]);
  });

  it("does not keep chats without messages", () => {
    const s = memory();
    saveAll([newConversation(), chat(1)], s);
    expect(loadAll(s)).toHaveLength(1);
  });

  it("keeps the 20 newest", () => {
    const s = memory();
    saveAll(
      Array.from({ length: 25 }, (_, i) => chat(i)),
      s,
    );
    const kept = loadAll(s);
    expect(kept).toHaveLength(20);
    expect(kept.at(-1)?.title).toBe("chat 5");
  });

  it("drops the oldest when storage is full", () => {
    const one = JSON.stringify([chat(1)]).length;
    const s = memory(one * 2.5);
    saveAll([chat(1), chat(2), chat(3), chat(4)], s);
    expect(loadAll(s).map((c) => c.title)).toEqual(["chat 4", "chat 3"]);
  });

  it("upsert replaces a chat by id", () => {
    const s = memory();
    const c = chat(1);
    upsert(c, s);
    upsert({ ...c, title: "renamed" }, s);
    expect(loadAll(s).map((x) => x.title)).toEqual(["renamed"]);
  });

  it("works without storage and with broken or corrupt storage", () => {
    expect(() => saveAll([chat(1)], null)).not.toThrow();
    expect(loadAll(null)).toEqual([]);
    expect(loadAll(memory(Infinity, true))).toEqual([]);
    expect(() => saveAll([chat(1)], memory(Infinity, true))).not.toThrow();
    const s = memory();
    s.setItem("eg.conversations.v1", "{not json");
    expect(loadAll(s)).toEqual([]);
  });

  it("stores only the last four searches with their events; older ones keep their question and job", () => {
    const event = { seq: 1, type: "status", at: "2026-10-20T00:00:00Z", data: { phase: "done" } };
    const turns = Array.from({ length: 6 }, (_, i) => ({
      ...newTurn(`search ${i}`),
      job_id: i === 1 ? null : `j${i}`,
      status: "done" as const,
      last_seq: 1,
      events: [event],
    }));
    const c = compact({ ...newConversation(), turns });
    expect(c.turns.map((t) => [t.text, t.events.length, t.last_seq])).toEqual([
      ["search 0", 0, 0],
      ["search 1", 1, 1], // never got a job: nothing to fetch again
      ["search 2", 1, 1],
      ["search 3", 1, 1],
      ["search 4", 1, 1],
      ["search 5", 1, 1],
    ]);
    expect(c.turns[0]!.job_id).toBe("j0");
  });

  it("new turns get their own client_msg_id and start as sending", () => {
    const a = newTurn("x");
    const b = newTurn("x");
    expect(a.client_msg_id).not.toBe(b.client_msg_id);
    expect(a).toMatchObject({ status: "sending", job_id: null, last_seq: 0, events: [] });
  });
});

describe("draft", () => {
  it("is kept, cleared, and survives broken storage", () => {
    const s = memory();
    draft.set("golf courses in", s);
    expect(draft.get(s)).toBe("golf courses in");
    draft.set("", s);
    expect(draft.get(s)).toBe("");
    expect(draft.get(memory(Infinity, true))).toBe("");
    expect(() => draft.set("x", memory(Infinity, true))).not.toThrow();
  });
});
