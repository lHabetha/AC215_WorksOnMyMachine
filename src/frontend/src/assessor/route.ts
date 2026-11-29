// The address bar holds what assessor mode shows, so a link opens the same thing and the back button works:
//   /assessor                        the first view
//   /assessor?q=...                  an area question in words
//   /assessor?kinds=pool&village=... a filtered work list (?all=1: every change)
//   /assessor/p/<id>?<the list>      one property, with the list it was opened from (if any)
import { NO_FILTERS, type Filters, type ReviewFilter, type Sort } from "./api";

export const ROOT = "/assessor";

export type ListQuery = { kind: "none" } | { kind: "question"; q: string } | { kind: "filters"; filters: Filters };

const SORTS: Sort[] = ["best", "size", "address"];
const REVIEWS: ReviewFilter[] = ["none", "reviewed", "confirmed", "dismissed", "follow_up"];
const FILTER_KEYS = ["all", "kinds", "town", "village", "min", "max", "level", "review", "sort"];

const number = (v: string | null): number | null => {
  if (v === null || v.trim() === "") return null;
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 ? n : null;
};

export function parseList(p: URLSearchParams): ListQuery {
  const q = (p.get("q") ?? "").trim();
  if (q) return { kind: "question", q };
  if (!FILTER_KEYS.some((k) => p.has(k))) return { kind: "none" };
  const sort = p.get("sort") as Sort | null;
  const review = p.get("review") as ReviewFilter | null;
  return {
    kind: "filters",
    filters: {
      kinds: (p.get("kinds") ?? "").split(",").filter(Boolean),
      town_id: number(p.get("town")),
      village: p.get("village") || null,
      min_area: number(p.get("min")),
      max_area: number(p.get("max")),
      level: p.get("level") === "likely" ? "likely" : null,
      review: review && REVIEWS.includes(review) ? review : null,
      sort: sort && SORTS.includes(sort) ? sort : "best",
    },
  };
}

export function listSearch(l: ListQuery): string {
  const p = new URLSearchParams();
  if (l.kind === "question") p.set("q", l.q);
  else if (l.kind === "filters") {
    const f = l.filters;
    if (f.kinds.length) p.set("kinds", f.kinds.join(","));
    if (f.town_id !== null) p.set("town", String(f.town_id));
    if (f.village) p.set("village", f.village);
    if (f.min_area !== null) p.set("min", String(f.min_area));
    if (f.max_area !== null) p.set("max", String(f.max_area));
    if (f.level) p.set("level", f.level);
    if (f.review) p.set("review", f.review);
    if (f.sort !== "best") p.set("sort", f.sort);
    if (![...p.keys()].length) p.set("all", "1");
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

export const listPath = (l: ListQuery) => `${ROOT}${listSearch(l)}`;
export const propertyPath = (id: string, l: ListQuery = { kind: "none" }) =>
  `${ROOT}/p/${encodeURIComponent(id)}${listSearch(l)}`;

export const filtersQuery = (patch: Partial<Filters>): ListQuery => ({
  kind: "filters",
  filters: { ...NO_FILTERS, ...patch },
});

export const sameFilters = (a: Filters, b: Filters) =>
  listSearch({ kind: "filters", filters: a }) === listSearch({ kind: "filters", filters: b });

/** What Enter does with the typed text when nothing else is picked: an address opens a property, anything else is
 * a question about an area. A text that starts with a house number is an address. */
export function looksLikeAddress(text: string): boolean {
  return /^\s*\d+\s*[a-z]?(\s|$)/i.test(text);
}
