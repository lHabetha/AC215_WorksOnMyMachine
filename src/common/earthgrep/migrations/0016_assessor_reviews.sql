-- Review marks from a withdrawn experiment (D44 in docs/decisions.md). Its endpoints and code are gone; the table
-- stays because databases that ran this migration already have it. Nothing reads or writes it now.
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
