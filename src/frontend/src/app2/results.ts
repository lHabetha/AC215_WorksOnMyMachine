// What the results sidebar and the map list (P47), without the DOM: the shown round's places through the filter
// (Default hides only sure-not; All; Sure keeps sure and probable, and unsure where the image was too coarse to be
// sure), grouped by tier from most to least sure, then by check score and search rank, at most 250.
import { useMemo } from "react";
import { TIER_ORDER, type TierId } from "../lib/words";
import { roundPlaces } from "./exportRound";
import { type Filter, useApp2 } from "./store";
import { listed, type Listed, type TurnView } from "./turn";

export const MAX_SHOWN = 250;

/** The tier's colour in the page: its CSS token in app2.css (--t-sure_yes, ...). */
export const tierVar = (t: string) => `var(--t-${t})`;

/** One colour per tier for the map's dots and outlines: the --t-* tokens of app2.css, which MapLibre cannot read.
 * Probably-not is also faded on the map. */
export const TIER_COLOR: Record<TierId, string> = {
  sure_yes: "#36f56c",
  likely_yes: "#9fc7aa",
  unsure: "#8f9893",
  unchecked: "#e3ece7",
  likely_no: "#5a605d",
  sure_no: "#40453f",
};

export function keeps(filter: Filter, p: Listed) {
  if (filter === "all") return true;
  if (filter === "sure")
    return p.tier === "sure_yes" || p.tier === "likely_yes" || (p.tier === "unsure" && !!p.check?.capped);
  return p.tier !== "sure_no";
}

const tierRank = (t: string) => {
  const i = TIER_ORDER.indexOf(t as TierId);
  return i < 0 ? TIER_ORDER.length : i;
};
export const checkScore = (p: Listed) => p.check?.score ?? p.check_score ?? null;

export interface Picked {
  places: Listed[]; // in display order, at most 250
  total: number; // how many of the round pass the filter (the cap and the agent's pick leave some out)
  filter: Filter; // the filter in effect
  agentFilter: Filter | null; // what the agent's show asked for
}

/** The places for a filter; null follows the agent's show (its own pick of places). */
export function pickPlaces(v: TurnView | null, own: Filter | null): Picked {
  const agentFilter = (v?.show?.filter as Filter | undefined) ?? null;
  const filter = own ?? agentFilter ?? "default";
  if (!v) return { places: [], total: 0, filter, agentFilter };
  // The agent's show already picked its places; another filter starts from the whole round.
  const pass = (p: Listed) => keeps(filter, p);
  const all = roundPlaces(v).filter(pass);
  const kept = v.show && filter === agentFilter ? listed(v).filter(pass) : all;
  kept.sort(
    (a, b) => tierRank(a.tier) - tierRank(b.tier) || (checkScore(b) ?? -2) - (checkScore(a) ?? -2) || a.rank - b.rank,
  );
  const total = Math.max(all.length, kept.length);
  return { places: kept.slice(0, MAX_SHOWN), total, filter, agentFilter };
}

/** The places grouped by tier, in TIER_ORDER, empty tiers left out. */
export function byTier(places: readonly Listed[]) {
  return TIER_ORDER.map((tier) => ({ tier, places: places.filter((p) => p.tier === tier) })).filter(
    (g) => g.places.length,
  );
}

/** "+1", "−0.5", "0" */
export function signed(x: number | null) {
  if (x === null) return "";
  const s = Math.abs(x).toString();
  return x > 0 ? `+${s}` : x < 0 ? `−${s}` : "0";
}

/** The shown places from the store: the same list for the sidebar and the map. */
export function usePicked(): Picked {
  const view = useApp2((s) => s.view);
  const filter = useApp2((s) => s.filter);
  return useMemo(() => pickPlaces(view, filter), [view, filter]);
}

/** A follow-up turn that refines a search does not set its scope again: take the scopes the chat's turns set. */
export function withChatScopes(v: TurnView, events: readonly { type: string; data: unknown }[]): TurnView {
  const scopes: TurnView["scopes"] = {};
  for (const e of events) {
    const d = e.data as { search_id?: string; scope?: TurnView["scopes"][string] };
    if (e.type === "scope" && d.search_id && d.scope) scopes[d.search_id] = d.scope;
  }
  return { ...v, scopes: { ...scopes, ...v.scopes } };
}

