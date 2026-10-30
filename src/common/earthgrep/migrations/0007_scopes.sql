-- Where a search looks (earthgrep.agent_schemas.Scope): whole index regions, or a polygon (GeoJSON in jsonb, no
-- PostGIS) that the search service holds as a mask (search_scope_id = its POST /v1/scopes id).
CREATE TABLE IF NOT EXISTS scopes (
    id                uuid PRIMARY KEY,
    search_id         uuid NOT NULL REFERENCES searches (id) ON DELETE CASCADE,
    kind              text NOT NULL CHECK (kind IN ('regions', 'polygon')),
    label             text NOT NULL,          -- the scope line: "63 US national parks"
    regions           text[] NOT NULL DEFAULT '{}',
    polygon           jsonb,                  -- GeoJSON Polygon / MultiPolygon, WGS84
    recipe            jsonb NOT NULL DEFAULT '{}',
    search_scope_id   text,
    resolution_m      smallint NOT NULL CHECK (resolution_m IN (40, 320)),
    year              smallint NOT NULL DEFAULT 2025,
    cells             bigint NOT NULL CHECK (cells >= 0),
    scan_cells        bigint,
    coverage          real NOT NULL CHECK (coverage BETWEEN 0 AND 1),
    area_km2          double precision,
    expected_results  integer,
    potential_results integer NOT NULL DEFAULT 100 CHECK (potential_results BETWEEN 1 AND 500),
    search_possible   boolean NOT NULL,
    reason_code       text,
    reason            text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (kind = 'regions' OR polygon IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS scopes_search ON scopes (search_id, created_at);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'rounds_scope_fk') THEN
        ALTER TABLE rounds ADD CONSTRAINT rounds_scope_fk FOREIGN KEY (scope_id) REFERENCES scopes (id)
            ON DELETE CASCADE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'searches_scope_fk') THEN
        ALTER TABLE searches ADD CONSTRAINT searches_scope_fk FOREIGN KEY (scope_id) REFERENCES scopes (id)
            ON DELETE SET NULL;
    END IF;
END;
$$;
