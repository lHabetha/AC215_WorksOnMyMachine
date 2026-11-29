// Every word assessor mode shows, and how it writes numbers: sq ft, US dollars, short plain sentences.
// The two flights are "spring 2023" and "spring 2025" (MassGIS's photo index has no flight day, so none is shown).
import type { Card, Filters, Finding, Meta, Property, ReviewFilter, ReviewStatus, Sort } from "./api";

export const ATTRIBUTION = "MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts";
export const ON_SITE = "A person must check this finding on site before any assessment changes.";

const int = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
export const count = (n: number) => int.format(n);
export const sqft = (n: number | null | undefined) => (n === null || n === undefined ? null : `${int.format(n)} sq ft`);
export const dollars = (n: number | null | undefined) =>
  n === null || n === undefined ? null : `$${int.format(Math.round(n))}`;
/** A lot's size: sq ft, with acres once it is an acre or more. */
export function lotSize(n: number | null | undefined): string | null {
  if (n === null || n === undefined) return null;
  const acres = n / 43_560;
  if (acres < 1) return `${int.format(n)} sq ft`;
  return `${acres >= 10 ? int.format(acres) : acres.toFixed(1)} acres`;
}
/** "about 450 sq ft (400 to 500)" when the tool measured it. */
export function findingSize(f: Pick<Finding, "area_sqft" | "area_low" | "area_high">): string | null {
  if (f.area_sqft === null || f.area_sqft === undefined) return null;
  const range =
    f.area_low !== null && f.area_high !== null && f.area_low < f.area_high
      ? ` (${int.format(f.area_low)} to ${int.format(f.area_high)})`
      : "";
  return `About ${int.format(f.area_sqft)} sq ft${range}`;
}

export const place = (c: Pick<Card, "village" | "town">) =>
  c.village && c.village !== c.town ? `${c.village}, ${c.town}` : c.town;

export const flightName = (label: string | undefined, fallback: string) => {
  const s = label || fallback;
  return s.charAt(0).toUpperCase() + s.slice(1);
};
export const flights = (meta: Meta | null) => ({
  before: flightName(meta?.before.label, "spring 2023"),
  after: flightName(meta?.after.label, "spring 2025"),
  beforeYear: String(meta?.before.year ?? 2023),
  afterYear: String(meta?.after.year ?? 2025),
});

export type Tone = "changed" | "unsure" | "none" | "unchecked";
export const tone = (status: string): Tone =>
  status === "changed" ? "changed" : status === "unsure" ? "unsure" : status === "none" ? "none" : "unchecked";

export const STATUS_WORD: Record<Tone, string> = {
  changed: "Change found",
  unsure: "Uncertain",
  none: "No visible change",
  unchecked: "Not checked",
};

const NO_CHANGE = /no (visible )?change/i;
/** The one or two sentences about a property. "No visible change" is said for status `none` only: a result that was
 * not checked, or one this app does not know, never borrows those words. */
export function verdict(c: Pick<Card, "status" | "summary">): string {
  const t = tone(c.status);
  const said = (c.summary ?? "").trim();
  if (t === "none") return said || "No visible change.";
  if (t === "unchecked")
    return said && !NO_CHANGE.test(said) ? said : "Not checked. The two photos could not be compared here.";
  return said && !NO_CHANGE.test(said)
    ? said
    : t === "unsure"
      ? "Possible change. Look at the photos."
      : "Change found.";
}

/** How sure the tool is, in words. Nothing is said for a property that was not checked. */
export function sureness(c: Pick<Card, "status" | "confidence_label">): string | null {
  if (tone(c.status) === "unchecked") return null;
  return c.confidence_label ? `${c.confidence_label} confidence` : null;
}

export const LEVEL_WORD = (level: string) =>
  level === "likely" ? "Likely" : level === "possible" ? "Possible" : level;

export const RECORD_CHECK: Record<string, string> = {
  maybe_missing: "May be missing from the record",
  maybe_recorded: "May already be in the record",
  unknown: "The record cannot tell",
};

export const REVIEW: Record<ReviewStatus, { label: string; done: string; key: string }> = {
  confirmed: { label: "Confirmed", done: "Confirmed", key: "1" },
  dismissed: { label: "Not a change", done: "Not a change", key: "2" },
  follow_up: { label: "Follow up", done: "Follow up", key: "3" },
};
export const REVIEW_ORDER: ReviewStatus[] = ["confirmed", "dismissed", "follow_up"];

export const REVIEW_FILTERS: { value: ReviewFilter | ""; label: string }[] = [
  { value: "", label: "Any review" },
  { value: "none", label: "Not reviewed" },
  { value: "reviewed", label: "Reviewed" },
  { value: "confirmed", label: "Confirmed" },
  { value: "dismissed", label: "Not a change" },
  { value: "follow_up", label: "Follow up" },
];
export const SORTS: { value: Sort; label: string }[] = [
  { value: "best", label: "Most certain first" },
  { value: "size", label: "Largest first" },
  { value: "address", label: "By address" },
];
export const SIZES: { value: number; label: string }[] = [100, 200, 400, 800].map((n) => ({
  value: n,
  label: `${int.format(n)} sq ft or more`,
}));

export const MATCH_WORD: Record<string, string> = {
  close: "Close matches",
  nearby: "Nearest numbers",
};

