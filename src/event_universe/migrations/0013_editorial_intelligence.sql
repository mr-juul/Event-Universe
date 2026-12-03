-- Phase 8.3: editorial intelligence. Research dossiers, trend findings, editorial briefs (planning), local article
-- variants, editorial comments, per-site distribution snapshots and the image-research workflow. Workflow state
-- itself stays in workflows/agent_tasks (Phase 3); these tables hold the editorial artefacts between the steps.

CREATE TABLE research_dossiers (
    dossier_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    version INTEGER NOT NULL CHECK (version > 0),
    status TEXT NOT NULL CHECK (status IN ('current', 'superseded')),
    fingerprint TEXT NOT NULL,
    research_id TEXT REFERENCES research(research_id),
    event_version INTEGER NOT NULL,
    identity_json TEXT NOT NULL CHECK (json_valid(identity_json)),
    facts_json TEXT NOT NULL CHECK (json_valid(facts_json)),
    sources_json TEXT NOT NULL CHECK (json_valid(sources_json)),
    changes_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(changes_json)),
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    confidence_reason TEXT NOT NULL,
    researched_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (event_id, version)
);
CREATE UNIQUE INDEX idx_dossiers_current ON research_dossiers(event_id) WHERE status = 'current';

CREATE TABLE trend_findings (
    finding_id TEXT PRIMARY KEY,
    finding_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('global', 'region', 'site')),
    scope_ref TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    relevance TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    event_ids_json TEXT NOT NULL CHECK (json_valid(event_ids_json)),
    source_refs_json TEXT NOT NULL CHECK (json_valid(source_refs_json)),
    evidence_json TEXT NOT NULL CHECK (json_valid(evidence_json)),
    observations INTEGER NOT NULL CHECK (observations >= 2),  -- one observation is never a trend
    priority REAL NOT NULL CHECK (priority BETWEEN 0 AND 1),
    angle TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'expired', 'used', 'dismissed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_trend_findings_status ON trend_findings(status, priority);

CREATE TABLE editorial_briefs (
    brief_id TEXT PRIMARY KEY,
    brief_key TEXT NOT NULL UNIQUE,
    format TEXT NOT NULL,
    content_type TEXT NOT NULL,
    opportunity_id TEXT UNIQUE REFERENCES opportunities(opportunity_id),
    finding_id TEXT REFERENCES trend_findings(finding_id),
    title_idea TEXT NOT NULL,
    angle TEXT NOT NULL,
    audience TEXT NOT NULL,
    geography_json TEXT NOT NULL CHECK (json_valid(geography_json)),
    event_ids_json TEXT NOT NULL CHECK (json_valid(event_ids_json)),
    source_refs_json TEXT NOT NULL CHECK (json_valid(source_refs_json)),
    timeliness TEXT NOT NULL,
    editorial_value REAL NOT NULL CHECK (editorial_value BETWEEN 0 AND 1),
    value_reasons_json TEXT NOT NULL CHECK (json_valid(value_reasons_json)),
    priority REAL NOT NULL CHECK (priority BETWEEN 0 AND 1),
    suggested_sites_json TEXT NOT NULL CHECK (json_valid(suggested_sites_json)),
    similarity_json TEXT NOT NULL CHECK (json_valid(similarity_json)),
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'in_production', 'produced', 'merged',
        'rejected')),
    decision_reason TEXT NOT NULL DEFAULT '',
    merged_into TEXT,
    content_id TEXT REFERENCES content_items(content_id),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_briefs_status ON editorial_briefs(status, priority);

-- An explicit local editorial variation of one central article; facts stay the central article's.
CREATE TABLE content_variants (
    variant_id INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    base_revision INTEGER NOT NULL,
    angle TEXT NOT NULL,
    headline TEXT NOT NULL,
    introduction TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'withdrawn')),
    reason TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (content_id, site_id)
);

CREATE TABLE content_comments (
    comment_id INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    revision INTEGER,
    kind TEXT NOT NULL CHECK (kind IN ('comment', 'revision_reason', 'source_change')),
    author TEXT NOT NULL,
    body TEXT NOT NULL CHECK (length(trim(body)) > 0),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_content_comments ON content_comments(content_id, comment_id);
CREATE TRIGGER content_comments_no_update BEFORE UPDATE ON content_comments
    BEGIN SELECT RAISE(ABORT, 'editorial comments are append-only'); END;
CREATE TRIGGER content_comments_no_delete BEFORE DELETE ON content_comments
    BEGIN SELECT RAISE(ABORT, 'editorial comments are append-only'); END;

-- Calculated eligibility per (article, site). A snapshot for overview only; nothing is distributed or published.
CREATE TABLE content_distribution (
    content_id TEXT NOT NULL REFERENCES content_items(content_id),
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    revision INTEGER NOT NULL,
    result TEXT NOT NULL,
    explanation TEXT NOT NULL,
    checks_json TEXT NOT NULL CHECK (json_valid(checks_json)),
    variant_id INTEGER REFERENCES content_variants(variant_id),
    computed_at TEXT NOT NULL,
    PRIMARY KEY (content_id, site_id)
);

CREATE TABLE image_research_requests (
    request_id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL CHECK (target_type IN ('event', 'article', 'guide', 'venue', 'section')),
    target_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'candidates', 'in_review', 'resolved', 'cancelled')),
    requested_by TEXT NOT NULL,
    resolved_media_id TEXT REFERENCES media_assets(media_id),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_image_requests_open ON image_research_requests(target_type, target_id)
    WHERE status IN ('open', 'candidates', 'in_review');

CREATE TABLE image_research_candidates (
    request_id TEXT NOT NULL REFERENCES image_research_requests(request_id),
    media_id TEXT NOT NULL REFERENCES media_assets(media_id),
    relevance REAL NOT NULL CHECK (relevance BETWEEN 0 AND 1),
    rationale TEXT NOT NULL,
    proposed_alt TEXT NOT NULL DEFAULT '',
    source_check_json TEXT NOT NULL CHECK (json_valid(source_check_json)),
    status TEXT NOT NULL CHECK (status IN ('proposed', 'rights_review', 'approved', 'rejected', 'attached')),
    proposed_by TEXT NOT NULL,
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (request_id, media_id)
);

-- Article structure: an underrubrik and a fact box bound to dossier facts.
ALTER TABLE content_revisions ADD COLUMN subheadline TEXT NOT NULL DEFAULT '';
ALTER TABLE content_revisions ADD COLUMN fact_box_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(fact_box_json));
