// What the map's year slider (YearSlider.tsx) shows: the years of the round on the map, and the year's imagery under
// the places (lib/wayback.ts picks it; here it goes on the map as a raster layer just above today's basemap).
import { useEffect, useState } from "react";
import type { Map as MapLibreMap, RasterSourceSpecification } from "maplibre-gl";
import type { components } from "../api/schema";
import { waybackFillTiles } from "../lib/imageryFill";
import { FIRST_YEAR, LATEST_YEAR, imageryFor, waybackCredit, type YearImagery } from "../lib/wayback";

// year_from and direction are in RoundData (agent_schemas.py) but not yet in the generated schema.d.ts.
export type Round = components["schemas"]["RoundData"] & {
  year_from?: number | null;
  direction?: "gained" | "lost" | null;
};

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

const YEAR_LAYER = "imagery-year";
const shownKey = new WeakMap<MapLibreMap, string>();

const keyOf = (img: YearImagery | null) =>
  !img || img.kind === "today" ? "" : img.kind === "wayback" ? `wb${img.release.num}` : img.sentinel.layer;

/** Puts the year's imagery over today's basemap (under the places and the area), or takes it off. */
export function showImagery(m: MapLibreMap, img: YearImagery | null) {
  const key = keyOf(img);
  if ((shownKey.get(m) ?? "") === key) return;
  if (m.getLayer(YEAR_LAYER)) m.removeLayer(YEAR_LAYER);
  if (m.getSource(YEAR_LAYER)) m.removeSource(YEAR_LAYER);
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
}

const MOVE_MS = 400; // after the map stops: the photo at the new centre
const YEAR_MS = 150; // after the thumb stops

/** The imagery for the year at the map centre, put on the map; null while it is looked up. Today's basemap needs no
 * lookup, only the photo date while the slider is open. */
export function useYearImagery(map: MapLibreMap, year: number, open: boolean): YearImagery | null {
  const [shown, setShown] = useState<{ year: number; img: YearImagery } | null>(null);
  useEffect(() => {
    let seq = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = year !== LATEST_YEAR || open;
    const run = () => {
      const mine = ++seq;
      if (!ask) {
        showImagery(map, null);
        setShown({ year, img: { kind: "today", capture: null } });
        return;
      }
      const c = map.getCenter();
      void imageryFor(year, c.lat, c.lng, map.getZoom()).then((img) => {
        if (mine !== seq) return;
        showImagery(map, img);
        setShown({ year, img });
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
      clearTimeout(timer);
      map.off("moveend", onMove);
    };
  }, [map, year, open]);
  return shown?.year === year ? shown.img : null;
}
