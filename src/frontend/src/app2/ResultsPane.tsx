// The results sidebar (right): the shown round's places grouped by Haiku's tier, most to least sure, each with its
// check score and search score; a Default / All / Sure filter; at most 250 rows. A row picks the place (the map flies
// to it); a place picked on the map is scrolled into view here.
import { useEffect, useRef } from "react";
import { FILTER_WORDS, TIER_WORDS, type TierId } from "../lib/words";
import { byTier, checkScore, MAX_SHOWN, signed, TIER_COLOR, usePicked } from "./results";
import { setApp2, useApp2, type Filter } from "./store";
import type { Listed } from "./turn";
import "./results.css";

const FILTERS = Object.keys(FILTER_WORDS) as Filter[];

export default function ResultsPane({ onPick }: { onPick?: (placeId: string) => void }) {
  const { places, total, filter } = usePicked();
  const hasView = useApp2((s) => !!s.view);
  const selected = useApp2((s) => s.selected);
  const list = useRef<HTMLDivElement>(null);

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
                <Row key={p.place_id} p={p} picked={p.place_id === selected} onPick={onPick} />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

function Row({ p, picked, onPick }: { p: Listed; picked: boolean; onPick?: (id: string) => void }) {
  const score = checkScore(p);
  const reason = p.check?.reason ?? p.reason;
  return (
    <li>
      <button
        type="button"
        className="result"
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
          <span className="result-score num" title="Search score">
            <span className="sr-only">, search score </span>
            {p.score.toFixed(2)}
          </span>
        </span>
        {reason && <span className="result-reason">{reason}</span>}
      </button>
    </li>
  );
}
