// The work list: what an area question (or a set of filters) found, most certain first. Each row has the two small
// photos of the place to look, the address and the sentence about it. Uncertain results come after the likely ones
// under their own heading and carry the word "Uncertain"; they are never left out. Also the first view's panel
// (HomePanel): the towns and kinds of change as ways in, built from /meta.
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import {
  csvUrl,
  NO_FILTERS,
  type Card,
  type Filters,
  type Meta,
  type Review,
  type ReviewFilter,
  type Sort,
} from "./api";
import { cropStyle, thumbCrop } from "./compare/view";
import { filtersQuery, listPath, propertyPath, type ListQuery } from "./route";
import type { ListState, Problem } from "./useData";
import {
  count,
  coverageLine,
  describe,
  emptyWords,
  placeOf,
  kindLabel,
  place,
  resultCount,
  REVIEW,
  REVIEW_FILTERS,
  SIZES,
  SORTS,
  sqft,
  sureness,
  TEXT,
  tone,
  verdict,
} from "./words";

export function ProblemNote({ problem, onRetry }: { problem: Problem; onRetry?: () => void }) {
  const text =
    problem === "offline"
      ? TEXT.offline
      : problem === "norelease"
        ? TEXT.noRelease
        : problem === "expired"
          ? TEXT.expired
          : problem === "notfound"
            ? TEXT.notFound
            : TEXT.failed;
  return (
    <div className="problem" role="alert">
      <p>{text}</p>
      {onRetry && problem !== "expired" && problem !== "notfound" && (
        <button type="button" className="btn" onClick={onRetry}>
          {TEXT.retry}
        </button>
      )}
    </div>
  );
}

/** True once the element has come near the visible part of its scroller. The browser's own lazy loading reaches
 * thousands of pixels ahead; a work list of whole photos should fetch only the rows about to be seen. */
function useNear<T extends Element>(): [React.RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const el = ref.current;
    if (!el || near) return;
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && setNear(true), {
      rootMargin: "400px",
    });
    io.observe(el);
    return () => io.disconnect();
  }, [near]);
  return [ref, near];
}

export function Thumbs({ card, years }: { card: Card; years: [string, string] }) {
  const style = cropStyle(thumbCrop(card.focus));
  const [ref, near] = useNear<HTMLSpanElement>();
  return (
    <span className="thumbs" aria-hidden="true" ref={ref}>
      {[card.before_url, card.after_url].map((url, i) => (
        <span className="thumb" key={i}>
          {url && near && (
            <img
              src={url}
              alt=""
              decoding="async"
              draggable={false}
              style={style}
              onError={(e) => (e.currentTarget.style.visibility = "hidden")}
            />
          )}
          <i>{years[i]}</i>
        </span>
      ))}
    </span>
  );
}

interface ListProps {
  list: ListState;
  query: ListQuery;
  meta: Meta | null;
  years: [string, string];
  selected: string | null;
  hovered: string | null;
  reviewOf: (c: Card) => Review | null;
  onFilters: (f: Filters) => void;
  onHover: (id: string | null) => void;
}

