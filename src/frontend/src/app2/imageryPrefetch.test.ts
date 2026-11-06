import { beforeEach, describe, expect, it, vi } from "vitest";
import { imageryFor, resetWayback, WAYBACK_CONFIG, type Fetch, type YearImagery } from "../lib/wayback";
import {
  Limit,
  planJobs,
  prefetchYears,
  Prefetcher,
  PREFETCH_AT_ONCE,
  PREFETCH_PLACES,
  resetPrefetch,
  warmTiles,
  type PrefetchDeps,
  type Spot,
} from "./imageryPrefetch";
import { lookupPoint, roundYears } from "./yearImagery";

vi.mock("maplibre-gl", () => ({ addProtocol: vi.fn() }));

const round = (extra: Record<string, unknown>) =>
  roundYears({
    search_id: "s",
    round_id: "r1",
    n: 1,
    type: "initial",
    resolution_m: 40,
    results: [],
    ...extra,
  } as never);

// A small Wayback: one release per quarter of 2016-2026, each showing a photo taken half a year before it.
const RELEASES = Array.from({ length: 44 }, (_, i) => {
  const y = 2016 + Math.floor(i / 4);
  const m = String(1 + 3 * (i % 4)).padStart(2, "0");
  return { num: 500 + i, date: `${y}-${m}-15`, photo: `${y - (m < "07" ? 1 : 0)}${m < "07" ? "1015" : "0115"}` };
});
const CONFIG = Object.fromEntries(
  RELEASES.map((r) => [
    String(r.num),
    {
      itemTitle: `World Imagery (Wayback ${r.date})`,
      itemURL: `https://tiles.example/${r.num}/{level}/{row}/{col}`,
      metadataLayerUrl: `https://meta.example/r${r.num}/MapServer`,
    },
  ]),
);
const answer = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
const wayback = () =>
  vi.fn<Fetch>(async (url) => {
    if (url === WAYBACK_CONFIG) return answer(CONFIG);
    const r = RELEASES.find((x) => url.includes(`/r${x.num}/`))!;
    return answer({ features: [{ attributes: { SRC_DATE: Number(r.photo), NICE_DESC: "Maxar" } }] });
  });

const spot = (lat: number, lon: number, zoom = 16): Spot => ({ lat, lon, zoom, at: [lon, lat] });
const ids = (n: number) => Array.from({ length: n }, (_, i) => `p${i}`);
const today: YearImagery = { kind: "today", capture: null };

/** Fake deps: every place at its own point, lookups answered at once, tiles recorded. */
function fakeDeps(extra: Partial<PrefetchDeps> = {}) {
  const looked: string[] = [];
  const tiles: string[] = [];
  const deps: PrefetchDeps = {
    spotOf: (id) => spot(42 + Number(id.slice(1)) / 10, -71.8),
    lookup: async (year, s) => {
      looked.push(`${s.lat.toFixed(1)}/${year}`);
      return today;
    },
    warm: async (_img, tile) => void tiles.push(tile),
    get: wayback(),
    ...extra,
  };
  return { deps, looked, tiles };
}

beforeEach(() => {
  resetWayback();
  resetPrefetch();
});

describe("which years are fetched ahead", () => {
  it("a change round: both, the slider's start year first", () => {
    expect(prefetchYears(round({ year: 2024, year_from: 2018, direction: "gained" }))).toEqual([2024, 2018]);
    expect(prefetchYears(round({ year: 2024, year_from: 2018, direction: "lost" }))).toEqual([2018, 2024]);
    expect(prefetchYears(round({ year: 2025, year_from: 2019, direction: "gained" }))).toEqual([2025, 2019]);
  });
  it("an older-year round: its year; today's round or none: nothing", () => {
    expect(prefetchYears(round({ year: 2019 }))).toEqual([2019]);
    expect(prefetchYears(round({ year: 2025 }))).toEqual([]);
    expect(prefetchYears(null)).toEqual([]);
  });
});

describe("planJobs", () => {
  it("the list's first places, capped, every year each", () => {
    const jobs = planJobs(ids(30), [2024, 2018]);
    expect(jobs).toHaveLength(PREFETCH_PLACES * 2);
    expect(jobs.slice(0, 3)).toEqual([
      { id: "p0", year: 2024 },
      { id: "p0", year: 2018 },
      { id: "p1", year: 2024 },
    ]);
    expect(jobs.at(-1)).toEqual({ id: `p${PREFETCH_PLACES - 1}`, year: 2018 });
  });
  it("a picked or hovered place first, also past the cap, and each place once", () => {
    const jobs = planJobs(ids(30), [2019], ["p27", "p1"], new Set(), 3);
    expect(jobs.map((j) => j.id)).toEqual(["p27", "p1", "p0", "p2"]);
  });
  it("leaves out jobs already started", () => {
    expect(planJobs(ids(2), [2024, 2018], [], new Set(["p0/2024", "p1/2018"]))).toEqual([
      { id: "p0", year: 2018 },
      { id: "p1", year: 2024 },
    ]);
  });
});

describe("warmTiles", () => {
  it("3 x 3 tiles around the point at the level the map draws (zoom 16: z17)", () => {
    const tiles = warmTiles(-71.8, 42.27, 16, 19);
    expect(tiles).toHaveLength(9);
    expect(new Set(tiles.map((t) => t.split("/")[0]))).toEqual(new Set(["17"]));
    // The middle one holds the point.
    const x = Math.floor(((-71.8 + 180) / 360) * 2 ** 17);
    expect(tiles[4]!.endsWith(`/${x}`)).toBe(true);
  });
  it("at most the source's maxzoom (Sentinel-2: z14, a tile or a few)", () => {
    const tiles = warmTiles(-71.8, 42.27, 16, 14);
    expect(tiles.every((t) => t.startsWith("14/"))).toBe(true);
    expect(tiles.length).toBeGreaterThanOrEqual(1);
    expect(tiles.length).toBeLessThanOrEqual(4);
  });
});

