-- Assessor mode reviews (docs/assessor/CONTRACT.md, PUT /assessor/properties/{id}/review): one row per account and
-- parcel. The parcel id is MassGIS LOC_ID, which stays the same from one release to the next, so reviews survive a new
-- release (no foreign key to any release table). Clearing a review deletes its row.
CREATE TABLE IF NOT EXISTS assessor_reviews (
    user_id    text NOT NULL REFERENCES users (id),
    parcel_id  text NOT NULL,
    status     text NOT NULL CHECK (status IN ('confirmed', 'dismissed', 'follow_up')),
    note       text NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, parcel_id)
);
CREATE INDEX IF NOT EXISTS assessor_reviews_user_status ON assessor_reviews (user_id, status);
