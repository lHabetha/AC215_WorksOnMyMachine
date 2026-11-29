// Everything about one property beside its photos: the address, the one or two sentences about what changed, how
// sure the tool is, each finding with a "Look here" button, what the town's record says (with the record's year),
// and the three review marks with an optional note. A value the record does not have is left out or shown as a
// dash, never guessed.
import { useState, type Ref } from "react";
import type { Finding, Meta, Property, Review, ReviewStatus } from "./api";
import {
  checkedHow,
  dollars,
  findingSize,
  flights,
  LEVEL_WORD,
  lotSize,
  ON_SITE,
  place,
  RECORD_CHECK,
  REVIEW,
  REVIEW_ORDER,
  reviewedAt,
  sqft,
  STATUS_WORD,
  sureness,
  TEXT,
  tone,
  verdict,
} from "./words";

export type Saving = "idle" | "saving" | "failed";

export function ReviewBar(props: {
  review: Review | null;
  saving: Saving;
  onReview: (status: ReviewStatus | null, note: string) => void;
  noteRef?: Ref<HTMLTextAreaElement>;
  only?: ReviewStatus; // a property that was not checked has nothing to confirm or dismiss
}) {
  const { review, saving, onReview, noteRef, only } = props;
  const [draft, setDraft] = useState(review?.note ?? "");
  const dirty = !!review && draft !== review.note;
  return (
    <div className="review" role="group" aria-label="Your review">
      <div className="review-marks">
        {REVIEW_ORDER.filter((s) => !only || s === only || review?.status === s).map((status) => (
          <button
            key={status}
            type="button"
            aria-pressed={review?.status === status}
            onClick={() => onReview(review?.status === status ? null : status, draft)}
          >
            {REVIEW[status].label}
            <kbd aria-hidden="true">{REVIEW[status].key}</kbd>
          </button>
        ))}
      </div>
      {review && (
        <div className="review-note">
          <label className="sr" htmlFor="review-note">
            Note
          </label>
          <textarea
            id="review-note"
            ref={noteRef}
            rows={2}
            maxLength={2000}
            placeholder="Note (optional)"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => dirty && onReview(review.status, draft)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) e.currentTarget.blur();
              if (e.key === "Escape") {
                e.stopPropagation();
                e.currentTarget.blur();
              }
            }}
          />
        </div>
      )}
      <p className="review-state" role="status">
        {saving === "failed"
          ? "Not saved. Try again."
          : saving === "saving"
            ? "Saving"
            : review
              ? [
                  `${REVIEW[review.status]?.done ?? review.status}`,
                  review.by && `by ${review.by}`,
                  reviewedAt(review.at),
                ]
                  .filter(Boolean)
                  .join(", ")
              : "Not reviewed"}
      </p>
    </div>
  );
}

const DASH = (
  <span className="dash" aria-label="not in the record">
    –
  </span>
);