/** How many of the places are in each tier (the tier bar). */
export function tierCounts(places: readonly Pick<Listed, "tier">[]): Partial<Record<TierId, number>> {
  const out: Partial<Record<TierId, number>> = {};
  for (const p of places) out[p.tier as TierId] = (out[p.tier as TierId] ?? 0) + 1;
  return out;
}

/** The agent's name for a result: "r2.15" = round 2, rank 15 (agents v2 schemas PLACE_REF). */
export const placeRef = (round: number, rank: number) => `r${round}.${rank}`;

/** "42.41000, -71.30000" */
export const coords = (p: Pick<Listed, "lat" | "lon">) => `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`;

/** "3.2 ha", "1.4 km²", "850 m²"; null without an area. */
export function sizeWords(m2: number | null | undefined): string | null {
  if (!m2 || m2 <= 0) return null;
  if (m2 >= 1e6) return `${(m2 / 1e6).toFixed(m2 >= 1e7 ? 0 : 1)} km²`;
  if (m2 >= 1e4) return `${(m2 / 1e4).toFixed(m2 >= 1e5 ? 0 : 1)} ha`;
  return `${Math.round(m2)} m²`;
}

type Energy = NonNullable<Listed["energy"]>;

/** "690 MW", "1.2 GW", "about 16 MW (11–23)" for an estimate; null without a capacity. */
export function capacityWords(e: Energy | null | undefined): string | null {
  if (e?.capacity_mw == null) return null;
  const mw = (x: number) => (x >= 1000 ? `${(x / 1000).toFixed(1)} GW` : `${Number(x.toPrecision(3))} MW`);
  if (!e.estimate) return mw(e.capacity_mw);
  const range =
    e.capacity_low_mw != null && e.capacity_high_mw != null
      ? ` (${Number(e.capacity_low_mw.toPrecision(2))}–${Number(e.capacity_high_mw.toPrecision(2))})`
      : "";
  return `about ${mw(e.capacity_mw)}${range}`;
}

/** "2024", or "between 2020 and 2025" from a change search; null without a year. */
export function builtWords(e: Energy | null | undefined): string | null {
  if (e?.first_year != null) return String(e.first_year);
  if (e?.built_from != null && e.built_to != null) return `between ${e.built_from} and ${e.built_to}`;
  return null;
}

/** "EIA-860M Oct 2026", "estimate from the footprint". */
export const sourceWords = (e: Energy) => (e.estimate ? "Estimated from the outline (about ±20 %)" : e.source);

/** Great-circle distance in km. */
export function distanceKm(a: Pick<Listed, "lat" | "lon">, b: Pick<Listed, "lat" | "lon">) {
  const r = Math.PI / 180;
  const dLat = (b.lat - a.lat) * r;
  const dLon = (b.lon - a.lon) * r;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** The other places within `km` of `p`, nearest first, at most `max`. */
export function nearby<T extends Pick<Listed, "place_id" | "lat" | "lon">>(
  places: readonly T[],
  p: T,
  km = 10,
  max = 6,
) {
  return places
    .filter((q) => q.place_id !== p.place_id)
    .map((q) => ({ place: q, km: distanceKm(p, q) }))
    .filter((x) => x.km <= km)
    .sort((a, b) => a.km - b.km)
    .slice(0, max);
}

/** The place in Google Maps' satellite view and on OpenStreetMap. */
export function placeLinks(p: Pick<Listed, "lat" | "lon">) {
  const at = `${p.lat.toFixed(5)},${p.lon.toFixed(5)}`;
  return {
    google: `https://www.google.com/maps/@${at},600m/data=!3m1!1e3`,
    osm: `https://www.openstreetmap.org/?mlat=${p.lat.toFixed(5)}&mlon=${p.lon.toFixed(5)}#map=17/${p.lat.toFixed(5)}/${p.lon.toFixed(5)}`,
  };
}
