// One found place, in the results pane (opened from a row, a dot on the map or a picture under the answer): the image
// the check saw, large (a click opens it full size), the check's verdict and reason, every number about the place, the
// user's Yes / No, links out (Google Maps, OpenStreetMap), the other places nearby, and "Dig deeper": messages about
// this place put in the composer for the agent (look it up, more like it, a question). ‹ › and the arrow keys step
// through the list in its order; Back (or Esc) returns to it.
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { regionName, useRegions } from "../lib/catalog";
import {
  DIG_WORDS,
  FINDS_WORDS,
  imageLine,
  isCoarse,
  MARK_WORDS,
  PREVIEW_WORDS,
  TIER_WORDS,
  type TierId,
} from "../lib/words";
import ChipViewer from "./ChipViewer";
import { Thumb } from "./FindsCard";
import { IconThumb } from "./icons";
import { imageOf } from "./imageOf";
import { markPlace, type Marked } from "./marks";
import { previewOf } from "./preview";
import { checkScore, coords, nearby, placeLinks, placeRef, signed, sizeWords, TIER_COLOR } from "./results";
import { draftMessage, setApp2, zoomToSelected } from "./store";
import type { Listed } from "./turn";

export default function PlaceDetail({
  p,
  places,
  round,
  searchId,
  mark,
  onBack,
  onMap,
  onDraft,
}: {
  p: Listed;
  places: readonly Listed[]; // the list it was opened from, for ‹ › and Nearby
  round: { n: number; type: string } | null;
  searchId: string | null;
  mark: Marked | null;
  onBack: () => void;
  onMap?: () => void; // phones: go to the map tab
  onDraft?: () => void; // phones: go to the chat tab
}) {
  const i = places.findIndex((x) => x.place_id === p.place_id);
  const go = (d: number) => {
    const q = places[(i + d + places.length) % places.length];
    if (q) setApp2({ selected: q.place_id });
  };
  const root = useRef<HTMLElement>(null);
  // A new place: the pane back at its top.
  useEffect(() => {
    const pane = root.current?.closest(".pane-body");
    if (pane) pane.scrollTop = 0;
  }, [p.place_id]);
  const key = (e: KeyboardEvent) => {
    if ((e.target as HTMLElement).closest("input, textarea")) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      go(e.key === "ArrowRight" ? 1 : -1);
    }
  };
  const regions = useRegions();
  const tier = p.tier as TierId;
  const score = checkScore(p);
  const reason = p.check?.reason ?? p.reason ?? null;
  const ref = round ? placeRef(round.n, p.rank) : `#${p.rank}`;
  const at = coords(p);
  const links = placeLinks(p);
  const near = nearby(places, p, 10);
  const dig = (text: string) => {
    draftMessage(text);
    onDraft?.();
  };
  return (
    <article ref={root} className="place" aria-label={`#${p.rank}`} tabIndex={-1} onKeyDown={key}>
      <nav className="place-nav">
        <button type="button" className="place-back" onClick={onBack}>
          <span aria-hidden="true">← </span>
          {FINDS_WORDS.back}
        </button>
        <span className="place-of num">{i >= 0 && FINDS_WORDS.of(i + 1, places.length)}</span>
        <button
          type="button"
          className="icon-btn"
          aria-label={FINDS_WORDS.prev}
          title={FINDS_WORDS.prev}
          onClick={() => go(-1)}
        >
          ‹
        </button>
        <button
          type="button"
          className="icon-btn"
          aria-label={FINDS_WORDS.next}
          title={FINDS_WORDS.next}
          onClick={() => go(1)}
        >
          ›
        </button>
      </nav>

      <Image p={p} />

      <header className="place-head" style={{ ["--tc" as string]: TIER_COLOR[tier] }}>
        <p className="place-verdict">
          <span className="tier-dot" aria-hidden="true" />
          {TIER_WORDS[tier]}
          {score !== null && <span className="num place-score"> {signed(score)}</span>}
          <span className="place-rank num">#{p.rank}</span>
        </p>
        <h3 className="place-where">{p.region ? regionName(regions, p.region) : at}</h3>
        <p className={reason ? "place-reason" : "place-reason muted"}>
          {reason ?? (p.check ? FINDS_WORDS.noReason : FINDS_WORDS.notChecked)}
        </p>
        {p.check?.capped && <p className="place-warn">{FINDS_WORDS.capped}</p>}
      </header>

      {searchId && (
        <section className="place-block" aria-label={FINDS_WORDS.yourMark}>
          <h4>{FINDS_WORDS.yourMark}</h4>
          <div className="place-marks">
            {(["yes", "no"] as const).map((m) => (
              <button
                key={m}
                type="button"
                className="mark-big"
                data-mark={m}
                aria-pressed={mark?.mark === m}
                onClick={() => void markPlace(searchId, p.place_id, mark?.mark === m ? null : m)}
              >
                <IconThumb down={m === "no"} />
                {MARK_WORDS[m]}
              </button>
            ))}
          </div>
        </section>
      )}

      <section className="place-block" aria-label={FINDS_WORDS.digDeeper}>
        <h4>{FINDS_WORDS.digDeeper}</h4>
        <div className="place-dig">
          <button type="button" onClick={() => dig(DIG_WORDS.whatIs(ref, at))}>
            {FINDS_WORDS.whatIs}
          </button>
          <button type="button" onClick={() => dig(DIG_WORDS.moreLike(ref, at))}>
            {FINDS_WORDS.moreLike}
          </button>
          <button type="button" onClick={() => dig(DIG_WORDS.ask(ref, at))}>
            {FINDS_WORDS.ask}
          </button>
        </div>
      </section>

      <dl className="place-facts">
        <Fact label={FINDS_WORDS.coordinates}>
          <span className="num">{at}</span> <CopyButton text={at} />
        </Fact>
        {sizeWords(p.area_m2) && <Fact label={FINDS_WORDS.size}>{sizeWords(p.area_m2)}</Fact>}
        {p.check?.seen && <Fact label={FINDS_WORDS.image}>{FINDS_WORDS.seen(p.check.seen)}</Fact>}
        {round && <Fact label={FINDS_WORDS.rank}>{FINDS_WORDS.rankOf(p.rank, round.n, round.type)}</Fact>}
        <Fact label={FINDS_WORDS.searchScore}>
          <span className="num">{p.score.toFixed(3)}</span>
        </Fact>
        {score !== null && (
          <Fact label={FINDS_WORDS.checkScore}>
            <span className="num">{signed(score)}</span>
          </Fact>
        )}
        <Fact label={FINDS_WORDS.ref}>
          <span className="num">{ref}</span>
        </Fact>
      </dl>

      <div className="place-links">
        <button
          type="button"
          onClick={() => {
            zoomToSelected();
            onMap?.();
          }}
        >
          {FINDS_WORDS.onMap}
        </button>
        <a href={links.google} target="_blank" rel="noopener noreferrer">
          {FINDS_WORDS.googleMaps} ↗
        </a>
        <a href={links.osm} target="_blank" rel="noopener noreferrer">
          {FINDS_WORDS.osm} ↗
        </a>
      </div>

      {near.length > 0 && (
        <section className="place-block" aria-label={FINDS_WORDS.nearby(10)}>
          <h4>{FINDS_WORDS.nearby(10)}</h4>
          <ul className="place-near">
            {near.map(({ place: q, km }) => (
              <li key={q.place_id}>
                <Thumb p={q} size="sm" onOpen={() => setApp2({ selected: q.place_id })} />
                <button type="button" className="near-text" onClick={() => setApp2({ selected: q.place_id })}>
                  <span className="num">#{q.rank}</span> {TIER_WORDS[q.tier as TierId]}
                  <span className="muted num"> · {FINDS_WORDS.km(km)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}

/** The image the check saw, as large as the pane; a click opens it at its own size. */
function Image({ p }: { p: Listed }) {
  const [open, setOpen] = useState(false);
  const c = previewOf(p);
  const img = p.check ? imageOf(p.check) : { source: null, gsd: null };
  const line = imageLine(img.source, img.gsd);
  if (c.kind !== "chip")
    return (
      <div className="place-img empty">
        <span>{FINDS_WORDS.notChecked}</span>
      </div>
    );
  return (
    <figure className="place-fig">
      <button type="button" className="place-img" onClick={() => p.check && setOpen(true)} disabled={!p.check}>
        <img src={c.url} alt="" decoding="async" />
      </button>
      {line && (
        <figcaption className={isCoarse(img.gsd) ? "coarse" : undefined}>
          {line}
          {isCoarse(img.gsd) && ` · ${PREVIEW_WORDS.coarse}`}
        </figcaption>
      )}
      {open && p.check && <ChipViewer checks={[p.check]} start={0} onClose={() => setOpen(false)} />}
    </figure>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="copy-btn"
      onClick={() =>
        navigator.clipboard?.writeText(text).then(
          () => {
            setDone(true);
            setTimeout(() => setDone(false), 1500);
          },
          () => undefined,
        )
      }
    >
      {done ? FINDS_WORDS.copied : FINDS_WORDS.copy}
    </button>
  );
}
