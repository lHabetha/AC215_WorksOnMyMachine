// Aerial imagery of an older year for /app2's year slider (YearSlider.tsx). Esri World Imagery Wayback keeps every
// release of World Imagery since Feb 2014 (allowed for this non-commercial use, the Esri decision); each release has a
// metadata service that gives the REAL capture date of the photo at a point. A release named "2017" can show a 2011
// photo (Worcester, MA), so a year is matched by capture date, never by release date. The rule is the backend's too
// (src/tools/earthgrep_tools/esri.py candidates/closest, docs/imagery.md "Which Wayback release"), so the map shows the
// release the agent checked: ask the candidates() at once at the map centre rounded to 0.001 deg (~100 m); of the
// photos captured within +-1 year of the year, the one closest to 1 July of the year wins, a tie the newer release.
// With none, the Sentinel-2 cloudless mosaic of that year (EOX, 10 m) instead, and the date text says so. 2025 (the
// newest year) is today's basemap, unchanged.
//
// Endpoints (each checked with curl on 5 Nov 2026, all answer with open CORS):
// - WAYBACK_CONFIG: the list of releases, {release number: {itemTitle "World Imagery (Wayback 2014-02-20)",
//   itemURL ".../tile/<n>/{level}/{row}/{col}", metadataLayerUrl ".../World_Imagery_Metadata_2014_r01/MapServer"}}
//   (198 releases). Release numbers are not in date order: releases are sorted by the date in their title.
// - itemURL: the release's tiles (JPEG). A tile unchanged since an older release answers 301 to that release's tile
//   (the redirect carries Access-Control-Allow-Origin: *); a tile with no imagery answers 404.
// - <metadataLayerUrl>/<layer>/query: one layer per scale (layer 0 = 1.9 cm ... 13 = 150 m; at zoom z the shown photo
//   is in layer 23 - z, as the Wayback app does it). SRC_DATE is the capture day (yyyymmdd), SRC_DATE2 the same in
//   epoch ms, NICE_DESC the provider ("Maxar", "USDA FSA"); zoom 11 and out is Earthstar's undated 15 m mosaic.
// - EOX WMTS (https://tiles.maps.eox.at/wmts/1.0.0/WMTSCapabilities.xml): layers s2cloudless-<year>_3857 for 2017-2025
//   (TileMatrixSet "g" = Google Maps tiling). The 2017 layer covers Europe only (empty PNG tiles over the US), so 2017
//   uses the 2018 layer, which EOX builds from Sentinel-2 data of 2017 & 2018. 2018 and later: CC BY-NC-SA 4.0.

export const WAYBACK_CONFIG = "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json";
export const FIRST_YEAR = 2017; // AlphaEarth's first year
export const LATEST_YEAR = 2025; // the newest layer: today's basemap
export const YEARS = Array.from({ length: LATEST_YEAR - FIRST_YEAR + 1 }, (_, i) => FIRST_YEAR + i);
/** Zoomed out this far (Earthstar's undated mosaic in every release) the Sentinel-2 mosaic is used without asking. */
export const MIN_PHOTO_ZOOM = 11.5;
/** A release's metadata service that has not answered by then is left out of the choice (they take 0.3-8 s; its
 * answer still fills the cache for the next time). */
export const PROBE_MS = 6000;

export interface Release {
  num: number; // the release number in the tile URL
  date: string; // release date, YYYY-MM-DD (not the photos' date)
  tiles: string; // tile URL template with {z}/{y}/{x}
  metadata: string; // the release's metadata MapServer
}

type ConfigEntry = { itemTitle?: string; itemURL?: string; metadataLayerUrl?: string };

/** The releases of the Wayback config, oldest first; entries without a date, tiles or metadata are left out. */
export function parseReleases(config: Record<string, ConfigEntry>): Release[] {
  const out: Release[] = [];
  for (const [k, v] of Object.entries(config)) {
    const date = /(\d{4}-\d{2}-\d{2})/.exec(v.itemTitle ?? "")?.[1];
    if (!date || !v.itemURL || !v.metadataLayerUrl || !/^\d+$/.test(k)) continue;
    const tiles = v.itemURL.replace("{level}", "{z}").replace("{row}", "{y}").replace("{col}", "{x}");
    out.push({ num: Number(k), date, tiles, metadata: v.metadataLayerUrl.replace(/\/+$/, "") });
  }
  return out.sort((a, b) => a.date.localeCompare(b.date) || a.num - b.num);
}

/** The releases asked for a year's photo: the first of each quarter of the year and of the next one, and of each half
 * of the year after (a photo is published months to ~2 years after it is taken: near Worcester, MA the May 2017 photo
 * is in the releases of Jun 2018 - May 2019). At most 10; the backend's esri.candidates() asks the same. */
