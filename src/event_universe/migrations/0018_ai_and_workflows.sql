-- The owner's own AI and orchestration controls.

-- The owner decided to let agents use AI (2026-12-04): agent calls may be authorized and the spending ceilings
-- raised from the Control Center. Ceilings still cannot be deleted, and every request is still reserved first.
DROP TRIGGER IF EXISTS ai_authorizations_locked;
DROP TRIGGER IF EXISTS ai_budget_limits_never_raised;

-- Room for real agent work on the OpenAI profile (articles and reviews need more than a smoke test).
UPDATE provider_profiles SET max_input_tokens = 16000, max_output_tokens = 4000, rate_limit_per_minute = 20,
    note = 'OpenAI Responses API. Used by the agents the owner switches to AI.'
WHERE profile_id = 'openai';

-- Per agent: use AI (1) or the deterministic rules (0). No row: the agent's role route decides (default: no AI).
CREATE TABLE agent_ai_settings (
    agent_id TEXT PRIMARY KEY,
    use_ai INTEGER NOT NULL CHECK (use_ai IN (0, 1)),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Short texts for event pages written by the Event Enrichment agent (with AI, from verified facts only).
CREATE TABLE event_texts (
    event_id TEXT PRIMARY KEY REFERENCES events(event_id),
    text TEXT NOT NULL,
    generation TEXT NOT NULL CHECK (generation IN ('ai', 'rules')),
    model TEXT,
    agent_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Orchestration editor: which steps a step waits for (steps waiting for the same steps run at the same time),
-- how often periodic agents run, and where the owner placed the boxes in the flow view.
CREATE TABLE workflow_step_overrides (
    workflow_type TEXT NOT NULL,
    step TEXT NOT NULL,
    depends_on_json TEXT NOT NULL CHECK (json_valid(depends_on_json)),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (workflow_type, step)
);
CREATE TABLE periodic_overrides (
    workflow_type TEXT PRIMARY KEY,
    every_hours INTEGER NOT NULL CHECK (every_hours BETWEEN 1 AND 168),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE flow_layout (
    node_id TEXT PRIMARY KEY,
    x REAL NOT NULL,
    y REAL NOT NULL,
    updated_at TEXT NOT NULL
);
