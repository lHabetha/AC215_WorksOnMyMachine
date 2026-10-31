// The results sidebar (right): what the shown search found. On top, the search and the area it scanned, how sure the
// check is about the places (a tier bar whose counts jump to their group) and a Default / All / Sure filter; then the
// places grouped by Haiku's tier, most to least sure, each with its image, check score and search score; at most 250
// rows. A row (or a dot on the map, or a picture under the answer) opens the place's own page (PlaceDetail) and the
// map flies to it; Back returns to the list where it was.
import { useEffect, useRef, useState } from "react";
import { regionName, useRegions } from "../lib/catalog";
import { FILTER_WORDS, FINDS_WORDS, MARK_WORDS, TIER_WORDS, type TierId } from "../lib/words";
import { exportRound, shownRound, shownScope } from "./exportRound";
import { Thumb, TierBar } from "./FindsCard";
import { IconThumb } from "./icons";
import { markPlace, type Mark, type Marked } from "./marks";
import PlaceDetail from "./PlaceDetail";
import { ResultPreview } from "./ResultPreview";
import { useResultPreview } from "./usePreview";
import { byTier, checkScore, MAX_SHOWN, signed, TIER_COLOR, usePicked } from "./results";
import { setApp2, useApp2, type Filter } from "./store";
import type { Listed } from "./turn";
import "./results.css";

const FILTERS = Object.keys(FILTER_WORDS) as Filter[];

export default function ResultsPane({ onPick, onDraft }: { onPick?: (placeId: string) => void; onDraft?: () => void }) {
  const { places, total, filter } = usePicked();
  const selected = useApp2((s) => s.selected);
  const view = useApp2((s) => s.view);
  const round = view ? shownRound(view) : null;
  const searchId = round?.search_id ?? null;
  const marks = useApp2((s) => (searchId ? s.marks[searchId] : undefined));
  const open = selected ? places.find((p) => p.place_id === selected) : undefined;
  // The place last opened: the list scrolls back to it.
  const [last, setLast] = useState<string | null>(null);
  if (open && open.place_id !== last) setLast(open.place_id);

  if (open)
    return (
      <div className="results-body">
        <PlaceDetail
          p={open}
          places={places}
          round={round && { n: round.n, type: round.type }}
          searchId={searchId}
          mark={marks?.[open.place_id] ?? null}
          onBack={() => setApp2({ selected: null })}
          onMap={onPick && (() => onPick(open.place_id))}
          onDraft={onDraft}
        />
      </div>
    );
  return <List places={places} total={total} filter={filter} marks={marks} searchId={searchId} last={last} />;
}

