// Assessor mode's API client: /api/v1/assessor, as docs/assessor/CONTRACT.md says ("As built (API 1.5.0)" included).
// The types are written by hand from that page; api.contract.ts checks them against the generated schema.d.ts at
// compile time. Same rules as ../api/client.ts: relative URLs on
// the page's own origin, the session cookie rides along, a reply that is not JSON means the session has ended.
// Unknown `kind` and `status` values and null fields are expected everywhere.
import type { Feature, FeatureCollection, Geometry, Point } from "geojson";
import { ApiError, NetworkError, SessionExpired } from "../api/client";

export type Level = "likely" | "possible";
export type ReviewStatus = "confirmed" | "dismissed" | "follow_up";
export type Sort = "best" | "size" | "address";
/** `none`: not reviewed by this account; `reviewed`: any review of this account. */
export type ReviewFilter = ReviewStatus | "none" | "reviewed";
export type RecordCheck = "maybe_recorded" | "maybe_missing" | "unknown";

export interface Flight {
  year: number;
  label: string; // "spring 2023"
}
export interface Town {
  id: number;
  name: string;
  fy: number | null;
  parcels: number;
  checked: number; // properties looked at as a whole
  spot_checked: number; // properties where only single spots were looked at
  changed: number;
  unsure: number;
  bbox: [number, number, number, number]; // min_lon, min_lat, max_lon, max_lat
  villages: string[];
}
export interface KindCount {
  kind: string;
  label: string;
  count: number;
}
export interface Meta {
  release: string;
  before: Flight;
  after: Flight;
  attribution: string;
  towns: Town[];
  kinds: KindCount[];
}

export interface Suggestion {
  id: string;
  address: string;
  village: string | null;
  town: string;
  lon: number;
  lat: number;
  match?: "exact" | "close" | "nearby" | string;
}

export interface Review {
  status: ReviewStatus;
  note: string;
  by: string;
  at: string;
}

export interface Filters {
  kinds: string[];
  town_id: number | null;
  village: string | null;
  min_area: number | null;
  max_area: number | null;
  level: "likely" | null;
  review: ReviewFilter | null;
  sort: Sort;
}
/** The filters as /search read them. `review` is a plain string there; unknown values are dropped on use. */
export type ReadFilters = Omit<Filters, "review"> & { review: string | null };
const REVIEW_FILTERS: readonly string[] = ["confirmed", "dismissed", "follow_up", "none", "reviewed"];
/** What /search read, as filters the list calls accept. */
export const asFilters = (f: ReadFilters): Filters => ({
  ...f,
  kinds: f.kinds ?? [],
  review: f.review !== null && REVIEW_FILTERS.includes(f.review) ? (f.review as ReviewFilter) : null,
});
export const NO_FILTERS: Filters = {
  kinds: [],
  town_id: null,
  village: null,
  min_area: null,
  max_area: null,
  level: null,
  review: null,
  sort: "best",
};

/** A rectangle in picture fractions (0..1, y down). */
export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}
export type Ring = [number, number][];

export interface Card {
  id: string;
  address: string;
  village: string | null;
  town: string;
  lon: number;
  lat: number;
  status: "changed" | "unsure" | "none" | "not_checked" | string;
  summary: string;
  confidence: number;
  confidence_label: "High" | "Medium" | "Low" | string;
  kinds: string[];
  area_sqft: number | null;
  before_url: string; // "" when the property has no photo
  after_url: string;
  focus: Rect | null;
  review: Review | null;
}
/** How much of the list's town or village (all towns when none) the comparison has reached. */
export interface Coverage {
  checked: number;
  spot_checked?: number;
  parcels: number;
}
export interface List {
  coverage?: Coverage | null; // newer API only
  total: number;
  likely: number;
  items: Card[];
  next_offset: number | null;
}
export interface SearchResult extends List {
  query: ReadFilters;
  words: string;
  understood: boolean;
  /** Who read the question: the model, the fixed rules, or nobody (then the list is every change). */
  source?: "claude" | "rules" | "none" | string;
}

export interface PhotoView {
  view: number;
  label: string;
  before_url: string;
  after_url: string;
  width_ft: number;
  m_per_px: number;
  outline: Ring[];
}
export interface Finding {
  id: string;
  kind: string;
  label: string;
  level: Level | string;
  summary: string;
  confidence: number;
  confidence_label: string;
  area_sqft: number | null;
  area_low: number | null;
  area_high: number | null;
  view: number;
  shape: Ring | null;
  record_check: RecordCheck | string;
  record_text: string | null;
}
export interface TownRecord {
  fy: number | null;
  records: number;
  use: string | null;
  year_built: number | null;
  bld_area: number | null;
  res_area: number | null;
  stories: number | null;
  style: string | null;
  units: number | null;
  bldg_val: number | null;
  land_val: number | null;
  other_val: number | null;
  total_val: number | null;
}
export interface Property extends Card {
  bbox: [number, number, number, number];
  geometry: Geometry;
  area_lot_sqft: number | null;
  views: PhotoView[];
  findings: Finding[];
  record: TownRecord;
  /** `whole: false`: only single spots were looked at, so other changes can be missing. */
  checked: { method: string; whole?: boolean; before: string; after: string };
  /** A live AI quick check, if someone asked for one (POST .../ai-check); never part of the release. */
  ai_check?: AiCheck | null;
}

