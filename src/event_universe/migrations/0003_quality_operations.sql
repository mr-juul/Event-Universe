-- Phase 2.1: title precedence, review queue, geocoding references, alerts, operations log.

ALTER TABLE event_sources ADD COLUMN editorial INTEGER NOT NULL DEFAULT 0 CHECK (editorial IN (0, 1));
UPDATE event_sources SET editorial = 1 WHERE kind = 'manual';

CREATE TABLE field_precedence (
    field TEXT NOT NULL,
    source_id TEXT NOT NULL REFERENCES event_sources(source_id),
    priority INTEGER NOT NULL CHECK (priority BETWEEN 0 AND 100),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (field, source_id)
);

ALTER TABLE events ADD COLUMN title_source_id TEXT REFERENCES event_sources(source_id);
ALTER TABLE events ADD COLUMN display_title TEXT;
ALTER TABLE events ADD COLUMN display_title_source TEXT;
UPDATE events SET title_source_id = primary_source_id;

ALTER TABLE event_source_records ADD COLUMN source_title TEXT;
UPDATE event_source_records SET source_title = json_extract(payload_json, '$.fields.canonical_title');

-- Editorial sources (e.g. the EventCPH register) supply the display title.
UPDATE events SET
    display_title = (
        SELECT r.source_title FROM event_source_records r JOIN event_sources s ON s.source_id = r.source_id
        WHERE r.event_id = events.event_id AND s.editorial = 1 ORDER BY r.record_id LIMIT 1),
    display_title_source = (
        SELECT 'source:' || r.source_id FROM event_source_records r JOIN event_sources s ON s.source_id = r.source_id
        WHERE r.event_id = events.event_id AND s.editorial = 1 ORDER BY r.record_id LIMIT 1)
WHERE EXISTS (
    SELECT 1 FROM event_source_records r JOIN event_sources s ON s.source_id = r.source_id
    WHERE r.event_id = events.event_id AND s.editorial = 1);

CREATE TABLE review_items (
    review_id INTEGER PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('event', 'venue')),
    entity_id TEXT NOT NULL,
    field TEXT NOT NULL,
    current_value TEXT,
    proposed_value TEXT,
    source_id TEXT REFERENCES event_sources(source_id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected')),
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT,
    resolution_note TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX one_pending_review ON review_items(entity_type, entity_id, field, proposed_value)
    WHERE status = 'pending';
CREATE INDEX idx_review_status ON review_items(status, created_at);

ALTER TABLE venues ADD COLUMN address_ref TEXT;

CREATE TABLE alerts (
    alert_key TEXT PRIMARY KEY,
    severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
    message TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json)),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    occurrences INTEGER NOT NULL DEFAULT 1,
    resolved_at TEXT
);

CREATE TABLE operation_runs (
    run_id TEXT PRIMARY KEY,
    command TEXT NOT NULL,
    host TEXT NOT NULL,
    pid INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed', 'skipped')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    enqueued INTEGER NOT NULL DEFAULT 0,
    jobs_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(jobs_json)),
    alerts INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_operation_runs_started ON operation_runs(started_at);
