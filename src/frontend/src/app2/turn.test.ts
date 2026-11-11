import { describe, expect, it } from "vitest";
import cantAnswer from "../mocks/fixtures/v2/cant-answer.json";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import places500 from "../mocks/fixtures/v2/places-500.json";
import refined from "../mocks/fixtures/v2/refined.json";
import { duration, processLine } from "../lib/words";
import { elapsedS, foldTurn, listed, runningToolOf, type JobEvent, type ToolItem } from "./turn";

const ev = (job: { events: unknown[] }) => job.events as JobEvent[];
const tools = (items: ReturnType<typeof foldTurn>["items"]) => items.filter((i): i is ToolItem => i.kind === "tool");

describe("foldTurn", () => {
  it("folds a whole search: thinking, tool calls with their output, cost and the final message", () => {
    const v = foldTurn(ev(golf));
    expect(v.running).toBe(false);
    expect(v.phase).toBe("done");
    expect(v.final?.kind).toBe("results");
    const calls = tools(v.items);
    expect(calls.map((t) => t.tool)).toContain("set_scope");
    expect(calls.every((t) => t.end !== null)).toBe(true);
    expect(v.steps).toBe(calls.length);
    const thinking = v.items.filter((i) => i.kind === "thinking");
    expect(thinking.length).toBeGreaterThan(0);
    expect(thinking[0]!.kind === "thinking" && thinking[0]!.text.split(" ").length).toBeGreaterThan(4); // deltas joined
    expect(calls.find((t) => t.tool === "set_scope")!.scope?.label).toBe("Massachusetts");
    expect(calls.some((t) => t.checks.length > 0)).toBe(true);
    expect(v.checked).toBeGreaterThan(100);
    expect(v.cost?.message_usd).toBeCloseTo(0.14);
  });

  it("is live part way: the running tool, no final yet", () => {
    const events = ev(golf);
    const at = events.findIndex((e) => e.type === "tool_start" && (e.data as { tool: string }).tool !== "set_scope");
    const v = foldTurn(events.slice(0, at + 2));
    expect(v.running).toBe(true);
    expect(v.runningTool).toBe((events[at]!.data as { tool: string }).tool);
    expect(v.final).toBeNull();
  });

  it("ignores unknown event types and survives a tool_end without its start", () => {
    const v = foldTurn([
      { seq: 1, type: "status", at: "2026-10-29T18:00:00Z", data: { phase: "running" } },
      { seq: 2, type: "brand_new", at: "2026-10-29T18:00:01Z", data: { x: 1 } },
      { seq: 3, type: "tool_end", at: "2026-10-29T18:00:02Z", data: { call_id: "nope" } },
    ]);
    expect(v.items).toHaveLength(0);
    expect(v.running).toBe(true);
  });

  it("a can't-answer ends with its reason and no results", () => {
    const v = foldTurn(ev(cantAnswer));
    expect(v.final).toMatchObject({ kind: "cant_answer", reason_code: "outside_coverage" });
    expect(listed(v)).toEqual([]);
  });
});

describe("listed", () => {
  it("lists the shown round in display order, with tiers from the checks", () => {
    const v = foldTurn(ev(golf));
    const rows = listed(v);
    expect(rows.map((r) => r.place_id)).toEqual(v.show!.place_ids);
    expect(rows.every((r) => r.tier !== "likely_no" && r.tier !== "sure_no")).toBe(true); // the default filter hides both
    expect(rows.every((r) => r.check === null || r.tier === r.check.label)).toBe(true);
  });

  it("caps at what show sent: 250 of 500", () => {
    const v = foldTurn(ev(places500));
    expect(Object.values(v.rounds).at(-1)!.results).toHaveLength(500);
    expect(listed(v)).toHaveLength(250);
  });

  it("before a show, lists the active search's latest round as it comes in", () => {
    const events = ev(refined);
    const show = events.findIndex((e) => e.type === "show");
    const v = foldTurn(events.slice(0, show));
    expect(v.show).toBeNull();
    expect(listed(v).length).toBeGreaterThan(0);
  });
});

describe("process line", () => {
  it("says what the turn did", () => {
    const v = foldTurn(ev(golf));
    const line = processLine({ seconds: elapsedS(v), steps: v.steps, checked: v.checked, usd: v.cost!.message_usd });
    expect(line).toMatch(/^Worked 1 min 2\d s · \d+ steps · \d+ checked · \$0\.14$/);
    expect(processLine({ seconds: 5, steps: 1, checked: 0, usd: null, ended: "cancelled" })).toBe(
      "Stopped after 5 s · 1 step",
    );
    expect(duration(72)).toBe("1 min 12 s");
  });
});

describe("runningToolOf", () => {
  it("agrees with foldTurn at every point of a turn", () => {
    const events = ev(golf);
    for (let n = 1; n <= events.length; n++) {
      const part = events.slice(0, n);
      const v = foldTurn(part);
      expect(runningToolOf(part)).toBe(v.running ? v.runningTool : null);
    }
  });
});
