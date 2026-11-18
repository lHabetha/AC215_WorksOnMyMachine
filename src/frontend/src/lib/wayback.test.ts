import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  candidates,
  captureUrl,
  closest,
  dateWords,
  imageryFor,
  knownImagery,
  metadataLayer,
  parseCapture,
  parseReleases,
  resetWayback,
  sentinel,
  waybackTileUrl,
  WAYBACK_CONFIG,
  type Fetch,
  type Release,
} from "./wayback";

// Real data: every Wayback release's date, and the photo each shows at the map centre near Worcester, MA
// (42.27, -71.80, zoom 16 = metadata layer 7), read from each release's metadata service on 5 Nov 2026. The releases
// of 2017 show an Aug 2016 photo; the May 2017 photo first appears in Jun 2018.
const RELEASE_DATES = (
  "2014-02-20 2014-03-26 2014-04-30 2014-05-14 2014-06-11 2014-06-25 2014-07-02 2014-07-30 2014-09-17 2014-10-01 " +
  "2014-10-29 2014-11-12 2014-12-03 2014-12-18 2014-12-30 2015-01-21 2015-02-18 2015-03-18 2015-03-25 2015-04-15 " +
  "2015-04-30 2015-05-13 2015-06-24 2015-07-08 2015-08-19 2015-09-02 2015-09-16 2015-09-30 2015-10-14 2015-10-28 " +
  "2015-11-18 2015-12-16 2016-01-13 2016-02-04 2016-02-17 2016-03-02 2016-03-16 2016-04-20 2016-04-28 2016-05-11 " +
  "2016-06-13 2016-07-06 2016-07-20 2016-08-11 2016-08-31 2016-09-14 2016-10-12 2016-10-25 2016-11-16 2016-12-07 " +
  "2016-12-20 2017-01-11 2017-01-25 2017-02-08 2017-02-27 2017-03-15 2017-03-29 2017-04-19 2017-05-03 2017-05-17 " +
  "2017-05-31 2017-06-14 2017-06-27 2017-07-14 2017-08-10 2017-08-30 2017-09-13 2017-10-04 2017-10-25 2017-11-16 " +
  "2018-01-08 2018-01-18 2018-01-31 2018-02-23 2018-03-14 2018-03-28 2018-04-11 2018-04-25 2018-05-16 2018-06-06 " +
  "2018-06-27 2018-07-25 2018-08-15 2018-09-06 2018-09-26 2018-10-17 2018-11-07 2018-11-29 2018-12-14 2019-01-09 " +
  "2019-01-31 2019-02-21 2019-03-13 2019-04-03 2019-04-24 2019-05-15 2019-06-05 2019-06-26 2019-07-17 2019-08-07 " +
  "2019-08-28 2019-09-18 2019-10-09 2019-10-30 2019-12-12 2020-01-08 2020-01-30 2020-02-20 2020-03-23 2020-04-08 " +
  "2020-04-29 2020-05-20 2020-06-10 2020-07-01 2020-07-22 2020-08-12 2020-09-02 2020-09-23 2020-10-14 2020-11-18 " +
  "2020-12-16 2021-01-13 2021-02-24 2021-03-17 2021-04-08 2021-04-28 2021-05-19 2021-06-09 2021-06-30 2021-07-21 " +
  "2021-08-11 2021-09-01 2021-09-28 2021-10-13 2021-11-03 2021-11-30 2021-12-21 2022-01-12 2022-02-02 2022-02-24 " +
  "2022-03-16 2022-04-06 2022-04-27 2022-05-18 2022-06-08 2022-06-29 2022-07-21 2022-08-10 2022-08-31 2022-09-21 " +
  "2022-10-12 2022-11-02 2022-12-14 2023-01-11 2023-02-23 2023-03-15 2023-04-05 2023-05-03 2023-06-13 2023-06-29 " +
  "2023-08-10 2023-08-31 2023-10-11 2023-11-01 2023-12-07 2024-01-18 2024-02-08 2024-03-07 2024-03-28 2024-05-09 " +
  "2024-06-06 2024-06-27 2024-08-15 2024-09-19 2024-10-10 2024-11-18 2024-12-12 2025-01-30 2025-02-27 2025-03-27 " +
  "2025-04-24 2025-05-29 2025-06-26 2025-07-31 2025-09-04 2025-09-25 2025-10-23 2025-11-20 2025-12-18 2026-01-29 " +
  "2026-02-26 2026-03-26 2026-04-30 2026-05-28 2026-06-30 2026-08-05 2026-09-24 2026-10-29"
).split(" ");
/** The release from which each photo is shown there (until the next one). */
const WORCESTER: [string, string][] = [
  ["2014-02-20", "2011-04-08"],
  ["2015-07-08", "2014-07-21"],
  ["2017-02-08", "2016-08-03"],
  ["2018-01-08", "2016-03-30"], // an older photo came back
  ["2018-06-06", "2017-05-04"],
  ["2019-06-05", "2018-10-16"],
  ["2020-07-01", "2019-04-03"],
  ["2022-02-24", "2021-06-29"],
  ["2024-03-07", "2023-07-12"],
  ["2025-04-24", "2024-10-08"],
  ["2026-03-26", "2025-08-30"],
  ["2026-08-05", "2025-03-18"],
];
const photoOn = (releaseDate: string) => WORCESTER.filter(([from]) => from <= releaseDate).at(-1)![1];