function List({
  places,
  total,
  filter,
  marks,
  searchId,
  last,
}: {
  places: Listed[];
  total: number;
  filter: Filter;
  marks: Record<string, Marked> | undefined;
  searchId: string | null;
  last: string | null;
}) {
  const view = useApp2((s) => s.view);
  const markError = useApp2((s) => s.markError);
  const regions = useRegions();
  const list = useRef<HTMLDivElement>(null);
  const preview = useResultPreview();
  const scope = view ? shownScope(view) : null;
  const round = view ? shownRound(view) : null;
  const title = view?.searches?.searches.find((x) => x.id === round?.search_id)?.title ?? null;

  // Back from a place: the list where it was, that place's row in view.
  useEffect(() => {
    if (!last) return;
    const row = list.current?.querySelector<HTMLElement>(`[data-place="${CSS.escape(last)}"]`);
    row?.scrollIntoView({ block: "center" });
    // Only when the list comes back, not when a mark changes it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const toTier = (t: TierId) =>
    list.current?.querySelector<HTMLElement>(`section[data-tier="${t}"]`)?.scrollIntoView({ block: "start" });

  return (
    <div className="results-body">
      {(title || scope) && (
        <header className="results-search">
          {title && <p className="results-title">{title}</p>}
          {scope && (
            <p className="results-area num">
              {scope.label} · {scope.year} · {scope.resolution_m} m{round && ` · round ${round.n}`}
            </p>
          )}
        </header>
      )}
      {!!places.length && <TierBar places={places} onTier={toTier} />}
      {view && round && !!places.length && (
        <p className="results-export" title={FINDS_WORDS.exportHint}>
          {FINDS_WORDS.exportAs}
          {(["csv", "json"] as const).map((f) => (
            <button key={f} type="button" onClick={() => exportRound(view, f)}>
              {f.toUpperCase()}
            </button>
          ))}
        </p>
      )}
      <div className="results-filter" role="group" aria-label="Show">
        {FILTERS.map((f) => (
          <button key={f} type="button" aria-pressed={filter === f} onClick={() => setApp2({ filter: f })}>
            {FILTER_WORDS[f]}
          </button>
        ))}
      </div>
      {view && (
        <p className="results-count num">
          {total > places.length
            ? `${places.length} of ${total} shown${total > MAX_SHOWN ? "; the export has all" : ""}`
            : `${places.length} ${places.length === 1 ? "place" : "places"}`}
        </p>
      )}
      {!!places.length && searchId && <p className="results-hint">{MARK_WORDS.hint}</p>}
      {markError && (
        <p className="results-hint results-error" role="alert">
          {markError}
        </p>
      )}
      {!places.length && (
        <p className="results-empty">
          {view ? "Nothing here with this filter." : "Places the agent finds are listed here, most sure first."}
        </p>
      )}
      <div ref={list}>
        {byTier(places).map((g) => (
          <section key={g.tier} className="tier" data-tier={g.tier} aria-label={TIER_WORDS[g.tier as TierId]}>
            <h3>
              <span className="tier-dot" style={{ background: TIER_COLOR[g.tier as TierId] }} />
              {TIER_WORDS[g.tier as TierId]} <span className="num">{g.places.length}</span>
            </h3>
            <ul>
              {g.places.map((p) => (
                <Row
                  key={p.place_id}
                  p={p}
                  where={p.region ? regionName(regions, p.region) : `${p.lat.toFixed(3)}, ${p.lon.toFixed(3)}`}
                  mark={marks?.[p.place_id] ?? null}
                  onMark={searchId ? (m) => void markPlace(searchId, p.place_id, m) : undefined}
                  hover={preview.rowProps(p)}
                  describedBy={preview.describedBy(p)}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>
      <ResultPreview shown={preview.shown} />
    </div>
  );
}

function Row(props: {
  p: Listed;
  where: string; // its region's name, or its coordinates
  mark: Marked | null;
  onMark?: (mark: Mark | null) => void;
  hover: ReturnType<ReturnType<typeof useResultPreview>["rowProps"]>;
  describedBy?: string;
}) {
  const { p, onMark } = props;
  const mark = props.mark?.mark ?? null;
  const tier = props.mark?.tier;
  const score = checkScore(p);
  const reason = p.check?.reason ?? p.reason;
  return (
    <li className="result-row" data-mark={mark ?? undefined} {...props.hover}>
      <Thumb p={p} size="sm" decorative onOpen={() => setApp2({ selected: p.place_id })} />
      <button
        type="button"
        className="result"
        aria-describedby={props.describedBy}
        data-place={p.place_id}
        onClick={() => setApp2({ selected: p.place_id })}
      >
        <span className="result-head">
          <span className="result-rank num">#{p.rank}</span>
          <span className="result-where">{props.where}</span>
          {score !== null && (
            <span className="result-check num" title="Check score, −1 to +1">
              <span className="sr-only">, check </span>
              {signed(score)}
            </span>
          )}
          {mark && (
            <span className="result-you">
              <span className="sr-only">, </span>
              {MARK_WORDS.you(mark)}
              {tier && tier !== p.tier && ` → ${TIER_WORDS[tier as TierId]}`}
            </span>
          )}
          <span className="result-score num" title="Search score">
            <span className="sr-only">, search score </span>
            {p.score.toFixed(2)}
          </span>
        </span>
        {reason && <span className="result-reason">{reason}</span>}
      </button>
      {onMark && (
        <span className="result-marks">
          {(["yes", "no"] as const).map((m) => (
            <button
              key={m}
              type="button"
              className="mark-btn"
              data-mark={m}
              aria-pressed={mark === m}
              aria-label={MARK_WORDS.button(m, p.rank)}
              title={MARK_WORDS.title(m)}
              onClick={() => onMark(mark === m ? null : m)}
            >
              <IconThumb down={m === "no"} />
            </button>
          ))}
        </span>
      )}
    </li>
  );
}
