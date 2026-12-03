-- Phase 6: editorial governance, site exceptions, provider profiles. Additive only.

-- Every central editorial decision (automatic by the Editor-in-Chief, or human), with its reasons.
CREATE TABLE editorial_decisions (
    decision_id INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    revision INTEGER,
    status TEXT NOT NULL CHECK (status IN ('approved', 'rejected', 'unresolved', 'revision_requested', 'in_review')),
    mode TEXT NOT NULL CHECK (mode IN ('automatic', 'human')),
    actor TEXT NOT NULL,
    reasons_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(reasons_json)),
    note TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL
);
CREATE INDEX idx_editorial_decisions ON editorial_decisions(content_id, decision_id);
-- Earlier decisions, reconstructed from the append-only audit log.
INSERT INTO editorial_decisions(content_id, revision, status, mode, actor, reasons_json, note, decided_at)
    SELECT entity_id, json_extract(detail_json, '$.revision'),
           CASE action WHEN 'content.approved' THEN 'approved' WHEN 'content.rejected' THEN 'rejected'
                WHEN 'content.unresolved' THEN 'unresolved' WHEN 'content.revision_requested' THEN 'revision_requested'
                WHEN 'content.human_approve' THEN 'approved' WHEN 'content.human_reject' THEN 'rejected'
                WHEN 'content.human_hold' THEN 'unresolved' WHEN 'content.human_revise' THEN 'revision_requested'
                ELSE 'in_review' END,
           CASE WHEN action LIKE 'content.human_%' THEN 'human' ELSE 'automatic' END,
           actor, '[]', 'reconstructed from the audit log (Phase 6 migration)', occurred_at
    FROM audit_log
    WHERE entity_type = 'content' AND action IN ('content.approved', 'content.rejected', 'content.unresolved',
        'content.revision_requested', 'content.human_approve', 'content.human_reject', 'content.human_hold',
        'content.human_revise', 'content.human_reopen')
    ORDER BY audit_id;

-- Destination-site exception requests: affect one site only, never the central editorial status.
CREATE TABLE site_exceptions (
    exception_id INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    reason TEXT NOT NULL CHECK (reason IN ('local_factual', 'geographic_relevance', 'legal_regulatory', 'reputational',
        'sensitive_subject', 'conflicting_local_information', 'other')),
    explanation TEXT NOT NULL CHECK (length(trim(explanation)) >= 40),
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    evidence TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('requested', 'awaiting_review', 'under_review', 'resolved_allow',
        'resolved_block', 'escalated', 'withdrawn')),
    requested_by TEXT NOT NULL,
    requested_via TEXT NOT NULL CHECK (requested_via IN ('user', 'service')),
    requested_at TEXT NOT NULL,
    distribution_at_request TEXT NOT NULL,
    resolution_note TEXT NOT NULL DEFAULT '',
    resolved_by TEXT,
    resolved_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX one_open_site_exception ON site_exceptions(content_id, site_id)
    WHERE status IN ('requested', 'awaiting_review', 'under_review', 'escalated');
CREATE INDEX idx_site_exceptions_status ON site_exceptions(status, requested_at);

CREATE TABLE site_exception_events (
    event_id INTEGER PRIMARY KEY,
    exception_id INTEGER NOT NULL REFERENCES site_exceptions(exception_id),
    action TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX idx_site_exception_events ON site_exception_events(exception_id, event_id);

-- Who may speak for a destination site: member users, or an internal service holding a site-bound token.
CREATE TABLE site_members (
    username TEXT NOT NULL REFERENCES web_users(username),
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (username, site_id)
);
CREATE TABLE site_service_tokens (
    token_id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    label TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);

-- Provider profiles and per-role routing. Profiles hold references to credentials (variable names), never secrets.
CREATE TABLE provider_profiles (
    profile_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('none', 'mock', 'copilot-cli', 'copilot-actions')),
    model TEXT,
    capabilities_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(capabilities_json)),
    config_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(config_json)),
    auth_ref TEXT,
    timeout_seconds INTEGER NOT NULL DEFAULT 120,
    max_retries INTEGER NOT NULL DEFAULT 0 CHECK (max_retries BETWEEN 0 AND 3),
    rate_limit_per_minute INTEGER NOT NULL DEFAULT 2,
    max_input_tokens INTEGER NOT NULL DEFAULT 12000,
    max_output_tokens INTEGER NOT NULL DEFAULT 4000,
    cost_per_1k_input REAL,
    cost_per_1k_output REAL,
    active INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO provider_profiles(profile_id, kind, model, capabilities_json, auth_ref, active, note, updated_by, updated_at)
VALUES
    ('deterministic', 'none', NULL, '["deterministic"]', NULL, 1,
     'No AI: agents run their deterministic logic. Not a model provider.', 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    ('mock', 'mock', 'mock-model', '["json_output"]', NULL, 0,
     'Automated tests only; refused outside tests.', 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    ('copilot-cli', 'copilot-cli', NULL, '["json_output", "long_context"]', 'EVENT_UNIVERSE_COPILOT_CLI', 0,
     'Local Copilot CLI. Inactive: needs installation, owner approval and a budget.', 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    ('copilot-actions', 'copilot-actions', NULL, '["json_output", "long_context", "asynchronous"]',
     'EVENT_UNIVERSE_GITHUB_TOKEN', 0,
     'Copilot CLI in an Event Universe-owned GitHub repository. Inactive: needs repository, token, approval.',
     'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));

CREATE TABLE provider_routes (
    role TEXT PRIMARY KEY CHECK (role IN ('research', 'enrichment', 'writing', 'editorial_review', 'seo', 'geo',
        'image_research', 'planning', 'operations')),
    profile_id TEXT NOT NULL REFERENCES provider_profiles(profile_id),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO provider_routes(role, profile_id, updated_by, updated_at)
    SELECT value, 'deterministic', 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now') FROM json_each('["research", "enrichment", "writing",
        "editorial_review", "seo", "geo", "image_research", "planning", "operations"]');
