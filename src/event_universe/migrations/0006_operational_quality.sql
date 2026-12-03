-- Phase 5: operational readiness and data quality. Additive only; no existing rows are changed.

-- Proposed venue coordinate corrections. Accepting one moves the pin (still unverified); verification stays a
-- separate human act.
CREATE TABLE venue_coordinate_proposals (
    proposal_id INTEGER PRIMARY KEY,
    venue_id TEXT NOT NULL REFERENCES venues(venue_id),
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    current_latitude REAL,
    current_longitude REAL,
    distance_m REAL,
    evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
    proposed_by TEXT NOT NULL,
    proposed_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected', 'withdrawn')),
    decided_by TEXT,
    decided_at TEXT,
    decision_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_venue_proposals ON venue_coordinate_proposals(venue_id, status);

-- Ticket links per event: candidates from review items and the current events.ticket_url.
CREATE TABLE ticket_links (
    link_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    url TEXT NOT NULL,
    origin TEXT NOT NULL,
    discovered_via TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'awaiting_verification' CHECK (status IN ('unknown', 'awaiting_verification',
        'verified', 'generic_shop', 'login_wall', 'broken', 'wrong_event', 'expired', 'rejected')),
    last_checked_at TEXT,
    last_check_id INTEGER,
    decided_by TEXT,
    decided_at TEXT,
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (event_id, url)
);

-- Every user-triggered check; append-only evidence. A check only suggests a status.
CREATE TABLE ticket_link_checks (
    check_id INTEGER PRIMARY KEY,
    link_id INTEGER NOT NULL REFERENCES ticket_links(link_id),
    requested_by TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('fetched', 'blocked', 'failed')),
    final_url TEXT,
    page_title TEXT,
    suggested_status TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(evidence_json)),
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_ticket_checks_link ON ticket_link_checks(link_id, check_id);

-- Fuller rights evidence plus an append-only history of every rights decision.
ALTER TABLE image_rights ADD COLUMN rights_holder TEXT;
ALTER TABLE image_rights ADD COLUMN license_url TEXT;
ALTER TABLE image_rights ADD COLUMN permission_reference TEXT;
ALTER TABLE image_rights ADD COLUMN checked_at TEXT;
CREATE TABLE image_rights_history (
    history_id INTEGER PRIMARY KEY,
    image_id TEXT NOT NULL REFERENCES image_candidates(image_id),
    status TEXT NOT NULL,
    snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL
);
CREATE INDEX idx_image_rights_history ON image_rights_history(image_id, history_id);

-- Unified review queue: notes, assignment and a full decision history.
CREATE TABLE review_notes (
    note_id INTEGER PRIMARY KEY,
    item_key TEXT NOT NULL,
    author TEXT NOT NULL,
    note TEXT NOT NULL CHECK (length(trim(note)) > 0),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_review_notes ON review_notes(item_key, note_id);
CREATE TABLE review_assignments (
    item_key TEXT PRIMARY KEY,
    assignee TEXT NOT NULL,
    assigned_by TEXT NOT NULL,
    assigned_at TEXT NOT NULL
);
CREATE TABLE review_decision_history (
    history_id INTEGER PRIMARY KEY,
    item_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('deferred', 'dismissed', 'accepted', 'rejected', 'reopened')),
    note TEXT NOT NULL DEFAULT '',
    deferred_until TEXT,
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL
);
CREATE INDEX idx_review_history ON review_decision_history(item_key, history_id);
-- Earlier Phase 4 decisions become the first history entries.
INSERT INTO review_decision_history(item_key, kind, decision, note, deferred_until, decided_by, decided_at)
    SELECT item_key, kind, decision, note, deferred_until, decided_by, decided_at FROM review_decisions;

-- Deterministic data-quality findings with lifecycle.
CREATE TABLE quality_runs (
    run_id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    counts_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(counts_json))
);
CREATE TABLE quality_findings (
    finding_id INTEGER PRIMARY KEY,
    finding_key TEXT NOT NULL UNIQUE,
    finding_type TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('critical', 'warning', 'info')),
    explanation TEXT NOT NULL,
    evidence_json TEXT NOT NULL CHECK (json_valid(evidence_json)),
    recommended_action TEXT NOT NULL,
    first_detected_at TEXT NOT NULL,
    last_detected_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
    resolved_at TEXT,
    last_run_id TEXT NOT NULL REFERENCES quality_runs(run_id)
);
CREATE INDEX idx_quality_findings_status ON quality_findings(status, severity);
CREATE INDEX idx_quality_findings_entity ON quality_findings(entity_type, entity_id);
