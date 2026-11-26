// Where a found place is, in words: the nearest town of public/towns.json (scripts/towns.py: GeoNames towns of 5,000
// people or more in the index's 49 countries), as "6 km NW of Amherst, MA", or "Amherst, MA" within 2 km. The file is
// fetched once, the first time places are listed; until it is in (or if it fails) a place keeps its region's name.
import { useEffect, useState } from "react";
import { regionName, useRegions } from "../lib/catalog";
import { NEAR_WORDS } from "../lib/words";
import { distanceKm } from "./results";
import type { Listed } from "./turn";

export interface Towns {
  name: string[];
  lat: number[];
  lon: number[];
  area: string[]; // the US state ("MA"), else the country ("FR")
}

const CELL = 1; // degrees per grid cell
const AT_KM = 2; // closer than this: the place is in the town
const MAX_RING = 4; // cells searched around a place (about 400 km); none nearer: no town

type Grid = Map<string, number[]>;
const cellKey = (lat: number, lon: number) => `${Math.floor(lat / CELL)},${Math.floor(lon / CELL)}`;

export function gridOf(t: Towns): Grid {
  const grid: Grid = new Map();
  t.name.forEach((_, i) => {
    const k = cellKey(t.lat[i]!, t.lon[i]!);
    const cell = grid.get(k);
    if (cell) cell.push(i);
    else grid.set(k, [i]);
  });
  return grid;
}

/** The nearest town to a point: its index and distance, or null with none within MAX_RING cells. */
export function nearestTown(t: Towns, grid: Grid, p: Pick<Listed, "lat" | "lon">) {
  const r0 = Math.floor(p.lat / CELL);
  const c0 = Math.floor(p.lon / CELL);
  let i = -1;
  let km = Infinity;
  for (let ring = 0; ring <= MAX_RING; ring++) {
    for (let r = r0 - ring; r <= r0 + ring; r++)
      for (let c = c0 - ring; c <= c0 + ring; c++) {
        if (Math.max(Math.abs(r - r0), Math.abs(c - c0)) !== ring) continue; // this ring's cells only
        for (const j of grid.get(`${r},${c}`) ?? []) {
          const d = distanceKm(p, { lat: t.lat[j]!, lon: t.lon[j]! });
          if (d < km) [i, km] = [j, d];
        }
      }
    // The next ring is at least `ring` cells away; a degree of longitude is shortest at the ring's far latitude.
    const far = Math.min(89, Math.abs(p.lat) + (ring + 1) * CELL);
    if (km < ring * CELL * 111.2 * Math.cos((far * Math.PI) / 180)) break;
  }
  return i < 0 ? null : { i, km };
}

const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"] as const;

/** The compass direction from a to b (8 points). */
export function bearing(a: Pick<Listed, "lat" | "lon">, b: Pick<Listed, "lat" | "lon">) {
  const r = Math.PI / 180;
  const y = Math.sin((b.lon - a.lon) * r) * Math.cos(b.lat * r);
  const x =
    Math.cos(a.lat * r) * Math.sin(b.lat * r) -
    Math.sin(a.lat * r) * Math.cos(b.lat * r) * Math.cos((b.lon - a.lon) * r);
  const deg = (Math.atan2(y, x) / r + 360) % 360;
  return COMPASS[Math.round(deg / 45) % 8]!;
}

/** "6 km NW of Amherst, MA", "Amherst, MA", or null with no town near. */
export function townWords(t: Towns, grid: Grid, p: Pick<Listed, "lat" | "lon">): string | null {
  const n = nearestTown(t, grid, p);
  if (!n) return null;
  const town = { lat: t.lat[n.i]!, lon: t.lon[n.i]! };
  const name = t.name[n.i]!;
  const area = t.area[n.i]!;
  return n.km < AT_KM ? NEAR_WORDS.at(name, area) : NEAR_WORDS.near(Math.round(n.km), bearing(town, p), name, area);
}

let loading: Promise<{ towns: Towns; grid: Grid }> | null = null;
const load = () =>
  (loading ??= fetch("/towns.json")
    .then((r) => {
      if (!r.ok) throw new Error(`towns.json: HTTP ${r.status}`);
      return r.json() as Promise<Towns>;
    })
    .then((towns) => ({ towns, grid: gridOf(towns) }))
    .catch((e: unknown) => {
      loading = null; // try again next time
      throw e;
    }));

/** A place in words: the nearest town once the towns are in, else its region's name, else its coordinates. */
export function usePlaceWords(): (p: Listed) => string {
  const regions = useRegions();
  const [towns, setTowns] = useState<{ towns: Towns; grid: Grid } | null>(null);
  useEffect(() => {
    let live = true;
    load().then(
      (t) => live && setTowns(t),
      () => {}, // no towns: regions stay
    );
    return () => {
      live = false;
    };
  }, []);
  return (p) =>
    (towns && townWords(towns.towns, towns.grid, p)) ??
    (p.region ? regionName(regions, p.region) : `${p.lat.toFixed(3)}, ${p.lon.toFixed(3)}`);
}
