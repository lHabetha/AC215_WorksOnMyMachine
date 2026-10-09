// MS2 frontend: plain MapLibre, no build step. Talks only to the API (proxied at /api by nginx).
const API = "/api";
const seeds = [];
const $ = (id) => document.getElementById(id);

const map = new maplibregl.Map({
  container: "map",
  center: [-98.5, 39.5],
  zoom: 3.6,
  style: {
    version: 8,
    sources: {
      imagery: {
        type: "raster", tileSize: 256, maxzoom: 19,
        tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
        attribution: "Esri World Imagery",
      },
    },
    layers: [{ id: "imagery", type: "raster", source: "imagery" }],
  },
});
map.addControl(new maplibregl.NavigationControl(), "top-left");

for (let y = 2025; y >= 2017; y--) $("year").add(new Option(y, y, y === 2024, y === 2024));

const markers = [];
function renderSeeds() {
  $("seeds").innerHTML = seeds.map((s) => `<li>${s.lat.toFixed(5)}, ${s.lon.toFixed(5)}</li>`).join("");
  $("search").disabled = seeds.length === 0;
}
map.on("click", (e) => {
  seeds.push({ lat: e.lngLat.lat, lon: e.lngLat.lng, source: "user" });
  markers.push(new maplibregl.Marker({ color: "#1a5fb4" }).setLngLat(e.lngLat).addTo(map));
  renderSeeds();
});
$("clear").onclick = () => { seeds.length = 0; markers.splice(0).forEach((m) => m.remove()); renderSeeds(); };

function showResults(objects) {
  const fc = { type: "FeatureCollection", features: objects.map((o, i) => ({
    type: "Feature", properties: { rank: i + 1, score: o.score }, geometry: { type: "Point", coordinates: [o.lon, o.lat] } })) };
  if (map.getSource("results")) map.getSource("results").setData(fc);
  else {
    map.addSource("results", { type: "geojson", data: fc });
    map.addLayer({ id: "results", type: "circle", source: "results",
      paint: { "circle-radius": 6, "circle-color": "#e66100", "circle-stroke-width": 1, "circle-stroke-color": "#fff" } });
  }
  $("results").innerHTML = objects.map((o) => {
    const g = `https://www.google.com/maps/place/${o.lat.toFixed(5)},${o.lon.toFixed(5)}/@${o.lat.toFixed(5)},${o.lon.toFixed(5)},3000m/data=!3m1!1e3`;
    return `<li>score ${o.score.toFixed(3)} · ${o.area_ha.toFixed(1)} ha · <a href="${g}" target="_blank" rel="noopener">map</a></li>`;
  }).join("");
}

$("search").onclick = async () => {
  $("search").disabled = true;
  $("message").className = "muted";
  $("message").textContent = "Searching…";
  try {
    const r = await fetch(`${API}/search`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ seeds, year: Number($("year").value) }),
    });
    const body = await r.json();
    if (!r.ok) throw new Error(body.detail || r.statusText);
    $("message").textContent = `${body.objects.length} objects in ${body.seconds.toFixed(1)} s (run ${body.run_id})`;
    showResults(body.objects);
  } catch (err) {
    $("message").className = "error";
    $("message").textContent = `Search failed: ${err.message}`;
  } finally {
    $("search").disabled = seeds.length === 0;
  }
};

fetch(`${API}/health`).then((r) => r.json()).then((h) => {
  const deps = Object.entries(h.deps || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
  $("status").textContent = `API ${h.status}${deps ? ` (${deps})` : ""}`;
}).catch(() => { $("status").textContent = "API unreachable"; $("status").className = "error"; });