const releases: Release[] = RELEASE_DATES.map((date, i) => ({
  num: 1000 + i,
  date,
  tiles: `https://tiles.example/${1000 + i}/{z}/{y}/{x}`,
  metadata: `https://meta.example/r${1000 + i}/MapServer`,
}));
// In the real config the release numbers are not in date order: listed newest first here.
const config = Object.fromEntries(
  [...releases].reverse().map((r) => [
    String(r.num),
    {
      itemTitle: `World Imagery (Wayback ${r.date})`,
      itemURL: r.tiles.replace("{z}/{y}/{x}", "{level}/{row}/{col}"),
      metadataLayerUrl: r.metadata,
    },
  ]),
);
const answer = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body });
const feature = (yyyymmdd: number, provider = "Maxar") => ({
  features: [{ attributes: { SRC_DATE: yyyymmdd, SRC_DATE2: null, NICE_DESC: provider } }],
});
/** A fetch that answers the config, and each release's photo from `photo` (null: none there). */
function fakeFetch(photo: (r: Release) => string | null) {
  return vi.fn<Fetch>(async (url) => {
    if (url === WAYBACK_CONFIG) return answer(config);
    const r = releases.find((x) => url.startsWith(x.metadata + "/"))!;
    const p = photo(r);
    return answer(p ? feature(Number(p.replaceAll("-", ""))) : { features: [] });
  });
}

beforeEach(() => resetWayback());

describe("parseReleases", () => {
  it("sorts by the date in the title and turns the tile URL into {z}/{y}/{x}", () => {
    const rs = parseReleases(config);
    expect(rs.map((r) => r.date)).toEqual(RELEASE_DATES);
    expect(rs[0]).toEqual(releases[0]);
  });
  it("leaves out entries without a date, tiles or metadata", () => {
    const bad = { "1": { itemTitle: "World Imagery" }, "2": { itemTitle: "(Wayback 2020-01-01)" } };
    expect(parseReleases(bad)).toEqual([]);
  });
});

describe("candidates", () => {
  it("asks the first release of each quarter of the year and the next, and of each half of the year after", () => {
    expect(candidates(releases, 2017).map((r) => r.date)).toEqual([
      "2017-01-11",
      "2017-04-19",
      "2017-07-14",
      "2017-10-04",
      "2018-01-08",
      "2018-04-11",
      "2018-07-25",
      "2018-10-17",
      "2019-01-09",
      "2019-07-17",
    ]);
    expect(candidates(releases, 2024).map((r) => r.date)).toEqual([
      "2024-01-18",
      "2024-05-09",
      "2024-08-15",
      "2024-10-10",
      "2025-01-30",
      "2025-04-24",
      "2025-07-31",
      "2025-10-23",
      "2026-01-29",
      "2026-08-05",
    ]);
  });
  it("asks only releases that exist", () => {
    expect(candidates(releases.slice(0, 5), 2017)).toEqual([]);
  });
});

