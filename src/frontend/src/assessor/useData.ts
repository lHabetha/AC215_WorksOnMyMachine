// Loading for assessor mode: the work list (a question or filters, page by page), one property, and the map's points.
// Each result is kept with the key it was asked for; "loading" is simply "the key on screen has no result yet", so
// an old answer can never show under a new question.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, NetworkError, SessionExpired } from "../api/client";
import {
  asFilters,
  changePoints,
  changes,
  getProperty,
  search,
  type Card,
  type ChangePoints,
  type Coverage,
  type Filters,
  type Property,
} from "./api";
import { listSearch, type ListQuery } from "./route";

export type Problem = "offline" | "expired" | "norelease" | "notfound" | "failed";
export function problemOf(e: unknown): Problem {
  if (e instanceof SessionExpired) return "expired";
  if (e instanceof NetworkError) return "offline";
  if (e instanceof ApiError && e.status === 503) return "norelease";
  if (e instanceof ApiError && e.status === 404) return "notfound";
  return "failed";
}
const aborted = (e: unknown) => e instanceof DOMException && e.name === "AbortError";

export interface ListData {
  key: string;
  problem: Problem | null;
  words: string | null; // how the API read a question
  understood: boolean;
  filters: Filters | null; // the filters in force (a question's come from the API)
  total: number;
  likely: number;
  coverage: Coverage | null;
  items: Card[];
  next: number | null;
  more: "idle" | "loading" | "failed";
}
export interface ListState extends ListData {
  loading: boolean;
  loadMore: () => void;
  retry: () => void;
}

const EMPTY: Omit<ListData, "key"> = {
  problem: null,
  words: null,
  understood: true,
  filters: null,
  total: 0,
  likely: 0,
  coverage: null,
  items: [],
  next: null,
  more: "idle",
};

export function useList(query: ListQuery): ListState | null {
  const key = query.kind === "none" ? "" : listSearch(query);
  const [data, setData] = useState<ListData>({ key: "", ...EMPTY });
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(key);
  useEffect(() => {
    latest.current = key;
  }, [key]);

  useEffect(() => {
    if (query.kind === "none") return;
    const ctl = new AbortController();
    const done = (d: Omit<ListData, "key">) => !ctl.signal.aborted && setData({ key, ...d });
    const run =
      query.kind === "question"
        ? search(query.q, ctl.signal).then((r) =>
            done({
              ...EMPTY,
              words: r.words,
              understood: r.understood !== false,
              filters: asFilters(r.query),
              total: r.total,
              likely: r.likely,
              coverage: r.coverage ?? null,
              items: r.items ?? [],
              next: r.next_offset,
            }),
          )
        : changes(query.filters, 0, ctl.signal).then((r) =>
            done({
              ...EMPTY,
              filters: query.filters,
              total: r.total,
              likely: r.likely,
              coverage: r.coverage ?? null,
              items: r.items ?? [],
              next: r.next_offset,
            }),
          );
    run.catch((e: unknown) => !aborted(e) && done({ ...EMPTY, problem: problemOf(e) }));
    return () => ctl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` stands for the whole query
  }, [key, attempt]);

  const current = useRef(data);
  useEffect(() => {
    current.current = data;
  }, [data]);
  const loadMore = useCallback(() => {
    const d = current.current;
    if (d.key !== latest.current || d.next === null || d.more === "loading" || !d.filters) return;
    const offset = d.next;
    current.current = { ...d, more: "loading" };
    setData(current.current);
    changes(d.filters, offset)
      .then((r) =>
        setData((now) =>
          now.key !== d.key || now.next !== offset
            ? now
            : {
                ...now,
                items: [...now.items, ...(r.items ?? []).filter((c) => !now.items.some((x) => x.id === c.id))],
                next: r.next_offset,
                total: r.total,
                likely: r.likely,
                more: "idle",
              },
        ),
      )
      .catch(() => setData((now) => (now.key === d.key ? { ...now, more: "failed" } : now)));
  }, []);
  const retry = useCallback(() => {
    setData({ key: "", ...EMPTY });
    setAttempt((n) => n + 1);
  }, []);

  if (query.kind === "none") return null;
  const mine = data.key === key;
  return { ...(mine ? data : { key, ...EMPTY }), loading: !mine, loadMore, retry };
}

const properties = new Map<string, Property>();
/** Fetches a property ahead of time (the next one in the list), so opening it is instant. */
export function warmProperty(id: string): void {
  if (properties.has(id)) return;
  getProperty(id)
    .then((p) => {
      properties.set(id, p);
      if (properties.size > 60) properties.delete(properties.keys().next().value!);
      for (const v of p.views?.slice(0, 1) ?? []) for (const url of [v.before_url, v.after_url]) new Image().src = url;
    })
    .catch(() => undefined);
}

export interface PropertyState {
  id: string;
  property: Property | null;
  problem: Problem | null;
  loading: boolean;
  retry: () => void;
}
export function useProperty(id: string | null): PropertyState | null {
  const [got, setGot] = useState<{ id: string; property: Property | null; problem: Problem | null } | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!id) return;
    const ctl = new AbortController();
    getProperty(id, ctl.signal)
      .then((property) => {
        properties.set(id, property);
        if (!ctl.signal.aborted) setGot({ id, property, problem: null });
      })
      .catch(
        (e: unknown) => !aborted(e) && !ctl.signal.aborted && setGot({ id, property: null, problem: problemOf(e) }),
      );
    return () => ctl.abort();
  }, [id, attempt]);
  const retry = useCallback(() => {
    setGot(null);
    setAttempt((n) => n + 1);
  }, []);
  if (!id) return null;
  if (got?.id === id) return { ...got, loading: false, retry };
  // Seen before (or warmed): show it at once; the fresh copy replaces it when it comes.
  const kept = properties.get(id) ?? null;
  return { id, property: kept, problem: null, loading: !kept, retry };
}

export function usePoints(filters: Filters | null, attempt = 0): ChangePoints | null {
  const key = filters ? listSearch({ kind: "filters", filters }) : null;
  const [got, setGot] = useState<{ key: string; points: ChangePoints } | null>(null);
  useEffect(() => {
    if (!filters || key === null) return;
    const ctl = new AbortController();
    changePoints(filters, ctl.signal)
      .then((points) => !ctl.signal.aborted && setGot({ key, points }))
      .catch(() => undefined); // the list says what is wrong; the map just stays without dots
    return () => ctl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` stands for the filters
  }, [key, attempt]);
  return got && got.key === key ? got.points : null;
}