export function candidates(releases: readonly Release[], year: number): Release[] {
  const spans: [string, string][] = [];
  const month = (y: number, m: number) => (m > 12 ? `${y + 1}-01-01` : `${y}-${String(m).padStart(2, "0")}-01`);
  for (const y of [year, year + 1]) for (const m of [1, 4, 7, 10]) spans.push([month(y, m), month(y, m + 3)]);
  for (const m of [1, 7]) spans.push([month(year + 2, m), month(year + 2, m + 6)]);
  return spans.flatMap(([from, to]) => releases.find((r) => r.date >= from && r.date < to) ?? []);
}

/** The metadata layer of the photo shown at a zoom (23 - z; the basemap stops at z19, so layer 4 and up). */
export const metadataLayer = (zoom: number) => Math.min(13, Math.max(4, 23 - Math.round(zoom)));

export interface Capture {
  date: string; // the photo's capture day, YYYY-MM-DD
  provider: string | null; // "Maxar", "USDA FSA"
}

const isoDay = (yyyymmdd: number) => {
  const s = String(yyyymmdd);
  return /^\d{8}$/.test(s) ? `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}` : null;
};

/** The capture of a metadata query's answer: its first feature with a date, or null (no photo, or undated). */
export function parseCapture(json: unknown): Capture | null {
  const features = (json as { features?: { attributes?: Record<string, unknown> }[] })?.features ?? [];
  for (const f of features) {
    const a = f.attributes ?? {};
    const date =
      (typeof a.SRC_DATE === "number" && isoDay(a.SRC_DATE)) ||
      (typeof a.SRC_DATE2 === "number" && new Date(a.SRC_DATE2).toISOString().slice(0, 10)) ||
      null;
    if (date) return { date, provider: typeof a.NICE_DESC === "string" && a.NICE_DESC ? a.NICE_DESC : null };
  }
  return null;
}

export const captureUrl = (r: Release, lat: number, lon: number, layer: number) =>
  `${r.metadata}/${layer}/query?f=json&where=1%3D1&outFields=SRC_DATE,SRC_DATE2,NICE_DESC` +
  `&geometry=${lon.toFixed(5)},${lat.toFixed(5)}&geometryType=esriGeometryPoint&inSR=4326` +
  `&spatialRel=esriSpatialRelIntersects&returnGeometry=false`;

const DAY_MS = 86_400_000;
const days = (iso: string) => Date.parse(`${iso}T00:00:00Z`) / DAY_MS;

export interface Probe {
  release: Release;
  capture: Capture | null;
}

/** The newer of two releases (by date, then number, as the backend sorts them). */
const newer = (a: Release, b: Release) => a.date > b.date || (a.date === b.date && a.num > b.num);

/** The release whose photo was taken closest to 1 July of the year, its capture year within +-1 of the year; a tie
 * goes to the newer release. Null when none is that close. The backend's esri.closest() picks the same. */
export function closest(year: number, probes: readonly Probe[]): { release: Release; capture: Capture } | null {
  const mid = days(`${year}-07-01`);
  let best: { release: Release; capture: Capture; d: number } | null = null;
  for (const p of probes) {
    if (!p.capture || Math.abs(Number(p.capture.date.slice(0, 4)) - year) > 1) continue;
    const d = Math.abs(days(p.capture.date) - mid);
    if (!best || d < best.d || (d === best.d && newer(p.release, best.release)))
      best = { release: p.release, capture: p.capture, d };
  }
  return best && { release: best.release, capture: best.capture };
}

export interface Sentinel {
  layer: string; // EOX layer id
  tiles: string;
  credit: string;
  label: string; // "2019", "2017–18"
}

/** The Sentinel-2 cloudless mosaic for a year (2017: the 2018 layer, made from 2017 & 2018 data; see the top). */
export function sentinel(year: number): Sentinel {
  const y = Math.min(LATEST_YEAR, Math.max(2018, year));
  const layer = `s2cloudless-${y}_3857`;
  const data = y === 2018 ? "2017 & 2018" : String(y);
  return {
    layer,
    tiles: `https://tiles.maps.eox.at/wmts/1.0.0/${layer}/default/g/{z}/{y}/{x}.jpg`,
    credit:
      `Sentinel-2 cloudless ${data} (https://cloudless.eox.at) by EOX IT Services GmbH ` +
      `(Contains modified Copernicus Sentinel data ${data}), CC BY-NC-SA 4.0`,
    label: year === 2017 ? "2017–18" : String(y),
  };
}