describe("closest (year -> release)", () => {
  const pick = (year: number) =>
    closest(
      year,
      candidates(releases, year).map((release) => ({
        release,
        capture: { date: photoOn(release.date), provider: null },
      })),
    );

  it("picks the release by the photo's real date, not the release date (Worcester, MA)", () => {
    // No release of 2017 has a 2017 photo there; the May 2017 one is in the 2018-19 releases (a tie: the newest).
    expect(pick(2017)).toMatchObject({ release: { date: "2019-01-09" }, capture: { date: "2017-05-04" } });
    expect(pick(2018)?.capture.date).toBe("2018-10-16");
    expect(pick(2019)?.capture.date).toBe("2019-04-03");
    expect(pick(2023)?.capture.date).toBe("2023-07-12");
    expect(pick(2024)?.capture.date).toBe("2024-10-08");
  });

  it("takes the nearest photo within a year when the year has none", () => {
    expect(pick(2020)?.capture.date).toBe("2021-06-29"); // 363 days from 1 Jul 2020; Apr 2019 is 455
    expect(pick(2022)?.capture.date).toBe("2021-06-29"); // 367 days from 1 Jul 2022; Jul 2023 is 376
  });

  it("measures from 1 July and breaks a tie by the newer release (the backend's esri.closest does the same)", () => {
    const [a, b] = [releases[100]!, releases[120]!];
    const p = (release: Release, date: string) => ({ release, capture: { date, provider: null } });
    expect(closest(2017, [p(a, "2017-07-01"), p(b, "2017-07-03")])?.release).toBe(a);
    expect(closest(2017, [p(b, "2017-06-30"), p(a, "2017-07-02")])?.release).toBe(b); // a tie: the newer
    expect(closest(2017, [p(b, "2017-03-01"), p(a, "2017-03-01")])?.release).toBe(b);
  });

  it("gives null when no photo is within a year", () => {
    const at = (date: string | null) => [{ release: releases[100]!, capture: date ? { date, provider: null } : null }];
    expect(closest(2017, at("2011-04-08"))).toBeNull();
    expect(closest(2017, at("2015-12-31"))).toBeNull();
    expect(closest(2017, at("2016-01-01"))).not.toBeNull();
    expect(closest(2017, at("2018-12-31"))).not.toBeNull();
    expect(closest(2017, at("2019-01-01"))).toBeNull();
    expect(closest(2017, at(null))).toBeNull();
  });
});

