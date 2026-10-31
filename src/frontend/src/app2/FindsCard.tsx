// What a search found, right under the agent's answer: how many places, how sure the check is about them (a tier bar
// with counts), the best eight as images, and "See all" into the results pane. A picture opens that place's page in
// the results pane (and the map goes there); on an earlier turn it first puts that turn's results on the map.
import { FINDS_WORDS, TIER_ORDER, TIER_WORDS, type TierId } from "../lib/words";
import { shownRound } from "./exportRound";
import { previewOf } from "./preview";
import { pickPlaces, TIER_COLOR, tierCounts } from "./results";
import { useApp2 } from "./store";
import type { Listed, TurnView } from "./turn";

const THUMBS = 8;

export default function FindsCard({
  view,
  onOpen,
}: {
  view: TurnView;
  onOpen: (placeId: string | null) => void; // a place's page, or (null) all of them
}) {
  const searchId = shownRound(view)?.search_id ?? null;
  const marks = useApp2((s) => (searchId ? s.marks[searchId] : undefined));
  const { places, total } = pickPlaces(view, null, marks);
  if (!total) return null;
  return (
    <section className="finds" aria-label={FINDS_WORDS.places(total)}>
      <header className="finds-head">
        <strong className="num">{FINDS_WORDS.places(total)}</strong>
        <button type="button" className="finds-all" onClick={() => onOpen(null)}>
          {FINDS_WORDS.seeAll(total)}
          <span aria-hidden="true"> →</span>
        </button>
      </header>
      <TierBar places={places} />
      <ul className="finds-thumbs">
        {places.slice(0, THUMBS).map((p) => (
          <li key={p.place_id}>
            <Thumb p={p} onOpen={() => onOpen(p.place_id)} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** How sure the check is about the places: one coloured segment per tier, with the counts under it. */
export function TierBar({ places, onTier }: { places: readonly Listed[]; onTier?: (tier: TierId) => void }) {
  const counts = tierCounts(places);
  const tiers = TIER_ORDER.filter((t) => counts[t]);
  const n = places.length || 1;
  return (
    <div className="tier-bar" aria-label={FINDS_WORDS.tierBar}>
      <div className="tier-bar-track" aria-hidden="true">
        {tiers.map((t) => (
          <span key={t} style={{ flexGrow: counts[t]! / n, background: TIER_COLOR[t] }} data-tier={t} />
        ))}
      </div>
      <ul className="tier-bar-legend">
        {tiers.map((t) => (
          <li key={t}>
            {onTier ? (
              <button type="button" onClick={() => onTier(t)}>
                <Legend tier={t} n={counts[t]!} />
              </button>
            ) : (
              <Legend tier={t} n={counts[t]!} />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

const Legend = ({ tier, n }: { tier: TierId; n: number }) => (
  <>
    <span className="tier-dot" style={{ background: TIER_COLOR[tier] }} aria-hidden="true" />
    <span className="num">{n}</span> {TIER_WORDS[tier]}
  </>
);

/** A place as its checked image (or a "not checked" tile), its rank in the corner and its tier as the frame. */
export function Thumb({
  p,
  onOpen,
  size = "md",
  decorative = false,
}: {
  p: Listed;
  onOpen: () => void;
  size?: "sm" | "md";
  decorative?: boolean; // beside a row that opens the same place: a click target, not a stop for the keyboard
}) {
  const c = previewOf(p);
  const where = p.region ?? `${p.lat.toFixed(3)}, ${p.lon.toFixed(3)}`;
  return (
    <button
      type="button"
      className={`thumb thumb-${size}`}
      style={{ ["--tc" as string]: TIER_COLOR[p.tier as TierId] }}
      title={[`#${p.rank} · ${TIER_WORDS[p.tier as TierId]} · ${where}`, p.check?.reason ?? p.reason]
        .filter(Boolean)
        .join("\n")}
      aria-label={FINDS_WORDS.open(p.rank, where)}
      aria-hidden={decorative || undefined}
      tabIndex={decorative ? -1 : undefined}
      onClick={onOpen}
    >
      {c.kind === "chip" ? <img src={c.url} alt="" loading="lazy" decoding="async" /> : <span className="no-img" />}
      <span className="thumb-rank num">#{p.rank}</span>
    </button>
  );
}
