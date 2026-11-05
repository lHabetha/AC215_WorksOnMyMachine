// The "find Waldo" easter egg (Linus 5 Nov 2026). The agent answers such a message itself, without searching, and
// marks its final message easter_egg: "waldo" (agents v2/easter_eggs.py). Here and in WaldoEgg.tsx: the globe zooms
// out and spins fast around its axis (2-6 turns in 4-8 s); while it slows down it already zooms in, a spiral that
// still turns about half a rotation, and lands on a random landmark where Waldo stands (Linus's own picture, white
// background cut out: waldo.png). He keeps his real size on the map, so he only shows in the last second of the zoom. All of the egg is in these files and waldo.css; it never
// touches the search. Finding him clears the map of earlier results (they come back with "Show on the map"); results
// shown again take him away.
import { useContext, useEffect, useRef, useSyncExternalStore } from "react";
import { Marker, type MapLibreMap } from "maplibre-gl";
import { MapPadding } from "./mapPadding";
import { getApp2, setApp2, useApp2 } from "./store";
import waldoPng from "./waldo.png";
import "./waldo.css";

export const WALDO = "waldo";

/** Places Waldo turns up at, [lon, lat] of a spot in the middle of each. Recalled from memory [verify]; a few hundred
 * metres off only changes the scenery. */
export const SPOTS: { name: string; at: [number, number] }[] = [
  { name: "Harvard Yard", at: [-71.1167, 42.3745] },
  { name: "Central Park", at: [-73.9665, 40.7812] },
  { name: "Copacabana", at: [-43.1822, -22.9711] },
  { name: "Shibuya", at: [139.7006, 35.6595] },
  { name: "Champ de Mars", at: [2.298, 48.856] },
  { name: "Giza", at: [31.1342, 29.9792] },
  { name: "Santa Monica Pier", at: [-118.4973, 34.0094] },
  { name: "Piazza San Marco", at: [12.3388, 45.4341] },
  { name: "Sydney Opera House", at: [151.2153, -33.8568] },
  { name: "Grand Canyon", at: [-112.1086, 36.0617] },
];

const GLOBE_ZOOM = 1.6; // the whole Earth in view while it spins
const ZOOM = 17; // about 1.5 km across a laptop window
const OUT_MS = 900; // zooming out before the spin
const IN_MS = 3000; // added to the spin: the zoom-in overlaps its end
const LEFT_TURNS = 0.6; // the globe still turns this much once the zoom-in starts (Linus: "maybe half a rotation")
const SETTLE = 0.92; // the turning ends a moment before the zoom does, so the last metres are a straight approach
const WALDO_PX = 120; // his height at ZOOM; at other zooms he scales with the map (half the size per zoom level out)

export const WORDS = {
  again: "Find him again",
  waldo: "Waldo",
  found: "Found him!",
  foundAt: (place: string) => `Found him near ${place}.`,
};

// ---- the egg's own state (outside the app's store, so nothing else depends on it) ----

export interface WaldoState {
  hides: number; // bumped: spin the globe and find him somewhere new
  spot: number | null; // index into SPOTS
  arrived: boolean; // the map has landed on him
}

let state: WaldoState = { hides: 0, spot: null, arrived: false };
const listeners = new Set<() => void>();
const set = (p: Partial<WaldoState>) => {
  state = { ...state, ...p };
  for (const l of listeners) l();
};
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};
export const getWaldo = () => state;
export const useWaldo = () => useSyncExternalStore(subscribe, getWaldo, getWaldo);

/** Another spot than the last one. */
export function pickSpot(last: number | null, rnd: () => number = Math.random): number {
  const n = SPOTS.length;
  const i = Math.floor(rnd() * (last === null ? n : n - 1));
  return last !== null && i >= last ? i + 1 : i;
}

/** The spin: how long (4-8 s) and how many turns (2-6), picked at random. */
export function pickSpin(rnd: () => number = Math.random): { ms: number; turns: number } {
  return { ms: 4000 + rnd() * 4000, turns: 2 + rnd() * 4 };
}

/** Slow start, fast middle, slow stop. */
export const easeInOut = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

/** The globe's centre longitude when the turning is `p` (0-1) done, ending over `lon` after `turns` turns. The
 * Earth turns the way it really does (west to east), so the longitude in the middle of the view goes down. */
export function spinLon(lon: number, turns: number, p: number): number {
  const x = lon + 360 * turns * (1 - easeInOut(p));
  return ((((x + 180) % 360) + 360) % 360) - 180;
}

/** When (0-1 of the whole flight) the zoom-in starts: once only LEFT_TURNS turns are left. */
export function zoomStart(turns: number): number {
  const left = Math.min(1, LEFT_TURNS / turns); // the share of the turning still to come: (2 - 2p)^3 / 2 = left
  return Math.min(0.85, Math.max(0.3, SETTLE * (1 - Math.cbrt(2 * left) / 2)));
}