describe("Limit", () => {
  it("runs at most n at once, and drops a queued task whose signal aborts", async () => {
    const limit = new Limit(2);
    let running = 0;
    let most = 0;
    const task = async () => {
      most = Math.max(most, ++running);
      await new Promise((r) => setTimeout(r, 5));
      running--;
    };
    const ctrl = new AbortController();
    const ran = vi.fn(task);
    const all = [1, 2, 3, 4].map(() => limit.run(task));
    const dropped = expect(limit.run(ran, ctrl.signal)).rejects.toBeDefined();
    ctrl.abort();
    await dropped;
    await Promise.all(all);
    expect(most).toBe(2);
    expect(ran).not.toHaveBeenCalled();
  });
});

describe("Prefetcher", () => {
  it("looks up the first places' years and fetches their tiles, a place picked next goes first", async () => {
    const { deps, looked, tiles } = fakeDeps();
    const pf = new Prefetcher([2024, 2018], deps);
    pf.update(ids(25));
    pf.prioritize("p24"); // hovered: past the cap, still fetched, and next
    await pf.idle();
    expect(looked).toHaveLength(PREFETCH_PLACES * 2 + 2);
    expect(looked.slice(0, 6)).toContain("44.4/2024");
    expect(tiles.length).toBeGreaterThan(0);
    // Nothing twice: the list again, the same place again.
    pf.update(ids(25));
    pf.prioritize("p24");
    await pf.idle();
    expect(looked).toHaveLength(PREFETCH_PLACES * 2 + 2);
  });

  it("fetches a tile shared by two places once", async () => {
    const { deps, tiles } = fakeDeps({ spotOf: () => spot(42.27, -71.8) });
    const pf = new Prefetcher([2019], deps);
    pf.update(["a", "b"]);
    await pf.idle();
    expect(tiles).toHaveLength(9);
    expect(new Set(tiles).size).toBe(9);
  });

  it(`asks Esri at most ${PREFETCH_AT_ONCE} requests at once, through the real lookup`, async () => {
    const real = wayback();
    let open = 0;
    let most = 0;
    const get = vi.fn<Fetch>(async (url, init) => {
      most = Math.max(most, ++open);
      await new Promise((r) => setTimeout(r, 2));
      open--;
      return real(url, init);
    });
    const { deps } = fakeDeps({
      get,
      lookup: (year, s, g, signal) => imageryFor(year, s.lat, s.lon, s.zoom, g, 30_000, signal),
    });
    const pf = new Prefetcher([2024, 2018], deps);
    pf.update(ids(3));
    await pf.idle();
    expect(get.mock.calls.length).toBeGreaterThan(PREFETCH_AT_ONCE * 2);
    expect(most).toBeLessThanOrEqual(PREFETCH_AT_ONCE);
  });

  it("stop() aborts what is in flight and runs nothing more", async () => {
    const signals: AbortSignal[] = [];
    const { deps, looked } = fakeDeps({
      lookup: (_year, s, _get, signal) => {
        looked.push(String(s.lat));
        signals.push(signal);
        return new Promise((_, fail) => signal.addEventListener("abort", () => fail(new Error("aborted"))));
      },
    });
    const pf = new Prefetcher([2024, 2018], deps);
    pf.update(ids(10));
    await vi.waitFor(() => expect(looked).toHaveLength(2)); // two jobs at once
    pf.stop();
    await pf.idle();
    expect(looked).toHaveLength(2);
    expect(signals.every((s) => s.aborted)).toBe(true);
    pf.update(ids(10)); // a stopped round's prefetch stays stopped
    await pf.idle();
    expect(looked).toHaveLength(2);
  });
});

describe("the slider's lookup on a picked place", () => {
  it("hits what the prefetch looked up, also when the map centre is an outline's middle", async () => {
    const place = { lat: 42.2712, lon: -71.8034 };
    const prefetchGet = wayback();
    const { deps } = fakeDeps({
      get: prefetchGet,
      spotOf: () => ({ ...place, zoom: 16, at: [-71.81, 42.274] }), // a fitted outline: the camera is not on the point
      lookup: (year, s, g, signal) => imageryFor(year, s.lat, s.lon, s.zoom, g, 30_000, signal),
    });
    const pf = new Prefetcher([2024, 2018], deps);
    pf.update(["p0"]);
    await pf.idle();
    expect(prefetchGet).toHaveBeenCalled();

    // The map has flown there; the slider switches between the years.
    const centre = { lat: 42.274, lon: -71.81 };
    const at = lookupPoint(centre, place, () => true);
    expect(at).toBe(place);
    const slider = wayback();
    for (const year of [2018, 2024]) {
      const img = await imageryFor(year, at.lat, at.lon, 16, slider);
      expect(img.kind).toBe("wayback");
    }
    expect(slider).not.toHaveBeenCalled();

    // Looked up at the map centre instead it would ask again; a picked place out of view: the centre.
    await imageryFor(2018, centre.lat, centre.lon, 16, slider);
    expect(slider).toHaveBeenCalled();
    expect(lookupPoint(centre, place, () => false)).toBe(centre);
  });
});
