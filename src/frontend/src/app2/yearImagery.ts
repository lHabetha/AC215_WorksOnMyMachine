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

// ---- the year's imagery on the map ----

export const YEAR_LAYER = "imagery-year";
export const BASE_LAYER = "imagery"; // today's basemap (MapPane.tsx)
const shownKey = new WeakMap<MapLibreMap, string>();
const stopWaiting = new WeakMap<MapLibreMap, () => void>();

const keyOf = (img: YearImagery | null) =>
  !img || img.kind === "today" ? "" : img.kind === "wayback" ? `wb${img.release.num}` : img.sentinel.layer;

function showBase(m: MapLibreMap, visible: boolean) {
  if (m.getLayer(BASE_LAYER)) m.setLayoutProperty(BASE_LAYER, "visibility", visible ? "visible" : "none");
}

/** Hides today's basemap once the year's layer has loaded over it: a Wayback release (filled where it has no tile,
 * like the basemap) or the EOX mosaic covers it entirely, so its tiles would only be fetched to stay hidden. Until
 * then it shows through, so a new year never flashes the map's background. */
function hideBaseWhenLoaded(m: MapLibreMap) {
  const onData = (e: MapSourceDataEvent) => {
    if (e.sourceId !== YEAR_LAYER || !m.getSource(YEAR_LAYER) || !m.isSourceLoaded(YEAR_LAYER)) return;
    stop();
    showBase(m, false);
  };
  const stop = () => {
    m.off("sourcedata", onData);
    stopWaiting.delete(m);
  };
  m.on("sourcedata", onData);
  stopWaiting.set(m, stop);
}

/** Puts the year's imagery over today's basemap (under the places and the area), or takes it off. */
export function showImagery(m: MapLibreMap, img: YearImagery | null) {
  const key = keyOf(img);
  if ((shownKey.get(m) ?? "") === key) return;
  stopWaiting.get(m)?.();
  if (m.getLayer(YEAR_LAYER)) m.removeLayer(YEAR_LAYER);
  if (m.getSource(YEAR_LAYER)) m.removeSource(YEAR_LAYER);
  showBase(m, true);
  shownKey.set(m, key);
  if (!img || img.kind === "today") return;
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
  m.addSource(YEAR_LAYER, source);
  const layers = m.getStyle().layers ?? [];
  const above = layers[layers.findIndex((l) => l.id === "imagery") + 1]?.id;
  m.addLayer({ id: YEAR_LAYER, type: "raster", source: YEAR_LAYER }, above);
  hideBaseWhenLoaded(m);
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
      // another zoom); else the first photo that answers, until every release has.
      const known = knownImagery(year, at.lat, at.lon, zoom);
      if (known) put(known);
      const ctrl = (asking = new AbortController());
      const early = (img: YearImagery) => {
        if (mine === seq && !ctrl.signal.aborted && !known) put(img);
      };
      void imageryFor(year, at.lat, at.lon, zoom, undefined, undefined, ctrl.signal, early).then((img) => {
        if (mine !== seq || ctrl.signal.aborted) return;
        put(img);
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