export default function WorkList({
  list,
  query,
  meta,
  years,
  selected,
  hovered,
  reviewOf,
  onFilters,
  onHover,
}: ListProps) {
  const filters = list.filters ?? (query.kind === "filters" ? query.filters : NO_FILTERS);
  const title = query.kind === "question" ? (list.words ?? query.q) : describe(filters, meta);
  const scroller = useRef<HTMLDivElement>(null);
  const sentinel = useRef<HTMLLIElement>(null);
  const { loadMore, next, more } = list;

  useEffect(() => {
    const el = sentinel.current;
    if (!el || next === null || more !== "idle") return;
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && loadMore(), {
      root: scroller.current,
      rootMargin: "600px",
    });
    io.observe(el);
    return () => io.disconnect();
  }, [loadMore, next, more, list.items.length]);

  // The open property's row stays in view while the keyboard walks the list.
  useEffect(() => {
    if (!selected) return;
    scroller.current?.querySelector(`[data-id="${CSS.escape(selected)}"]`)?.scrollIntoView({ block: "nearest" });
  }, [selected, list.items.length]);

  const arrows = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const rows = [...(scroller.current?.querySelectorAll<HTMLElement>("a.row") ?? [])];
    const i = rows.indexOf(document.activeElement as HTMLElement);
    if (i < 0) return;
    e.preventDefault();
    rows[i + (e.key === "ArrowDown" ? 1 : -1)]?.focus();
  };

  const firstUnsure = filters.sort === "best" ? list.items.findIndex((c) => tone(c.status) !== "changed") : -1;
  const covered = coverageLine(list.coverage);
  const empty = emptyWords(list.coverage, placeOf(filters, meta), filters.kinds);
  const unreached =
    !!list.coverage &&
    list.coverage.parcels > 0 &&
    list.coverage.checked <= 0 &&
    (list.coverage.spot_checked ?? 0) <= 0;
  const filtered = listPath({ kind: "filters", filters }) !== listPath(filtersQuery({}));

  return (
    <div className="wl">
      <header className="wl-head">
        <h1 title={title}>{title}</h1>
        <p className="wl-count" role="status">
          {list.loading ? "Searching" : list.problem ? "" : list.total > 0 ? resultCount(list.total, list.likely) : ""}
          {!list.loading && !list.problem && covered && (
            <span className="wl-cover">{list.total > 0 ? ` · ${covered}` : covered}</span>
          )}
        </p>
        {!list.loading && !list.problem && !list.understood && <p className="wl-hint">{TEXT.notUnderstood}</p>}
        <FilterBar filters={filters} meta={meta} onFilters={onFilters} disabled={list.loading && !list.filters} />
      </header>

      <div className="wl-scroll" ref={scroller} onKeyDown={arrows}>
        {list.loading && (
          <ol className="rows" aria-hidden="true">
            {Array.from({ length: 7 }, (_, i) => (
              <li key={i} className="row ghost">
                <span className="thumbs">
                  <span className="thumb" />
                  <span className="thumb" />
                </span>
                <span className="row-text">
                  <span className="bar" style={{ width: "62%" }} />
                  <span className="bar" style={{ width: "88%" }} />
                  <span className="bar" style={{ width: "40%" }} />
                </span>
              </li>
            ))}
          </ol>
        )}
        {list.problem && <ProblemNote problem={list.problem} onRetry={list.retry} />}
        {!list.loading && !list.problem && list.total === 0 && (
          <div className="empty">
            <p className="empty-title">{empty.title}</p>
            <p>{empty.text}</p>
            {filtered && !unreached && (
              <Link className="btn" to={listPath(filtersQuery({}))}>
                Show all changes
              </Link>
            )}
          </div>
        )}
        {!list.loading && list.items.length > 0 && (
          <ol className="rows" aria-label={title}>
            {list.items.map((c, i) => {
              const t = tone(c.status);
              const review = reviewOf(c);
              const facts = [sureness(c), sqft(c.area_sqft)].filter(Boolean);
              return (
                <li key={c.id}>
                  {i === firstUnsure && (
                    <p className="rows-sep">
                      Uncertain <span>{count(list.total - list.likely)}</span>
                    </p>
                  )}
                  <Link
                    className="row"
                    to={propertyPath(c.id, query)}
                    data-id={c.id}
                    data-tone={t}
                    data-hover={hovered === c.id || undefined}
                    aria-current={selected === c.id ? "true" : undefined}
                    onMouseEnter={() => onHover(c.id)}
                    onMouseLeave={() => onHover(null)}
                    onFocus={() => onHover(c.id)}
                    onBlur={() => onHover(null)}
                  >
                    <Thumbs card={c} years={years} />
                    <span className="row-text">
                      <span className="row-top">
                        <span className="row-address">{c.address}</span>
                        {review && (
                          <span className="tag" data-review={review.status}>
                            {REVIEW[review.status]?.done ?? review.status}
                          </span>
                        )}
                      </span>
                      <span className="row-place">{place(c)}</span>
                      <span className="row-summary">
                        {t === "unsure" && (
                          <span className="tag" data-tone="unsure">
                            Uncertain
                          </span>
                        )}
                        {verdict(c)}
                      </span>
                      <span className="row-facts">{facts.join(" · ")}</span>
                    </span>
                  </Link>
                </li>
              );
            })}
            {next !== null && (
              <li ref={sentinel} className="rows-more">
                {more === "failed" ? (
                  <button type="button" className="btn" onClick={loadMore}>
                    Could not load more. {TEXT.retry}
                  </button>
                ) : (
                  <button type="button" className="btn" onClick={loadMore} disabled={more === "loading"}>
                    {more === "loading" ? "Loading" : `Show more (${count(list.total - list.items.length)} left)`}
                  </button>
                )}
              </li>
            )}
          </ol>
        )}
      </div>
    </div>
  );
}