/** A kind's label from /meta; a kind the app has never heard of is shown as it is, in plain words. */
export function kindLabel(meta: Meta | null, kind: string): string {
  const known = meta?.kinds.find((k) => k.kind === kind)?.label;
  if (known) return known;
  const s = kind.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function resultCount(total: number, likely: number): string {
  if (total === 0) return "Nothing found";
  const n = `${count(total)} ${total === 1 ? "property" : "properties"}`;
  const unsure = total - likely;
  return unsure > 0 && likely > 0 ? `${n}: ${count(likely)} likely, ${count(unsure)} uncertain` : n;
}

export function reviewedAt(at: string): string {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export const TEXT = {
  product: "Assessor",
  inputLabel: "Address or question",
  inputHint: "Type an address, or what to look for and where",
  openProperty: "Open property",
  searchArea: "Search an area",
  noAddress: "No address like this.",
  loadingPhotos: "Loading photos",
  outlines: "Outlines",
  lookHere: "Look here",
  noOutline: "No outline for this finding",
  exportCsv: "Export CSV",
  print: "Print",
  retry: "Try again",
  offline: "Cannot reach Earthgrep. Check the connection.",
  failed: "Something went wrong on our side.",
  notHere: "Assessor mode is not available on this server.",
  noRelease: "The photo comparison is not loaded yet. Try again in a few minutes.",
  expired: "Your session has ended.",
  signIn: "Sign in",
  notFound: "This property is not in the comparison.",
  nothing: "Nothing found",
  nothingHint: "Remove a filter, or ask in other words.",
  notUnderstood: "Could not read the question. These are all changes, most certain first.",
  noParcel: "No parcel here.",
  zoomToClick: "Zoom in to open a parcel.",
} as const;

/** How the property was checked, as the release says it (plain English). Nothing for a property that was not
 * checked. `partial` (the API's `whole: false`): only new building outlines were looked at, so other changes on the
 * property have not been looked for. */
export function checkedHow(p: Pick<Property, "status" | "checked">): { text: string; partial: boolean } | null {
  const text = (p.checked?.method ?? "").trim();
  if (!text || tone(p.status) === "unchecked" || /^not checked/i.test(text)) return null;
  return { text: /[.!?]$/.test(text) ? text : `${text}.`, partial: p.checked.whole === false };
}

/** How a list of one kind is called, the API's own words for /search ("Pools in Hyannis"); a kind that is not here
 * keeps its label. */
export const KIND_PLURAL: Record<string, string> = {
  new_building: "New buildings",
  addition: "Additions",
  outbuilding: "Garages and outbuildings",
  pool: "Pools",
  deck: "Decks, porches and patios",
  paving: "Driveways and paving",
  dock: "Docks and piers",
  demolition: "Buildings removed",
  other: "Other changes",
};

/** The place a list is about: the village, else the town, else nothing (all towns). */
export function placeOf(f: Pick<Filters, "village" | "town_id">, meta: Meta | null): string | null {
  return f.village ?? meta?.towns.find((t) => t.id === f.town_id)?.name ?? null;
}

/** What the filters say, as the list's title, in the words the API uses: "Pools in Hyannis", "All changes". */
export function describe(f: Filters, meta: Meta | null): string {
  const kinds = f.kinds.map((k) => KIND_PLURAL[k] ?? kindLabel(meta, k));
  const where = placeOf(f, meta);
  const joined = [kinds[0], ...kinds.slice(1).map((k) => k.toLowerCase())].join("; ");
  const what = kinds.length ? joined : "All changes";
  return where ? `${what} in ${where}` : what;
}

type Reach = { checked: number; spot_checked?: number; parcels: number } | null | undefined;
/** Kinds the spot checks can find: they looked only at building outlines new in the 2025 map. */
const BUILDING_KINDS = ["new_building", "addition", "outbuilding"];
export const SPOT_ONLY = "Only new building outlines checked so far";

/** "7,576 of 26,873 properties checked so far"; nothing when the API does not say or everything is checked. */
export function coverageLine(c: Reach): string | null {
  if (!c || !(c.parcels > 0) || c.checked >= c.parcels) return null;
  if (c.checked > 0) return `${count(c.checked)} of ${count(c.parcels)} properties checked so far`;
  return (c.spot_checked ?? 0) > 0 ? SPOT_ONLY : "Not checked yet";
}

/** An empty list, said truthfully: a place the comparison has not reached is not a place without changes, and a
 * place where only new buildings were checked has not been searched for pools. */
export function emptyWords(c: Reach, where: string | null, kinds: string[] = []): { title: string; text: string } {
  const there = where ? ` in ${where}` : "";
  if (c && c.parcels > 0 && c.checked <= 0) {
    if ((c.spot_checked ?? 0) <= 0)
      return {
        title: `${where ?? "This area"} has not been checked yet`,
        text: "Its photos are there. Every address can be looked up.",
      };
    const other = kinds.filter((k) => !BUILDING_KINDS.includes(k));
    if (other.length) {
      const names = other.map((k) => KIND_PLURAL[k] ?? k.replace(/_/g, " ")).map((n, i) => (i ? n.toLowerCase() : n));
      return {
        title: `${names.join(" and ")} have not been looked for${there} yet`,
        text: "Only new building outlines were checked there. Every address can be looked up.",
      };
    }
    return {
      title: `No new buildings found${there} so far`,
      text: "Only new building outlines were checked. Pools, decks and other changes have not been looked for yet.",
    };
  }
  if (c && c.parcels > 0 && c.checked < c.parcels)
    return {
      title: `None among the ${count(c.checked)} properties checked so far`,
      text: "Remove a filter, or look up an address.",
    };
  return { title: TEXT.nothing, text: TEXT.nothingHint };
}
