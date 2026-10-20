// The map (MapLibre GL, OpenFreeMap basemap, frontend-contract 3.2). MapLibre gets flat feature properties only
// (site_id, rank, similarity, verification_status; 3.3); the full site objects stay in React state.
import type { FeatureCollection, Point, Polygon } from "geojson";
import { Component, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  MapLibreMap,
  NavigationControl,
  Popup,
  setWorkerUrl,
  type ExpressionSpecification,
  type GeoJSONSource,
  type LngLatBoundsLike,
} from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import type { CheckData, Region, Site } from "../api/client";
import { verdict } from "../state/events";
import { fmtSim } from "../lib/format";

// MapLibre finds its worker next to its own module, which breaks once a bundler moves files: name it outright.
setWorkerUrl(workerUrl);

const STYLE = "https://tiles.openfreemap.org/styles/dark"; // no key; never tile.openstreetmap.org (its policy)
const CONUS: LngLatBoundsLike = [-125, 24.3, -66.9, 49.4];
const AEF = "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.";
const SOURCES = ["sites", "outlines"] as const;

export interface Selection {
  id: string;
  via: "map" | "list"; // a pick in the list moves the map to the site
}

interface Props {
  sites: Site[]; // the shown result set, by rank
  checks: Record<string, CheckData>;
  resultId: string | null; // a new set: fit the map to it
  bbox: number[] | null;
  searched: Region[]; // the plan's regions: the label, and the view while no sites are in
  label: string | null;
  selected: Selection | null;
  hovered: string | null;
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
}

const on = (key: string): ExpressionSpecification => ["boolean", ["feature-state", key], false];
// Green only for what the agent confirmed: an unchecked site is a similar place, not a verified fact.
const COLOR: ExpressionSpecification = [
  "match",
  ["get", "verification_status"],
  "confirmed",
  "#36f56c",
  "uncertain",
  "#f2c14e",
  "rejected",
  "#ff4a3d",
  "#e3ece7",
];

/** Size and strength by rank within the set (1 = best), so the order reads at a glance. */
function byRank(n: number, best: number, worst: number): ExpressionSpecification {
  return ["interpolate", ["linear"], ["get", "rank"], 1, best, Math.max(2, n), worst];
}

interface Flat {
  site_id: string;
  rank: number;
  similarity: number;
  verification_status: string;
}

function collections(sites: Site[], checks: Record<string, CheckData>) {
  const points: FeatureCollection<Point, Flat> = { type: "FeatureCollection", features: [] };
  const outlines: FeatureCollection<Polygon, Flat> = { type: "FeatureCollection", features: [] };
  for (const s of sites) {
    const p = s.properties;
    const props: Flat = {
      site_id: p.site_id,
      rank: p.rank,
      similarity: p.similarity,
      verification_status: verdict(s, checks).status,
    };
    points.features.push({ type: "Feature", geometry: s.geometry, properties: props });
    if (p.outline) outlines.features.push({ type: "Feature", geometry: p.outline, properties: props });
  }
  return { points, outlines };
}

function boundsOf(sites: Site[], regions: Region[]): LngLatBoundsLike | null {
  const boxes = sites.length
    ? sites.map(({ geometry: g }) => [...g.coordinates.slice(0, 2), ...g.coordinates.slice(0, 2)])
    : regions.map((r) => r.bbox ?? []);
  const ok = boxes.filter((b): b is [number, number, number, number] => b.length === 4);
  if (!ok.length) return null;
  return [
    Math.min(...ok.map((b) => b[0])),
    Math.min(...ok.map((b) => b[1])),
    Math.max(...ok.map((b) => b[2])),
    Math.max(...ok.map((b) => b[3])),
  ];
}

/** Without WebGL the map cannot start (MapLibre throws); everything else keeps working. */
export default function MapView(props: Props) {
  return (
    <NoMapFallback>
      <MapCanvas {...props} />
    </NoMapFallback>
  );
}

class NoMapFallback extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <div className="absolute inset-0 grid place-items-center bg-panel p-6 text-center text-sm text-ink-2">
        The map could not start in this browser (it needs WebGL). The results list still works.
      </div>
    ) : (
      this.props.children
    );
  }
}

