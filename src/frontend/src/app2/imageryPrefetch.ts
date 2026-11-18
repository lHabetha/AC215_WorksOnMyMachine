// The year slider's imagery around the top results, fetched ahead (Linus, 6 Nov): on a change round, switching a
// picked result between its two years took ~10 s (up to 10 Wayback metadata services asked, then the release's
// tiles). For the first PREFETCH_PLACES places of the list, and a place picked or hovered, and each year the slider
// starts on or switches to (a change round's two years, an older-year round's one year), the year's imagery is chosen
// at the place's own point and the zoom the map shows it at (wayback.ts imageryFor: the cache key the slider's lookup
// uses there, yearImagery.ts lookupPoint), then the few tiles around the place at that zoom are fetched once, so the
// map finds them in the browser's HTTP cache. Polite to Esri (per query, never in bulk, nothing stored beyond the
// browser's own cache): at most PREFETCH_AT_ONCE requests at a time, only the shown round's places, everything
// aborted when another round or chat is shown, nothing asked twice.
import { useEffect, useRef } from "react";
import type { Map as MapLibreMap, PaddingOptions } from "maplibre-gl";
import { tileX, tileY, warmTile } from "../lib/imageryFill";
import { LATEST_YEAR, imageryFor, type Fetch, type YearImagery } from "../lib/wayback";
import { shownRound } from "./exportRound";
import { placeCamera } from "./placesLayer";
import { usePicked } from "./results";
import { useApp2 } from "./store";
import type { Listed } from "./turn";
import { roundYears, startYear, type Round, type RoundYears } from "./yearImagery";

/** How many of the list's first places are fetched ahead (a picked or hovered place comes on top). */
export const PREFETCH_PLACES = 20;
/** Requests to Esri / EOX in flight at once, for all the places together. */
export const PREFETCH_AT_ONCE = 4;
/** Places x years worked on at once (each asks up to 10 metadata services, through the limit above). */
const JOBS_AT_ONCE = 2;
/** Half the side of the square around a place whose tiles are fetched (512 px: 3 x 3 tiles at 256 px). */
export const WARM_PX = 256;
/** A probe waits in the queue behind the limit, so the prefetch gives it longer than the slider's PROBE_MS. */
const PROBE_MS = 30_000;

/** The years to fetch ahead for the round on the map, the slider's start year first: a change round's two years, an
 * older-year round's year; none for today's (the basemap). */
export function prefetchYears(r: RoundYears | null): number[] {
  if (!r) return [];
  if (r.yearFrom === null) return r.year < LATEST_YEAR ? [r.year] : [];
  const first = startYear(r);
  return [first, first === r.year ? r.yearFrom : r.year];
}

export interface Job {
  id: string; // place_id
  year: number;
}
export const jobKey = (j: Job) => `${j.id}/${j.year}`;

/** What to fetch, in order: the picked / hovered places (`first`, most recent first), then the list's first places,
 * `cap` of each, every year for each place; a place is planned once, and jobs already started (`done`) are left out. */
export function planJobs(
  ids: readonly string[],
  years: readonly number[],
  first: readonly string[] = [],
  done: ReadonlySet<string> = new Set(),
  cap = PREFETCH_PLACES,
): Job[] {
  const order = [...new Set([...first.slice(0, cap), ...ids.slice(0, cap)])];
  return order.flatMap((id) => years.map((year) => ({ id, year }))).filter((j) => !done.has(jobKey(j)));
}

/** The tiles (z/y/x) within `px` of a point, at the level MapLibre draws a 256 px raster source at that map zoom
 * (round(zoom + 1), at most the source's maxzoom). */
export function warmTiles(lon: number, lat: number, zoom: number, maxzoom: number, px = WARM_PX): string[] {
  const z = Math.max(0, Math.min(maxzoom, Math.round(zoom + 1)));
  const r = px / (512 * 2 ** (zoom - z)); // in tiles
  const n = 2 ** z;
  const cx = tileX(lon, z);
  const cy = tileY(lat, z);
  const out: string[] = [];
  for (let y = Math.max(0, Math.floor(cy - r)); y <= Math.min(n - 1, Math.floor(cy + r)); y++)
    for (let x = Math.floor(cx - r); x <= Math.floor(cx + r); x++) out.push(`${z}/${y}/${((x % n) + n) % n}`);
  return out;
}

