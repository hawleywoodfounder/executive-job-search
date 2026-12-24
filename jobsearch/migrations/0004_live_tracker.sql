-- Keeping the user's live tracker, a spreadsheet, and this database the same.

-- What an application's row on the tracker says, beyond what the other tables
-- hold, and what both sides said when they last agreed. Comparing each side
-- with `agreed` tells which one changed.
CREATE TABLE tracker_rows (
    application_id INTEGER PRIMARY KEY REFERENCES applications (id),
    -- The tracker's own wording of the status, when several mean the same here.
    label          TEXT,
    -- The whole Notes cell.
    notes          TEXT,
    -- JSON of the compared values, and when they were last read as equal.
    agreed         TEXT,
    agreed_at      TEXT
);

-- Counts the user typed on the tracker that `people` doesn't have.
CREATE TABLE tracker_counts (
    name  TEXT PRIMARY KEY,
    typed INTEGER NOT NULL
);
