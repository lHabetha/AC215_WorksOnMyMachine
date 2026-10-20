// A result set as the places the column and the map show, as the prototype showed them: in the search's order, each
// with what OpenStreetMap says of it (details.osm, from the search) and what the agent saw on its aerial image (its
// check event, or the site's verification).
import type { CheckData, Site } from "../api/client";
import { verdict } from "./events";

/** example: a mapped site the search learned from; mapped: a mapped site it was not shown; new: not on the map;
 * found: the search says nothing about the map. */
export type Kind = "example" | "mapped" | "new" | "found";

export interface Place {
  site: Site;
  id: string;
  lat: number;
  lon: number;
  kind: Kind;
  name: string | null;
  osmRef: string | null; // "osm:way/123"
  check: ReturnType<typeof verdict>;
}

const KINDS = new Set<string>(["example", "mapped", "new"]);
const text = (v: unknown) => (typeof v === "string" && v ? v : null);
const cache = new WeakMap<Site[], WeakMap<Record<string, CheckData>, Place[]>>();

/** The places of a result set; the same sites and checks give the same array, so the map redraws only on change. */
export function placesOf(sites: Site[], checks: Record<string, CheckData>): Place[] {
  let byChecks = cache.get(sites);
  if (!byChecks) cache.set(sites, (byChecks = new WeakMap()));
  let places = byChecks.get(checks);
  if (!places) byChecks.set(checks, (places = build(sites, checks)));
  return places;
}

function build(sites: Site[], checks: Record<string, CheckData>): Place[] {
  return [...sites]
    .sort((a, b) => a.properties.rank - b.properties.rank)
    .map((site) => {
      const d = site.properties.details ?? {};
      const [lon = 0, lat = 0] = site.geometry.coordinates;
      return {
        site,
        id: site.properties.site_id,
        lat,
        lon,
        kind: typeof d.osm === "string" && KINDS.has(d.osm) ? (d.osm as Kind) : "found",
        name: text(d.name),
        osmRef: text(d.osm_ref),
        check: verdict(site, checks),
      };
    });
}

/** Marks are kept by place, not by site id: the same place found again in a later search keeps its Yes or No. */
export const placeKey = (p: { lat: number; lon: number }) => `${p.lat.toFixed(5)},${p.lon.toFixed(5)}`;

export function osmUrl(ref: string | null) {
  const m = /^osm:(node|way|relation)\/(\d+)$/.exec(ref ?? "");
  return m ? `https://www.openstreetmap.org/${m[1]}/${m[2]}` : null;
}