/** The tile set an imagery choice draws (keys the tiles fetched) and its maxzoom (yearImagery.ts showImagery). */
export const tileSet = (img: YearImagery) =>
  img.kind === "sentinel"
    ? { ns: img.sentinel.layer, maxzoom: 14 }
    : { ns: img.kind === "wayback" ? `wb${img.release.num}` : "today", maxzoom: 19 };

/** At most `n` tasks at once; a queued task whose signal aborts is dropped without running. */
export class Limit {
  private running = 0;
  private queue: (() => void)[] = [];
  constructor(private readonly n: number) {}

  async run<T>(task: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    signal?.throwIfAborted();
    if (this.running < this.n) this.running++;
    else
      await new Promise<void>((go, fail) => {
        const turn = () => {
          signal?.removeEventListener("abort", drop);
          go();
        };
        const drop = () => {
          this.queue = this.queue.filter((t) => t !== turn);
          fail(signal!.reason);
        };
        this.queue.push(turn);
        signal?.addEventListener("abort", drop, { once: true });
      });
    try {
      return await task();
    } finally {
      const next = this.queue.shift();
      if (next)
        next(); // the slot passes on
      else this.running--;
    }
  }
}

/** Where the map shows a place: the point its imagery is looked up at (the place's own, as the slider does when it is
 * picked), the camera's zoom and centre (for the tiles). */
export interface Spot {
  lat: number;
  lon: number;
  zoom: number;
  at: [number, number]; // [lon, lat]
}

export interface PrefetchDeps {
  spotOf: (id: string) => Spot | null;
  lookup: (year: number, spot: Spot, get: Fetch, signal: AbortSignal) => Promise<YearImagery>;
  warm: (img: YearImagery, tile: string, signal: AbortSignal) => Promise<void>;
  get: Fetch;
}

// Tiles fetched (or being fetched), by tile set: never twice in a page (a failed or aborted one is forgotten).
const warmed = new Map<string, Promise<void>>();

/** One round's prefetch: `update` with the list, `prioritize` a picked or hovered place, `stop` when it goes. */
export class Prefetcher {
  private ids: string[] = [];
  private first: string[] = [];
  private queue: Job[] = [];
  private readonly started = new Set<string>();
  private workers = 0;
  private readonly ctrl = new AbortController();
  private readonly limit = new Limit(PREFETCH_AT_ONCE);

  constructor(
    private readonly years: readonly number[],
    private readonly deps: PrefetchDeps,
  ) {}

  update(ids: readonly string[]) {
    this.ids = [...ids];
    this.plan();
  }

  prioritize(id: string) {
    this.first = [id, ...this.first.filter((x) => x !== id)].slice(0, PREFETCH_PLACES);
    this.plan();
  }

  stop() {
    this.ctrl.abort();
    this.queue = [];
  }

  /** Tests: settles when the queue is empty and nothing is running. */
  async idle() {
    while (this.workers) await new Promise((r) => setTimeout(r, 1));
  }

  private plan() {
    if (this.ctrl.signal.aborted) return;
    this.queue = planJobs(this.ids, this.years, this.first, this.started);
    // Each worker takes its first job at once (before its first await), so the queue says what is left.
    while (this.workers < JOBS_AT_ONCE && this.queue.length) {
      this.workers++;
      void this.work();
    }
  }

  private async work() {
    try {
      for (let job = this.queue.shift(); job && !this.ctrl.signal.aborted; job = this.queue.shift()) {
        this.started.add(jobKey(job));
        await this.run(job).catch(() => undefined);
      }
    } finally {
      this.workers--;
    }
  }

