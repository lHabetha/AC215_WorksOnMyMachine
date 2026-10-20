import { describe, expect, it, vi } from "vitest";
import type { JobEvent, Site } from "../api/client";
import { phaseText, timeline, verdict, viewOf } from "./events";

let seq = 0;
const ev = (type: string, data: Record<string, unknown>): JobEvent => ({
  seq: ++seq,
  type,
  at: "2026-10-20T14:03:11Z",
  data,
});

const site = (id: string, rank: number, extra: Partial<Site["properties"]> = {}): Site => ({
  type: "Feature",
  id,
  geometry: { type: "Point", coordinates: [-71.2, 42.35] },
  properties: {
    site_id: id,
    rank,
    similarity: 0.9 - rank / 100,
    region: "US-MA",
    cell_count: 10,
    area_m2: 16000,
    verification: { status: "unverified", confidence: null, reason: null },
    details: {},
    ...extra,
  },
});

const results = (id: string, replaces: string | null, sites: Site[]) =>
  ev("results", {
    result_id: id,
    replaces,
    sites: { type: "FeatureCollection", features: sites },
    bbox: null,
    truncated: false,
  });

describe("viewOf", () => {
  it("shows the latest result set, which replaces the earlier one", () => {
    const v = viewOf([results("r1", null, [site("a", 1)]), results("r2", "r1", [site("a", 1), site("b", 2)])]);
    expect(v.results?.result_id).toBe("r2");
    expect(v.results?.sites.features).toHaveLength(2);
  });

  it("keeps the latest check per site, merges seeds by id and collects tools and messages in order", () => {
    const v = viewOf([
      ev("tool", { name: "osm", summary: "Found 37", ms: 1800 }),
      ev("seeds", { seeds: [{ id: "s1", lon: 0, lat: 0, source: "osm", kept: true }] }),
      ev("seeds", { seeds: [{ id: "s1", lon: 0, lat: 0, source: "osm", kept: false, reason: "a lot" }] }),
      ev("check", { site_id: "a", status: "uncertain", confidence: 0.5 }),
      ev("check", { site_id: "a", status: "confirmed", confidence: 0.9 }),
      ev("message", { role: "agent", text: "one", format: "plain" }),
      ev("message", { role: "agent", text: "two", format: "markdown" }),
    ]);
    expect(v.tools.map((t) => t.summary)).toEqual(["Found 37"]);
    expect(v.seeds).toEqual([expect.objectContaining({ id: "s1", kept: false })]);
    expect(v.checks.a?.status).toBe("confirmed");
    expect(v.messages.map((m) => m.text)).toEqual(["one", "two"]);
  });

  it("ignores event types it does not know, without failing", () => {
    const info = vi.spyOn(console, "info").mockImplementation(() => undefined);
    const v = viewOf([ev("status", { phase: "searching", detail: "Massachusetts" }), ev("trace", { x: 1 })]);
    expect(v.phase).toBe("searching");
    expect(v.detail).toBe("Massachusetts");
    info.mockRestore();
  });

  it("reads events by seq, whatever order they arrive in", () => {
    const a = ev("status", { phase: "parsing" });
    const b = ev("status", { phase: "searching" });
    expect(viewOf([b, a]).phase).toBe("searching");
  });

  it("gives the same view for the same array, so unchanged turns are not redrawn", () => {
    const events = [ev("status", { phase: "queued" })];
    expect(viewOf(events)).toBe(viewOf(events));
  });

  it("keeps the error of a failed job", () => {
    const v = viewOf([ev("error", { code: "concept_unknown", message: "no", retry_after_s: null, details: {} })]);
    expect(v.error?.code).toBe("concept_unknown");
  });
});

describe("verdict", () => {
  it("prefers a check event over the site's own verification", () => {
    const s = site("a", 1, { details: { chip_id: "c-site" } });
    expect(verdict(s, {})).toEqual({ status: "unverified", confidence: null, reason: null, chipId: "c-site" });
    const checks = { a: { site_id: "a", status: "rejected", confidence: 0.8, reason: "a park", chip_id: "c-check" } };
    expect(verdict(s, checks)).toEqual({ status: "rejected", confidence: 0.8, reason: "a park", chipId: "c-check" });
  });
});

describe("timeline", () => {
  it("groups tool steps, shows one checks summary and the result set once, where its latest version came", () => {
    const items = timeline([
      ev("status", { phase: "parsing" }),
      ev("tool", { name: "plan", summary: "a" }),
      ev("tool", { name: "osm", summary: "b" }),
      ev("plan", { concept: "golf_course", regions: ["US-MA"] }),
      ev("results", {}),
      ev("check", { site_id: "a", status: "confirmed" }),
      ev("check", { site_id: "b", status: "rejected" }),
      ev("trace", {}),
      ev("results", {}),
      ev("message", { role: "agent", text: "done", format: "plain" }),
    ]);
    expect(items.map((i) => i.kind)).toEqual(["steps", "plan", "checks", "results", "message"]);
    expect(items[0]).toMatchObject({ tools: [{ summary: "a" }, { summary: "b" }] });
  });
});

describe("phaseText", () => {
  it("puts known phases in words and shows unknown ones as they come", () => {
    expect(phaseText("searching", "Massachusetts")).toBe("Searching Massachusetts…");
    expect(phaseText("parsing", null)).toBe("Understanding your question…");
    expect(phaseText("thinking", null)).toBe("thinking…");
    expect(phaseText(null, null)).toBe("Starting…");
  });
});