describe("imageryFor", () => {
  it("asks each candidate release once at the map centre's layer and uses the closest photo", async () => {
    const get = fakeFetch((r) => photoOn(r.date));
    const img = await imageryFor(2017, 42.27, -71.8, 16, get);
    expect(img).toMatchObject({ kind: "wayback", capture: { date: "2017-05-04", provider: "Maxar" } });
    expect(dateWords(img)).toBe("photo May 2017");
    const urls = get.mock.calls.map((c) => c[0]).filter((u) => u !== WAYBACK_CONFIG);
    expect(urls).toHaveLength(10);
    expect(urls.every((u) => u.includes("/7/query?") && u.includes("geometry=-71.80000,42.27000"))).toBe(true);
    // The same place and year again: from the cache.
    await imageryFor(2017, 42.27, -71.8, 16, get);
    expect(get).toHaveBeenCalledTimes(11);
    // The release's tiles can now be loaded by imageryFill.
    if (img.kind === "wayback") expect(waybackTileUrl(img.release.num, 16, 1, 2)).toMatch(/\/16\/1\/2$/);
  });

  it("falls back to the year's Sentinel-2 mosaic when no photo is within a year, and says so", async () => {
    const img = await imageryFor(
      2019,
      42.27,
      -71.8,
      16,
      fakeFetch(() => "2011-04-08"),
    );
    expect(img).toMatchObject({ kind: "sentinel", why: "no-photo", sentinel: { layer: "s2cloudless-2019_3857" } });
    expect(dateWords(img)).toBe("Sentinel-2 · no photo within a year");
  });

  it("uses Sentinel-2 without asking when zoomed out to Earthstar's undated mosaic", async () => {
    const get = fakeFetch(() => "2019-01-01");
    expect(await imageryFor(2019, 42.27, -71.8, 9, get)).toMatchObject({ kind: "sentinel", why: "zoomed-out" });
    expect(get).not.toHaveBeenCalled();
  });

  it("says the dates could not be read when Esri does not answer", async () => {
    const img = await imageryFor(
      2019,
      42.27,
      -71.8,
      16,
      vi.fn<Fetch>(async () => answer({}, 503)),
    );
    expect(img).toMatchObject({ kind: "sentinel", why: "unavailable" });
    expect(dateWords(img)).toBe("Sentinel-2 · photo dates unavailable");
  });

  it("leaves out a release whose metadata does not answer in time", async () => {
    const slow = fakeFetch((r) => photoOn(r.date));
    const get = vi.fn<Fetch>(
      (url) => (url.includes("/r1089/") ? new Promise(() => {}) : slow(url)), // the 2019-01-09 release hangs
    );
    const img = await imageryFor(2017, 42.27, -71.8, 16, get, 50);
    expect(img).toMatchObject({ kind: "wayback", release: { date: "2018-10-17" }, capture: { date: "2017-05-04" } });
  });

  it("keeps the release it showed at a spot when a lookup there misses a release", async () => {
    let hang = false;
    const ok = fakeFetch((r) => photoOn(r.date));
    const get = vi.fn<Fetch>((url) => (hang && url.includes("/r1089/") ? new Promise(() => {}) : ok(url)));
    const first = await imageryFor(2017, 42.27, -71.8, 16, get, 50);
    expect(first).toMatchObject({ kind: "wayback", release: { date: "2019-01-09" } });
    resetWayback("photos"); // as if the photos had been forgotten; the 2019-01-09 release is slow this time
    hang = true;
    const again = await imageryFor(2017, 42.2702, -71.8001, 16, get, 50); // ~20 m away: the same spot
    expect(again).toBe(first); // not the 2018-10-17 release for a moment
  });

  it("stops waiting when superseded, and its answers still fill the cache for going back (Linus, 18 Nov)", async () => {
    const ok = fakeFetch((r) => photoOn(r.date));
    let release!: () => void;
    const gate = new Promise<void>((go) => (release = go));
    const inits: unknown[] = [];
    const get = vi.fn<Fetch>((url, init) => {
      if (url === WAYBACK_CONFIG) return ok(url);
      inits.push(init);
      return gate.then(() => ok(url));
    });
    const ctrl = new AbortController();
    const asked = imageryFor(2017, 42.27, -71.8, 16, get, 5000, ctrl.signal);
    await vi.waitFor(() => expect(inits).toHaveLength(10));
    expect(inits.every((i) => i === undefined)).toBe(true); // the slider's requests are never aborted
    ctrl.abort(); // the user moved on to another year
    await asked; // at once, without waiting for Esri
    release(); // the requests answer anyway
    await vi.waitFor(() => expect(get.mock.results.length).toBe(11));
    await new Promise((r) => setTimeout(r, 0));
    // Back to that year: nothing asked again, the photo is there.
    const t = performance.now();
    expect(await imageryFor(2017, 42.27, -71.8, 16, get)).toMatchObject({ capture: { date: "2017-05-04" } });
    expect(get).toHaveBeenCalledTimes(11);
    expect(performance.now() - t).toBeLessThan(40);
  });

  it("aborts the prefetch's (background) requests with its signal, and asks again at the same spot afterwards", async () => {
    const signals: AbortSignal[] = [];
    const ok = fakeFetch((r) => photoOn(r.date));
    const get = Object.assign(
      vi.fn<Fetch>((url, init) => {
        if (url === WAYBACK_CONFIG) return ok(url);
        signals.push(init!.signal!);
        return new Promise((_, fail) => init!.signal!.addEventListener("abort", () => fail(new Error("aborted"))));
      }),
      { background: true },
    );
    const ctrl = new AbortController();
    const asked = imageryFor(2017, 42.27, -71.8, 16, get, 5000, ctrl.signal);
    await vi.waitFor(() => expect(signals).toHaveLength(10));
    ctrl.abort();
    await asked;
    expect(signals.every((s) => s.aborted)).toBe(true);
    // Nothing aborted stays cached: the next lookup there asks Esri again and gets the photo.
    expect(await imageryFor(2017, 42.27, -71.8, 16, ok)).toMatchObject({ capture: { date: "2017-05-04" } });
  });

  it("never waits behind a request the prefetch still has in its queue: it asks too", async () => {
    const ok = fakeFetch((r) => photoOn(r.date));
    const queued = Object.assign(
      vi.fn<Fetch>((url) => (url === WAYBACK_CONFIG ? ok(url) : new Promise(() => {}))), // stuck in the queue
      { background: true },
    );
    void imageryFor(2017, 42.27, -71.8, 16, queued, 30_000, new AbortController().signal);
    await vi.waitFor(() => expect(queued).toHaveBeenCalledTimes(11));
    const slider = fakeFetch((r) => photoOn(r.date));
    const img = await imageryFor(2017, 42.27, -71.8, 16, slider, 50);
    expect(img).toMatchObject({ kind: "wayback", capture: { date: "2017-05-04" } }); // not "photo dates unavailable"
    expect(slider).toHaveBeenCalledTimes(10);
    // The prefetch, asking the same again, takes the slider's answers.
    queued.mockClear();
    await imageryFor(2017, 42.27, -71.8, 16, queued, 30_000, new AbortController().signal);
    expect(queued).not.toHaveBeenCalled();
  });

  it("puts a release that missed the time on the map once it answers", async () => {
    const ok = fakeFetch((r) => photoOn(r.date));
    let release!: () => void;
    const gate = new Promise<void>((go) => (release = go));
    // the 2018-07-25 release (the May 2017 photo, also in the 2019-01-09 one) is slow
    const get = vi.fn<Fetch>((url) => (url.includes("/r1081/") ? gate.then(() => ok(url)) : ok(url)));
    const update = vi.fn();
    const first = await imageryFor(2017, 42.27, -71.8, 16, get, 50, undefined, update);
    expect(first).toMatchObject({ capture: { date: "2017-05-04" }, release: { date: "2019-01-09" } });
    update.mockClear();
    release();
    // The same photo is in later releases too: the choice redone with it is the same, so nothing changes.
    await new Promise((r) => setTimeout(r, 10));
    expect(update).not.toHaveBeenCalled();
    expect(knownImagery(2017, 42.27, -71.8, 16)).toEqual(first);
  });

  it("gives the better choice to update when a slow release changes it", async () => {
    // Only the slow release has a photo of the year.
    const get0 = fakeFetch((r) => (r.date === "2018-07-25" ? "2017-05-04" : "2011-04-08"));
    let release!: () => void;
    const gate = new Promise<void>((go) => (release = go));
    const get = vi.fn<Fetch>((url) => (url.includes("/r1081/") ? gate.then(() => get0(url)) : get0(url)));
    const update = vi.fn();
    const first = await imageryFor(2017, 42.27, -71.8, 16, get, 50, undefined, update);
    expect(first).toMatchObject({ kind: "sentinel", why: "no-photo" });
    release();
    await vi.waitFor(() =>
      expect(update).toHaveBeenLastCalledWith(
        expect.objectContaining({ capture: expect.objectContaining({ date: "2017-05-04" }) }),
      ),
    );
    expect(knownImagery(2017, 42.27, -71.8, 16)).toMatchObject({ kind: "wayback", release: { date: "2018-07-25" } });
  });

  it("shows Sentinel-2 while every release is slow, then the photo once they answer", async () => {
    const ok = fakeFetch((r) => photoOn(r.date));
    let release!: () => void;
    const gate = new Promise<void>((go) => (release = go));
    const get = vi.fn<Fetch>((url) => (url === WAYBACK_CONFIG ? ok(url) : gate.then(() => ok(url))));
    const update = vi.fn();
    const first = await imageryFor(2017, 42.27, -71.8, 16, get, 20, undefined, update);
    expect(first).toMatchObject({ kind: "sentinel", why: "slow" }); // not "photo dates unavailable"
    expect(dateWords(first)).toBe("Sentinel-2 2017–18 · finding the photo…");
    expect(knownImagery(2017, 42.27, -71.8, 16)).toBeNull(); // nothing kept: the next lookup asks (the same requests)
    release();
    await vi.waitFor(() =>
      expect(update).toHaveBeenLastCalledWith(
        expect.objectContaining({ kind: "wayback", capture: expect.objectContaining({ date: "2017-05-04" }) }),
      ),
    );
    expect(get).toHaveBeenCalledTimes(11);
  });

  it("says the dates are unavailable once the slow releases fail", async () => {
    let fail!: () => void;
    const gate = new Promise<void>((go) => (fail = go));
    const ok = fakeFetch(() => null);
    const get = vi.fn<Fetch>((url) => (url === WAYBACK_CONFIG ? ok(url) : gate.then(() => answer({}, 503))));
    const update = vi.fn();
    expect(await imageryFor(2017, 42.27, -71.8, 16, get, 20, undefined, update)).toMatchObject({ why: "slow" });
    fail();
    await vi.waitFor(() => expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ why: "unavailable" })));
  });

  it("only a 2019 photo there: 2019 and 2020 both show it, from two releases (Linus, 18 Nov)", async () => {
    // Every release from Jul 2019 on shows the Apr 2019 photo; the older ones a 2016 photo.
    const get = fakeFetch((r) => (r.date >= "2019-07-01" ? "2019-04-03" : "2016-08-03"));
    const y2019 = await imageryFor(2019, 42.27, -71.8, 16, get);
    const y2020 = await imageryFor(2020, 42.27, -71.8, 16, get);
    expect(y2019).toMatchObject({ kind: "wayback", capture: { date: "2019-04-03" } });
    expect(y2020).toMatchObject({ kind: "wayback", capture: { date: "2019-04-03" } });
    // Two releases with the same photo: the map keeps the one it shows (yearImagery.ts showImagery).
    if (y2019.kind === "wayback" && y2020.kind === "wayback") expect(y2019.release).not.toBe(y2020.release);
    expect(await imageryFor(2021, 42.27, -71.8, 16, get)).toMatchObject({ kind: "sentinel", why: "no-photo" });
  });

  it("knows at once what it chose at a spot, also after zooming in there (Linus, 6 Nov)", async () => {
    const get = fakeFetch((r) => photoOn(r.date));
    expect(knownImagery(2017, 42.27, -71.8, 16)).toBeNull();
    expect(knownImagery(2017, 42.27, -71.8, 9)).toMatchObject({ kind: "sentinel", why: "zoomed-out" });
    expect(knownImagery(2025, 42.27, -71.8, 16)).toEqual({ kind: "today", capture: null }); // no date yet
    const img = await imageryFor(2017, 42.27, -71.8, 16, get);
    expect(knownImagery(2017, 42.2701, -71.8, 16)).toBe(img);
    expect(knownImagery(2017, 42.27, -71.8, 18.2)).toBe(img); // another zoom's layer: the same release for now
    expect(knownImagery(2018, 42.27, -71.8, 16)).toBeNull();
    await imageryFor(2025, 42.27, -71.8, 16, get);
    expect(knownImagery(2025, 42.27, -71.8, 16)).toEqual({
      kind: "today",
      capture: { date: "2025-03-18", provider: "Maxar" },
    });
  });

  it("shows the best photo so far while slow releases are still asked", async () => {
    const ok = fakeFetch((r) => photoOn(r.date));
    let release!: () => void;
    const gate = new Promise<void>((go) => (release = go));
    // every release but the 2018-06-06 one (May 2017 photo) answers at once
    const get = vi.fn<Fetch>((url) => (url.includes("/r1078/") ? gate.then(() => ok(url)) : ok(url)));
    const early = vi.fn();
    const asked = imageryFor(2017, 42.27, -71.8, 16, get, 5000, undefined, early);
    await vi.waitFor(() => expect(early).toHaveBeenCalled());
    expect(early.mock.calls.at(-1)![0]).toMatchObject({ kind: "wayback" });
    release();
    expect(await asked).toMatchObject({ capture: { date: "2017-05-04" } });
    expect(
      early.mock.calls.every(([img]) => img.capture.date !== "2017-05-04" || img.release.date !== "2018-06-06"),
    ).toBe(true); // the final answer comes from the lookup itself, not from early
  });

  it("answers a spot chosen without a slow release at once next time, and takes the slow one in behind it", async () => {
    const ok = fakeFetch((r) => photoOn(r.date));
    let release!: () => void;
    const gate = new Promise<void>((go) => (release = go));
    const get = vi.fn<Fetch>((url) => (url.includes("/r1089/") ? gate.then(() => ok(url)) : ok(url)));
    const first = await imageryFor(2017, 42.27, -71.8, 16, get, 50);
    expect(first).toMatchObject({ release: { date: "2018-10-17" } }); // without the slow 2019-01-09 release
    release(); // its answer comes in later
    const t = performance.now();
    expect(await imageryFor(2017, 42.27, -71.8, 16, get, 5000)).toBe(first); // no wait for the slow one again
    expect(performance.now() - t).toBeLessThan(40);
    await vi.waitFor(() =>
      expect(knownImagery(2017, 42.27, -71.8, 16)).toMatchObject({ release: { date: "2019-01-09" } }),
    );
  });

  it("2025 is today's basemap, dated by the newest release's photo", async () => {
    const img = await imageryFor(
      2025,
      42.27,
      -71.8,
      16,
      fakeFetch((r) => photoOn(r.date)),
    );
    expect(img).toEqual({ kind: "today", capture: { date: "2025-03-18", provider: "Maxar" } });
    expect(dateWords(img)).toBe("photo Mar 2025");
  });
});

