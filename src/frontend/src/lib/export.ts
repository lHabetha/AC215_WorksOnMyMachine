// Downloads of what a search found (CSV, GeoJSON), built in the browser from its result set: every place in the
// search's order, with its map label, the agent's check, the user's Yes or No and a link to look at it.
import type { Place } from "../state/places";
import { osmUrl, placeKey } from "../state/places";
import { gmapsUrl } from "./imagery";
import { placeTitle } from "./words";

export const ATTRIBUTION =
  "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0). " +
  "Mapped sites: (c) OpenStreetMap contributors (ODbL).";

type Marks = Record<string, "right" | "wrong">;

function row(p: Place, noun: string | null, marks: Marks) {
  const s = p.site.properties;
  return {
    rank: s.rank,
    name: placeTitle(p, noun),
    label: p.kind,
    check: p.check.status,
    lat: Number(p.lat.toFixed(5)),
    lon: Number(p.lon.toFixed(5)),
    similarity: s.similarity,
    area_ha: Math.round(s.area_m2 / 100) / 100,
    region: s.region,
    osm: osmUrl(p.osmRef),
    mark: marks[placeKey(p)] ?? null,
    google_maps: gmapsUrl(p.lat, p.lon),
  };
}

export function toGeoJSON(places: Place[], noun: string | null, marks: Marks, query: string) {
  return {
    type: "FeatureCollection",
    query, // foreign members (RFC 7946 6.1)
    attribution: ATTRIBUTION,
    features: places.map((p) => ({
      type: "Feature",
      geometry: p.site.properties.outline ?? p.site.geometry,
      properties: row(p, noun, marks),
    })),
  };
}

const cell = (v: unknown) => {
  const s = v == null ? "" : String(v);
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

const HEAD = ["rank", "name", "label", "check", "lat", "lon", "similarity", "area_ha", "region", "osm", "mark"];

export function toCSV(places: Place[], noun: string | null, marks: Marks) {
  const rows = places.map((p) => row(p, noun, marks) as Record<string, unknown>);
  const lines = [[...HEAD, "google_maps"], ...rows.map((r) => [...HEAD, "google_maps"].map((k) => r[k]))];
  return lines.map((r) => r.map(cell).join(",")).join("\n") + "\n";
}

export function download(name: string, text: string, type: string) {
  saveBlob(name, new Blob([text], { type }));
}

/** Hands the browser a file to save under `name`. */
export function saveBlob(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
