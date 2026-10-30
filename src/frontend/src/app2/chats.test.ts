import { afterEach, describe, expect, it } from "vitest";
import type { ChatSummary } from "../api/client";
import { cleanTitle, groupChats, groupOf } from "./chats";
import { costShown, getApp2, resetApp2, setApp2 } from "./store";
import type { TurnView } from "./turn";

const NOW = new Date(2026, 9, 29, 15, 0).getTime(); // local time
const ago = (h: number) => new Date(NOW - h * 3600_000).toISOString();
const chat = (id: string, h: number): ChatSummary => ({ id, title: id, created_at: ago(h), updated_at: ago(h) });

describe("chats by date", () => {
  it("puts each chat in its local-day group", () => {
    expect(groupOf(ago(1), NOW)).toBe("Today");
    expect(groupOf(ago(16), NOW)).toBe("Yesterday"); // 23:00 the day before
    expect(groupOf(ago(3 * 24), NOW)).toBe("Previous 7 days");
    expect(groupOf(ago(20 * 24), NOW)).toBe("Previous 30 days");
    expect(groupOf(ago(90 * 24), NOW)).toBe("Older");
  });

  it("lists non-empty groups in order, newest first", () => {
    const g = groupChats([chat("old", 90 * 24), chat("a", 2), chat("b", 1), chat("wk", 72)], NOW);
    expect(g.map((x) => x.group)).toEqual(["Today", "Previous 7 days", "Older"]);
    expect(g[0]!.chats.map((c) => c.id)).toEqual(["b", "a"]);
  });

  it("cleans a typed title", () => {
    expect(cleanTitle("  golf \n courses ")).toBe("golf courses");
    expect(cleanTitle("   ")).toBeNull();
    expect(cleanTitle("x".repeat(300))).toHaveLength(200);
  });
});

describe("store", () => {
  afterEach(resetApp2);
  const view = (round: string) => ({ show: { round_id: round } }) as unknown as TurnView;

  it("drops the pick and the filter when another round is shown", () => {
    setApp2({ view: view("r1") });
    setApp2({ selected: "p1", filter: "all" });
    setApp2({ view: view("r1") }); // the same turn polled again: kept
    expect(getApp2().selected).toBe("p1");
    setApp2({ view: view("r2") });
    expect(getApp2()).toMatchObject({ selected: null, filter: null });
  });

  it("shows cost only when the server allows it and the user wants it", () => {
    expect(costShown(getApp2())).toBe(false);
    setApp2({ features: { show_cost: true } as never });
    expect(costShown(getApp2())).toBe(true);
    setApp2({ showCost: false });
    expect(costShown(getApp2())).toBe(false);
  });
});
