// The before/after view of one property: the heart of assessor mode. Two photos of exactly the same ground share one
// View (view.ts), so wheel, pinch, drag, double-click and the buttons move both together. Three ways to compare:
// a divider to drag, side by side, and a flip (hold F or the button) that swaps the whole frame, which shows a change
// best. The parcel line and the finding outlines are SVG over the photos, redrawn from the same View every frame:
// they stay sharp at any zoom. Nothing here re-renders React while a gesture runs; one write per animation frame.
import {
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type Ref,
} from "react";
import type { Finding, PhotoView, Rect } from "../api";
import { TEXT } from "../words";
import {
  bboxOfRings,
  clampView,
  focusView,
  homeView,
  limits,
  mixView,
  panBy,
  pinch,
  resizeView,
  ringPath,
  sameView,
  scaleBar,
  svgMatrix,
  toScreen,
  zoomAt,
  type Pt,
  type Size,
  type View,
} from "./view";

export type Mode = "slider" | "side" | "flip";
const MODES: { value: Mode; label: string }[] = [
  { value: "slider", label: "Divider" },
  { value: "side", label: "Side by side" },
  { value: "flip", label: "Flip" },
];
export interface CompareHandle {
  lookAt: (rect: Rect) => void;
  home: () => void;
}
export interface CompareNames {
  before: string; // "Spring 2023"
  after: string;
}
interface Props {
  ref?: Ref<CompareHandle>;
  photo: PhotoView;
  findings: Finding[]; // of this picture
  names: CompareNames;
  mode: Mode;
  onMode: (m: Mode) => void;
  outlines: boolean;
  onOutlines: (on: boolean) => void;
  active?: string | null; // the finding to stress
  startAt?: Rect | null; // open on this part of the picture
  gaps?: boolean; // the property was not checked: a photo that does not come is missing, not broken
  views?: { view: number; label: string }[];
  onView?: (view: number) => void;
}

type Year = "before" | "after";
type Load = "loading" | "ok" | "error";
const YEARS: Year[] = ["before", "after"];

const typing = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

