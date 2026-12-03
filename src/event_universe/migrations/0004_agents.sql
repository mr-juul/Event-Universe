-- Phase 3: agent organization, orchestrator, providers, research, editorial content.

CREATE TABLE agent_definitions (
    agent_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    definition_hash TEXT NOT NULL,
    definition_json TEXT NOT NULL CHECK (json_valid(definition_json)),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY (agent_id, version),
    UNIQUE (agent_id, definition_hash)
);

CREATE TABLE agents (
    agent_id TEXT PRIMARY KEY,
    active_version INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    updated_at TEXT NOT NULL,
    FOREIGN KEY (agent_id, active_version) REFERENCES agent_definitions(agent_id, version)
);

CREATE TABLE agent_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK (json_valid(value_json)),
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL
);

CREATE TABLE workflows (
    workflow_id TEXT PRIMARY KEY,
    workflow_type TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    subject_hash TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed', 'cancelled', 'waiting')),
    priority INTEGER NOT NULL DEFAULT 100,
    trigger TEXT NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(summary_json)),
    ai_calls INTEGER NOT NULL DEFAULT 0,
    estimated_cost REAL NOT NULL DEFAULT 0,
    actual_cost REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX idx_workflows_subject ON workflows(subject_type, subject_id, workflow_type);
CREATE INDEX idx_workflows_status ON workflows(status, priority);

CREATE TABLE agent_tasks (
    task_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id),
    task_type TEXT NOT NULL,
    description TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    status TEXT NOT NULL CHECK (status IN ('pending', 'planned', 'assigned', 'running', 'waiting',
        'completed', 'failed', 'cancelled', 'awaiting_approval')),
    agent_id TEXT NOT NULL REFERENCES agents(agent_id),
    agent_version INTEGER,
    idempotency_key TEXT NOT NULL UNIQUE,
    input_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(input_json)),
    output_json TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
    output_refs_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(output_refs_json)),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    error TEXT NOT NULL DEFAULT '',
    wait_reason TEXT NOT NULL DEFAULT '',
    estimated_cost REAL,
    actual_cost REAL,
    run_after TEXT NOT NULL,
    lease_owner TEXT,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_agent_tasks_ready ON agent_tasks(status, priority, run_after);
CREATE INDEX idx_agent_tasks_workflow ON agent_tasks(workflow_id);

CREATE TABLE task_dependencies (
    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id),
    depends_on TEXT NOT NULL REFERENCES agent_tasks(task_id),
    PRIMARY KEY (task_id, depends_on),
    CHECK (task_id != depends_on)
);
CREATE INDEX idx_task_dependencies_on ON task_dependencies(depends_on);

CREATE TABLE agent_runs (
    run_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id),
    workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id),
    agent_id TEXT NOT NULL,
    agent_version INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    execution_mode TEXT NOT NULL CHECK (execution_mode IN ('deterministic', 'ai')),
    provider TEXT,
    model TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed', 'waiting', 'denied')),
    input_refs_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(input_refs_json)),
    output_refs_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(output_refs_json)),
    decision TEXT NOT NULL DEFAULT '',
    tool_calls INTEGER NOT NULL DEFAULT 0,
    ai_calls INTEGER NOT NULL DEFAULT 0,
    usage_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(usage_json)),
    estimated_cost REAL NOT NULL DEFAULT 0,
    actual_cost REAL,
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX idx_agent_runs_agent ON agent_runs(agent_id, started_at);
CREATE INDEX idx_agent_runs_task ON agent_runs(task_id);

CREATE TABLE tool_calls (
    call_id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES agent_runs(run_id),
    agent_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments_json TEXT NOT NULL CHECK (json_valid(arguments_json)),
    status TEXT NOT NULL CHECK (status IN ('ok', 'denied', 'error')),
    result_summary TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_tool_calls_run ON tool_calls(run_id);

CREATE TABLE provider_calls (
    call_id TEXT PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    model TEXT,
    task_id TEXT REFERENCES agent_tasks(task_id),
    run_id TEXT,
    workflow_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('submitted', 'completed', 'failed')),
    handle TEXT,
    response_json TEXT CHECK (response_json IS NULL OR json_valid(response_json)),
    requests INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER,
    output_tokens INTEGER,
    usage_units REAL,
    estimated_cost REAL NOT NULL DEFAULT 0,
    actual_cost REAL,
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX idx_provider_calls_time ON provider_calls(provider, started_at);

CREATE TABLE provider_health (
    provider TEXT PRIMARY KEY,
    available INTEGER NOT NULL CHECK (available IN (0, 1)),
    reason TEXT NOT NULL,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT NOT NULL
);

CREATE TABLE research (
    research_id TEXT PRIMARY KEY,
    subject_key TEXT NOT NULL,
    subject TEXT NOT NULL,
    related_event_ids_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(related_event_ids_json)),
    questions_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(questions_json)),
    findings_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(findings_json)),
    verified_facts_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(verified_facts_json)),
    unverified_claims_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(unverified_claims_json)),
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    agent_id TEXT NOT NULL,
    task_id TEXT,
    status TEXT NOT NULL DEFAULT 'current' CHECK (status IN ('current', 'superseded', 'expired')),
    created_at TEXT NOT NULL,
    review_after TEXT NOT NULL
);
CREATE INDEX idx_research_subject ON research(subject_key, status, created_at);

