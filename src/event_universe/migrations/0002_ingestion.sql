-- Phase 2: venue registry, geocoding cache, ingestion runs, imports, scheduler.

ALTER TABLE venues ADD COLUMN postal_code TEXT;
ALTER TABLE venues ADD COLUMN country TEXT NOT NULL DEFAULT 'DK';
ALTER TABLE venues ADD COLUMN website TEXT;
ALTER TABLE venues ADD COLUMN record_source TEXT NOT NULL DEFAULT 'ingest';
ALTER TABLE venues ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'unverified'
    CHECK (verification_status IN ('unverified', 'verified', 'disputed'));
ALTER TABLE venues ADD COLUMN last_verified_at TEXT;
ALTER TABLE venues ADD COLUMN coordinate_source TEXT;
ALTER TABLE venues ADD COLUMN coordinate_confidence REAL
    CHECK (coordinate_confidence IS NULL OR coordinate_confidence BETWEEN 0 AND 1);
ALTER TABLE venues ADD COLUMN coordinate_status TEXT NOT NULL DEFAULT 'missing'
    CHECK (coordinate_status IN ('missing', 'unverified', 'verified', 'ambiguous'));
UPDATE venues SET coordinate_status = 'unverified', coordinate_source = 'source'
    WHERE latitude IS NOT NULL;

CREATE TABLE venue_aliases (
    normalized_alias TEXT NOT NULL,
    normalized_city TEXT NOT NULL DEFAULT '',
    venue_id TEXT NOT NULL REFERENCES venues(venue_id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (normalized_alias, normalized_city)
);

CREATE TABLE venue_coordinate_history (
    history_id INTEGER PRIMARY KEY,
    venue_id TEXT NOT NULL REFERENCES venues(venue_id),
    old_latitude REAL,
    old_longitude REAL,
    latitude REAL,
    longitude REAL,
    coordinate_source TEXT NOT NULL,
    confidence REAL,
    coordinate_status TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL
);
CREATE INDEX idx_venue_coordinate_history ON venue_coordinate_history(venue_id, history_id);

ALTER TABLE events ADD COLUMN time_precision TEXT NOT NULL DEFAULT 'datetime'
    CHECK (time_precision IN ('date', 'datetime'));
ALTER TABLE events ADD COLUMN coordinate_source TEXT
    CHECK (coordinate_source IS NULL OR coordinate_source IN ('source', 'venue'));
UPDATE events SET coordinate_source = 'source' WHERE latitude IS NOT NULL;

CREATE TABLE geocode_cache (
    query_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    query_text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'ambiguous', 'not_found', 'error')),
    latitude REAL,
    longitude REAL,
    confidence REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    candidates_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(candidates_json)),
    attribution TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT,
    PRIMARY KEY (query_key, provider)
);

CREATE TABLE fetch_cache (
    url TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES event_sources(source_id),
    status INTEGER NOT NULL,
    content_type TEXT NOT NULL,
    etag TEXT,
    last_modified TEXT,
    content_hash TEXT NOT NULL,
    body BLOB NOT NULL,
    fetched_at TEXT NOT NULL,
    checked_at TEXT NOT NULL
);

CREATE TABLE source_runs (
    run_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES event_sources(source_id),
    job_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'partial', 'failed', 'interrupted')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    lease_expires_at TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    not_modified INTEGER NOT NULL DEFAULT 0,
    observed INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    unchanged INTEGER NOT NULL DEFAULT 0,
    possible_duplicates INTEGER NOT NULL DEFAULT 0,
    rejected INTEGER NOT NULL DEFAULT 0,
    errors_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(errors_json))
);
CREATE INDEX idx_source_runs_source ON source_runs(source_id, started_at);
CREATE UNIQUE INDEX one_running_source_run ON source_runs(source_id) WHERE status = 'running';

CREATE TABLE import_batches (
    batch_id TEXT PRIMARY KEY,
    importer TEXT NOT NULL,
    source_id TEXT NOT NULL REFERENCES event_sources(source_id),
    file_path TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    file_bytes INTEGER NOT NULL,
    row_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    summary_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(summary_json)),
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE import_rows (
    batch_id TEXT NOT NULL REFERENCES import_batches(batch_id),
    row_number INTEGER NOT NULL,
    source_row_key TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL CHECK (outcome IN (
        'created', 'updated', 'unchanged', 'possible_duplicate', 'rejected')),
    event_id TEXT REFERENCES events(event_id),
    complete INTEGER NOT NULL CHECK (complete IN (0, 1)),
    issues_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(issues_json)),
    raw_json TEXT NOT NULL CHECK (json_valid(raw_json)),
    PRIMARY KEY (batch_id, row_number)
);

CREATE TABLE schedules (
    schedule_id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    interval_seconds INTEGER NOT NULL CHECK (interval_seconds >= 60),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    next_run_at TEXT NOT NULL,
    last_enqueued_at TEXT,
    last_job_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE scheduler_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    paused INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    heartbeat_at TEXT,
    heartbeat_owner TEXT,
    updated_at TEXT NOT NULL
);
INSERT INTO scheduler_state(id, paused, updated_at) VALUES (1, 0, '1970-01-01T00:00:00+00:00');
