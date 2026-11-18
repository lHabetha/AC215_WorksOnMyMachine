// The map's year slider (Linus, 4 Nov): folded, only the year ("2025") over the map's bottom right, above the zoom
// buttons, in the style of the map's other labels. Pointing at it (desktop) or tapping it (phones) unfolds it into a
// slider over 2017-2025 with the photo's real capture date next to the year ("2019 · photo Apr 2019"); it folds again
// about 3 s after the last touch (retract.ts). Moving it puts that year's aerial photo under the places: the Esri
// Wayback release whose photo at the map centre was taken closest to the year, else the year's Sentinel-2 mosaic
// (lib/wayback.ts); 2025 is today's basemap. When the map shows an older-year round the slider starts at its year; a
// change round marks both years on the track and its folded label names both ("2018 → 2024"), with a button that
// switches between them to compare before and after. Any other round has that button too, to the far end of the
// slider and back (a 2025 round: 2017; an older year: 2025). It starts on the year that shows the found things
// (gained: the later year; lost: the earlier one).
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { IControl, Map as MapLibreMap } from "maplibre-gl";
import { FIRST_YEAR, LATEST_YEAR, YEARS, dateWords } from "../lib/wayback";
import { YEAR_WORDS } from "../lib/words";
import { shownRound } from "./exportRound";
import { usePicked } from "./results";
import { Retract } from "./retract";
import { useApp2 } from "./store";
import { compareYear, roundYears, startYear, useYearImagery, type Round } from "./yearImagery";

/** Under the track: the first and last year, and a change search's two years (an end too close to one is left out). */
const tickLabelled = (y: number, marks: number[]) =>
  marks.includes(y) || ((y === FIRST_YEAR || y === LATEST_YEAR) && !marks.some((m) => Math.abs(m - y) < 2));

/** Focus that came from the keyboard (:focus-visible; a tap or click on the thumb is not). */
function keyboardFocus(el: Element) {
  try {
    return el.matches(":focus-visible");
  } catch {
    return false; // a browser without :focus-visible: as before, it folds
  }
}

/** The slider as a MapLibre control (so it stacks above the zoom buttons and moves out from under the cards). */
export default function YearControl({ map }: { map: MapLibreMap | null }) {
  const [host] = useState(() => {
    const el = document.createElement("div");
    el.className = "maplibregl-ctrl year-ctrl";
    return el;
  });
  useEffect(() => {
    if (!map) return;
    const ctrl: IControl = { onAdd: () => host, onRemove: () => host.remove() };
    map.addControl(ctrl, "bottom-right");
    return () => {
      try {
        map.removeControl(ctrl);
      } catch {
        // the map is already gone
      }
    };
  }, [map, host]);
  return map ? createPortal(<YearSlider map={map} />, host) : null;
}

