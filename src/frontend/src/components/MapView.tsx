// The map, as in the prototype: satellite imagery, the places found with their outlines, coloured by what the map
// says of them (green an example, white mapped, red not on the map), and the view kept clear of the column.
// MapLibre gets flat properties only; the full places stay in React state (frontend-contract 3.3).
import type { FeatureCollection, Point, Polygon } from "geojson";
import { Component, useEffect, useRef, useState, type ReactNode } from "react";
import {
  MapLibreMap,
  NavigationControl,
  Popup,
  setWorkerUrl,
  type ExpressionSpecification,
  type GeoJSONSource,
  type LngLatBoundsLike,
  type PaddingOptions,
} from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import type { Region } from "../api/client";
import { IMAGERY_CREDIT } from "../lib/imagery";
import { IMAGERY_FILL_TILES, registerImageryFill } from "../lib/imageryFill";
import { placeTitle } from "../lib/words";
import { placeKey, type Place } from "../state/places";
import type { Mark } from "../state/marks";

// MapLibre finds its worker next to its own module, which breaks once a bundler moves files: name it outright.
setWorkerUrl(workerUrl);
// Where Esri has no fine imagery, a coarser tile enlarged instead of its grey "not yet available" tile.
registerImageryFill();

const CONUS: LngLatBoundsLike = [-125, 24.4, -66.9, 49.4];
const WHOLE_US = 49; // searchable regions (48 states and DC): a search of all of them outlines none
const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };

// The searched states' outlines (US Census 2024, simplified: scripts/us_states.py), read once, when first needed.
let stateFile: Promise<FeatureCollection> | null = null;
const stateOutlines = () =>
  (stateFile ??= fetch("/us-states.json").then((r) => {
    if (!r.ok) throw new Error(`us-states.json: HTTP ${r.status}`);
    return r.json() as Promise<FeatureCollection>;
  }));
const AEF = "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.";
const NARROW = "(max-width: 899px)"; // as app.css: the column stacks under the map
const C = { pin: "#ff4a3d", mapped: "#f4f7f5", example: "#36f56c", ground: "#0b1014" };
const KIND_COLOR: ExpressionSpecification = ["match", ["get", "kind"], "mapped", C.mapped, "example", C.example, C.pin];
const on = (key: string): ExpressionSpecification => ["boolean", ["feature-state", key], false];

interface Props {
  places: Place[];
  noun: string | null; // the kind of place searched for, for the hover label
  marks: Record<string, Mark>;
  resultKey: string | null; // a new result set: show all of it
  bbox: number[] | null;
  searched: Region[]; // where the search looks, shown while no places are in
  selectedId: string | null;
  focus: number; // bumped when a place is picked in the list: the map goes to it
  onSelect: (id: string | null) => void;
}

interface Flat {
  id: string;
  kind: string;
  dim: boolean;
  title: string;
}

/** The part of the map the column leaves visible. */
function padding(): PaddingOptions {
  if (matchMedia(NARROW).matches) return { top: 24, bottom: 24, left: 24, right: 24 };
  const right = document.querySelector(".eg .column")?.getBoundingClientRect().right ?? 440;
  return { top: 60, bottom: 40, left: right + 40, right: 60 };
}

/** Without WebGL MapLibre cannot start; the column still works. */
export default function MapView(props: Props) {
  return (
    <NoMap>
      <MapCanvas {...props} />
    </NoMap>
  );
}

class NoMap extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <div className="map map-failed">
        This browser can't draw the map (WebGL is off or blocked). The search and the list of places still work.
      </div>
    ) : (
      this.props.children
    );
  }
}