/** A live AI quick check: one look at both photos by Claude, not the release's checked method. */
export interface AiCheck {
  verdict: "change" | "none" | "unclear";
  summary: string;
  changes: {
    kind: string;
    label: string;
    what: string;
    sure: boolean;
    view: number;
    certainty?: number | null; // 0 to 100, Claude's own number
    shape?: number[][] | null;
    area_sqft?: number | null;
  }[];
  model: string;
  at: string;
  views: number;
}

/** What a point of /changes.geojson carries. Only `id` is needed; the rest draws and names the dot. */
export interface ChangePoint {
  id: string;
  status?: string;
  address?: string;
  kinds?: string[] | string; // MapLibre hands arrays back as JSON text
  confidence?: number;
  area_sqft?: number | null;
  review?: ReviewStatus | string | null;
}
export type ChangePoints = FeatureCollection<Point, ChangePoint>;
export type ChangeFeature = Feature<Point, ChangePoint>;

const BASE = "/api/v1/assessor";
const CLIENT = { "X-Earthgrep-Client": "web/1" } as const;
export const PAGE = 50;

type Query = Record<string, string | number | null | undefined>;

function withQuery(path: string, query: Query = {}): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

/** The filters as query parameters, the same for the list, the map points and the CSV file. */
export type FilterParams = {
  kinds: string | null;
  town_id: number | null;
  village: string | null;
  min_area: number | null;
  max_area: number | null;
  level: "likely" | null;
  review: ReviewFilter | null;
  sort: Sort | null;
};
export function filterQuery(f: Filters): FilterParams {
  return {
    kinds: f.kinds.length ? f.kinds.join(",") : null,
    town_id: f.town_id,
    village: f.village,
    min_area: f.min_area,
    max_area: f.max_area,
    level: f.level,
    review: f.review,
    sort: f.sort === "best" ? null : f.sort,
  };
}

/** Every call of assessor mode; `fetchFn` differs only in tests. */
export function assessorClient(fetchFn: typeof fetch = (...a) => fetch(...a)) {
  async function request<T>(url: string, init: RequestInit = {}): Promise<T> {
    let r: Response;
    try {
      r = await fetchFn(url, {
        credentials: "same-origin",
        redirect: "manual",
        ...init,
        headers: { ...CLIENT, Accept: "application/json", ...init.headers },
      });
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") throw e;
      throw new NetworkError(e instanceof Error ? e.message : String(e));
    }
    if (r.type === "opaqueredirect" || r.status === 0) throw new SessionExpired();
    const json = (r.headers.get("content-type") ?? "").includes("json");
    if (!json) {
      // An HTML page with status 200 is a login redirect; a bare 502/503 from a proxy is the server being away.
      if (r.ok || r.status === 401) throw new SessionExpired();
      throw new ApiError(
        r.status,
        r.status === 503 ? "assessor_unavailable" : "internal",
        `The server answered ${r.status}.`,
      );
    }
    const body = (await r.json().catch(() => null)) as unknown;
    if (r.ok) return body as T;
    const error = (body as { error?: { code?: string; message?: string; retry_after_s?: number | null } } | null)
      ?.error;
    if (r.status === 401) throw new SessionExpired(error?.message);
    throw new ApiError(
      r.status,
      error?.code ?? (r.status === 503 ? "assessor_unavailable" : "internal"),
      error?.message ?? `The server answered ${r.status}.`,
      error?.retry_after_s ?? null,
    );
  }

  return {
    getMeta: (signal?: AbortSignal) => request<Meta>(`${BASE}/meta`, { signal }),
    suggest: (q: string, signal?: AbortSignal, limit = 8) =>
      request<{ items: Suggestion[] }>(withQuery(`${BASE}/suggest`, { q, limit }), { signal }),
    getProperty: (id: string, signal?: AbortSignal) =>
      request<Property>(`${BASE}/properties/${encodeURIComponent(id)}`, { signal }),
    at: (lon: number, lat: number, signal?: AbortSignal) =>
      request<{ items: Card[] }>(withQuery(`${BASE}/at`, { lon: lon.toFixed(7), lat: lat.toFixed(7) }), {
        signal,
      }),
    search: (q: string, signal?: AbortSignal) => request<SearchResult>(withQuery(`${BASE}/search`, { q }), { signal }),
    changes: (f: Filters, offset = 0, signal?: AbortSignal, limit = PAGE) =>
      request<List>(withQuery(`${BASE}/changes`, { ...filterQuery(f), limit, offset: offset || null }), { signal }),
    changePoints: (f: Filters, signal?: AbortSignal) =>
      request<ChangePoints>(withQuery(`${BASE}/changes.geojson`, filterQuery(f)), { signal }),
    aiCheck: (id: string) =>
      request<AiCheck>(`${BASE}/properties/${encodeURIComponent(id)}/ai-check`, { method: "POST" }),
    putReview: (id: string, status: ReviewStatus | null, note: string) =>
      request<Review | null>(`${BASE}/properties/${encodeURIComponent(id)}/review`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, note }),
      }),
  };
}

export const { getMeta, suggest, getProperty, at, search, changes, changePoints, putReview, aiCheck } =
  assessorClient();

/** The list as a file; a plain link downloads it with the session cookie. */
export const csvUrl = (f: Filters) => withQuery(`${BASE}/changes.csv`, filterQuery(f));
