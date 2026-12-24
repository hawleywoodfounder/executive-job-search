-- The tabs of the live tracker where the user decides and answers.

-- What the review tab says about a role, and what the user picked there.
CREATE TABLE desk_reviews (
    application_id INTEGER PRIMARY KEY REFERENCES applications (id),
    pros           TEXT,
    cons           TEXT,
    progress       TEXT,
    decision       TEXT,
    decided_at     TEXT
);

-- Questions for the user, and their answers.
CREATE TABLE desk_questions (
    id             INTEGER PRIMARY KEY,
    application_id INTEGER REFERENCES applications (id),
    about          TEXT,
    question       TEXT NOT NULL,
    asked_on       TEXT NOT NULL,
    answer         TEXT,
    answered_on    TEXT,
    -- When the answer was put to use, and what was done with it.
    done_on        TEXT,
    result         TEXT
);
