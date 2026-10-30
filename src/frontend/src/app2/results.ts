// What the results sidebar and the map list (P47), without the DOM: the shown round's places through the filter
// (Default hides only sure-not; All; Sure keeps sure and probable, and unsure where the image was too coarse to be
// sure), grouped by tier from most to least sure, then by check score and search rank, at most 250.
import { useMemo } from "react";
import { TIER_ORDER, type TierId } from "../lib/words";
import { roundPlaces, shownRound } from "./exportRound";
import type { Marked } from "./marks";
import { type Filter, useApp2 } from "./store";
import { listed, type Listed, type TurnView } from "./turn";

export const MAX_SHOWN = 250;

/** One colour per tier, for the map's dots and the sidebar's headings. Probably-not is also faded on the map. */
export const TIER_COLOR: Record<TierId, string> = {
  sure_yes: "#36f56c",
  likely_yes: "#9be8a8",
  unsure: "#f2c14e",
  unchecked: "#e3ece7",
  likely_no: "#ff8a7a",
  sure_no: "#ff4a3d",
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

/** A place the user marked sits in the tier the server returned for the mark (a mark beats Haiku's label). */
function withMarks(places: Listed[], marks: Record<string, Marked> | undefined): Listed[] {
  if (!marks) return places;
  return places.map((p) => (marks[p.place_id] ? { ...p, tier: marks[p.place_id]!.tier } : p));
}

/** The places for a filter; null follows the agent's show (its own pick of places). A marked place stays listed
 * whatever the filter, in its new tier, so the mark can be seen and undone. */
export function pickPlaces(v: TurnView | null, own: Filter | null, marks?: Record<string, Marked>): Picked {
  const agentFilter = (v?.show?.filter as Filter | undefined) ?? null;
  const filter = own ?? agentFilter ?? "default";
  if (!v) return { places: [], total: 0, filter, agentFilter };
  // The agent's show already picked its places; another filter starts from the whole round.
  const pass = (p: Listed) => keeps(filter, p) || !!marks?.[p.place_id];
  const all = withMarks(roundPlaces(v), marks).filter(pass);
  const kept = v.show && filter === agentFilter ? withMarks(listed(v), marks).filter(pass) : all;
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
  const searchId = view ? (shownRound(view)?.search_id ?? null) : null;
  const marks = useApp2((s) => (searchId ? s.marks[searchId] : undefined));
  return useMemo(() => pickPlaces(view, filter, marks), [view, filter, marks]);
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
