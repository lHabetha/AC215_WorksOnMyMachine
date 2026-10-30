-- Search agent v2: chats, messages, searches, places, rounds, results, labels (earthgrep.agent_schemas records;
-- docs/agent/CONTRACTS.md). Plain postgres:16: no PostGIS; outlines are GeoJSON in jsonb.
-- Deleting a chat is soft (deleted_at); its content is purged after 30 days, ledger and step timings stay.
CREATE TABLE IF NOT EXISTS chats (
    id               uuid PRIMARY KEY,
    user_id          text NOT NULL,
    title            text NOT NULL DEFAULT '',
    active_search_id uuid,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    deleted_at       timestamptz
);
CREATE INDEX IF NOT EXISTS chats_user ON chats (user_id, updated_at DESC) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS messages (
    id          uuid PRIMARY KEY,
    chat_id     uuid NOT NULL REFERENCES chats (id) ON DELETE CASCADE,
    role        text NOT NULL CHECK (role IN ('user', 'agent')),
    text        text NOT NULL DEFAULT '',
    job_id      text,
    search_id   uuid,
    status      text NOT NULL DEFAULT 'done' CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    kind        text CHECK (kind IN ('results', 'reply', 'question', 'cant_answer', 'error', 'cancelled')),
    reason_code text,
    cost_usd    numeric(12, 6),
    created_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS messages_chat ON messages (chat_id, created_at);
CREATE INDEX IF NOT EXISTS messages_job ON messages (job_id);

CREATE TABLE IF NOT EXISTS searches (
    id                uuid PRIMARY KEY,
    chat_id           uuid NOT NULL REFERENCES chats (id) ON DELETE CASCADE,
    handle            text NOT NULL CHECK (handle ~ '^s[1-9][0-9]*$'),  -- what the model sees: s1, s2, ...
    title             text NOT NULL,
    concept_card      jsonb,
    scope_id          uuid,                   -- the current scope (FK added in 0007)
    resolution_m      smallint CHECK (resolution_m IN (40, 320)),
    year              smallint NOT NULL DEFAULT 2025,
    potential_results integer NOT NULL DEFAULT 100 CHECK (potential_results BETWEEN 1 AND 500),
    expected_results  integer CHECK (expected_results >= 0),
    search_possible   boolean,
    reason_code       text,
    rounds            integer NOT NULL DEFAULT 0,
    shown             integer NOT NULL DEFAULT 0,
    schema_version    integer NOT NULL DEFAULT 1,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (chat_id, handle)
);

-- Examples and result places of one search. A place found again in a later round keeps its id (and its label).
CREATE TABLE IF NOT EXISTS places (
    id         uuid PRIMARY KEY,
    search_id  uuid NOT NULL REFERENCES searches (id) ON DELETE CASCADE,
    origin     text NOT NULL CHECK (origin IN ('example', 'result')),
    source     text NOT NULL CHECK (source IN ('osm', 'wikidata', 'places', 'search')),
    name       text,
    ref        text,
    lon        double precision NOT NULL,
    lat        double precision NOT NULL,
    geometry   jsonb,                         -- GeoJSON outline
    area_m2    double precision,
    region     text,
    best_cells jsonb NOT NULL DEFAULT '[]',   -- [{cell_id, score, lon, lat}], <= 20 (examples) / 10 (results)
    accepted   boolean,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS places_search ON places (search_id, origin);

CREATE TABLE IF NOT EXISTS rounds (
    id                uuid PRIMARY KEY,
    search_id         uuid NOT NULL REFERENCES searches (id) ON DELETE CASCADE,
    n                 integer NOT NULL CHECK (n >= 1),
    type              text NOT NULL CHECK (type IN ('initial', 'refine', 'historic')),
    message_id        uuid,
    scope_id          uuid NOT NULL,          -- FK added in 0007
    resolution_m      smallint NOT NULL CHECK (resolution_m IN (40, 320)),
    year              smallint NOT NULL DEFAULT 2025,
    potential_results integer NOT NULL CHECK (potential_results BETWEEN 1 AND 500),
    direction         double precision[] NOT NULL CHECK (cardinality(direction) IN (64, 65)),  -- 65 = LR w+gm, b
    fingerprint       text NOT NULL,          -- G4: no round identical to an earlier one
    example_ids       uuid[] NOT NULL DEFAULT '{}',
    label_count       integer NOT NULL DEFAULT 0,
    check_bias        text NOT NULL DEFAULT 'none',
    lr                jsonb,
    cells_in_scope    bigint,
    cells_scanned     bigint,
    ms_search         real,
    diagnosis         text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (search_id, n)
);
CREATE INDEX IF NOT EXISTS rounds_fingerprint ON rounds (search_id, fingerprint);

CREATE TABLE IF NOT EXISTS results (
    round_id uuid NOT NULL REFERENCES rounds (id) ON DELETE CASCADE,
    place_id uuid NOT NULL REFERENCES places (id) ON DELETE CASCADE,
    rank     integer NOT NULL CHECK (rank BETWEEN 1 AND 500),
    score    double precision NOT NULL,
    PRIMARY KEY (round_id, rank),
    UNIQUE (round_id, place_id)
);

-- Labels belong to exactly one search: no label sharing (search_id NOT NULL; the only read is by search_id).
CREATE TABLE IF NOT EXISTS labels (
    id             uuid PRIMARY KEY,
    search_id      uuid NOT NULL REFERENCES searches (id) ON DELETE CASCADE,
    place_id       uuid NOT NULL REFERENCES places (id) ON DELETE CASCADE,
    label          text NOT NULL CHECK (label IN ('sure_yes', 'likely_yes', 'unsure', 'likely_no', 'sure_no')),
    score          real NOT NULL CHECK (score IN (1, 0.5, 0, -0.5, -1)),
    raw_label      text,
    cap_reason     text,
    source         text NOT NULL CHECK (source IN ('haiku', 'user')),
    reason         text,
    instead        text,
    seen           text,
    bias           text NOT NULL DEFAULT 'none',
    prompt_version text,
    chip_id        text,
    round_id       uuid,
    message_id     uuid,
    lon            double precision NOT NULL,
    lat            double precision NOT NULL,
    year           smallint NOT NULL DEFAULT 2025,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS labels_search ON labels (search_id, place_id, created_at);
