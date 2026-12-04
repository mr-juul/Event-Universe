-- Autonomous operation: web sources the agents find and maintain, and social media channels and posts.

-- An event source read from any website's structured data (schema.org JSON-LD events or an iCal feed). Found by
-- the Source Scout agent or added by the owner; watched by the Source Watch agent. The matching row in
-- event_sources (same source_id) holds name, kind and trust like every other source.
CREATE TABLE web_sources (
    source_id TEXT PRIMARY KEY,
    start_url TEXT NOT NULL UNIQUE,
    method TEXT NOT NULL CHECK (method IN ('jsonld', 'ical')),
    city TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'rejected')),
    found_by TEXT NOT NULL,
    found_via TEXT NOT NULL DEFAULT '',
    events_found INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    last_checked_at TEXT,
    last_success_at TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Hosts the scout has looked at, so a site without usable event data is not fetched again every run.
CREATE TABLE source_probes (
    host TEXT PRIMARY KEY,
    result TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    probed_at TEXT NOT NULL
);

-- One social channel per site and network. Access tokens are never stored here (see social.py: they live in
-- the local settings file next to the Cloudflare settings).
CREATE TABLE social_channels (
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    network TEXT NOT NULL CHECK (network IN ('facebook', 'instagram')),
    account_id TEXT NOT NULL,
    account_name TEXT NOT NULL DEFAULT '',
    live INTEGER NOT NULL DEFAULT 0 CHECK (live IN (0, 1)),
    max_posts_per_day INTEGER NOT NULL DEFAULT 3 CHECK (max_posts_per_day BETWEEN 0 AND 20),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, network)
);

CREATE TABLE social_posts (
    post_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    network TEXT NOT NULL,
    subject_type TEXT NOT NULL CHECK (subject_type IN ('article', 'event')),
    subject_id TEXT NOT NULL,
    message TEXT NOT NULL,
    link TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'posted', 'failed', 'skipped')),
    external_id TEXT,
    error TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    posted_at TEXT,
    UNIQUE (site_id, network, subject_type, subject_id)
);
CREATE INDEX idx_social_posts_status ON social_posts(status, site_id, network);