function YearSlider({ map }: { map: MapLibreMap }) {
  const round = useApp2((s) => (s.view ? shownRound(s.view) : null)) as Round | null;
  const ry = roundYears(round);
  const [year, setYear] = useState(() => startYear(ry));
  const [seen, setSeen] = useState(ry?.key ?? null);
  if ((ry?.key ?? null) !== seen) {
    setSeen(ry?.key ?? null);
    setYear(startYear(ry));
  }

  const box = useRef<HTMLDivElement>(null);
  const label = useRef<HTMLButtonElement>(null);
  const range = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [retract] = useState(() => new Retract(setOpen));
  // Folded with the focus inside (the keyboard, or a tap on the thumb): the focus goes back to the year.
  useLayoutEffect(() => {
    if (!open && box.current?.contains(document.activeElement) && document.activeElement !== label.current)
      label.current?.focus({ preventScroll: true });
  }, [open]);
  useEffect(() => {
    const up = () => retract.release("drag");
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    return () => {
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      retract.dispose();
    };
  }, [retract]);

  // A picked place's photo is looked up at its own point (fetched ahead there: imageryPrefetch.ts).
  const selected = useApp2((s) => s.selected);
  const pick = usePicked().places.find((p) => p.place_id === selected);
  const picked = useMemo(() => (pick ? { lat: pick.lat, lon: pick.lon } : null), [pick]);
  const img = useYearImagery(map, year, open, picked);
  // An older year's photo is being looked up (up to wayback.PROBE_MS; the map still shows the one before), or Esri's
  // dates are slow and the year's Sentinel-2 mosaic is shown until they are in.
  const pending = (img === null && year !== LATEST_YEAR) || (img?.kind === "sentinel" && img.why === "slow");
  const words = dateWords(img);
  const marks = ry?.yearFrom != null ? [ry.yearFrom, ry.year].sort((a, b) => a - b) : [];
  // One click to the other year: a change round's other year, else the far end of the slider and back.
  const other = compareYear(ry, year);
  const panel = useId();
  const provider = img && img.kind !== "sentinel" ? img.capture?.provider : null;

  return (
    <div
      ref={box}
      className="year-pill"
      data-open={open || undefined}
      data-change={marks.length ? "" : undefined}
      onPointerEnter={(e) => e.pointerType === "mouse" && retract.hoverIn()}
      onPointerLeave={(e) => e.pointerType === "mouse" && retract.hoverOut()}
      onPointerDown={() => retract.hold("drag")}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          retract.collapse();
        } else retract.poke();
      }}
    >
      <div
        className="year-panel"
        id={panel}
        inert={!open}
        // The keyboard focus inside (Tab, the arrow keys) keeps it open; a tap on the thumb does not.
        onFocus={(e) => keyboardFocus(e.target) && retract.hold("focus")}
        onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) retract.release("focus");
        }}
      >
        <div className="year-inner">
          <p className="year-head">
            <span className="year-now" title={provider ? `${words} (${provider})` : words}>
              <strong className="num">{year}</strong> · {words}
            </span>
            {other !== year && (
              <button
                type="button"
                className="year-swap num"
                title={
                  marks.length
                    ? YEAR_WORDS.swapTitle(marks[0]!, marks[1]!)
                    : YEAR_WORDS.compareTitle(Math.min(year, other), Math.max(year, other))
                }
                onClick={() => {
                  setYear(other);
                  retract.poke();
                }}
              >
                <span aria-hidden="true">⇄ </span>
                {YEAR_WORDS.swap(other)}
              </button>
            )}
          </p>
          <input
            ref={range}
            type="range"
            className="year-range"
            min={FIRST_YEAR}
            max={LATEST_YEAR}
            step={1}
            value={year}
            aria-label={YEAR_WORDS.slider}
            aria-valuetext={`${year}, ${words}`}
            onChange={(e) => {
              setYear(Number(e.target.value));
              retract.poke();
            }}
          />
          <div className="year-ticks num" aria-hidden="true">
            {YEARS.map((y) => (
              <span key={y} data-mark={marks.includes(y) || undefined} data-on={y === year || undefined}>
                <i />
                {tickLabelled(y, marks) && <b>{y}</b>}
              </span>
            ))}
          </div>
        </div>
      </div>
      <button
        ref={label}
        type="button"
        className="year-label num"
        aria-expanded={open}
        aria-controls={panel}
        aria-busy={pending || undefined}
        aria-label={marks.length ? YEAR_WORDS.pair(marks[0]!, marks[1]!, year) : undefined}
        data-pending={pending || undefined}
        title={pending ? `${YEAR_WORDS.title} (${words})` : YEAR_WORDS.title}
        onClick={() => {
          retract.expand();
          // The keyboard (Enter, Space) goes on to the slider; a tap leaves the focus where it is.
          if (document.activeElement === label.current) requestAnimationFrame(() => range.current?.focus());
        }}
      >
        {marks.length ? (
          <>
            <span data-on={year === marks[0] || undefined}>{marks[0]}</span>
            <span className="year-arrow" aria-hidden="true">
              →
            </span>
            <span data-on={year === marks[1] || undefined}>{marks[1]}</span>
          </>
        ) : (
          <span data-on>{year}</span>
        )}
        {pending && <i className="year-wait" aria-hidden="true" />}
      </button>
    </div>
  );
}