export type YearImagery =
  | { kind: "today"; capture: Capture | null } // today's basemap; the newest release's photo date at the centre
  | { kind: "wayback"; release: Release; capture: Capture }
  | { kind: "sentinel"; sentinel: Sentinel; why: "no-photo" | "zoomed-out" | "unavailable" | "slow" };

/** The credit of a Wayback release: the copyrightText of the releases' metadata services (the same in every release
 * checked, 2018-2026; Esri's "Geograpics" typo fixed). */
export const waybackCredit = (r: Release) =>
  `Imagery: Esri World Imagery Wayback, release ${r.date}. Source: Esri, DigitalGlobe, Earthstar Geographics, ` +
  `CNES/Airbus DS, USDA FSA, USGS, Aerogrid, IGN, IGP, and the GIS User Community`;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "Apr 2019" */
export const monthYear = (iso: string) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`;

/** The words next to the year: "photo Apr 2019", or what the map shows instead ("Sentinel-2 · no photo within a
 * year"; the year itself is next to them). */
export function dateWords(img: YearImagery | null): string {
  if (!img) return "finding the photo…";
  if (img.kind === "today") return img.capture ? `photo ${monthYear(img.capture.date)}` : "today's photo";
  if (img.kind === "wayback") return `photo ${monthYear(img.capture.date)}`;
  const s = img.sentinel.label.includes("–") ? `Sentinel-2 ${img.sentinel.label}` : "Sentinel-2";
  if (img.why === "zoomed-out") return `${s} · zoom in for photos`;
  if (img.why === "unavailable") return `${s} · photo dates unavailable`;
  if (img.why === "slow") return `${s} · finding the photo…`;
  return `${s} · no photo within a year`;
}

// ---- fetching (cached: a release's photo at a point never changes) ----

/** A fetch; `background` marks the prefetch's (app2/imageryPrefetch.ts): its requests wait in a queue and stop when
 * the round goes, so the slider never waits for one of them (captureAt asks itself). */
export type Fetch = ((
  url: string,
  init?: { signal?: AbortSignal },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>) & { background?: boolean };
const defaultFetch: Fetch = (url, init) => fetch(url, init);

let releasesPromise: Promise<Release[]> | null = null;
let loaded: Release[] | null = null; // the releases once the config is in (knownImagery reads them at once)
const byNum = new Map<number, Release>();

/** The Wayback releases (the config is fetched once per page; a failed fetch is tried again next time). */
export function loadReleases(get: Fetch = defaultFetch): Promise<Release[]> {
  releasesPromise ??= get(WAYBACK_CONFIG)
    .then(async (r) => {
      if (!r.ok) throw new Error(`Wayback config: ${r.status}`);
      const rs = parseReleases((await r.json()) as Record<string, ConfigEntry>);
      for (const x of rs) byNum.set(x.num, x);
      loaded = rs;
      return rs;
    })
    .catch((e: unknown) => {
      releasesPromise = null;
      throw e;
    });
  return releasesPromise;
}

/** A loaded release's tile URL (imageryFill.ts loads Wayback tiles through it); null before the config is loaded. */
export function waybackTileUrl(num: number, z: number, y: number, x: number): string | null {
  const r = byNum.get(num);
  return r ? r.tiles.replace("{z}", String(z)).replace("{y}", String(y)).replace("{x}", String(x)) : null;
}

/** A photo asked for: its answer, whether the prefetch asked it (in its queue, stopped with the round), and done. */
interface Asked {
  p: Promise<Capture | null>;
  background: boolean;
  done: boolean;
}
const captures = new Map<string, Asked>();
const settled = new Map<string, Capture | null>(); // the answers that are in, by the same key (knownImagery)

/** `p`, or a rejection as soon as `signal` aborts (`p` itself goes on). */
function until<T>(p: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return p;
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise<T>((ok, fail) => {
    const stop = () => fail(signal.reason);
    signal.addEventListener("abort", stop, { once: true });
    p.then(ok, fail).finally(() => signal.removeEventListener("abort", stop));
  });
}

/** The photo of a release at a point (rounded to ~100 m) and zoom's layer; throws when the service cannot be read.
 * `signal` stops the wait (a lookup superseded by a newer one: another year, the map moved). The slider's request
 * itself goes on and its answer is cached, so going back to that year finds it (Linus, 18 Nov: switching between
 * older years kept asking again). Only the prefetch's requests (a `background` fetch) are stopped with its signal. A
 * slider lookup that finds the prefetch's request still pending asks too; the first answer counts. */
export function captureAt(
  r: Release,
  lat: number,
  lon: number,
  layer: number,
  get: Fetch = defaultFetch,
  signal?: AbortSignal,
): Promise<Capture | null> {
  const key = `${r.num}/${layer}/${lat.toFixed(3)},${lon.toFixed(3)}`;
  const background = get.background === true;
  let a = captures.get(key);
  if (!a || (a.background && !a.done && !background)) {
    const url = captureUrl(r, Number(lat.toFixed(3)), Number(lon.toFixed(3)), layer);
    const own = get(url, background && signal ? { signal } : undefined).then(async (res) => {
      if (!res.ok) throw new Error(`Wayback metadata ${r.num}: ${res.status}`);
      const json = await res.json();
      if ((json as { error?: unknown })?.error) throw new Error(`Wayback metadata ${r.num}: error`);
      return parseCapture(json);
    });
    const behind = a;
    const p = behind ? Promise.any([own, behind.p]).catch(() => own) : own;
    const mine: Asked = { p, background: background && !behind, done: false };
    p.then(
      (capture) => {
        mine.done = true;
        if (settled.size > 2000) settled.clear();
        settled.set(key, capture);
      },
      () => {
        if (captures.get(key) === mine) captures.delete(key); // not cached: asked again next time
      },
    );
    if (captures.size > 2000) captures.clear();
    captures.set(key, mine);
    a = mine;
  }
  return until(a.p, signal);
}

/** What was last shown for a year at a spot (year, layer, centre to ~100 m): a lookup there in which some releases
 * did not answer in time keeps it, so a slow probe does not switch the map to another release and back. */
const chosen = new Map<string, { img: YearImagery; complete: boolean }>();
/** The last choice for a year at a spot at any zoom's layer: shown at once after zooming in or out there, until the
 * lookup at the new layer answers (Linus, 6 Nov: switching years after zooming in took 6-10 s). */
const chosenNear = new Map<string, YearImagery>();
const spotKey = (lat: number, lon: number) => `${lat.toFixed(3)},${lon.toFixed(3)}`;
// Lookups whose choice is redone in the background (some releases did not answer in time), so one runs at a time.
const refreshing = new Set<string>();

/** Which imagery a choice shows: the same key, the same tiles. */
export const choiceKey = (img: YearImagery) =>
  img.kind === "today"
    ? "today"
    : img.kind === "wayback"
      ? `wb${img.release.num}/${img.capture.date}`
      : `${img.sentinel.layer}/${img.why}`;

/** What can be shown for a year at a point and zoom without asking anyone, or null: today's basemap (dated when the
 * newest release's photo date is already in), Sentinel-2 when zoomed out, the release chosen there before (at this
 * zoom's layer, else at another zoom's). The map shows it at once while imageryFor looks up the rest. */
export function knownImagery(year: number, lat: number, lon: number, zoom: number): YearImagery | null {
  const layer = metadataLayer(zoom);
  if (year >= LATEST_YEAR) {
    const newest = loaded?.at(-1);
    const key = newest && `${newest.num}/${layer}/${spotKey(lat, lon)}`;
    return { kind: "today", capture: (zoom >= MIN_PHOTO_ZOOM && key && settled.get(key)) || null };
  }
  if (zoom < MIN_PHOTO_ZOOM) return { kind: "sentinel", sentinel: sentinel(year), why: "zoomed-out" };
  return (
    chosen.get(`${year}/${layer}/${spotKey(lat, lon)}`)?.img ?? chosenNear.get(`${year}/${spotKey(lat, lon)}`) ?? null
  );
}

/** What the map shows for a year at a centre and zoom. `update` gets each better choice than the one the map has:
 * on a first lookup at a spot, the best photo among the releases that have answered so far, each time it changes,
 * while the rest are still asked; after the answer, the choice redone once releases that missed the time are in. A
 * spot chosen before answers at once; when some releases had not answered then, the choice is redone behind it. */
export async function imageryFor(
  year: number,
  lat: number,
  lon: number,
  zoom: number,
  get: Fetch = defaultFetch,
  probeMs = PROBE_MS,
  signal?: AbortSignal,
  update?: (img: YearImagery) => void,
): Promise<YearImagery> {
  const layer = metadataLayer(zoom);
  if (year >= LATEST_YEAR) {
    try {
      const newest = (await loadReleases(get)).at(-1);
      const capture = newest && zoom >= MIN_PHOTO_ZOOM ? await captureAt(newest, lat, lon, layer, get, signal) : null;
      return { kind: "today", capture };
    } catch {
      return { kind: "today", capture: null };
    }
  }
  if (zoom < MIN_PHOTO_ZOOM) return { kind: "sentinel", sentinel: sentinel(year), why: "zoomed-out" };
  let releases: Release[];
  try {
    releases = await loadReleases(get);
  } catch {
    return { kind: "sentinel", sentinel: sentinel(year), why: "unavailable" };
  }
  const spot = `${year}/${layer}/${spotKey(lat, lon)}`;
  const before = chosen.get(spot);
  if (before) {
    if (!before.complete && !refreshing.has(spot)) {
      refreshing.add(spot); // without the caller's signal: the answers are cached for the next time too
      const later = (img: YearImagery) => !signal?.aborted && update?.(img);
      void choose(releases, year, lat, lon, layer, get, probeMs, undefined, undefined, later)
        .then((img) => choiceKey(img) !== choiceKey(before.img) && later(img))
        .finally(() => refreshing.delete(spot));
    }
    return before.img;
  }
  return choose(releases, year, lat, lon, layer, get, probeMs, signal, update, update);
}

/** Asks the year's candidate releases at the spot (each up to probeMs) and keeps the closest photo as the spot's
 * choice. A lookup in which some releases did not answer keeps the release shown there before, so a slow probe does
 * not switch the map to another release and back. `early` gets the best photo so far while releases are asked;
 * `later` the choice redone once the releases that missed the time have answered, when it is another one. */
async function choose(
  releases: Release[],
  year: number,
  lat: number,
  lon: number,
  layer: number,
  get: Fetch,
  probeMs: number,
  signal?: AbortSignal,
  early?: (img: YearImagery) => void,
  later?: (img: YearImagery) => void,
): Promise<YearImagery> {
  const asked = candidates(releases, year);
  const spot = `${year}/${layer}/${spotKey(lat, lon)}`;
  const sofar: Probe[] = [];
  let told = "";
  let returned = false;
  let failed = 0; // releases whose metadata could not be read
  const answers = asked.map((release) =>
    captureAt(release, lat, lon, layer, get, signal).then(
      (capture): Probe => {
        const p = { release, capture };
        sofar.push(p);
        const best =
          early && !returned && sofar.length < asked.length && !signal?.aborted ? closest(year, sofar) : null;
        const img: YearImagery | null = best && { kind: "wayback", ...best };
        if (img && choiceKey(img) !== told) {
          told = choiceKey(img);
          early!(img);
        }
        return p;
      },
      () => {
        failed++;
        return null;
      },
    ),
  );
  const probes = await Promise.all(
    answers.map((answer) => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      return Promise.race([
        answer,
        new Promise<null>((done) => (timer = setTimeout(() => done(null), probeMs))),
      ]).finally(() => clearTimeout(timer));
    }),
  );
  returned = true;
  /** The choice from the photos in; with none in, "slow" while some are still asked. */
  const decide = (got: Probe[], asking: boolean): YearImagery => {
    const best = closest(year, got);
    if (best) return { kind: "wayback", ...best };
    const why = got.length ? "no-photo" : asking ? "slow" : "unavailable";
    return { kind: "sentinel", sentinel: sentinel(year), why };
  };
  const keep = (img: YearImagery, complete: boolean) => {
    if (chosen.size > 500) chosen.clear();
    if (chosenNear.size > 500) chosenNear.clear();
    chosen.set(spot, { img, complete });
    chosenNear.set(`${year}/${spotKey(lat, lon)}`, img);
  };
  const answered = probes.filter((p): p is Probe => p !== null);
  const complete = answered.length === asked.length;
  const before = chosen.get(spot);
  const img = !complete && before ? before.img : decide(answered, failed < asked.length);
  if (!(!complete && before) && answered.length && !signal?.aborted) keep(img, complete);
  if (!complete && !signal?.aborted) {
    // The releases that missed the time still answer (their requests go on; Esri's metadata services took up to 50 s
    // on 18 Nov): each answer redoes the choice, and a new one goes to `later`.
    const got = [...answered];
    let left = asked.length - answered.length;
    let current = img;
    answers.forEach((answer, i) => {
      if (probes[i] !== null) return;
      void answer.then((p) => {
        left--;
        if (signal?.aborted) return;
        if (p) got.push(p);
        const next = decide(got, left > 0);
        if (got.length) keep(next, got.length === asked.length);
        if (choiceKey(next) === choiceKey(current)) return;
        current = next;
        later?.(next);
      });
    });
  }
  return img;
}

/** Tests: forget the cached config, photos and choices; "photos": only the photos. */
export function resetWayback(what: "all" | "photos" = "all") {
  captures.clear();
  settled.clear();
  if (what === "photos") return;
  releasesPromise = null;
  loaded = null;
  byNum.clear();
  chosen.clear();
  chosenNear.clear();
  refreshing.clear();
}
