import { describe, expect, it, vi } from "vitest";
import type { Map as MapLibreMap } from "maplibre-gl";
import { sentinel } from "../lib/wayback";
import { roundYears, showImagery, startYear } from "./yearImagery";

vi.mock("maplibre-gl", () => ({ addProtocol: vi.fn() }));

const round = (extra: Record<string, unknown>) =>
  ({ search_id: "s", round_id: "r1", n: 1, type: "initial", resolution_m: 40, results: [], ...extra }) as never;

describe("the slider's year for the round on the map", () => {
  it("no round, or a newest-year round: today (2025)", () => {
    expect(startYear(null)).toBe(2025);
    expect(startYear(roundYears(round({ year: 2025 })))).toBe(2025);
  });

  it("an older-year round: its year", () => {
    expect(roundYears(round({ year: 2019 }))).toMatchObject({ year: 2019, yearFrom: null, direction: null });
    expect(startYear(roundYears(round({ year: 2019 })))).toBe(2019);
  });

  it("a change round: both years; it starts where the found things are (gained: after, lost: before)", () => {
    const gained = roundYears(round({ year: 2024, year_from: 2018, direction: "gained" }));
    expect(gained).toMatchObject({ year: 2024, yearFrom: 2018, direction: "gained" });
    expect(startYear(gained)).toBe(2024);
    expect(startYear(roundYears(round({ year: 2024, year_from: 2018, direction: "lost" })))).toBe(2018);
  });

  it("keys on the round, so a new round sets the slider again", () => {
    expect(roundYears(round({ year: 2019 }))?.key).not.toBe(roundYears(round({ year: 2019, round_id: "r2" }))?.key);
  });

  it("keeps years in 2017-2025", () => {
    expect(roundYears(round({ year: 2031, year_from: 2009 }))).toMatchObject({ year: 2025, yearFrom: 2017 });
  });
});

/** Just enough of a MapLibre map for showImagery: layers, sources, visibility and "sourcedata" listeners. */
function fakeMap() {
  const layers: { id: string; visibility?: string }[] = [{ id: "imagery" }, { id: "places" }];
  const sources = new Set<string>(["imagery"]);
  const listeners = new Set<(e: { sourceId: string }) => void>();
  let loaded = false;
  const m = {
    getLayer: (id: string) => layers.find((l) => l.id === id),
    getSource: (id: string) => (sources.has(id) ? {} : undefined),
    addSource: (id: string) => sources.add(id),
    removeSource: (id: string) => sources.delete(id),
    addLayer: (l: { id: string }, before?: string) => {
      const i = before ? layers.findIndex((x) => x.id === before) : layers.length;
      layers.splice(i, 0, { id: l.id });
    },
    removeLayer: (id: string) =>
      layers.splice(
        layers.findIndex((l) => l.id === id),
        1,
      ),
    getStyle: () => ({ layers }),
    setLayoutProperty: (id: string, _: string, v: string) => (m.getLayer(id)!.visibility = v),
    isSourceLoaded: () => loaded,
    on: (_: string, f: (e: { sourceId: string }) => void) => listeners.add(f),
    off: (_: string, f: (e: { sourceId: string }) => void) => listeners.delete(f),
  };
  const fire = (sourceId: string, isLoaded: boolean) => {
    loaded = isLoaded;
    for (const f of [...listeners]) f({ sourceId });
  };
  return { m, layers, listeners, fire, base: () => layers[0]!.visibility ?? "visible" };
}

describe("the year's imagery on the map", () => {
  const sentinelImg = (y: number) => ({ kind: "sentinel", sentinel: sentinel(y), why: "no-photo" }) as const;

  it("goes just above today's basemap, which is hidden once it has loaded and shown again for today", () => {
    const f = fakeMap();
    const map = f.m as unknown as MapLibreMap;
    showImagery(map, sentinelImg(2019));
    expect(f.layers.map((l) => l.id)).toEqual(["imagery", "imagery-year", "places"]);
    f.fire("imagery-year", false);
    expect(f.base()).toBe("none"); // still loading: never today's photo under another yearthrough
    f.fire("imagery-year", true);
    expect(f.base()).toBe("none"); // covered: its tiles are not fetched
    expect(f.listeners.size).toBe(0);
    showImagery(map, sentinelImg(2021)); // another year: today's shows through until it has loaded
    expect(f.base()).toBe("none"); // never today's photo under another year
    showImagery(map, { kind: "today", capture: null });
    expect(f.base()).toBe("visible");
    expect(f.layers.map((l) => l.id)).toEqual(["imagery", "places"]);
    expect(f.listeners.size).toBe(0);
  });
});