function FilterBar(props: { filters: Filters; meta: Meta | null; onFilters: (f: Filters) => void; disabled: boolean }) {
  const { filters: f, meta, onFilters, disabled } = props;
  const [open, setOpen] = useState(false);
  const set = (patch: Partial<Filters>) => onFilters({ ...f, ...patch });
  const placeValue = f.village ? `v:${f.town_id ?? ""}:${f.village}` : f.town_id !== null ? `t:${f.town_id}` : "";
  const knownPlace =
    !placeValue ||
    !!meta?.towns.some((t) =>
      f.village ? t.villages.includes(f.village) && (f.town_id ?? t.id) === t.id : t.id === f.town_id,
    );
  const sizes =
    SIZES.some((s) => s.value === f.min_area) || f.min_area === null
      ? SIZES
      : [...SIZES, { value: f.min_area, label: `${sqft(f.min_area)} or more` }];
  const set_ = [f.kinds.length > 0, !!placeValue, f.min_area !== null, !!f.review, !!f.level].filter(Boolean).length;
  return (
    <div className="filters" role="group" aria-label="Filters" data-open={open || undefined}>
      {/* Phones: the filters fold away behind one button, so the results start near the top. */}
      <button type="button" className="btn filters-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        Filters{set_ > 0 ? ` (${set_})` : ""}
      </button>
      <KindPicker filters={f} meta={meta} onKinds={(kinds) => set({ kinds })} disabled={disabled} />
      <select
        aria-label="Place"
        value={placeValue}
        disabled={disabled}
        data-set={!!placeValue || undefined}
        onChange={(e) => {
          const [type, town, village] = e.target.value.split(":");
          if (!type) set({ town_id: null, village: null });
          else if (type === "t") set({ town_id: Number(town), village: null });
          else set({ town_id: town ? Number(town) : null, village: village ?? null });
        }}
      >
        <option value="">Any place</option>
        {!knownPlace && <option value={placeValue}>{f.village ?? `Town ${f.town_id}`}</option>}
        {(meta?.towns ?? []).map((t) => (
          <optgroup key={t.id} label={t.name}>
            <option value={`t:${t.id}`}>All of {t.name}</option>
            {t.villages
              .filter((v) => v !== t.name)
              .map((v) => (
                <option key={v} value={`v:${t.id}:${v}`}>
                  {v}
                </option>
              ))}
          </optgroup>
        ))}
      </select>
      <select
        aria-label="Size"
        value={f.min_area ?? ""}
        disabled={disabled}
        data-set={f.min_area !== null || undefined}
        onChange={(e) => set({ min_area: e.target.value ? Number(e.target.value) : null })}
      >
        <option value="">Any size</option>
        {sizes.map((s) => (
          <option key={s.value} value={s.value}>
            {s.label}
          </option>
        ))}
      </select>
      <select
        aria-label="Review state"
        value={f.review ?? ""}
        disabled={disabled}
        data-set={!!f.review || undefined}
        onChange={(e) => set({ review: (e.target.value as ReviewFilter) || null })}
      >
        {REVIEW_FILTERS.map((r) => (
          <option key={r.value} value={r.value}>
            {r.label}
          </option>
        ))}
      </select>
      <label className="check">
        <input
          type="checkbox"
          checked={f.level === "likely"}
          disabled={disabled}
          onChange={(e) => set({ level: e.target.checked ? "likely" : null })}
        />
        Likely only
      </label>
      <span className="filters-end">
        <select
          aria-label="Order"
          value={f.sort}
          disabled={disabled}
          onChange={(e) => set({ sort: e.target.value as Sort })}
        >
          {SORTS.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <a className="btn" href={csvUrl(f)} download="earthgrep-changes.csv" aria-disabled={disabled || undefined}>
          {TEXT.exportCsv}
        </a>
      </span>
    </div>
  );
}

function KindPicker(props: { filters: Filters; meta: Meta | null; onKinds: (k: string[]) => void; disabled: boolean }) {
  const { filters, meta, onKinds, disabled } = props;
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => !root.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc, true);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", esc, true);
    };
  }, [open]);
  const known = meta?.kinds ?? [];
  const extra = filters.kinds.filter((k) => !known.some((x) => x.kind === k));
  const all = [...known, ...extra.map((kind) => ({ kind, label: kindLabel(meta, kind), count: null }))];
  const label =
    filters.kinds.length === 0
      ? "Any kind"
      : filters.kinds.length === 1
        ? kindLabel(meta, filters.kinds[0])
        : `${filters.kinds.length} kinds`;
  return (
    <div className="pick" ref={root}>
      <button
        ref={button}
        type="button"
        className="pick-btn"
        aria-expanded={open}
        aria-haspopup="true"
        disabled={disabled}
        data-set={filters.kinds.length > 0 || undefined}
        onClick={() => setOpen((o) => !o)}
      >
        {label}
      </button>
      {open && (
        <div className="pick-pop" role="group" aria-label="Kind of change">
          {all.map((k) => {
            const on = filters.kinds.includes(k.kind);
            return (
              <label key={k.kind} className="check">
                <input
                  type="checkbox"
                  checked={on}
                  onChange={() => onKinds(on ? filters.kinds.filter((x) => x !== k.kind) : [...filters.kinds, k.kind])}
                />
                <span>{k.label}</span>
                {k.count !== null && <span className="n">{count(k.count)}</span>}
              </label>
            );
          })}
          {filters.kinds.length > 0 && (
            <button type="button" className="link" onClick={() => onKinds([])}>
              Any kind
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function HomePanel({ meta, flightsLine }: { meta: Meta; flightsLine: string }) {
  const kinds = meta.kinds.filter((k) => k.count > 0).sort((a, b) => b.count - a.count);
  const total = meta.towns.reduce((n, t) => n + t.changed + t.unsure, 0);
  const parcels = meta.towns.reduce((n, t) => n + t.parcels, 0);
  const checked = meta.towns.reduce((n, t) => n + t.checked, 0);
  const spot = meta.towns.some((t) => (t.spot_checked ?? 0) > 0);
  // Towns with results first, in the release's order; a town the comparison has not reached is said so, not "0".
  const reach = (t: Meta["towns"][number]) =>
    t.checked > 0 ? 2 : (t.spot_checked ?? 0) > 0 || t.changed + t.unsure > 0 ? 1 : 0;
  const towns = [...meta.towns].sort((a, b) => reach(b) - reach(a));
  return (
    <div className="home">
      <h1>Property changes</h1>
      <p className="home-lead">{flightsLine}</p>
      {parcels > 0 && (
        <p className="home-cover">
          {checked > 0
            ? `${count(checked)} of ${count(parcels)} parcels checked.`
            : spot
              ? "Only new building outlines checked so far. Every address can be looked up."
              : `The comparison has not run yet. Every one of the ${count(parcels)} parcels can be looked up by address or on the map.`}
        </p>
      )}
      <section aria-labelledby="home-towns">
        <h2 id="home-towns">Towns</h2>
        <ul className="ways">
          {towns.map((t) => (
            <li key={t.id}>
              {reach(t) > 0 ? (
                <Link to={listPath(filtersQuery({ town_id: t.id }))}>
                  <span>{t.name}</span>
                  <span className="n">
                    {count(t.changed)} likely{t.unsure > 0 ? `, ${count(t.unsure)} uncertain` : ""}
                    {/* only the building outlines new in the 2025 map were looked at here */}
                    {reach(t) === 1 && <span className="way-spot">New buildings only</span>}
                  </span>
                </Link>
              ) : (
                <div className="way-off">
                  <span>{t.name}</span>
                  <span className="n">Not checked yet</span>
                </div>
              )}
            </li>
          ))}
          {meta.towns.length > 1 && total > 0 && (
            <li>
              <Link to={listPath(filtersQuery({}))}>
                <span>All towns</span>
                <span className="n">{count(total)}</span>
              </Link>
            </li>
          )}
        </ul>
      </section>
      {kinds.length > 0 && (
        <section aria-labelledby="home-kinds">
          <h2 id="home-kinds">Kinds of change</h2>
          <ul className="ways">
            {kinds.map((k) => (
              <li key={k.kind}>
                <Link to={listPath(filtersQuery({ kinds: [k.kind] }))}>
                  <span>{k.label || kindLabel(meta, k.kind)}</span>
                  <span className="n">{count(k.count)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
