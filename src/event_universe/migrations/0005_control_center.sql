-- Phase 4: Control Center - local authentication, sessions, human review decisions, image rights, indexes.

CREATE TABLE web_users (
    user_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'editor', 'viewer')),
    disabled INTEGER NOT NULL DEFAULT 0 CHECK (disabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE web_sessions (
    session_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES web_users(user_id),
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    remote_addr TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_web_sessions_user ON web_sessions(user_id);

CREATE TABLE login_attempts (
    attempt_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    remote_addr TEXT NOT NULL,
    success INTEGER NOT NULL CHECK (success IN (0, 1)),
    attempted_at TEXT NOT NULL
);
CREATE INDEX idx_login_attempts ON login_attempts(username, remote_addr, attempted_at);

-- Human rights decisions for image candidates (the agent's own assessment stays in image_candidates).
CREATE TABLE image_rights (
    image_id TEXT PRIMARY KEY REFERENCES image_candidates(image_id),
    status TEXT NOT NULL CHECK (status IN ('unknown', 'awaiting_permission', 'licensed', 'public_domain',
        'creative_commons', 'rejected', 'expired')),
    license TEXT,
    attribution TEXT,
    evidence TEXT,
    permission_contact TEXT,
    valid_until TEXT,
    note TEXT NOT NULL DEFAULT '',
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL
);

-- Deferrals and decisions for review items that have no status of their own (and notes on all).
CREATE TABLE review_decisions (
    item_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('deferred', 'dismissed', 'accepted', 'rejected')),
    note TEXT NOT NULL DEFAULT '',
    deferred_until TEXT,
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL
);

CREATE INDEX idx_events_created ON events(created_at);
CREATE INDEX idx_events_updated ON events(updated_at);
CREATE INDEX idx_events_venue ON events(venue_id, start_date);
CREATE INDEX idx_events_source ON events(primary_source_id);
CREATE INDEX idx_audit_time ON audit_log(occurred_at);
CREATE INDEX idx_agent_runs_time ON agent_runs(started_at);
CREATE INDEX idx_content_status ON content_items(status, updated_at);
CREATE INDEX idx_image_candidates_content ON image_candidates(content_id);
CREATE INDEX idx_jobs_state ON jobs(state, job_type);
