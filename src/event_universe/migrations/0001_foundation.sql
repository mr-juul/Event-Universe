-- Event Universe foundation schema. Portable to Cloudflare D1 (no PRAGMA, no extensions).

CREATE TABLE sites (
    site_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL UNIQUE,
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    radius_km REAL NOT NULL CHECK (radius_km > 0 AND radius_km <= 1000),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE site_changes (
    change_id INTEGER PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    version INTEGER NOT NULL,
    actor TEXT NOT NULL,
    change_json TEXT NOT NULL CHECK (json_valid(change_json)),
    changed_at TEXT NOT NULL
);
CREATE INDEX idx_site_changes_site ON site_changes(site_id, change_id);

CREATE TABLE event_sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'organizer', 'venue', 'ticketing', 'aggregator', 'government', 'news', 'manual', 'other')),
    base_url TEXT,
    trust_rank INTEGER NOT NULL DEFAULT 50 CHECK (trust_rank BETWEEN 0 AND 100),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE venues (
    venue_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    address TEXT,
    city TEXT,
    normalized_city TEXT NOT NULL DEFAULT '',
    latitude REAL CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    longitude REAL CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((latitude IS NULL) = (longitude IS NULL)),
    UNIQUE (normalized_name, normalized_city)
);

CREATE TABLE organizers (
    organizer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    url TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    canonical_title TEXT NOT NULL CHECK (length(trim(canonical_title)) > 0),
    original_title TEXT NOT NULL,
    normalized_title TEXT NOT NULL,
    description TEXT,
    long_description TEXT,
    category TEXT,
    subcategory TEXT,
    venue_id TEXT REFERENCES venues(venue_id),
    venue_name TEXT,
    normalized_venue TEXT NOT NULL DEFAULT '',
    address TEXT,
    city TEXT,
    latitude REAL CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    longitude REAL CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    start_datetime TEXT NOT NULL,
    end_datetime TEXT,
    start_date TEXT NOT NULL,
    timezone TEXT NOT NULL,
    organizer_id TEXT REFERENCES organizers(organizer_id),
    organizer_name TEXT,
    organizer_url TEXT,
    official_event_url TEXT,
    official_url_key TEXT,
    ticket_url TEXT,
    price_text TEXT,
    price_min REAL CHECK (price_min IS NULL OR price_min >= 0),
    price_max REAL CHECK (price_max IS NULL OR price_max >= 0),
    currency TEXT,
    event_status TEXT NOT NULL CHECK (event_status IN (
        'discovered', 'pending_verification', 'verified', 'enriched', 'editorially_selected',
        'published', 'cancelled', 'completed', 'archived')),
    verification_status TEXT NOT NULL DEFAULT 'unverified' CHECK (verification_status IN (
        'unverified', 'pending', 'verified', 'disputed')),
    confidence REAL NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 1),
    last_verified_at TEXT,
    primary_source_id TEXT NOT NULL REFERENCES event_sources(source_id),
    content_hash TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((latitude IS NULL) = (longitude IS NULL))
);
CREATE INDEX idx_events_url_date ON events(official_url_key, start_date);
CREATE INDEX idx_events_title_date ON events(normalized_title, start_date);
CREATE INDEX idx_events_date ON events(start_date);
CREATE INDEX idx_events_latitude ON events(latitude);
CREATE INDEX idx_events_status ON events(event_status);

CREATE TABLE event_source_records (
    record_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    source_id TEXT NOT NULL REFERENCES event_sources(source_id),
    external_id TEXT NOT NULL,
    source_url TEXT,
    match_level INTEGER NOT NULL CHECK (match_level BETWEEN 0 AND 4),
    payload_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    UNIQUE (source_id, external_id)
);
CREATE INDEX idx_source_records_event ON event_source_records(event_id);

CREATE TABLE event_changes (
    change_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    version INTEGER NOT NULL,
    change_type TEXT NOT NULL CHECK (change_type IN ('created', 'updated', 'status')),
    changes_json TEXT NOT NULL CHECK (json_valid(changes_json)),
    source_id TEXT REFERENCES event_sources(source_id),
    actor TEXT NOT NULL,
    changed_at TEXT NOT NULL
);
CREATE INDEX idx_event_changes_event ON event_changes(event_id, change_id);

CREATE TABLE duplicate_candidates (
    candidate_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    possible_duplicate_of TEXT NOT NULL REFERENCES events(event_id),
    score REAL NOT NULL CHECK (score BETWEEN 0 AND 1),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'confirmed', 'rejected')),
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    CHECK (event_id != possible_duplicate_of),
    UNIQUE (event_id, possible_duplicate_of)
);

CREATE TABLE event_site_links (
    event_id TEXT NOT NULL REFERENCES events(event_id),
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    distance_km REAL NOT NULL CHECK (distance_km >= 0),
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    link_version INTEGER NOT NULL CHECK (link_version > 0),
    linked_at TEXT NOT NULL,
    unlinked_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (event_id, site_id)
);
CREATE INDEX idx_links_site ON event_site_links(site_id, active);

CREATE TABLE jobs (
    job_id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    priority INTEGER NOT NULL DEFAULT 100,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    run_after TEXT NOT NULL,
    lease_owner TEXT,
    lease_expires_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    result_json TEXT CHECK (result_json IS NULL OR json_valid(result_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX idx_jobs_ready ON jobs(state, priority, run_after);

CREATE TABLE external_actions (
    action_id TEXT PRIMARY KEY,
    action_type TEXT NOT NULL,
    destination TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    mode TEXT NOT NULL CHECK (mode IN ('shadow', 'live')),
    state TEXT NOT NULL CHECK (state IN ('recorded', 'executing', 'succeeded', 'failed')),
    result_json TEXT CHECK (result_json IS NULL OR json_valid(result_json)),
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE audit_log (
    audit_id INTEGER PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    detail_json TEXT NOT NULL CHECK (json_valid(detail_json))
);
CREATE INDEX idx_audit_entity ON audit_log(entity_type, entity_id);

CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
