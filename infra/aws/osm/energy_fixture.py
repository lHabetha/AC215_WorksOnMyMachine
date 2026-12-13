"""Cut one state out of energy_us.gpkg (test fixture for the PostGIS tests, e.g. RI).

Run: uvx --with geopandas --with pyogrio python -I infra/aws/osm/energy_fixture.py energy_us.gpkg energy_us_RI.gpkg RI
"""

import sys

import geopandas as gpd


def main(src: str, out: str, state: str) -> None:
    assets = gpd.read_file(src, layer="assets")
    assets = assets[assets.state == state]
    footprints = gpd.read_file(src, layer="footprints")
    footprints = footprints[footprints.asset_id.isin(assets.asset_id)]
    turbines = gpd.read_file(src, layer="turbines")
    turbines = turbines[turbines.t_state == state]
    totals = gpd.read_file(src, layer="state_totals")
    totals = totals[totals.state == state]
    for layer, df in [("assets", assets), ("footprints", footprints), ("turbines", turbines), ("state_totals", totals)]:
        df.to_file(out, layer=layer, driver="GPKG")
    print(state, len(assets), len(footprints), len(turbines), len(totals))


if __name__ == "__main__":
    main(*sys.argv[1:4])
