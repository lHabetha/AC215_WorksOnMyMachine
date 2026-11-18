// What the map's year slider (YearSlider.tsx) shows: the years of the round on the map, and the year's imagery under
// the places (lib/wayback.ts picks it; here it goes on the map as a raster layer just above today's basemap).
import { useEffect, useRef, useState } from "react";
import type { MapSourceDataEvent, Map as MapLibreMap, RasterSourceSpecification } from "maplibre-gl";
import type { components } from "../api/schema";
import { waybackFillTiles } from "../lib/imageryFill";
import { FIRST_YEAR, LATEST_YEAR, imageryFor, knownImagery, waybackCredit, type YearImagery } from "../lib/wayback";

export type Round = components["schemas"]["RoundData"];

export interface RoundYears {
  key: string; // the round, so a new one sets the slider again
  year: number;
  yearFrom: number | null; // a change round's earlier year
  direction: "gained" | "lost" | null;
}

const clampYear = (y: number) => Math.min(LATEST_YEAR, Math.max(FIRST_YEAR, Math.round(y)));

/** The years of the round the map shows. */
export function roundYears(r: Round | null | undefined): RoundYears | null {
  if (!r) return null;
  const year = clampYear(typeof r.year === "number" ? r.year : LATEST_YEAR);
  const yearFrom = typeof r.year_from === "number" && r.year_from !== r.year ? clampYear(r.year_from) : null;
  const direction = r.direction === "gained" || r.direction === "lost" ? r.direction : null;
  return { key: `${r.round_id}/${year}/${yearFrom}`, year, yearFrom, direction };
}

/** Where the slider starts for a round: its year; for a change round the year that shows what was found (gained:
 * the later year, lost: the earlier one). No round: today. */
export function startYear(r: RoundYears | null): number {
  if (!r) return LATEST_YEAR;
  return r.yearFrom !== null && r.direction === "lost" ? r.yearFrom : r.year;
}

/** The year the slider's swap button shows: a change round's other year; otherwise, from the round's year, the far
 * end of the slider (a 2025 round: 2017; an older-year round: 2025), and back (Linus, 18 Nov: a "got built since"
 * question that ended as a 2025 search had no one-click before/after). */
export function compareYear(r: RoundYears | null, year: number): number {
  if (r?.yearFrom != null) {
    const [a, b] = [r.yearFrom, r.year].sort((x, y) => x - y) as [number, number];
    return year === a ? b : a;
  }
  const home = startYear(r);
  return year === home ? (home === LATEST_YEAR ? FIRST_YEAR : LATEST_YEAR) : home;
}

// ---- the year's imagery on the map ----

/** The id of the year's imagery layer (and its source); each new imagery gets `imagery-year-<n>`. */
export const YEAR_LAYER = "imagery-year";
export const BASE_LAYER = "imagery"; // today's basemap (MapPane.tsx)

/** A year's imagery on a map: its layer (= source) id, what it shows. */
interface OnMap {
  id: string;
  key: string;
  img: YearImagery;
}
/** Per map: the year's layer that has loaded (`shown`), and the one loading over it (`coming`). */
interface Layers {
  shown: OnMap | null;
  coming: OnMap | null;
  stop?: () => void;
}
const onMaps = new WeakMap<MapLibreMap, Layers>();
let layerSeq = 0;

const keyOf = (img: YearImagery | null) =>
  !img || img.kind === "today" ? "" : img.kind === "wayback" ? `wb${img.release.num}` : img.sentinel.layer;

/** The same photo (capture day and provider) from another Wayback release: a later release shows the photo of an
 * older one where nothing newer came in, so one photo is often the choice for two or three years (Worcester, MA: the
 * Jun 2021 photo for 2020, 2021 and 2022, from three releases). The map keeps the release it has then. */
const samePhoto = (a: YearImagery, b: YearImagery) =>
  a.kind === "wayback" &&
  b.kind === "wayback" &&
  a.capture.date === b.capture.date &&
  a.capture.provider === b.capture.provider;

function showBase(m: MapLibreMap, visible: boolean) {
  if (m.getLayer(BASE_LAYER)) m.setLayoutProperty(BASE_LAYER, "visibility", visible ? "visible" : "none");
}

function drop(m: MapLibreMap, id: string) {
  if (m.getLayer(id)) m.removeLayer(id);
  if (m.getSource(id)) m.removeSource(id);
}

/** Puts the year's imagery over today's basemap (under the places and the area), or takes it off. A new year's layer
 * loads over the one shown before, which goes (with today's basemap under it) only once the new one has loaded: a
 * Wayback release (filled where it has no tile, like the basemap) or the EOX mosaic covers the map entirely, so
 * switching years never flashes today's photo or the map's background (Linus, 18 Nov). The same photo from another
 * release keeps the layer shown (samePhoto). */
