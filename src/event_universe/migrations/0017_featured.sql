-- The front page's featured slot under "Ugens udvalgte": the owner's own pieces (sponsored or a pinned editorial
-- pick) for a chosen period. Sponsored always wins, then the owner's pick, then the automatic choice.
CREATE TABLE featured_content (
    feature_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    sponsored INTEGER NOT NULL DEFAULT 1 CHECK (sponsored IN (0, 1)),
    sponsor TEXT NOT NULL DEFAULT '',
    headline TEXT NOT NULL,
    introduction TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    link_url TEXT NOT NULL DEFAULT '',
    link_text TEXT NOT NULL DEFAULT '',
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'stopped')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on)
);
CREATE INDEX idx_featured_site ON featured_content(site_id, status, starts_on, ends_on);
