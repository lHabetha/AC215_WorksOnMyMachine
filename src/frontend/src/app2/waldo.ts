// The "find Waldo" easter egg (Linus 5 Nov 2026). The agent answers such a message itself, without searching, and
// marks its final message easter_egg: "waldo" (agents v2/easter_eggs.py). Here and in WaldoEgg.tsx: the globe zooms
// out and spins fast around its axis (2-6 turns in 4-8 s), then flies in to a random landmark where Waldo stands
// (Linus's own picture, white background cut out: waldo.png). All of the egg is in these files and waldo.css; it never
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
const IN_MS = 3500; // flying in after it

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

/** The globe's centre longitude `t` (0-1) into a spin that ends over `lon` after `turns` turns. The Earth turns the
 * way it really does (west to east), so the longitude in the middle of the view goes down. */
export function spinLon(lon: number, turns: number, t: number): number {
  const x = lon + 360 * turns * (1 - easeInOut(t));
  return ((((x + 180) % 360) + 360) % 360) - 180;
}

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

/** MapPane's part: on each find, spin the globe, fly in to a new spot and put Waldo there. */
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
    marker.current = null;
    let frame = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const land = () => {
      if (stopped) return;
      marker.current = new Marker({ element: waldoElement(), anchor: "bottom" }).setLngLat(where).addTo(map);
      map.flyTo({ center: where, zoom: ZOOM, padding, duration: reduced() ? 0 : IN_MS, essential: true });
      timer = setTimeout(() => set({ arrived: true }), reduced() ? 0 : IN_MS);
    };
    if (reduced()) {
      land();
    } else {
      // Out to the whole globe, then spin it with the map's own camera, one frame at a time.
      const { ms, turns } = pickSpin();
      const lat = where[1] * 0.4; // tilted a little towards where he is
      map.easeTo({ center: [spinLon(where[0], turns, 0), lat], zoom: GLOBE_ZOOM, padding, duration: OUT_MS });
      timer = setTimeout(() => {
        const t0 = performance.now();
        const step = (now: number) => {
          if (stopped) return;
          const t = Math.min(1, (now - t0) / ms);
          map.jumpTo({ center: [spinLon(where[0], turns, t), lat] });
          if (t < 1) frame = requestAnimationFrame(step);
          else land();
        };
        frame = requestAnimationFrame(step);
      }, OUT_MS);
    }
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      clearTimeout(timer);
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
