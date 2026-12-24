-- Letter grades, interviews, what was said in them, and people.
--
-- The older `fit` columns stay as history. Fixed lists (grades, levels, kinds
-- of people) are checked in Python, in jobsearch/model.py.

ALTER TABLE applications ADD COLUMN grade TEXT;
ALTER TABLE applications ADD COLUMN grade_reason TEXT;
-- Whether the role's level suits the candidate.
ALTER TABLE applications ADD COLUMN level TEXT;
-- The recommendation when it was graded: "build" or "skip".
ALTER TABLE applications ADD COLUMN call TEXT;
-- The user's own grouping, such as "Customer Success", for reply rates.
ALTER TABLE applications ADD COLUMN category TEXT;
-- The day it was sent, when the history has it wrong. Overrides the events.
ALTER TABLE applications ADD COLUMN sent_on TEXT;

-- What `pay_min` and `pay_max` mean: "base", or "ote" for on-target earnings.
ALTER TABLE roles ADD COLUMN pay_basis TEXT;
-- 1 when the figures are an estimate and not the posting's own.
ALTER TABLE roles ADD COLUMN pay_estimated INTEGER NOT NULL DEFAULT 0;
-- The base part of on-target earnings.
ALTER TABLE roles ADD COLUMN base_min INTEGER;
ALTER TABLE roles ADD COLUMN base_max INTEGER;

CREATE TABLE interviews (
    id             INTEGER PRIMARY KEY,
    application_id INTEGER NOT NULL REFERENCES applications (id),
    held_on        TEXT NOT NULL,
    round          TEXT,
    interviewers   TEXT,
    grade          TEXT,
    -- Files, relative to the workspace.
    transcript     TEXT,
    debrief        TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX interviews_application ON interviews (application_id);

-- Every factual claim the user made out loud, who heard it, and whether the
-- profile backs it. Append-only, like the history.
CREATE TABLE spoken_claims (
    id           INTEGER PRIMARY KEY,
    interview_id INTEGER NOT NULL REFERENCES interviews (id),
    claim        TEXT NOT NULL,
    quote        TEXT,
    heard_by     TEXT,
    verdict      TEXT NOT NULL,
    source       TEXT,
    note         TEXT,
    recorded_at  TEXT NOT NULL
);
CREATE INDEX spoken_claims_interview ON spoken_claims (interview_id);

CREATE TRIGGER spoken_claims_no_update BEFORE UPDATE ON spoken_claims
BEGIN
    SELECT RAISE(ABORT, 'spoken claims are append-only');
END;

CREATE TRIGGER spoken_claims_no_delete BEFORE DELETE ON spoken_claims
BEGIN
    SELECT RAISE(ABORT, 'spoken claims are append-only');
END;

CREATE TABLE objections (
    id             INTEGER PRIMARY KEY,
    application_id INTEGER NOT NULL REFERENCES applications (id),
    interview_id   INTEGER REFERENCES interviews (id),
    objection      TEXT NOT NULL,
    raised_by      TEXT,
    raised_on      TEXT NOT NULL,
    answer         TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX objections_application ON objections (application_id);

-- Recruiters, referrals and warm contacts, apart from applications.
CREATE TABLE people (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    key            TEXT NOT NULL,
    company        TEXT,
    company_key    TEXT NOT NULL DEFAULT '',
    kind           TEXT NOT NULL,
    application_id INTEGER REFERENCES applications (id),
    next_step      TEXT,
    next_on        TEXT,
    created_at     TEXT NOT NULL,
    UNIQUE (key, company_key)
);

CREATE TABLE people_events (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES people (id),
    kind        TEXT NOT NULL,
    note        TEXT,
    occurred_on TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX people_events_person ON people_events (person_id);

CREATE TRIGGER people_events_no_update BEFORE UPDATE ON people_events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only; record a new event instead');
END;

CREATE TRIGGER people_events_no_delete BEFORE DELETE ON people_events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only; record a new event instead');
END;

-- Each time an outside tracker was loaded into this database.
CREATE TABLE tracker_imports (
    id          INTEGER PRIMARY KEY,
    source      TEXT NOT NULL,
    row_count   INTEGER NOT NULL,
    imported_at TEXT NOT NULL
);
