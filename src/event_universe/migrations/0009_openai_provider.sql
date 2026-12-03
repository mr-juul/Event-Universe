-- Phase 7.1: OpenAI API provider kind, persistent AI budget and request ledger.

-- Rebuild provider_profiles to allow the 'openai-api' kind (CHECK constraints cannot be altered in place).
CREATE TABLE provider_routes_backup AS SELECT * FROM provider_routes;
DROP TABLE provider_routes;
CREATE TABLE provider_profiles_new (
    profile_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('none', 'mock', 'copilot-cli', 'copilot-actions', 'openai-api')),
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
INSERT INTO provider_profiles_new SELECT * FROM provider_profiles;
DROP TABLE provider_profiles;
ALTER TABLE provider_profiles_new RENAME TO provider_profiles;
CREATE TABLE provider_routes (
    role TEXT PRIMARY KEY CHECK (role IN ('research', 'enrichment', 'writing', 'editorial_review', 'seo', 'geo',
        'image_research', 'planning', 'operations')),
    profile_id TEXT NOT NULL REFERENCES provider_profiles(profile_id),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO provider_routes SELECT * FROM provider_routes_backup;
DROP TABLE provider_routes_backup;

-- The OpenAI profile: inactive until a successful smoke test and an explicit activation. Pricing checked
-- 2026-11-13 on https://developers.openai.com/api/docs/models/gpt-6.1-terra (USD per 1M tokens).
INSERT INTO provider_profiles(profile_id, kind, model, capabilities_json, config_json, auth_ref, timeout_seconds,
    max_retries, rate_limit_per_minute, max_input_tokens, max_output_tokens, cost_per_1k_input, cost_per_1k_output,
    active, note, updated_by, updated_at)
VALUES ('openai', 'openai-api', 'gpt-6.1-terra', '["json_output", "structured_outputs"]',
    '{"endpoint": "https://api.openai.com/v1/responses", "connect_timeout_seconds": 10, "reasoning_effort": "none",
      "store": false, "max_response_bytes": 2000000,
      "pricing": {"input_per_1m": 1.0, "cached_input_per_1m": 0.05, "cache_write_per_1m": 1.25,
                  "output_per_1m": 5.0, "long_context_threshold": 272000, "long_context_input_multiplier": 2.0,
                  "long_context_output_multiplier": 1.5,
                  "source": "https://developers.openai.com/api/docs/models/gpt-6.1-terra", "checked_at": "2026-11-13"}}',
    'OPENAI_API_KEY', 60, 0, 2, 4000, 1200, 0.001, 0.005, 0,
    'OpenAI Responses API. Connectivity only in Phase 7.1; no agent role may route to it.', 'migration',
    strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));

-- Hard ceilings (USD). They can be lowered, never raised or removed, by the application.
CREATE TABLE ai_budget_limits (
    key TEXT PRIMARY KEY CHECK (key IN ('phase7_total_usd', 'phase71_test_usd', 'per_request_usd')),
    value_usd REAL NOT NULL CHECK (value_usd >= 0),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO ai_budget_limits(key, value_usd, updated_by, updated_at) VALUES
    ('phase7_total_usd', 2.00, 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    ('phase71_test_usd', 0.10, 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    ('per_request_usd', 0.05, 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));
CREATE TRIGGER ai_budget_limits_never_raised BEFORE UPDATE ON ai_budget_limits
    WHEN NEW.value_usd > OLD.value_usd OR NEW.key != OLD.key
    BEGIN SELECT RAISE(ABORT, 'AI budget ceilings can only be lowered'); END;
CREATE TRIGGER ai_budget_limits_never_deleted BEFORE DELETE ON ai_budget_limits
    BEGIN SELECT RAISE(ABORT, 'AI budget ceilings cannot be removed'); END;

-- Agent use of a real provider is not authorized in Phase 7.1; only a later migration may lift this.
CREATE TABLE ai_authorizations (
    key TEXT PRIMARY KEY CHECK (key IN ('agent_calls')),
    granted INTEGER NOT NULL DEFAULT 0 CHECK (granted IN (0, 1)),
    note TEXT NOT NULL DEFAULT ''
);
INSERT INTO ai_authorizations(key, granted, note) VALUES ('agent_calls', 0, 'Phase 7.1: connectivity only');
CREATE TRIGGER ai_authorizations_locked BEFORE UPDATE ON ai_authorizations
    WHEN NEW.granted = 1
    BEGIN SELECT RAISE(ABORT, 'agent AI calls are not authorized in Phase 7.1'); END;

-- Every real AI request: reserved before sending, reconciled after. Never holds credentials or payloads.
CREATE TABLE ai_requests (
    request_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    profile_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('smoke_test', 'agent')),
    agent_role TEXT,
    budget_scope TEXT NOT NULL CHECK (budget_scope IN ('phase71_test', 'phase7')),
    status TEXT NOT NULL CHECK (status IN ('reserved', 'sent', 'succeeded', 'failed', 'outcome_unknown',
        'released')),
    cost_status TEXT NOT NULL CHECK (cost_status IN ('reserved', 'actual', 'zero', 'unknown')),
    reserved_usd REAL NOT NULL CHECK (reserved_usd >= 0),
    actual_usd REAL CHECK (actual_usd IS NULL OR actual_usd >= 0),
    max_input_tokens INTEGER NOT NULL,
    max_output_tokens INTEGER NOT NULL,
    input_tokens INTEGER,
    cached_tokens INTEGER,
    cache_write_tokens INTEGER,
    output_tokens INTEGER,
    reasoning_tokens INTEGER,
    provider_request_id TEXT,
    response_id TEXT,
    error_class TEXT,
    error_message TEXT NOT NULL DEFAULT '',
    pricing_json TEXT NOT NULL CHECK (json_valid(pricing_json)),
    created_at TEXT NOT NULL,
    sent_at TEXT,
    finished_at TEXT,
    reconciled_by TEXT,
    reconciled_at TEXT,
    reconcile_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_ai_requests_status ON ai_requests(status, cost_status);
CREATE INDEX idx_ai_requests_created ON ai_requests(created_at);