export function RecordTable({ p }: { p: Property }) {
  const r = p.record;
  // A description the record does not have (empty, or 0 for vacant land) is left out; money stays, $0 included,
  // because "no value for other structures" is exactly what an assessor compares a new pool or shed with.
  const some = <T extends number>(n: T | null | undefined) => (n ? n : null);
  const all: [string, string | number | null][] = [
    ["Use", r.use || null],
    ["Year built", some(r.year_built)],
    ["Building area", sqft(some(r.bld_area))],
    ["Living area", sqft(some(r.res_area))],
    ["Stories", some(r.stories)],
    ["Style", r.style || null],
    ["Units", some(r.units)],
  ];
  const rows = all.filter(([, v]) => v !== null && v !== undefined);
  const values: [string, string | null][] = [
    ["Building", dollars(r.bldg_val)],
    ["Land", dollars(r.land_val)],
    ["Other structures", dollars(r.other_val)],
    ["Total", dollars(r.total_val)],
  ];
  const bare = rows.length === 0 && values.every(([, v]) => v === null || v === undefined);
  if (bare)
    return (
      <section className="record" aria-labelledby="record-title">
        <h2 id="record-title">Town record</h2>
        <p className="record-sum">The town's public record has no values for this parcel.</p>
      </section>
    );
  return (
    <section className="record" aria-labelledby="record-title">
      <h2 id="record-title">
        Town record <span>{r.fy ? `fiscal year ${r.fy}` : "year not given"}</span>
      </h2>
      {r.records > 1 && <p className="record-sum">Sums of {r.records} records on this parcel.</p>}
      {rows.length > 0 && (
        <dl>
          {rows.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
      <dl className="values">
        {values.map(([k, v]) => (
          <div key={k} data-total={k === "Total" || undefined}>
            <dt>{k}</dt>
            <dd>{v ?? DASH}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function FindingText({ f, said = "" }: { f: Finding; said?: string }) {
  const size = findingSize(f);
  const check = f.record_text ?? (f.record_check && f.record_check !== "unknown" ? RECORD_CHECK[f.record_check] : null);
  return (
    <>
      <span className="finding-name">{f.label || f.kind}</span>
      <span className="finding-level" data-level={f.level}>
        {LEVEL_WORD(f.level)}
        {f.confidence_label ? `, ${f.confidence_label.toLowerCase()} confidence` : ""}
      </span>
      {f.summary && !said.includes(f.summary) && <span className="finding-summary">{f.summary}</span>}
      {size && <span className="finding-size">{size}</span>}
      {check && <span className="finding-record">{check}</span>}
    </>
  );
}

interface Props {
  p: Property;
  meta: Meta | null;
  view: number; // the picture on screen
  active: string | null;
  onActive: (id: string | null) => void;
  onLook: (f: Finding) => void;
  mapOnly?: boolean; // no photos of this property: the map beside this panel shows both flights
}

export default function PropertyPanel({ p, meta, view, active, onActive, onLook, mapOnly }: Props) {
  const names = flights(meta);
  const how = checkedHow(p);
  const t = tone(p.status);
  const sure = sureness(p);
  const lot = lotSize(p.area_lot_sqft);
  const findings = p.findings ?? [];
  const said = verdict(p);
  // The status word is not repeated when the sentence already starts with it ("No visible change.").
  const line = [said.toLowerCase().startsWith(STATUS_WORD[t].toLowerCase()) ? null : STATUS_WORD[t], sure]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="facts-body">
      <header className="facts-head">
        <h1 tabIndex={-1}>{p.address}</h1>
        <p className="facts-place">
          {place(p)}
          {lot && <span> · Lot {lot}</span>}
        </p>
      </header>

      <section className="verdict" data-tone={t} aria-label="Result">
        <p className="verdict-text">{said}</p>
        {line && (
          <p className="verdict-word">
            <span className="mark" aria-hidden="true" />
            {line}
          </p>
        )}
        {t === "unsure" && <p className="verdict-hint">The tool is not sure. Look at the photos before you decide.</p>}
        {(t === "changed" || t === "unsure") && <p className="verdict-hint">{ON_SITE}</p>}
        {how && (
          <p className="verdict-how" data-partial={how.partial || undefined}>
            {how.partial ? how.text : `Checked: ${how.text}`}
          </p>
        )}
        {mapOnly && (
          <p className="verdict-hint">
            There are no comparison photos of this property yet. On the map, switch between {names.beforeYear} and{" "}
            {names.afterYear} to compare the two flights yourself.
          </p>
        )}
      </section>

      {findings.length > 0 && (
        <section className="findings" aria-labelledby="findings-title">
          <h2 id="findings-title">{findings.length === 1 ? "Finding" : `${findings.length} findings`}</h2>
          <ol>
            {findings.map((f, i) => {
              const here = f.view === view;
              const can = !!f.shape && f.shape.length >= 3;
              return (
                <li
                  key={f.id}
                  data-active={active === f.id || undefined}
                  data-level={f.level}
                  onMouseEnter={() => onActive(f.id)}
                  onMouseLeave={() => onActive(null)}
                >
                  <span className="finding-n" aria-hidden="true">
                    {i + 1}
                  </span>
                  <div className="finding-text">
                    <FindingText f={f} said={p.summary ?? ""} />
                    <button
                      type="button"
                      className="btn small"
                      disabled={!can}
                      title={can ? undefined : TEXT.noOutline}
                      onClick={() => onLook(f)}
                      onFocus={() => onActive(f.id)}
                      onBlur={() => onActive(null)}
                    >
                      {can ? (here ? TEXT.lookHere : `${TEXT.lookHere} (other picture)`) : TEXT.noOutline}
                    </button>
                  </div>
                </li>
              );
            })}
          </ol>
        </section>
      )}

      <RecordTable p={p} />
      <p className="facts-id">Parcel {p.id}</p>
    </div>
  );
}
