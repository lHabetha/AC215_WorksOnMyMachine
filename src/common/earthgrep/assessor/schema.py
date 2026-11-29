"""The release's SQLite tables (docs/assessor/CONTRACT.md "Release"), their indexes, and the words of the contract.
Pure Python (the release builder runs it on Python 3.12 in the geo env, the API on 3.14).

Beyond the contract's columns: `parcel_rtree` (R*Tree over parcel bounding boxes, for GET /at) and the meta keys
`place_aliases` and `villages` (see experiments/ma-assessor/build_release.py). Additive only."""

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE town (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, fy INTEGER, parcels INTEGER NOT NULL, checked INTEGER NOT NULL,
    changed INTEGER NOT NULL, unsure INTEGER NOT NULL, min_lon REAL, min_lat REAL, max_lon REAL, max_lat REAL
);
CREATE TABLE parcel (
    id TEXT PRIMARY KEY, town_id INTEGER NOT NULL REFERENCES town (id), town TEXT NOT NULL, village TEXT,
    address TEXT NOT NULL, lon REAL NOT NULL, lat REAL NOT NULL,
    min_lon REAL NOT NULL, min_lat REAL NOT NULL, max_lon REAL NOT NULL, max_lat REAL NOT NULL,
    area_sqft REAL NOT NULL, geometry TEXT NOT NULL,
    use_code TEXT, use_desc TEXT, fy INTEGER, year_built INTEGER, bld_area INTEGER, res_area INTEGER, stories REAL,
    style TEXT, units INTEGER, bldg_val INTEGER, land_val INTEGER, other_val INTEGER, total_val INTEGER,
    records INTEGER NOT NULL
);
CREATE TABLE address (
    parcel_id TEXT NOT NULL REFERENCES parcel (id), number INTEGER, number_text TEXT, street TEXT NOT NULL,
    street_key TEXT NOT NULL, street_core TEXT NOT NULL, place_key TEXT, unit TEXT, display TEXT NOT NULL
);
CREATE TABLE photo (
    parcel_id TEXT NOT NULL REFERENCES parcel (id), view INTEGER NOT NULL, label TEXT NOT NULL,
    west REAL NOT NULL, south REAL NOT NULL, east REAL NOT NULL, north REAL NOT NULL,
    px INTEGER NOT NULL, m_per_px REAL NOT NULL, outline TEXT NOT NULL,
    before_pack TEXT NOT NULL, before_off INTEGER NOT NULL, before_len INTEGER NOT NULL,
    after_pack TEXT NOT NULL, after_off INTEGER NOT NULL, after_len INTEGER NOT NULL, shift_m REAL,
    PRIMARY KEY (parcel_id, view)
);
CREATE TABLE result (
    parcel_id TEXT PRIMARY KEY REFERENCES parcel (id), status TEXT NOT NULL, summary TEXT NOT NULL,
    confidence REAL NOT NULL, score REAL NOT NULL, area_sqft REAL, kinds TEXT NOT NULL, n_findings INTEGER NOT NULL,
    method TEXT NOT NULL
);
CREATE TABLE finding (
    id TEXT PRIMARY KEY, parcel_id TEXT NOT NULL REFERENCES parcel (id), kind TEXT NOT NULL, label TEXT NOT NULL,
    level TEXT NOT NULL, summary TEXT NOT NULL, confidence REAL NOT NULL,
    area_sqft REAL, area_low REAL, area_high REAL, lon REAL, lat REAL, view INTEGER NOT NULL, shape TEXT,
    record_check TEXT NOT NULL, record_text TEXT
);
CREATE VIRTUAL TABLE parcel_rtree USING rtree (rid, min_lon, max_lon, min_lat, max_lat);
"""

INDEXES = """
CREATE INDEX address_street ON address (street_key, number);
CREATE INDEX address_parcel ON address (parcel_id);
CREATE INDEX parcel_town ON parcel (town_id, village);
CREATE INDEX result_rank ON result (status, confidence DESC);
CREATE INDEX finding_parcel ON finding (parcel_id);
CREATE INDEX finding_kind ON finding (kind, parcel_id);
"""

BEFORE_YEAR, AFTER_YEAR = 2023, 2025
ATTRIBUTION = "MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts"

STATUSES = ("changed", "unsure", "none", "not_checked")
LEVELS = ("likely", "possible")
RECORD_CHECKS = ("maybe_recorded", "maybe_missing", "unknown")
KIND_LABELS: dict[str, str] = {
    "new_building": "New building",
    "addition": "Addition",
    "outbuilding": "Garage or outbuilding",
    "pool": "Pool",
    "deck": "Deck, porch or patio",
    "solar": "Solar panels",
    "paving": "Driveway or paving",
    "dock": "Dock or pier",
    "demolition": "Building removed",
    "site_work": "Construction under way",
    "other": "Other change",
}


def confidence_label(c: float) -> str:
    """Words for people (contract "level of a finding"): High from 0.8, Medium from 0.5, else Low."""
    return "High" if c >= 0.8 else "Medium" if c >= 0.5 else "Low"