  private async run(job: Job) {
    const spot = this.deps.spotOf(job.id);
    if (!spot) return;
    const signal = this.ctrl.signal;
    // A background fetch: the slider does not wait behind it in the queue (wayback.ts captureAt).
    const get: Fetch = Object.assign(
      (url: string, init?: { signal?: AbortSignal }) =>
        this.limit.run(() => this.deps.get(url, init), init?.signal ?? signal),
      { background: true },
    );
    const img = await this.deps.lookup(job.year, spot, get, signal);
    if (signal.aborted) return;
    const { ns, maxzoom } = tileSet(img);
    const tiles = warmTiles(spot.at[0], spot.at[1], spot.zoom, maxzoom);
    await Promise.all(
      tiles.map((tile) => {
        const key = `${ns}:${tile}`;
        let p = warmed.get(key);
        if (!p) {
          const asked = this.limit.run(() => this.deps.warm(img, tile, signal), signal);
          asked.catch(() => warmed.get(key) === asked && warmed.delete(key));
          if (warmed.size > 4000) warmed.clear();
          warmed.set(key, asked);
          p = asked;
        }
        return p.catch(() => undefined);
      }),
    );
  }
}

/** Tests: forget the tiles fetched. */
export const resetPrefetch = () => warmed.clear();

// ---- on the map ----

/** Where the map shows a listed place (placesLayer.ts placeCamera): its point at POINT_ZOOM, or its outline fitted. */
function spotOf(map: MapLibreMap, p: Listed, padding: PaddingOptions): Spot | null {
  const cam = placeCamera(p);
  if ("center" in cam) return { lat: p.lat, lon: p.lon, zoom: cam.zoom, at: cam.center };
  const zoom = map.cameraForBounds(cam.bounds, { padding, maxZoom: 18 })?.zoom;
  const [w, s, e, n] = cam.bounds;
  return zoom === undefined ? null : { lat: p.lat, lon: p.lon, zoom, at: [(w + e) / 2, (s + n) / 2] };
}

const fetchTile = (img: YearImagery, tile: string, signal: AbortSignal) => {
  const [z, y, x] = tile.split("/").map(Number) as [number, number, number];
  if (img.kind !== "sentinel") return warmTile(z, y, x, img.kind === "wayback" ? img.release.num : null, signal);
  const url = img.sentinel.tiles.replace("{z}", String(z)).replace("{y}", String(y)).replace("{x}", String(x));
  return fetch(url, { signal }).then(async (r) => void (await r.arrayBuffer()));
};

let current: Prefetcher | null = null;

/** A place the user is about to look at (its preview card shows): fetched next. */
export const prefetchFirst = (placeId: string) => current?.prioritize(placeId);

/** Fetches ahead for the round on the map while it is shown (MapPane). */
export function useImageryPrefetch(map: MapLibreMap | null, padding: PaddingOptions) {
  const { places } = usePicked();
  const selected = useApp2((s) => s.selected);
  const ry = roundYears(useApp2((s) => (s.view ? shownRound(s.view) : null)) as Round | null);
  const live = useRef({ places, padding });
  useEffect(() => {
    live.current = { places, padding };
  });
  const years = prefetchYears(ry).join(",");
  const key = map && years ? `${ry!.key}:${years}` : null;
  useEffect(() => {
    if (!map || !key) return;
    const find = (id: string) => live.current.places.find((p) => p.place_id === id);
    const pf = new Prefetcher(years.split(",").map(Number), {
      spotOf: (id) => {
        const p = find(id);
        return p ? spotOf(map, p, live.current.padding) : null;
      },
      lookup: (year, s, get, signal) => imageryFor(year, s.lat, s.lon, s.zoom, get, PROBE_MS, signal),
      warm: fetchTile,
      get: (url, init) => fetch(url, init),
    });
    current = pf;
    pf.update(live.current.places.map((p) => p.place_id));
    return () => {
      pf.stop();
      if (current === pf) current = null;
    };
    // Only when another round (or map) is shown; the list and padding are read when a job runs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, key]);
  useEffect(() => {
    current?.update(places.map((p) => p.place_id));
  }, [places]);
  useEffect(() => {
    if (selected) current?.prioritize(selected);
  }, [selected]);
}
