// The results sidebar (right): what the shown search found. On top, the search and the area it scanned, how sure the
// check is about the places (a tier bar whose counts jump to their group) and a Default / All / Sure filter; then the
// places grouped by Haiku's tier, most to least sure, each with its image, nearest town and the check's reason (the
// scores are on the place's page); at most 250 rows. A row (or a dot on the map, or a picture under the answer) opens
// the place's own page (PlaceDetail) and the map flies to it; Back returns to the list where it was.
import { useEffect, useRef, useState } from "react";
import { FILTER_WORDS, FINDS_WORDS, TIER_WORDS, type TierId } from "../lib/words";
import { exportRound, shownRound, shownScope } from "./exportRound";
import { Thumb, TierBar } from "./FindsCard";
import PlaceDetail from "./PlaceDetail";
import { ResultPreview } from "./ResultPreview";
import { useResultPreview } from "./usePreview";
import { byTier, MAX_SHOWN, TIER_COLOR, usePicked } from "./results";
import { setApp2, useApp2, type Filter } from "./store";
import { usePlaceWords } from "./towns";
import type { Listed } from "./turn";
import "./results.css";

/** Scrolls `el` into view inside its pane only, below the sticky filter. scrollIntoView also scrolls every ancestor,
 * the app's own root (overflow hidden) included, which shifted the whole app up and left an empty band at the bottom. */
function scrollInPane(el: HTMLElement, block: "start" | "center") {
  const pane = el.closest<HTMLElement>(".pane-body");
  if (!pane) return;
  const sticky = pane.querySelector<HTMLElement>(".results-filter")?.offsetHeight ?? 0;
  const top = el.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop - sticky;
  pane.scrollTop = block === "start" ? top - 8 : top - (pane.clientHeight - sticky - el.offsetHeight) / 2;
}

const FILTERS = Object.keys(FILTER_WORDS) as Filter[];

export default function ResultsPane({ onPick, onDraft }: { onPick?: (placeId: string) => void; onDraft?: () => void }) {
  const { places, total, filter } = usePicked();
  const selected = useApp2((s) => s.selected);
  const view = useApp2((s) => s.view);
  const round = view ? shownRound(view) : null;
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
          onBack={() => setApp2({ selected: null })}
          onMap={onPick && (() => onPick(open.place_id))}
          onDraft={onDraft}
        />
      </div>
    );
  return <List places={places} total={total} filter={filter} last={last} />;
}

function List({
  places,
  total,
  filter,
  last,
}: {
  places: Listed[];
  total: number;
  filter: Filter;
  last: string | null;
}) {
  const view = useApp2((s) => s.view);
  const where = usePlaceWords();
  const list = useRef<HTMLDivElement>(null);
  const preview = useResultPreview();
  const scope = view ? shownScope(view) : null;
  const round = view ? shownRound(view) : null;
  const title = view?.searches?.searches.find((x) => x.id === round?.search_id)?.title ?? null;

  // Back from a place: the list where it was, that place's row in view.
  useEffect(() => {
    if (!last) return;
    const row = list.current?.querySelector<HTMLElement>(`[data-place="${CSS.escape(last)}"]`);
    if (row) scrollInPane(row, "center");
    // Only when the list comes back.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const toTier = (t: TierId) => {
    const section = list.current?.querySelector<HTMLElement>(`section[data-tier="${t}"]`);
    if (section) scrollInPane(section, "start");
  };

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
                  where={where(p)}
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
  where: string; // its nearest town, else its region's name, else its coordinates
  hover: ReturnType<ReturnType<typeof useResultPreview>["rowProps"]>;
  describedBy?: string;
}) {
  const { p } = props;
  const reason = p.check?.reason ?? p.reason;
  return (
    <li className="result-row" {...props.hover}>
      <Thumb p={p} where={props.where} size="sm" decorative onOpen={() => setApp2({ selected: p.place_id })} />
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
        </span>
        {reason && <span className="result-reason">{reason}</span>}
      </button>
    </li>
  );
}