export function showImagery(m: MapLibreMap, img: YearImagery | null) {
  let s = onMaps.get(m);
  if (!s) onMaps.set(m, (s = { shown: null, coming: null }));
  const target = s.coming ?? s.shown;
  const key = keyOf(img);
  if ((target?.key ?? "") === key) return;
  if (img && target && samePhoto(target.img, img)) return;
  s.stop?.();
  s.stop = undefined;
  if (s.coming) drop(m, s.coming.id); // superseded before it loaded: the one shown stays
  s.coming = null;
  if (!img || img.kind === "today") {
    if (s.shown) drop(m, s.shown.id);
    s.shown = null;
    showBase(m, true);
    return;
  }
  const id = `${YEAR_LAYER}-${++layerSeq}`;
  const source: RasterSourceSpecification =
    img.kind === "wayback"
      ? {
          type: "raster",
          tiles: [waybackFillTiles(img.release.num)],
          tileSize: 256,
          maxzoom: 19,
          attribution: waybackCredit(img.release),
        }
      : // Sentinel-2 is 10 m: tiles past z14 are only enlarged, so MapLibre enlarges z14 itself.
        { type: "raster", tiles: [img.sentinel.tiles], tileSize: 256, maxzoom: 14, attribution: img.sentinel.credit };
  m.addSource(id, source);
  const layers = m.getStyle().layers ?? [];
  const below = s.shown && m.getLayer(s.shown.id) ? s.shown.id : BASE_LAYER;
  const above = layers[layers.findIndex((l) => l.id === below) + 1]?.id;
  m.addLayer({ id, type: "raster", source: id }, above);
  const coming: OnMap = { id, key, img };
  s.coming = coming;
  const layersOf = s;
  const onData = (e: MapSourceDataEvent) => {
    if (e.sourceId !== id || !m.getSource(id) || !m.isSourceLoaded(id)) return;
    stop();
    if (layersOf.shown) drop(m, layersOf.shown.id);
    layersOf.shown = coming;
    layersOf.coming = null;
    showBase(m, false);
  };
  const stop = () => {
    m.off("sourcedata", onData);
    if (layersOf.stop === stop) layersOf.stop = undefined;
  };
  m.on("sourcedata", onData);
  s.stop = stop;
}

const MOVE_MS = 400; // after the map stops: the photo at the new centre
const YEAR_MS = 150; // after the thumb stops

export interface Point {
  lat: number;
  lon: number;
}

/** Where the year's photo is looked up: the picked result's own point while it is in view (the point the prefetch
 * asked for, imageryPrefetch.ts, so the answer is already cached; a fitted outline's centre is not the point), else
 * the map centre. */
export function lookupPoint(center: Point, picked: Point | null, inView: (p: Point) => boolean): Point {
  return picked && inView(picked) ? picked : center;
}

/** The imagery for the year at the map centre (or the picked result, `picked`), put on the map; null while it is
 * looked up (the old year's layer stays until then, and the slider says it is looking). Today's basemap needs no
 * lookup, only the photo date while the slider is open. A lookup superseded by a newer one (the map moved again,
 * another year) is aborted. */
export function useYearImagery(
  map: MapLibreMap,
  year: number,
  open: boolean,
  picked: Point | null = null,
): YearImagery | null {
  const [shown, setShown] = useState<{ year: number; img: YearImagery } | null>(null);
  // Read when a lookup runs (a pick moves the map, and its moveend looks up there).
  const anchor = useRef(picked);
  useEffect(() => {
    anchor.current = picked;
  });
  useEffect(() => {
    let seq = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let asking: AbortController | undefined;
    const ask = year !== LATEST_YEAR || open;
    const run = () => {
      const mine = ++seq;
      asking?.abort();
      asking = undefined;
      if (!ask) {
        showImagery(map, null);
        setShown({ year, img: { kind: "today", capture: null } });
        return;
      }
      const c = map.getCenter();
      const at = lookupPoint({ lat: c.lat, lon: c.lng }, anchor.current, (p) =>
        map.getBounds().contains([p.lon, p.lat]),
      );
      const zoom = map.getZoom();
      const put = (img: YearImagery) => {
        showImagery(map, img);
        setShown({ year, img });
      };
      // What is known already goes on the map at once (today's basemap, a release chosen here before, also at
      // another zoom); else the first photo that answers, until every release has. A better choice that comes in
      // after the answer (releases that were slow) goes on the map too.
      const known = knownImagery(year, at.lat, at.lon, zoom);
      if (known) put(known);
      const ctrl = (asking = new AbortController());
      let answered = false;
      let better: YearImagery | null = null; // came in before the answer to a known spot: it wins
      const update = (img: YearImagery) => {
        if (mine !== seq || ctrl.signal.aborted) return;
        if (answered || !known) put(img);
        else better = img;
      };
      void imageryFor(year, at.lat, at.lon, zoom, undefined, undefined, ctrl.signal, update).then((img) => {
        if (mine !== seq || ctrl.signal.aborted) return;
        answered = true;
        put(better ?? img);
      });
    };
    const later = (ms: number) => {
      clearTimeout(timer);
      timer = setTimeout(run, ms);
    };
    const onMove = () => later(MOVE_MS);
    later(YEAR_MS);
    if (ask) map.on("moveend", onMove);
    return () => {
      seq++;
      asking?.abort();
      clearTimeout(timer);
      map.off("moveend", onMove);
    };
  }, [map, year, open]);
  return shown?.year === year ? shown.img : null;
}