CREATE TABLE research_sources (
    source_ref TEXT PRIMARY KEY,
    research_id TEXT NOT NULL REFERENCES research(research_id),
    url TEXT,
    title TEXT,
    publisher TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('official', 'secondary', 'unverified', 'inference', 'internal')),
    observed_at TEXT NOT NULL,
    content_hash TEXT,
    excerpt TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_research_sources_research ON research_sources(research_id);

CREATE TABLE knowledge (
    knowledge_id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('source_reliability', 'venue', 'event_relation', 'editorial_decision',
        'rejected_content', 'editorial_insight', 'operational_summary', 'trend')),
    subject_key TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK (json_valid(content_json)),
    provenance_json TEXT NOT NULL CHECK (json_valid(provenance_json)),
    agent_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    superseded_at TEXT
);
CREATE INDEX idx_knowledge_subject ON knowledge(kind, subject_key, created_at);

CREATE TABLE opportunities (
    opportunity_id TEXT PRIMARY KEY,
    opportunity_key TEXT NOT NULL UNIQUE,
    recommendation TEXT NOT NULL CHECK (recommendation IN ('individual_article', 'weekend_guide',
        'weekly_roundup', 'artist_feature', 'venue_feature', 'thematic_guide', 'trend_article',
        'local_news', 'no_article')),
    title TEXT NOT NULL,
    event_ids_json TEXT NOT NULL CHECK (json_valid(event_ids_json)),
    score REAL NOT NULL,
    dimensions_json TEXT NOT NULL CHECK (json_valid(dimensions_json)),
    reasoning TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'selected', 'declined', 'covered', 'superseded')),
    agent_id TEXT NOT NULL,
    workflow_id TEXT,
    content_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_opportunities_status ON opportunities(status, score);

CREATE TABLE content_items (
    content_id TEXT PRIMARY KEY,
    content_type TEXT NOT NULL CHECK (content_type IN ('event_article', 'weekend_guide', 'weekly_roundup',
        'artist_feature', 'venue_feature', 'thematic_guide', 'trend_article', 'local_news')),
    opportunity_id TEXT REFERENCES opportunities(opportunity_id),
    status TEXT NOT NULL CHECK (status IN ('drafting', 'in_review', 'revision_requested', 'approved',
        'rejected', 'unresolved')),
    current_revision INTEGER NOT NULL DEFAULT 0,
    revision_cycles INTEGER NOT NULL DEFAULT 0,
    language TEXT NOT NULL DEFAULT 'da',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT
);

CREATE TABLE content_revisions (
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    revision INTEGER NOT NULL CHECK (revision > 0),
    task_id TEXT NOT NULL UNIQUE,
    headline TEXT NOT NULL,
    introduction TEXT NOT NULL,
    body TEXT NOT NULL,
    sections_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(sections_json)),
    event_ids_json TEXT NOT NULL CHECK (json_valid(event_ids_json)),
    venue_ids_json TEXT NOT NULL CHECK (json_valid(venue_ids_json)),
    research_refs_json TEXT NOT NULL CHECK (json_valid(research_refs_json)),
    source_refs_json TEXT NOT NULL CHECK (json_valid(source_refs_json)),
    claims_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(claims_json)),
    image_refs_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(image_refs_json)),
    seo_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(seo_json)),
    geo_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(geo_json)),
    generation TEXT NOT NULL CHECK (generation IN ('deterministic', 'ai')),
    author_agent TEXT NOT NULL,
    author_run TEXT,
    change_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (content_id, revision)
);

CREATE TABLE content_reviews (
    review_id TEXT PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    revision INTEGER NOT NULL,
    reviewer_agent TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('seo', 'geo', 'image', 'editorial')),
    verdict TEXT NOT NULL CHECK (verdict IN ('approve', 'revise', 'reject', 'advisory')),
    findings_json TEXT NOT NULL CHECK (json_valid(findings_json)),
    feedback_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(feedback_json)),
    task_id TEXT NOT NULL UNIQUE,
    run_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_content_reviews_content ON content_reviews(content_id, revision);

CREATE TABLE image_candidates (
    image_id TEXT PRIMARY KEY,
    event_id TEXT REFERENCES events(event_id),
    content_id TEXT REFERENCES content_items(content_id),
    url TEXT NOT NULL,
    source_page TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('official_page', 'press_page', 'other')),
    license TEXT,
    license_evidence TEXT,
    attribution TEXT,
    rights_status TEXT NOT NULL CHECK (rights_status IN ('unknown', 'licensed', 'restricted')),
    suitability TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    task_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (url, content_id)
);

-- Agent proposals reach the existing review queue without an event source; keep who proposed them.
ALTER TABLE review_items ADD COLUMN proposed_by TEXT;