function MapCanvas(props: Props) {
  const { sites, checks, resultId, bbox, searched, label, selected, hovered } = props;
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MapLibreMap | null>(null);
  const handlers = useRef({ onSelect: props.onSelect, onHover: props.onHover });
  useEffect(() => {
    handlers.current = { onSelect: props.onSelect, onHover: props.onHover };
  });

  useEffect(() => {
    const m = new MapLibreMap({
      container: box.current!,
      style: STYLE,
      bounds: CONUS,
      fitBoundsOptions: { padding: 16 },
      attributionControl: { compact: true, customAttribution: AEF },
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
    });
    m.touchZoomRotate.disableRotation();
    // The compact attribution opens expanded over the sites on a phone-sized map: start it folded, as MapLibre does
    // itself after the first drag (its "i" button opens it).
    if (m.getContainer().clientWidth < 640)
      m.getContainer().querySelector(".maplibregl-compact-show")?.classList.remove("maplibregl-compact-show");
    m.addControl(new NavigationControl({ showCompass: false }), "bottom-right");
    const popup = new Popup({ closeButton: false, closeOnClick: false, offset: 12 });
    let hoverId: string | null = null;
    const setHover = (id: string | null) => {
      if (hoverId) for (const s of SOURCES) m.setFeatureState({ source: s, id: hoverId }, { hover: false });
      hoverId = id;
      if (id) for (const s of SOURCES) m.setFeatureState({ source: s, id }, { hover: true });
    };

    m.on("load", () => {
      for (const s of SOURCES)
        m.addSource(s, { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "site_id" });
      m.addLayer({
        id: "outline-fill",
        type: "fill",
        source: "outlines",
        paint: { "fill-color": COLOR, "fill-opacity": ["case", on("selected"), 0.3, on("hover"), 0.22, 0.1] },
      });
      m.addLayer({
        id: "outline-line",
        type: "line",
        source: "outlines",
        paint: { "line-color": COLOR, "line-width": ["case", on("selected"), 2, 1], "line-opacity": 0.8 },
      });
      m.addLayer({
        id: "sites",
        type: "circle",
        source: "sites",
        paint: {
          "circle-color": COLOR,
          "circle-stroke-color": ["case", on("selected"), "#ffffff", "#0b1014"],
          "circle-stroke-width": ["case", on("selected"), 2.5, on("hover"), 2, 1],
        },
      });
      setMap(m);
    });
    m.on("mousemove", "sites", (e) => {
      const f = e.features?.[0];
      if (!f) return;
      const p = f.properties as Flat;
      m.getCanvas().style.cursor = "pointer";
      setHover(p.site_id);
      handlers.current.onHover(p.site_id);
      const status = p.verification_status === "unverified" ? "" : ` · ${p.verification_status}`;
      popup
        .setLngLat((f.geometry as Point).coordinates as [number, number])
        .setText(`#${p.rank} · similarity ${fmtSim(p.similarity)}${status}`)
        .addTo(m);
    });
    m.on("mouseleave", "sites", () => {
      m.getCanvas().style.cursor = "";
      setHover(null);
      handlers.current.onHover(null);
      popup.remove();
    });
    m.on("click", (e) => {
      const layers = ["sites", "outline-fill"].filter((l) => m.getLayer(l));
      const f = layers.length ? m.queryRenderedFeatures(e.point, { layers })[0] : undefined;
      handlers.current.onSelect(f ? String(f.properties.site_id) : null);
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

  // The shown set, drawn; only redrawn when a site or its verdict changes.
  const data = useMemo(() => collections(sites, checks), [sites, checks]);
  const dataKey = useMemo(() => JSON.stringify(data.points.features.map((f) => f.properties)), [data]);
  useEffect(() => {
    if (!map) return;
    (map.getSource("sites") as GeoJSONSource).setData(data.points);
    (map.getSource("outlines") as GeoJSONSource).setData(data.outlines);
    const n = data.points.features.length;
    map.setPaintProperty("sites", "circle-radius", [
      "+",
      byRank(n, 8, 4),
      ["case", on("selected"), 4, on("hover"), 2, 0],
    ]);
    map.setPaintProperty("sites", "circle-opacity", [
      "case",
      ["==", ["get", "verification_status"], "rejected"],
      0.55,
      byRank(n, 1, 0.55),
    ]);
    // dataKey stands for data's content
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, dataKey]);

  // A new result set (or newly named regions while it is searching): show all of it.
  const searchedKey = searched.map((r) => r.id).join();
  useEffect(() => {
    if (!map) return;
    const b = bbox?.length === 4 ? (bbox as LngLatBoundsLike) : (boundsOf(sites, searched) ?? CONUS);
    map.fitBounds(b, { padding: 56, maxZoom: 11, duration: 700 });
    // Only when the set or the regions change, not on every redraw.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, resultId, searchedKey]);

  useEffect(() => {
    if (!map || !selected) return;
    const id = selected.id;
    for (const s of SOURCES) map.setFeatureState({ source: s, id }, { selected: true });
    const site = sites.find((x) => x.properties.site_id === id);
    if (site && selected.via === "list") {
      const wide = window.matchMedia("(min-width: 768px)").matches; // the details panel covers the map's left side
      map.easeTo({
        center: site.geometry.coordinates as [number, number],
        zoom: Math.max(map.getZoom(), 10),
        offset: wide ? [180, 0] : [0, 0],
      });
    }
    return () => {
      if (map.getSource("sites")) for (const s of SOURCES) map.setFeatureState({ source: s, id }, { selected: false });
    };
    // Not when the sites redraw: the selection stays where it is.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, selected]);

  useEffect(() => {
    if (!map || !hovered) return;
    for (const s of SOURCES) map.setFeatureState({ source: s, id: hovered }, { hover: true });
    return () => {
      if (map.getSource("sites"))
        for (const s of SOURCES) map.setFeatureState({ source: s, id: hovered }, { hover: false });
    };
  }, [map, hovered]);

  const verified = data.points.features.some((f) => f.properties.verification_status !== "unverified");

  return (
    <div className="absolute inset-0">
      <div ref={box} className="h-full w-full" />
      <div className="pointer-events-none absolute top-3 left-3 flex max-w-[calc(100%-1.5rem)] flex-col items-start gap-1.5 font-mono text-[11px] text-ink-2">
        {label && <div className="rounded-md bg-ground/80 px-2.5 py-1 ring-1 ring-line">{label}</div>}
        {verified && (
          <div className="flex flex-wrap gap-x-3 gap-y-0.5 rounded-md bg-ground/80 px-2.5 py-1 ring-1 ring-line">
            <Key color="bg-phosphor" text="confirmed" />
            <Key color="bg-amber" text="uncertain" />
            <Key color="bg-pin" text="rejected" />
            <Key color="bg-ink" text="not checked" />
          </div>
        )}
      </div>
    </div>
  );
}

function Key({ color, text }: { color: string; text: string }) {
  return (
    <span className="flex items-center gap-1">
      <span className={`h-2 w-2 rounded-full ${color}`} />
      {text}
    </span>
  );
}
