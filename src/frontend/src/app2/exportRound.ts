// Export of a search round (P48): every result of the round the turn shows (up to 500, not only the 250 shown), built
// in the browser as JSON or CSV with its tier, check score, search score, reason, place, round, type, resolution and
// year. The final message's Export buttons call exportRound(view, format).
import { ATTRIBUTION, download } from "../lib/export";
import type { ExportFormat } from "./FinalMessage";
import { listed, type Listed, type TurnView } from "./turn";

/** The round the turn shows: the shown one, else the latest of the active search (as listed() picks it). */
export function shownRound(v: TurnView) {
  const id = v.show?.round_id ?? (v.searches?.active_search_id && v.latestRound[v.searches.active_search_id]);
  return (id && v.rounds[id]) || Object.values(v.rounds).at(-1) || null;
}

/** The scope the map outlines: the shown round's search, else (no round yet) the scope set last. */
export function shownScope(v: TurnView) {
  const round = shownRound(v);
  return (round ? v.scopes[round.search_id] : Object.values(v.scopes).at(-1)) ?? null;
}

/** Every place of the shown round, tiers as the latest checks left them, in search order. */
export function roundPlaces(v: TurnView): Listed[] {
  const round = shownRound(v);
  if (!round) return [];
  const ids = [...round.results].sort((a, b) => a.rank - b.rank).map((r) => r.place_id);
  const show = { search_id: round.search_id, round_id: round.round_id, filter: "all" as const, total: ids.length };
  return listed({ ...v, show: { scope_line: "", ...v.show, ...show, place_ids: ids } });
}

export const EXPORT_COLUMNS = [
  "ref",
  "rank",
  "tier",
  "check_score",
  "search_score",
  "reason",
  "lon",
  "lat",
  "region",
  "area_m2",
  "round",
  "type",
  "resolution_m",
  "year",
] as const;
/** Only when the round has energy facts (the agent's show ran with an energy filter). */
export const ENERGY_COLUMNS = [
  "capacity_mw",
  "storage_mwh",
  "first_year",
  "capacity_estimate",
  "capacity_source",
] as const;
type Row = Record<(typeof EXPORT_COLUMNS)[number], string | number | null> &
  Partial<Record<(typeof ENERGY_COLUMNS)[number], string | number | boolean | null>>;

export function exportRows(v: TurnView): Row[] {
  const round = shownRound(v);
  if (!round) return [];
  return roundPlaces(v).map((p) => ({
    ref: p.place_id,
    rank: p.rank,
    tier: p.tier,
    check_score: p.check?.score ?? p.check_score ?? null,
    search_score: Number(p.score.toFixed(4)),
    reason: p.check?.reason ?? p.reason ?? null,
    lon: Number(p.lon.toFixed(5)),
    lat: Number(p.lat.toFixed(5)),
    region: p.region ?? null,
    area_m2: p.area_m2 == null ? null : Math.round(p.area_m2),
    round: round.n,
    type: round.type,
    resolution_m: round.resolution_m,
    year: round.year,
    ...(p.energy
      ? {
          capacity_mw: p.energy.capacity_mw ?? null,
          storage_mwh: p.energy.storage_mwh ?? null,
          first_year: p.energy.first_year ?? null,
          capacity_estimate: p.energy.estimate ?? false,
          capacity_source: p.energy.source,
        }
      : {}),
  }));
}

const cell = (x: unknown) => {
  const s = x == null ? "" : String(x);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export function toRoundCSV(v: TurnView) {
  const rows = exportRows(v);
  const cols: readonly (keyof Row)[] = rows.some((r) => "capacity_source" in r)
    ? [...EXPORT_COLUMNS, ...ENERGY_COLUMNS]
    : EXPORT_COLUMNS;
  return [cols.join(","), ...rows.map((r) => cols.map((k) => cell(r[k])).join(","))].join("\n") + "\n";
}

export function toRoundJSON(v: TurnView) {
  const round = shownRound(v);
  const scope = round ? v.scopes[round.search_id] : undefined;
  return {
    search_id: round?.search_id ?? null,
    round_id: round?.round_id ?? null,
    round: round?.n ?? null,
    type: round?.type ?? null,
    resolution_m: round?.resolution_m ?? null,
    year: round?.year ?? null,
    scope: scope?.label ?? null,
    attribution: ATTRIBUTION,
    results: exportRows(v),
  };
}

/** "earthgrep-golf-courses-in-massachusetts-round-2" */
export function exportName(v: TurnView) {
  const round = shownRound(v);
  const search = v.searches?.searches.find((s) => s.id === round?.search_id);
  const words = search?.title ?? v.scopes[round?.search_id ?? ""]?.label ?? "search";
  const slug = words
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 60);
  return `earthgrep-${slug || "search"}${round ? `-round-${round.n}` : ""}`;
}

/** Downloads every result of the turn's round. */
export function exportRound(v: TurnView, format: ExportFormat) {
  if (format === "csv") download(`${exportName(v)}.csv`, toRoundCSV(v), "text/csv");
  else download(`${exportName(v)}.json`, JSON.stringify(toRoundJSON(v), null, 1), "application/json");
}
