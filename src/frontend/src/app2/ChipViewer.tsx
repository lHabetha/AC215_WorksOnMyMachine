// The large view of a checked chip: exactly the image Haiku was sent (the same /api/v1/chips/{chip_id} URL as the
// thumbnail: same crop, yellow outline and JPEG; the browser shows its natural size, scaled down only to fit), with
// its label, score and reason. Arrow keys (or swipes) step through the chips of that check; Esc or a click outside
// closes it. A native <dialog>, so focus stays inside while it is open.
import { useEffect, useRef, useState, type PointerEvent } from "react";
import type { components } from "../api/schema";
import { monthYear } from "../lib/wayback";
import { imageLine, isCoarse, TIER_WORDS, VIEWER_WORDS } from "../lib/words";
import { imageOf } from "./imageOf";
import { signed } from "./results";

type Check = components["schemas"]["CheckResultData"];

export default function ChipViewer({
  checks,
  start,
  onClose,
}: {
  checks: Check[];
  start: number;
  onClose: () => void;
}) {
  const box = useRef<HTMLDialogElement>(null);
  const [i, setI] = useState(start);
  const swipe = useRef<number | null>(null);
  const c = checks[Math.min(i, checks.length - 1)];
  const step = (d: number) => setI((x) => (x + d + checks.length) % checks.length);

  useEffect(() => {
    const d = box.current;
    if (!d) return;
    if (!d.open) d.showModal?.();
    const close = () => onClose();
    d.addEventListener("close", close); // Esc closes a modal dialog natively
    return () => d.removeEventListener("close", close);
  }, [onClose]);

  if (!c) return null;
  const img = imageOf(c);
  const line = imageLine(img.source, img.gsd);
  const down = (e: PointerEvent) => (swipe.current = e.clientX);
  const up = (e: PointerEvent) => {
    if (swipe.current === null) return;
    const dx = e.clientX - swipe.current;
    swipe.current = null;
    if (Math.abs(dx) > 40) step(dx < 0 ? 1 : -1);
  };
  return (
    <dialog
      ref={box}
      className="chip-viewer"
      aria-label={VIEWER_WORDS.title}
      onClick={(e) => e.target === box.current && box.current?.close()} // the backdrop
      onKeyDown={(e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          step(e.key === "ArrowRight" ? 1 : -1);
        }
      }}
    >
      <div className="viewer-frame">
        <figure className={`viewer-fig t-${c.label}`} onPointerDown={down} onPointerUp={up}>
          {c.before_chip_url ? (
            <div className="viewer-pair">
              <PairImage side="before" url={c.before_chip_url} date={c.before_captured} />
              {c.chip_url && c.chip_url !== c.before_chip_url && (
                <PairImage side="after" url={c.chip_url} date={c.captured} />
              )}
            </div>
          ) : c.chip_url ? (
            <img src={c.chip_url} alt={`${TIER_WORDS[c.label]}: ${c.reason ?? ""}`} draggable={false} />
          ) : (
            <p className="muted">{VIEWER_WORDS.noImage}</p>
          )}
          <figcaption>
            <span className="viewer-label">
              {TIER_WORDS[c.label]} <span className="num">{signed(c.score)}</span>
              {c.capped && <span className="viewer-capped"> · {VIEWER_WORDS.capped}</span>}
            </span>
            {c.reason && <span className="viewer-reason">{c.reason}</span>}
            {line && (
              <span className={`viewer-image${isCoarse(img.gsd) ? " coarse" : ""}`}>
                {line}
                {c.captured && !c.before_chip_url && ` · ${VIEWER_WORDS.photo(monthYear(c.captured))}`}
                {isCoarse(img.gsd) && ` · ${VIEWER_WORDS.coarse}`}
              </span>
            )}
          </figcaption>
        </figure>
        <div className="viewer-bar">
          <button type="button" onClick={() => step(-1)} aria-label={VIEWER_WORDS.prev} disabled={checks.length < 2}>
            ‹
          </button>
          <span className="num">{VIEWER_WORDS.of(i + 1, checks.length)}</span>
          <button type="button" onClick={() => step(1)} aria-label={VIEWER_WORDS.next} disabled={checks.length < 2}>
            ›
          </button>
          <button type="button" className="viewer-close" onClick={() => box.current?.close()} autoFocus>
            {VIEWER_WORDS.close}
          </button>
        </div>
      </div>
    </dialog>
  );
}

/** One photo of a change check's before/after pair, with its side and real capture date. */
function PairImage({ side, url, date }: { side: "before" | "after"; url: string; date?: string | null }) {
  const words = VIEWER_WORDS.side(side, date ? monthYear(date) : null);
  return (
    <figure className="viewer-side">
      <img src={url} alt={words} draggable={false} />
      <figcaption className="muted">{words}</figcaption>
    </figure>
  );
}
