// The results sidebar's image preview: rest the pointer on a result (or reach it with the keyboard) for ~0.6 s and
// its satellite image pops out just left of the row, over the map's edge. It hides on leave, blur, scroll and Esc.
// Fixed position, so the sidebar's layout never moves; pointer devices only (touch screens skip it).
import { PREVIEW_WORDS, TIER_WORDS, type TierId } from "../lib/words";
import { PREVIEW_ID, PREVIEW_W, previewOf } from "./preview";
import { checkScore, signed } from "./results";
import type { Shown } from "./usePreview";

export function ResultPreview({ shown }: { shown: Shown | null }) {
  if (!shown) return null;
  const { p } = shown;
  const c = previewOf(p);
  const score = checkScore(p);
  return (
    <div
      id={PREVIEW_ID}
      role="tooltip"
      className="result-preview"
      style={{ left: shown.left, top: shown.top, width: PREVIEW_W }}
    >
      {c.kind === "chip" ? (
        <img src={c.url} alt="" width={224} height={224} decoding="async" />
      ) : (
        <div className="preview-empty">
          <strong>{PREVIEW_WORDS.unchecked}</strong>
          <span>{PREVIEW_WORDS.uncheckedWhy}</span>
        </div>
      )}
      <div className="preview-caption">
        <span>
          #{p.rank} · {TIER_WORDS[p.tier as TierId]}
          {score !== null && <span className="num"> {signed(score)}</span>}
        </span>
        {c.kind === "chip" && c.line && (
          <span className={c.coarse ? "preview-line coarse" : "preview-line"}>
            {c.line}
            {c.coarse && ` · ${PREVIEW_WORDS.coarse}`}
          </span>
        )}
      </div>
    </div>
  );
}