describe("pieces", () => {
  it("reads the capture day from SRC_DATE, else SRC_DATE2", () => {
    expect(parseCapture(feature(20190403))).toEqual({ date: "2019-04-03", provider: "Maxar" });
    const fromMs = { features: [{ attributes: { SRC_DATE: null, SRC_DATE2: 1554249600000, NICE_DESC: "" } }] };
    expect(parseCapture(fromMs)).toEqual({ date: "2019-04-03", provider: null });
    expect(parseCapture({ features: [{ attributes: { SRC_DATE: null, SRC_DATE2: null } }] })).toBeNull();
    expect(parseCapture({ features: [] })).toBeNull();
  });
  it("maps a zoom to the metadata layer of the photo shown (23 - z, layers 4-13)", () => {
    expect(metadataLayer(16)).toBe(7);
    expect(metadataLayer(16.4)).toBe(7);
    expect(metadataLayer(22)).toBe(4);
    expect(metadataLayer(3)).toBe(13);
  });
  it("builds the metadata query", () => {
    expect(captureUrl(releases[0]!, 42.27, -71.8, 7)).toBe(
      "https://meta.example/r1000/MapServer/7/query?f=json&where=1%3D1&outFields=SRC_DATE,SRC_DATE2,NICE_DESC" +
        "&geometry=-71.80000,42.27000&geometryType=esriGeometryPoint&inSR=4326" +
        "&spatialRel=esriSpatialRelIntersects&returnGeometry=false",
    );
  });
  it("uses EOX's 2018 layer (2017 & 2018 data) for 2017, whose own layer covers Europe only", () => {
    expect(sentinel(2017)).toMatchObject({ layer: "s2cloudless-2018_3857", label: "2017–18" });
    expect(sentinel(2017).credit).toContain("Copernicus Sentinel data 2017 & 2018");
    expect(sentinel(2021).tiles).toBe(
      "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2021_3857/default/g/{z}/{y}/{x}.jpg",
    );
    const img = { kind: "sentinel", sentinel: sentinel(2017), why: "no-photo" } as const;
    expect(dateWords(img)).toBe("Sentinel-2 2017–18 · no photo within a year");
  });
});