function MapCanvas({ places, noun, marks, resultKey, bbox, searched, selectedId, focus, onSelect }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MapLibreMap | null>(null);
  const select = useRef(onSelect);
  useEffect(() => {
    select.current = onSelect;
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
      bounds: CONUS,
      fitBoundsOptions: { padding: padding() },
      attributionControl: { compact: true, customAttribution: AEF },
      renderWorldCopies: false,
      maxPitch: 0,
    });
    m.addControl(new NavigationControl({ showCompass: false }), "bottom-right");
    m.dragRotate.disable();
    m.touchZoomRotate.disableRotation();

    // The credits are also in the column, so MapLibre's own stay folded behind their (i) button. MapLibre opens them
    // when they first turn compact (when the imagery's credit arrives, or on a resize): fold them then, once.
    const FOLD_ON = ["styledata", "sourcedata", "resize"] as const;
    const fold = () => {
      const credit = box.current?.querySelector(".maplibregl-ctrl-attrib.maplibregl-compact");
      if (!credit) return;
      credit.classList.remove("maplibregl-compact-show");
      for (const ev of FOLD_ON) m.off(ev, fold);
    };
    for (const ev of FOLD_ON) m.on(ev, fold);

    // Layers go in when the style is ready, not on "load", which waits for every imagery tile.
    m.once("style.load", () => {
      m.addSource("regions", { type: "geojson", data: EMPTY });
      m.addSource("outlines", { type: "geojson", data: EMPTY, promoteId: "id" });
      m.addSource("places", { type: "geojson", data: EMPTY, promoteId: "id" });
      // The searched states' border, under the places: a dark casing keeps the line visible on bright imagery.
      m.addLayer({
        id: "regions-casing",
        type: "line",
        source: "regions",
        paint: { "line-color": C.ground, "line-opacity": 0.55, "line-width": 4 },
      });
      m.addLayer({
        id: "regions-line",
        type: "line",
        source: "regions",
        paint: { "line-color": C.mapped, "line-opacity": 0.85, "line-width": 1.5 },
      });
      m.addLayer({
        id: "outline-line",
        type: "line",
        source: "outlines",
        minzoom: 9,
        paint: { "line-color": KIND_COLOR, "line-width": ["case", on("selected"), 2.5, 1.2] },
      });
      // Pins as on earthgrep.com: a dark halo, a ring, and the colour of the place's kind.
      m.addLayer({
        id: "places-halo",
        type: "circle",
        source: "places",
        paint: {
          "circle-color": C.ground,
          "circle-opacity": 0.55,
          "circle-radius": ["case", on("selected"), 12, 8],
        },
      });
      m.addLayer({
        id: "places",
        type: "circle",
        source: "places",
        paint: {
          "circle-color": KIND_COLOR,
          "circle-radius": ["case", on("selected"), 8.5, 5.5],
          "circle-stroke-color": ["match", ["get", "kind"], "mapped", C.ground, "#ffffff"],
          "circle-stroke-width": ["case", on("selected"), 3, 1.6],
          "circle-opacity": ["case", ["get", "dim"], 0.35, 1],
        },
      });
      setMap(m);
    });

    const popup = new Popup({ closeButton: false, closeOnClick: false, offset: 12 });
    m.on("mousemove", "places", (e) => {
      const f = e.features?.[0];
      if (!f) return;
      m.getCanvas().style.cursor = "pointer";
      popup
        .setLngLat((f.geometry as Point).coordinates as [number, number])
        .setText((f.properties as Flat).title)
        .addTo(m);
    });
    m.on("mouseleave", "places", () => {
      m.getCanvas().style.cursor = "";
      popup.remove();
    });
    m.on("click", (e) => {
      const hit = m.getLayer("places") ? m.queryRenderedFeatures(e.point, { layers: ["places"] })[0] : undefined;
      select.current(hit ? String((hit.properties as Flat).id) : null);
    });
    const resize = new ResizeObserver(() => m.resize());
    resize.observe(box.current!);
    return () => {
      resize.disconnect();
      popup.remove();
      m.remove();
      setMap(null);
    };
  }, []);

  // The places, redrawn when the set, a mark or a check changes.
  useEffect(() => {
    if (!map) return;
    const flat = (p: Place): Flat => ({
      id: p.id,
      kind: p.kind,
      dim: marks[placeKey(p)] === "wrong" || p.check.status === "rejected",
      title: placeTitle(p, noun),
    });
    const points: FeatureCollection<Point, Flat> = {
      type: "FeatureCollection",
      features: places.map((p) => ({ type: "Feature", geometry: p.site.geometry as Point, properties: flat(p) })),
    };
    const outlines: FeatureCollection<Polygon, Flat> = {
      type: "FeatureCollection",
      features: places.flatMap((p) =>
        p.site.properties.outline
          ? [{ type: "Feature" as const, geometry: p.site.properties.outline as Polygon, properties: flat(p) }]
          : [],
      ),
    };
    (map.getSource("places") as GeoJSONSource).setData(points);
    (map.getSource("outlines") as GeoJSONSource).setData(outlines);
  }, [map, places, noun, marks]);

  const searchedKey = searched.map((r) => r.id).join();

  // The border of the states the search covers (not of the whole country).
  useEffect(() => {
    if (!map) return;
    const source = map.getSource("regions") as GeoJSONSource;
    const ids = new Set(searchedKey.split(",").filter(Boolean));
    if (!ids.size || ids.size >= WHOLE_US) {
      source.setData(EMPTY);
      return;
    }
    let current = true;
    stateOutlines().then(
      (all) => {
        if (current) void source.setData({ ...all, features: all.features.filter((f) => ids.has(String(f.id))) });
      },
      () => void source.setData(EMPTY), // no outlines without the file; the search itself is unaffected
    );
    return () => {
      current = false;
    };
  }, [map, searchedKey]);

  // A new result set, or newly named regions while it is searching: show all of it, beside the column.
  useEffect(() => {
    if (!map) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const boxes = places.length
      ? places.map((p) => [p.lon, p.lat, p.lon, p.lat])
      : searched.flatMap((r) => (r.bbox?.length === 4 ? [r.bbox] : []));
    const b: LngLatBoundsLike =
      bbox?.length === 4
        ? (bbox as LngLatBoundsLike)
        : boxes.length
          ? [
              Math.min(...boxes.map((x) => x[0]!)),
              Math.min(...boxes.map((x) => x[1]!)),
              Math.max(...boxes.map((x) => x[2]!)),
              Math.max(...boxes.map((x) => x[3]!)),
            ]
          : CONUS;
    map.fitBounds(b, { padding: padding(), maxZoom: 11, duration: reduced ? 0 : 900 });
    // Only when the set or the regions change, not on every redraw.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, resultKey, searchedKey]);

  useEffect(() => {
    if (!map || !selectedId) return;
    for (const s of ["places", "outlines"]) map.setFeatureState({ source: s, id: selectedId }, { selected: true });
    return () => {
      if (map.getSource("places"))
        for (const s of ["places", "outlines"]) map.setFeatureState({ source: s, id: selectedId }, { selected: false });
    };
  }, [map, selectedId]);

  // A place picked in the list: go to it.
  useEffect(() => {
    if (!map || !focus || !selectedId) return;
    const p = places.find((x) => x.id === selectedId);
    if (!p) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const to = { center: [p.lon, p.lat] as [number, number], zoom: Math.max(map.getZoom(), 14), padding: padding() };
    if (reduced) map.jumpTo(to);
    else map.easeTo({ ...to, duration: 700 });
    // Only on a pick in the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, focus]);

  return <div ref={box} className="map" role="region" aria-label="Map of the places found" />;
}
