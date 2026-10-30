// The results sidebar (right): the shown round's places grouped by Haiku's tier, most to least sure, each with its
// check score and search score; a Default / All / Sure filter; at most 250 rows. A row picks the place (the map flies
// to it); a place picked on the map is scrolled into view here.
import { useEffect, useRef } from "react";
import { FILTER_WORDS, MARK_WORDS, TIER_WORDS, type TierId } from "../lib/words";
import { shownRound } from "./exportRound";
import { IconThumb } from "./icons";
import { markPlace, type Mark, type Marked } from "./marks";
import { ResultPreview } from "./ResultPreview";
import { useResultPreview } from "./usePreview";
import { byTier, checkScore, MAX_SHOWN, signed, TIER_COLOR, usePicked } from "./results";
import { setApp2, useApp2, type Filter } from "./store";
import type { Listed } from "./turn";
import "./results.css";

const FILTERS = Object.keys(FILTER_WORDS) as Filter[];

export default function ResultsPane({ onPick }: { onPick?: (placeId: string) => void }) {
  const { places, total, filter } = usePicked();
  const hasView = useApp2((s) => !!s.view);
  const selected = useApp2((s) => s.selected);
  const view = useApp2((s) => s.view);
  const searchId = view ? (shownRound(view)?.search_id ?? null) : null;
  const marks = useApp2((s) => (searchId ? s.marks[searchId] : undefined));
  const markError = useApp2((s) => s.markError);
  const list = useRef<HTMLDivElement>(null);
  const preview = useResultPreview();

  useEffect(() => {
    if (!selected) return;
    const row = list.current?.querySelector<HTMLElement>(`[data-place="${CSS.escape(selected)}"]`);
    row?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selected]);

  return (
    <div className="results-body">
      <div className="results-filter" role="group" aria-label="Show">
        {FILTERS.map((f) => (
          <button key={f} type="button" aria-pressed={filter === f} onClick={() => setApp2({ filter: f })}>
            {FILTER_WORDS[f]}
          </button>
        ))}
      </div>
      {hasView && (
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
          {hasView ? "Nothing here with this filter." : "Places the agent finds are listed here, most sure first."}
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
                  picked={p.place_id === selected}
                  onPick={onPick}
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
  picked: boolean;
  onPick?: (id: string) => void;
  mark: Marked | null;
  onMark?: (mark: Mark | null) => void;
  hover: ReturnType<ReturnType<typeof useResultPreview>["rowProps"]>;
  describedBy?: string;
}) {
  const { p, picked, onPick, onMark } = props;
  const mark = props.mark?.mark ?? null;
  const tier = props.mark?.tier;
  const score = checkScore(p);
  const reason = p.check?.reason ?? p.reason;
  return (
    <li className="result-row" data-mark={mark ?? undefined} {...props.hover}>
      <button
        type="button"
        className="result"
        aria-describedby={props.describedBy}
        data-place={p.place_id}
        aria-pressed={picked}
        onClick={() => {
          setApp2({ selected: p.place_id });
          onPick?.(p.place_id);
        }}
      >
        <span className="result-head">
          <span className="result-rank num">#{p.rank}</span>
          <span className="result-where">{p.region ?? `${p.lat.toFixed(3)}, ${p.lon.toFixed(3)}`}</span>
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
              title={MARK_WORDS[m]}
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
