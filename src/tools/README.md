# tools: the `earthgrep_tools` library

**Milestone:** MS2

Async tools the agent workers call: OSM places (Overpass, or the Geo VM's PostGIS with
`EARTHGREP_OSM_BACKEND=postgis`, see docs/ms2/geo.md), geocoding (Nominatim), Wikidata search and SPARQL, NAIP
aerial chips (read straight from the NAIP COGs hosted by Microsoft Planetary Computer; `docs/ms2/imagery.md`) and
the US state regions. A library like `common`: no container of its
own; the `agents` component depends on it.

Full reference, limits, terms of use and measured latency: [`docs/ms2/tools.md`](../../docs/ms2/tools.md).

```python
from earthgrep_tools import osm_find, geocode, wikidata_search, wikidata_sparql, imagery_chip, regions

res = await osm_find(["leisure=golf_course"], region="US-MA", limit=20)  # OsmFindResult, res.summary()
chip = await imagery_chip(res.places[0].lon, res.places[0].lat, size_m=600)  # Chip: png_bytes, captured, ...
```

## Run

```bash
uv run pytest src/tools                          # offline (recorded answers in tests/fixtures)
uv run pytest -m network src/tools               # one live call per tool
uv run python -m earthgrep_tools demo "golf courses in Massachusetts"   # 10 places + 3 chips in a temp folder
```

On a laptop whose IPv6 route is broken (this team's network), set `EARTHGREP_TOOLS_IPV4_ONLY=1`. Chips need the NAIP
footprint index: the VMs download it from the bucket; on a laptop build it once (`python -m earthgrep_tools
build-naip-index --out naip.parquet`, ~1 min) and set `EARTHGREP_TOOLS_NAIP_INDEX_PATH`, or use
`EARTHGREP_IMAGERY_BACKEND=pc_tiler`.

## Attribution

OSM data "© OpenStreetMap contributors" (ODbL); NAIP imagery USDA Farm Service Agency (public domain) via Microsoft
Planetary Computer; Wikidata (CC0); state outlines US Census Bureau (public domain).
