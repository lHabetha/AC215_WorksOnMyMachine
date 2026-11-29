// One property on paper, for the assessor's file: the address, both photos with the parcel line and the findings,
// what the tool found, the town record, the review, the credit, and the line that a person must check on site.
// Hidden on screen; the print style in assessor.css shows only this.
import type { Meta, Property, Review } from "./api";
import { ringPath } from "./compare/view";
import { FindingText, RecordTable } from "./PropertyPanel";
import {
  ATTRIBUTION,
  checkedHow,
  lotSize,
  ON_SITE,
  place,
  REVIEW,
  reviewedAt,
  STATUS_WORD,
  sureness,
  tone,
  verdict,
} from "./words";

interface Props {
  p: Property;
  meta: Meta | null;
  view: number;
  review: Review | null;
  names: { before: string; after: string };
}

export default function PrintSheet({ p, meta, view, review, names }: Props) {
  const photo = p.views?.find((v) => v.view === view) ?? p.views?.[0];
  const findings = p.findings ?? [];
  const here = findings.map((f, i) => ({ f, n: i + 1 })).filter(({ f }) => f.view === photo?.view && f.shape);
  const t = tone(p.status);
  const sure = sureness(p);
  const how = checkedHow(p);
  const lot = lotSize(p.area_lot_sqft);
  const today = new Date().toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" });
  return (
    <article className="sheet" aria-hidden="true">
      <header>
        <p className="sheet-brand">Earthgrep Assessor</p>
        <h1>{p.address}</h1>
        <p>
          {place(p)} · Parcel {p.id}
          {lot && ` · Lot ${lot}`}
        </p>
      </header>
      {photo && (
        <div className="sheet-photos">
          {(["before", "after"] as const).map((year) => (
            <figure key={year}>
              <div className="sheet-photo">
                <img src={year === "before" ? photo.before_url : photo.after_url} alt="" />
                <svg viewBox="0 0 1 1" preserveAspectRatio="none">
                  {(photo.outline ?? []).map((ring, i) => (
                    <path key={i} className="parcel" d={ringPath(ring)} />
                  ))}
                  {here.map(({ f }) => (
                    <path key={f.id} className="find" data-level={f.level} d={ringPath(f.shape!)} />
                  ))}
                </svg>
              </div>
              <figcaption>
                {names[year]}
                {year === "before" && photo.width_ft > 0 ? ` · picture is ${Math.round(photo.width_ft)} ft wide` : ""}
              </figcaption>
            </figure>
          ))}
        </div>
      )}
      <section className="sheet-result">
        <h2>
          {STATUS_WORD[t]}
          {sure ? ` · ${sure}` : ""}
        </h2>
        {t !== "none" && !verdict(p).toLowerCase().startsWith(STATUS_WORD[t].toLowerCase()) && <p>{verdict(p)}</p>}
        {how && <p className="sheet-how">{how.partial ? how.text : `Checked: ${how.text}`}</p>}
        {findings.length > 0 && (
          <ol>
            {findings.map((f) => (
              <li key={f.id}>
                <FindingText f={f} said={p.summary ?? ""} />
              </li>
            ))}
          </ol>
        )}
      </section>
      <RecordTable p={p} />
      <section className="sheet-review">
        <h2>Review</h2>
        <p>
          {review
            ? [REVIEW[review.status]?.done ?? review.status, review.by && `by ${review.by}`, reviewedAt(review.at)]
                .filter(Boolean)
                .join(", ")
            : "Not reviewed"}
        </p>
        {review?.note && <p className="sheet-note">{review.note}</p>}
      </section>
      <footer>
        <p className="sheet-must">{ON_SITE}</p>
        <p>
          Aerial photos and parcels: {meta?.attribution || ATTRIBUTION}. Compared by Earthgrep
          {meta?.release ? ` (release ${meta.release})` : ""}. Printed {today}.
        </p>
      </footer>
    </article>
  );
}