export interface Camera {
  lon: number;
  lat: number;
  zoom: number;
}

/** The camera `t` (0-1) into the flight: spinning out at the whole globe, then spiralling in to `at`. */
export function spiral(at: [number, number], turns: number, t: number): Camera {
  const z0 = zoomStart(turns);
  const u = t <= z0 ? 0 : easeInOut((t - z0) / (1 - z0)); // 0-1 through the zoom-in
  const lat0 = at[1] * 0.4; // the globe tilted a little towards him while it spins
  return {
    lon: spinLon(at[0], turns, Math.min(1, t / SETTLE)),
    lat: lat0 + (at[1] - lat0) * u,
    zoom: GLOBE_ZOOM + (ZOOM - GLOBE_ZOOM) * u,
  };
}

/** His height in pixels at a map zoom: true to the map's scale, capped close up. */
export const waldoPx = (zoom: number) => Math.min(WALDO_PX * 2.5, WALDO_PX * 2 ** (zoom - ZOOM));

export const findAgain = () => set({ hides: state.hides + 1, spot: pickSpot(state.spot), arrived: false });

// ---- on the map ----

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function waldoElement(): HTMLElement {
  const el = document.createElement("div");
  el.className = "waldo-figure";
  const img = document.createElement("img");
  img.src = waldoPng;
  img.alt = WORDS.waldo;
  img.draggable = false;
  const bubble = document.createElement("span");
  bubble.className = "waldo-bubble";
  bubble.textContent = WORDS.found;
  el.append(bubble, img);
  return el;
}

/** MapPane's part: on each find, spin the globe, spiral in to a new spot where Waldo stands. */
export function useWaldoOnMap(map: MapLibreMap | null) {
  const padding = useContext(MapPadding);
  const { hides, spot } = useWaldo();
  const marker = useRef<Marker | null>(null);
  const left = useRef<unknown>(null); // the view a find took off the map: only another one ends the egg

  useEffect(() => {
    if (!map || !hides || spot === null) return;
    const where = SPOTS[spot]!.at;
    left.current = getApp2().view;
    setApp2({ view: null }); // no earlier search's dots or dimmed outside around him
    marker.current?.remove();
    const el = waldoElement();
    marker.current = new Marker({ element: el, anchor: "bottom" }).setLngLat(where).addTo(map);
    // He is as big as the map's scale makes him, during the flight and after it (zooming out shrinks him again).
    const size = () => {
      const px = waldoPx(map.getZoom());
      el.style.setProperty("--waldo-h", `${px.toFixed(1)}px`);
      el.dataset.small = px < WALDO_PX * 0.6 ? "1" : "";
    };
    size();
    map.on("zoom", size);
    let frame = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const arrive = () => {
      el.dataset.arrived = "1";
      set({ arrived: true });
    };
    // A drag or a scroll during the flight hands the map back to the user (he is already there).
    const userTakesOver = () => {
      if (stopped) return;
      stopped = true;
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      arrive();
    };
    const box = map.getCanvasContainer();
    for (const ev of ["pointerdown", "wheel", "touchstart"]) box.addEventListener(ev, userTakesOver, { passive: true });
    if (reduced()) {
      map.jumpTo({ center: where, zoom: ZOOM, padding });
      arrive();
    } else {
      // Out to the whole globe, then one frame at a time: the spin, and while it slows down, the spiral in.
      const { ms, turns } = pickSpin();
      const start = spiral(where, turns, 0);
      map.easeTo({ center: [start.lon, start.lat], zoom: start.zoom, padding, duration: OUT_MS });
      timer = setTimeout(() => {
        const t0 = performance.now();
        const total = ms + IN_MS;
        const step = (now: number) => {
          if (stopped) return;
          const t = Math.min(1, (now - t0) / total);
          const c = spiral(where, turns, t);
          map.jumpTo({ center: [c.lon, c.lat], zoom: c.zoom });
          if (t < 1) frame = requestAnimationFrame(step);
          else {
            stopped = true;
            arrive();
          }
        };
        frame = requestAnimationFrame(step);
      }, OUT_MS);
    }
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      map.off("zoom", size);
      for (const ev of ["pointerdown", "wheel", "touchstart"]) box.removeEventListener(ev, userTakesOver);
    };
    // Only on a new find (not when the cards move the padding).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, hides]);

  // Results on the map again (a new answer, "Show on the map"): Waldo leaves.
  const view = useApp2((s) => s.view);
  useEffect(() => {
    if (view === null || view === left.current || !marker.current) return;
    marker.current.remove();
    marker.current = null;
    set({ spot: null, arrived: false });
  }, [view]);

  // The map going away takes him with it.
  useEffect(
    () => () => {
      marker.current?.remove();
      marker.current = null;
    },
    [map],
  );
}
