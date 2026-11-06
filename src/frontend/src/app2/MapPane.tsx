// /app2's map: satellite imagery on a globe, the whole window on wide screens (the chat and results cards float over
// it) and the Map tab on phones. It keeps the same place in the middle when its box changes size. Fits leave room for
// the cards (mapPadding.ts). The listed places and the search area boxed in: placesLayer.ts; the area's name sits over
// the map's top left corner (AreaTag), what the dots' colours mean over its bottom left (Legend), the year of its
// photo over its bottom right (YearSlider.tsx).
import { Component, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { MapLibreMap, NavigationControl, setWorkerUrl, type LngLatBoundsLike } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { IMAGERY_CREDIT } from "../lib/imagery";
import { IMAGERY_FILL_TILES, registerImageryFill } from "../lib/imageryFill";
import { AREA_WORDS, FINDS_WORDS, LEGEND_WORDS, TIER_ORDER, TIER_WORDS } from "../lib/words";
import { shownScope } from "./exportRound";
import { IconFit } from "./icons";
import { useImageryPrefetch } from "./imageryPrefetch";
import { MAP_PADDING, MapPadding } from "./mapPadding";
import { usePlacesLayer } from "./placesLayer";
import { tierCounts, tierVar, usePicked } from "./results";
import { showAllPlaces, useApp2 } from "./store";
import { searchArea } from "./turn";
import { useWaldoOnMap } from "./waldo";
import YearControl from "./YearSlider";

setWorkerUrl(workerUrl);
// Where Esri has no fine imagery, a coarser tile enlarged instead of its grey "not yet available" tile.
registerImageryFill();

const START: LngLatBoundsLike = [-125, 24.4, -66.9, 49.4];
const AEF = "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.";
const TOWNS = "Town names: GeoNames (CC BY 4.0)."; // the results' "6 km NW of Amherst, MA" (towns.ts)

/** Without WebGL MapLibre cannot start; the chat and the results still work. */
export default function MapPane({ onMap }: { onMap?: (m: MapLibreMap | null) => void }) {
  const [map, setMap] = useState<MapLibreMap | null>(null);
  const padding = useContext(MapPadding);
  usePlacesLayer(map, padding);
  useImageryPrefetch(map, padding); // the year slider's imagery around the top results
  useWaldoOnMap(map); // the "find Waldo" easter egg
  return (
    <NoMap>
      <Canvas
        onMap={(m) => {
          setMap(m);
          onMap?.(m);
        }}
      />
      <AreaTag />
      <ShowAll />
      <Legend />
      <YearControl map={map} />
    </NoMap>
  );
}

/** What the dots' colours mean: one entry per tier on the map, probably-not faded as its dots are. */
function Legend() {
  const { places } = usePicked();
  const counts = tierCounts(places);
  const tiers = TIER_ORDER.filter((t) => counts[t]);
  if (!tiers.length) return null;
  return (
    <ul className="map-legend" aria-label={LEGEND_WORDS.title} title={LEGEND_WORDS.title}>
      {tiers.map((t) => (
        <li key={t} data-tier={t}>
          <span className="legend-dot" style={{ background: tierVar(t) }} aria-hidden="true" />
          {TIER_WORDS[t]}
        </li>
      ))}
    </ul>
  );
}

/** Back out to every place found (after zooming into one), or to the area before any are listed. */
function ShowAll() {
  const n = usePicked().places.length;
  const hasArea = useApp2((s) => !!(s.view && searchArea(shownScope(s.view))));
  if (!n && !hasArea) return null;
  return (
    <button type="button" className="show-all" onClick={showAllPlaces}>
      <IconFit />
      {n ? FINDS_WORDS.showAll(n) : FINDS_WORDS.showArea}
    </button>
  );
}

/** The boxed-in area's name: "Searching Massachusetts · 2025 · 40 m" while the agent works, then "Searched …". */
function AreaTag() {
  const view = useApp2((s) => s.view);
  const scope = view ? shownScope(view) : null;
  if (!view || !scope?.search_possible) return null;
  return (
    <p className="area-tag" title={AREA_WORDS.title} data-running={view.running || undefined}>
      <span className="area-swatch" aria-hidden="true" />
      <span className="area-text">{AREA_WORDS.tag(view.running, scope.label, scope.year, scope.resolution_m)}</span>
    </p>
  );
}

class NoMap extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <div className="map-failed">
        This browser can't draw the map (WebGL is off or blocked). The chat and the results still work.
      </div>
    ) : (
      this.props.children
    );
  }
}

function Canvas({ onMap }: { onMap?: (m: MapLibreMap | null) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const report = useRef(onMap);
  useEffect(() => {
    report.current = onMap;
  });

  useEffect(() => {
    const m = new MapLibreMap({
      container: box.current!,
      style: {
        version: 8,
        projection: { type: "globe" },
        sources: {
          imagery: {
            type: "raster",
            tiles: [IMAGERY_FILL_TILES],
            tileSize: 256,
            maxzoom: 19,
            attribution: IMAGERY_CREDIT,
          },
        },
        layers: [{ id: "imagery", type: "raster", source: "imagery" }],
        sky: { "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 4, 0.4, 7, 0] },
      },
      bounds: START,
      fitBoundsOptions: { padding: MAP_PADDING },
      attributionControl: { compact: true, customAttribution: [AEF, TOWNS] },
      renderWorldCopies: false,
      maxPitch: 0,
    });
    m.addControl(new NavigationControl({ showCompass: false }), "bottom-right");
    m.dragRotate.disable();
    m.touchZoomRotate.disableRotation();
    // The credits stay folded behind their (i) button, as in /app: fold them once when MapLibre first opens them.
    const FOLD_ON = ["styledata", "sourcedata", "resize"] as const;
    const foldCredits = () => {
      const credit = box.current?.querySelector(".maplibregl-ctrl-attrib.maplibregl-compact");
      if (!credit) return;
      credit.classList.remove("maplibregl-compact-show");
      for (const ev of FOLD_ON) m.off(ev, foldCredits);
    };
    for (const ev of FOLD_ON) m.on(ev, foldCredits);
    m.once("style.load", () => report.current?.(m));
    // A resized window (or a phone turned) resizes the map: keep the same centre (MapLibre keeps it on resize).
    const resize = new ResizeObserver(() => m.resize());
    resize.observe(box.current!);
    return () => {
      resize.disconnect();
      report.current?.(null);
      m.remove();
    };
  }, []);

  return (
    <div
      ref={box}
      className="map-canvas"
      role="region"
      aria-label="Map of the listed places (the same places are under Results)"
    />
  );
}
