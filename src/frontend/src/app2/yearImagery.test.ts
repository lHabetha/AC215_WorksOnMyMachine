import { describe, expect, it, vi } from "vitest";
import type { Map as MapLibreMap } from "maplibre-gl";
import { sentinel } from "../lib/wayback";
import { compareYear, roundYears, showImagery, startYear } from "./yearImagery";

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

  it("swaps in one click: a change round between its years, any other round to the far end and back", () => {
    const change = roundYears(round({ year: 2024, year_from: 2018, direction: "gained" }));
    expect(compareYear(change, 2024)).toBe(2018);
    expect(compareYear(change, 2018)).toBe(2024);
    expect(compareYear(change, 2021)).toBe(2018); // dragged between them: the earlier one
    // A 2025 round (Linus, 18 Nov: "built since" that ended as a 2025 search): 2017 and back.
    const today = roundYears(round({ year: 2025 }));
    expect(compareYear(today, 2025)).toBe(2017);
    expect(compareYear(today, 2017)).toBe(2025);
    expect(compareYear(today, 2020)).toBe(2025);
    expect(compareYear(null, 2025)).toBe(2017); // no search yet
    const older = roundYears(round({ year: 2019 }));
    expect(compareYear(older, 2019)).toBe(2025);
    expect(compareYear(older, 2025)).toBe(2019);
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
  const release = (num: number, date: string) => ({ num, date, tiles: "", metadata: "" });
  const photo = (num: number, date: string, provider: string | null = "Maxar") =>
    ({ kind: "wayback", release: release(num, "2021-01-01"), capture: { date, provider } }) as const;
  const ids = (f: ReturnType<typeof fakeMap>) => f.layers.map((l) => l.id);

  it("goes just above today's basemap, which is hidden once it has loaded and shown again for today", () => {
    const f = fakeMap();
    const map = f.m as unknown as MapLibreMap;
    showImagery(map, sentinelImg(2019));
    const [, first] = ids(f);
    expect(first).toMatch(/^imagery-year-\d+$/);
    expect(ids(f)).toEqual(["imagery", first, "places"]);
    f.fire(first!, false);
    expect(f.base()).toBe("visible"); // still loading: today's shows through
    f.fire(first!, true);
    expect(f.base()).toBe("none"); // covered: its tiles are not fetched
    expect(f.listeners.size).toBe(0);
    showImagery(map, { kind: "today", capture: null });
    expect(f.base()).toBe("visible");
    expect(ids(f)).toEqual(["imagery", "places"]);
    expect(f.listeners.size).toBe(0);
  });

  it("loads another year over the one shown, which goes once the new one has loaded (no flash of today's)", () => {
    const f = fakeMap();
    const map = f.m as unknown as MapLibreMap;
    showImagery(map, sentinelImg(2019));
    const [, y2019] = ids(f);
    f.fire(y2019!, true);
    showImagery(map, photo(7, "2021-06-29"));
    const [, , y2021] = ids(f);
    expect(ids(f)).toEqual(["imagery", y2019, y2021, "places"]); // the new one on top, the old one under it
    expect(f.base()).toBe("none"); // today's photo stays hidden
    f.fire(y2021!, false);
    expect(ids(f)).toContain(y2019);
    f.fire(y2021!, true);
    expect(ids(f)).toEqual(["imagery", y2021, "places"]);
    expect(f.base()).toBe("none");
    expect(f.listeners.size).toBe(0);
  });

  it("drops a year that was superseded before it loaded, and keeps the one shown", () => {
    const f = fakeMap();
    const map = f.m as unknown as MapLibreMap;
    showImagery(map, sentinelImg(2019));
    const [, y2019] = ids(f);
    f.fire(y2019!, true);
    showImagery(map, sentinelImg(2021));
    showImagery(map, sentinelImg(2023)); // the slider moved on before 2021 loaded
    const [, , y2023] = ids(f);
    expect(ids(f)).toEqual(["imagery", y2019, y2023, "places"]);
    expect(f.listeners.size).toBe(1);
    f.fire(y2023!, true);
    expect(ids(f)).toEqual(["imagery", y2023, "places"]);
  });

  it("keeps the layer for the same photo from another release (one photo for 2019 and 2020)", () => {
    const f = fakeMap();
    const map = f.m as unknown as MapLibreMap;
    showImagery(map, photo(5, "2019-04-03"));
    const before = ids(f);
    f.fire(before[1]!, true);
    showImagery(map, photo(9, "2019-04-03")); // 2020: the same photo, a later release
    expect(ids(f)).toEqual(before);
    expect(f.listeners.size).toBe(0);
    showImagery(map, photo(9, "2019-04-03", "USDA FSA")); // another provider's photo of that day: another photo
    expect(ids(f)).toHaveLength(4);
  });
});