export default function Compare(props: Props) {
  const { ref, photo, findings, names, mode, onMode, outlines, onOutlines, active, startAt, views, onView, gaps } =
    props;
  const stage = useRef<HTMLDivElement>(null);
  const clipId = useId();
  const layerBefore = useRef<HTMLDivElement>(null);
  const layerAfter = useRef<HTMLDivElement>(null);
  const clip = useRef<HTMLDivElement>(null);
  const divider = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLSpanElement>(null);
  const barText = useRef<HTMLSpanElement>(null);
  const ghost = useRef<HTMLDivElement>(null);

  const [load, setLoad] = useState<Record<Year, Load>>({ before: "loading", after: "loading" });
  const [tries, setTries] = useState<Record<Year, number>>({ before: 0, after: 0 });
  const [flipped, setFlipped] = useState(false);
  const [row, setRow] = useState(true); // side by side: next to each other, or one above the other
  const [zoom, setZoom] = useState({ min: true, max: false });
  const [splitPct, setSplitPct] = useState(50);
  const [dragging, setDragging] = useState(false);
  const ready = load.before === "ok" && load.after === "ok";

  const guess = photo.m_per_px > 0 ? Math.round((photo.width_ft * 0.3048) / photo.m_per_px) : 0;
  const state = useRef({
    view: null as View | null,
    box: { w: 0, h: 0 } as Size,
    aspect: 1,
    native: guess > 0 ? guess : (null as number | null),
    nat: { before: 0, after: 0 } as Record<Year, number>,
    split: 0.5,
    touched: false,
    whole: false, // "whole property" was asked for: a resize keeps it, it does not go back to the finding
    frame: 0,
    anim: 0,
    zoom: { min: true, max: false },
  });

  const parcel = useMemo(() => bboxOfRings(photo.outline ?? []), [photo.outline]);
  const shapes = useMemo(
    () =>
      findings
        .map((f, i) => ({ f, n: i + 1 }))
        .filter(({ f }) => f.shape && f.shape.length >= 3)
        .map(({ f, n }) => {
          const ring = f.shape!;
          const top = ring.reduce((a, b) => (b[1] < a[1] ? b : a));
          return { id: f.id, n, d: ringPath(ring), top: [top[0], top[1]] as Pt, possible: f.level !== "likely" };
        }),
    [findings],
  );
  const parcelPath = useMemo(() => (photo.outline ?? []).map(ringPath).join(""), [photo.outline]);

  const lim = useCallback(() => limits(state.current.box, state.current.aspect, state.current.native), []);
  const start = useCallback(
    () =>
      startAt && !state.current.whole
        ? focusView(startAt, state.current.box, state.current.aspect, lim(), state.current.native)
        : homeView(state.current.box, state.current.aspect, lim(), parcel),
    [lim, startAt, parcel],
  );

  /** Writes the View to the DOM: both photos, both overlays, the scale bar. */
  const draw = useCallback(() => {
    state.current.frame = 0;
    const v = state.current.view;
    if (!v) return;
    const matrix = svgMatrix(v, state.current.aspect);
    for (const year of YEARS) {
      const layer = (year === "before" ? layerBefore : layerAfter).current;
      if (!layer) continue;
      const img = layer.querySelector<HTMLImageElement>("img");
      if (img && state.current.nat[year])
        img.style.transform = `translate3d(${v.x}px, ${v.y}px, 0) scale(${v.k / state.current.nat[year]})`;
      layer.querySelector("g.shapes")?.setAttribute("transform", matrix);
      layer.querySelectorAll<SVGGElement>("g.badge").forEach((g) => {
        const p = toScreen(v, state.current.aspect, [Number(g.dataset.x), Number(g.dataset.y)]);
        g.setAttribute("transform", `translate(${p[0].toFixed(1)} ${(p[1] - 15).toFixed(1)})`);
      });
    }
    const sb = scaleBar(photo.width_ft, v.k);
    if (sb && bar.current && barText.current) {
      bar.current.style.width = `${sb.px.toFixed(1)}px`;
      barText.current.textContent = `${sb.ft} ft`;
    }
    const l = lim();
    const z = { min: v.k <= l.min * 1.001, max: v.k >= l.max * 0.999 };
    if (z.min !== state.current.zoom.min || z.max !== state.current.zoom.max) {
      state.current.zoom = z;
      setZoom(z);
    }
  }, [lim, photo.width_ft]);

  const schedule = useCallback(() => {
    if (!state.current.frame) state.current.frame = requestAnimationFrame(draw);
  }, [draw]);
  const stop = useCallback(() => {
    if (state.current.anim) cancelAnimationFrame(state.current.anim);
    state.current.anim = 0;
  }, []);
  const set = useCallback(
    (v: View, byUser = true) => {
      state.current.view = v;
      if (byUser) state.current.touched = true;
      schedule();
    },
    [schedule],
  );
  /** Moves to a view over a quarter of a second (at once with reduced motion): the eye can follow where it goes. */
  const glide = useCallback(
    (to: View, byUser = true) => {
      stop();
      const from = state.current.view;
      if (!from || reducedMotion() || sameView(from, to)) return set(to, byUser);
      if (byUser) state.current.touched = true;
      const t0 = performance.now();
      const step = (now: number) => {
        const t = Math.min(1, (now - t0) / 240);
        const eased = 1 - Math.pow(1 - t, 3);
        state.current.view =
          t >= 1
            ? to
            : clampView(
                mixView(from, to, eased, state.current.box, state.current.aspect),
                state.current.box,
                state.current.aspect,
                lim(),
              );
        draw();
        state.current.anim = t < 1 ? requestAnimationFrame(step) : 0;
      };
      state.current.anim = requestAnimationFrame(step);
    },
    [set, stop, draw, lim],
  );

  useImperativeHandle(
    ref,
    () => ({
      lookAt: (rect) =>
        glide(focusView(rect, state.current.box, state.current.aspect, lim(), state.current.native)),
      home: () => {
        state.current.touched = false;
        state.current.whole = true;
        glide(homeView(state.current.box, state.current.aspect, lim(), parcel), false);
      },
    }),
    [glide, lim, parcel],
  );

  // The layer's box: measured, never guessed. A new size keeps the same ground in the middle.
  useLayoutEffect(() => {
    const el = layerBefore.current!;
    const s = state.current;
    const measure = () => {
      const box = { w: el.clientWidth, h: el.clientHeight };
      if (!box.w || !box.h) return;
      const old = state.current.box;
      state.current.box = box;
      if (!state.current.view || !state.current.touched) state.current.view = start();
      else if (old.w !== box.w || old.h !== box.h)
        state.current.view = resizeView(state.current.view, old, box, state.current.aspect, state.current.native);
      const st = stage.current!;
      setRow(st.clientWidth >= st.clientHeight * 0.95);
      draw();
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => {
      ro.disconnect();
      stop();
      if (s.frame) cancelAnimationFrame(s.frame);
      s.frame = 0;
    };
  }, [start, draw, stop, mode, row]);

  // The shapes changed (or the overlay came back): put them where the view is.
  useLayoutEffect(draw, [draw, shapes, parcelPath, outlines]);

  const loaded = (year: Year, img: HTMLImageElement) => {
    // Decoded before it is shown, so the first flip is as fast as every other.
    void img
      .decode()
      .catch(() => undefined)
      .then(() => {
        if (!img.naturalWidth) return setLoad((l) => ({ ...l, [year]: "error" }));
        state.current.nat[year] = img.naturalWidth;
        img.style.width = `${img.naturalWidth}px`;
        const aspect = img.naturalHeight / img.naturalWidth;
        const changed = Math.abs(aspect - state.current.aspect) > 0.002 || state.current.native !== img.naturalWidth;
        state.current.aspect = aspect;
        state.current.native = img.naturalWidth;
        if (changed && state.current.box.w)
          state.current.view =
            state.current.touched && state.current.view
              ? clampView(state.current.view, state.current.box, aspect, lim())
              : start();
        draw();
        setLoad((l) => ({ ...l, [year]: "ok" }));
      });
  };

  // ---- gestures: wheel, drag, pinch, double-click and double-tap ----
  useEffect(() => {
    const el = stage.current!;
    const pts = new Map<number, Pt>();
    let origin = { left: 0, top: 0 };
    let pinchFrom: { view: View; a: Pt; b: Pt } | null = null;
    let travelled = 0;
    let downAt = 0;
    let lastTap = { t: 0, x: 0, y: 0 };
    let lastType = "mouse";

    const layerAt = (x: number, y: number) => {
      for (const l of [layerAfter.current, layerBefore.current]) {
        const r = l?.getBoundingClientRect();
        if (r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return r;
      }
      return layerBefore.current!.getBoundingClientRect();
    };
    const local = (p: Pt): Pt => [p[0] - origin.left, p[1] - origin.top];
    const zoomBy = (factor: number, x: number, y: number, smooth: boolean) => {
      if (!state.current.view) return;
      const r = layerAt(x, y);
      const to = zoomAt(
        state.current.view,
        factor,
        [x - r.left, y - r.top],
        state.current.box,
        state.current.aspect,
        lim(),
      );
      if (smooth) glide(to);
      else set(to);
    };

    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      stop();
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? state.current.box.h : 1;
      const dy = Math.max(-120, Math.min(120, e.deltaY * unit));
      zoomBy(Math.exp(-dy * (e.ctrlKey ? 0.012 : 0.0022)), e.clientX, e.clientY, false);
    };
    const down = (e: PointerEvent) => {
      lastType = e.pointerType;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if ((e.target as HTMLElement).closest("[data-nopan]")) return;
      stop();
      el.setPointerCapture(e.pointerId);
      if (!pts.size) {
        const r = layerAt(e.clientX, e.clientY);
        origin = { left: r.left, top: r.top };
        travelled = 0;
        downAt = e.timeStamp;
      }
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pts.size === 2 && state.current.view) {
        const [a, b] = [...pts.values()];
        pinchFrom = { view: state.current.view, a: local(a), b: local(b) };
      }
      el.dataset.grab = "1";
    };
    const move = (e: PointerEvent) => {
      const g = ghost.current;
      if (g && e.pointerType === "mouse" && !pts.size) {
        // Side by side: a cross in the other photo marks the same ground the pointer is on.
        const r = layerAt(e.clientX, e.clientY);
        const before = layerBefore.current!.getBoundingClientRect();
        const other =
          r.left === before.left && r.top === before.top ? layerAfter.current!.getBoundingClientRect() : before;
        const st = el.getBoundingClientRect();
        g.style.transform = `translate(${other.left - st.left + e.clientX - r.left}px, ${other.top - st.top + e.clientY - r.top}px)`;
        g.dataset.on = "1";
      }
      const prev = pts.get(e.pointerId);
      if (!prev || !state.current.view) return;
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pts.size === 1) {
        const dx = e.clientX - prev[0];
        const dy = e.clientY - prev[1];
        travelled += Math.abs(dx) + Math.abs(dy);
        set(panBy(state.current.view, dx, dy, state.current.box, state.current.aspect, lim()));
      } else if (pts.size === 2 && pinchFrom) {
        const [a, b] = [...pts.values()];
        travelled += 10;
        set(
          pinch(
            pinchFrom.view,
            pinchFrom.a,
            pinchFrom.b,
            local(a),
            local(b),
            state.current.box,
            state.current.aspect,
            lim(),
          ),
        );
      }
    };
    const up = (e: PointerEvent) => {
      if (!pts.delete(e.pointerId)) return;
      pinchFrom = null;
      if (pts.size) return;
      delete el.dataset.grab;
      if (e.pointerType === "mouse" || travelled > 10 || e.timeStamp - downAt > 300) return;
      // Two quick taps in one place: zoom in there.
      const near = Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 32;
      if (e.timeStamp - lastTap.t < 320 && near) {
        zoomBy(2, e.clientX, e.clientY, true);
        lastTap = { t: 0, x: 0, y: 0 };
      } else lastTap = { t: e.timeStamp, x: e.clientX, y: e.clientY };
    };
    const dbl = (e: MouseEvent) => {
      // A finger's double tap is handled above; some browsers also send dblclick for it.
      if (lastType !== "mouse" || (e.target as HTMLElement).closest("[data-nopan]")) return;
      e.preventDefault();
      zoomBy(e.shiftKey ? 0.5 : 2, e.clientX, e.clientY, true);
    };
    const leave = () => {
      if (ghost.current) delete ghost.current.dataset.on;
    };
    el.addEventListener("wheel", wheel, { passive: false });
    el.addEventListener("pointerdown", down);
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", up);
    el.addEventListener("pointerleave", leave);
    el.addEventListener("dblclick", dbl);
    return () => {
      el.removeEventListener("wheel", wheel);
      el.removeEventListener("pointerdown", down);
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
      el.removeEventListener("pointercancel", up);
      el.removeEventListener("pointerleave", leave);
      el.removeEventListener("dblclick", dbl);
    };
  }, [set, glide, stop, lim]);

  const step = (factor: number) => {
    if (state.current.view)
      glide(
        zoomAt(
          state.current.view,
          factor,
          [state.current.box.w / 2, state.current.box.h / 2],
          state.current.box,
          state.current.aspect,
          lim(),
        ),
      );
  };
  const home = () => {
    state.current.touched = false;
    state.current.whole = true;
    glide(homeView(state.current.box, state.current.aspect, lim(), parcel), false);
  };

  // ---- the divider ----
  const placeSplit = useCallback((f: number) => {
    state.current.split = Math.min(1, Math.max(0, f));
    const pct = `${(state.current.split * 100).toFixed(2)}%`;
    if (clip.current) clip.current.style.clipPath = `inset(0 0 0 ${pct})`;
    if (divider.current) divider.current.style.left = pct;
  }, []);
  useLayoutEffect(() => {
    if (mode === "slider") placeSplit(state.current.split);
    else if (clip.current) clip.current.style.clipPath = "";
  }, [mode, placeSplit]);
  const dragDivider = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    setDragging(true);
    const r = stage.current!.getBoundingClientRect();
    const to = (ev: PointerEvent) => placeSplit((ev.clientX - r.left) / r.width);
    const end = () => {
      el.removeEventListener("pointermove", to);
      el.removeEventListener("pointerup", end);
      el.removeEventListener("pointercancel", end);
      setDragging(false);
      setSplitPct(Math.round(state.current.split * 100));
    };
    el.addEventListener("pointermove", to);
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
  };
  const keyDivider = (e: React.KeyboardEvent) => {
    const to =
      e.key === "ArrowLeft"
        ? state.current.split - 0.05
        : e.key === "ArrowRight"
          ? state.current.split + 0.05
          : e.key === "Home"
            ? 0
            : e.key === "End"
              ? 1
              : null;
    if (to === null) return;
    e.preventDefault();
    e.stopPropagation();
    placeSplit(to);
    setSplitPct(Math.round(state.current.split * 100));
  };

  // ---- keys: F (or Space on the photos) held shows the older photo; arrows, + and - on the photos ----
  useEffect(() => {
    const flipKey = (e: KeyboardEvent) =>
      !e.metaKey &&
      !e.ctrlKey &&
      !e.altKey &&
      !typing(e.target) &&
      (e.key === "f" || e.key === "F" || (e.key === " " && (e.target === stage.current || e.target === document.body)));
    const down = (e: KeyboardEvent) => {
      if (!flipKey(e)) return;
      e.preventDefault();
      if (e.repeat) return;
      if (mode !== "flip") onMode("flip");
      else if (ready) setFlipped(true);
    };
    const up = (e: KeyboardEvent) => {
      if (e.key === "f" || e.key === "F" || e.key === " ") setFlipped(false);
    };
    const off = () => setFlipped(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", off);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", off);
    };
  }, [mode, onMode, ready]);

  const keyStage = (e: React.KeyboardEvent) => {
    if (!state.current.view || e.target !== e.currentTarget) return;
    const pan: Record<string, [number, number]> = {
      ArrowLeft: [80, 0],
      ArrowRight: [-80, 0],
      ArrowUp: [0, 80],
      ArrowDown: [0, -80],
    };
    if (pan[e.key]) {
      e.preventDefault();
      set(panBy(state.current.view, pan[e.key][0], pan[e.key][1], state.current.box, state.current.aspect, lim()));
    } else if (e.key === "+" || e.key === "=") step(1.6);
    else if (e.key === "-" || e.key === "_") step(1 / 1.6);
    else if (e.key === "0") home();
  };

  const viewAt = views ? views.findIndex((v) => v.view === photo.view) : -1;
  const showing: Year = mode === "flip" && flipped ? "before" : "after";
  const failed = YEARS.filter((y) => load[y] === "error");
  const hold = {
    onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => {
      e.currentTarget.setPointerCapture(e.pointerId);
      setFlipped(true);
    },
    onPointerUp: () => setFlipped(false),
    onPointerCancel: () => setFlipped(false),
    onLostPointerCapture: () => setFlipped(false),
    onKeyDown: (e: React.KeyboardEvent) => (e.key === " " || e.key === "Enter") && setFlipped(true),
    onKeyUp: () => setFlipped(false),
    onBlur: () => setFlipped(false),
    onContextMenu: (e: React.MouseEvent) => e.preventDefault(),
  };

  const layer = (year: Year) => {
    const url = year === "before" ? photo.before_url : photo.after_url;
    const src = tries[year] ? `${url}${url.includes("?") ? "&" : "?"}try=${tries[year]}` : url;
    return (
      <div className="cmp-layer" data-year={year} ref={year === "before" ? layerBefore : layerAfter}>
        <div className="cmp-clip" ref={year === "after" ? clip : undefined}>
          {load[year] !== "error" && (
            <img
              key={src}
              src={src}
              alt={`Aerial photo, ${names[year].toLowerCase()}`}
              draggable={false}
              decoding="async"
              data-ok={load[year] === "ok" || undefined}
              onLoad={(e) => loaded(year, e.currentTarget)}
              onError={() => setLoad((l) => ({ ...l, [year]: "error" }))}
            />
          )}
          <svg className="cmp-over" aria-hidden="true" focusable="false">
            {/* A lot line may run far outside the picture (large lots): it is drawn as it is and cut at the
                picture's edge, never pulled inside. */}
            <clipPath id={`${clipId}-${year}`} clipPathUnits="userSpaceOnUse">
              <rect x="0" y="0" width="1" height="1" />
            </clipPath>
            <g className="shapes">
              <g clipPath={`url(#${clipId}-${year})`}>
                {parcelPath && (
                  <>
                    <path className="parcel-case" d={parcelPath} />
                    <path className="parcel" d={parcelPath} />
                  </>
                )}
                {shapes.map((sh) => (
                  <g key={sh.id} data-active={sh.id === active || undefined} data-possible={sh.possible || undefined}>
                    <path className="find-case" d={sh.d} />
                    <path className="find" d={sh.d} />
                  </g>
                ))}
              </g>
            </g>
            {shapes.map((sh) => (
              <g
                key={sh.id}
                className="badge"
                data-x={sh.top[0]}
                data-y={sh.top[1]}
                data-active={sh.id === active || undefined}
              >
                <circle r="10" />
                <text textAnchor="middle" dy="4">
                  {sh.n}
                </text>
              </g>
            ))}
          </svg>
        </div>
      </div>
    );
  };

  return (
    <div className="cmp" data-mode={mode}>
      <div className="cmp-tools">
        <div className="seg" role="group" aria-label="How to compare">
          {MODES.map((m) => (
            <button
              key={m.value}
              type="button"
              aria-pressed={mode === m.value}
              title={m.value === "flip" ? "Flip (F)" : undefined}
              onClick={() => onMode(m.value)}
            >
              {m.label}
            </button>
          ))}
        </div>
        {views && views.length === 2 && (
          <div className="seg" role="group" aria-label="Picture">
            {views.map((v) => (
              <button key={v.view} type="button" aria-pressed={v.view === photo.view} onClick={() => onView?.(v.view)}>
                {v.label || `Picture ${v.view + 1}`}
              </button>
            ))}
          </div>
        )}
        {views && views.length > 2 && (
          // A large lot has several pictures: step through them; the label says which one is on screen.
          <div className="seg step" role="group" aria-label="Picture">
            <button
              type="button"
              aria-label="Previous picture"
              disabled={viewAt <= 0}
              onClick={() => onView?.(views[viewAt - 1].view)}
            >
              ‹
            </button>
            <span aria-live="polite">{photo.label || `Picture ${viewAt + 1} of ${views.length}`}</span>
            <button
              type="button"
              aria-label="Next picture"
              disabled={viewAt >= views.length - 1}
              onClick={() => onView?.(views[viewAt + 1].view)}
            >
              ›
            </button>
          </div>
        )}
        <label className="check">
          <input type="checkbox" checked={outlines} onChange={(e) => onOutlines(e.target.checked)} />
          {TEXT.outlines}
        </label>
        {mode === "flip" && (
          <button type="button" className="hold" disabled={!ready} aria-pressed={flipped} {...hold}>
            Hold to see {names.before.toLowerCase()}
            <kbd>F</kbd>
          </button>
        )}
      </div>

      <div
        ref={stage}
        className="cmp-stage"
        tabIndex={0}
        role="group"
        aria-label={`Photos of the property, ${names.before.toLowerCase()} and ${names.after.toLowerCase()}. Arrow keys move, plus and minus zoom, 0 shows the whole parcel.`}
        data-side={mode === "side" ? (row ? "row" : "column") : undefined}
        data-outlines={outlines || undefined}
        data-showing={showing}
        data-dragging={dragging || undefined}
        onKeyDown={keyStage}
      >
        {layer("before")}
        {layer("after")}

        <span className="cmp-year" data-year="before">
          {names.before}
        </span>
        <span className="cmp-year" data-year="after">
          {names.after}
        </span>

        {mode === "slider" && (
          <div
            ref={divider}
            className="cmp-divider"
            data-nopan
            role="slider"
            tabIndex={0}
            aria-label={`Divider. Left of it ${names.before.toLowerCase()}, right of it ${names.after.toLowerCase()}.`}
            aria-orientation="horizontal"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={splitPct}
            aria-valuetext={`${splitPct} percent from the left`}
            onPointerDown={dragDivider}
            onKeyDown={keyDivider}
          >
            <span className="grip" aria-hidden="true" />
          </div>
        )}
        {mode === "side" && <div className="cmp-ghost" ref={ghost} aria-hidden="true" />}

        <div className="cmp-scale" aria-hidden="true">
          <span className="rule" ref={bar} />
          <span ref={barText} />
        </div>
        <div className="cmp-zoom" data-nopan>
          <button type="button" aria-label="Zoom in" title="Zoom in (+)" disabled={zoom.max} onClick={() => step(1.6)}>
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M8 3v10M3 8h10" />
            </svg>
          </button>
          <button
            type="button"
            aria-label="Zoom out"
            title="Zoom out (-)"
            disabled={zoom.min}
            onClick={() => step(1 / 1.6)}
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M3 8h10" />
            </svg>
          </button>
          <button type="button" aria-label="Show the whole parcel" title="Whole parcel (0)" onClick={home}>
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3" />
            </svg>
          </button>
        </div>

        {failed.length > 0 ? (
          <p className="cmp-note" role="alert" data-nopan>
            {failed.length === 2
              ? gaps
                ? "There are no photos of this property."
                : "The photos did not load."
              : gaps
                ? `There is no ${names[failed[0]].toLowerCase()} photo of this property.`
                : `The ${names[failed[0]].toLowerCase()} photo did not load.`}
            {!gaps && (
              <button
                type="button"
                onClick={() => {
                  setLoad((l) => ({
                    before: l.before === "error" ? "loading" : l.before,
                    after: l.after === "error" ? "loading" : l.after,
                  }));
                  setTries((n) => ({
                    before: n.before + (load.before === "error" ? 1 : 0),
                    after: n.after + (load.after === "error" ? 1 : 0),
                  }));
                }}
              >
                {TEXT.retry}
              </button>
            )}
          </p>
        ) : (
          !ready && (
            <p className="cmp-note cmp-wait" role="status">
              {TEXT.loadingPhotos}
            </p>
          )
        )}
      </div>
    </div>
  );
}
