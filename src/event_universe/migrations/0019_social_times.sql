-- Social posting at the owner's chosen times, and round-up posts ("Weekendens bedste").
ALTER TABLE social_channels ADD COLUMN post_times TEXT NOT NULL DEFAULT '10:00,16:00,19:00';

CREATE TABLE social_posts_new (
    post_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    network TEXT NOT NULL,
    subject_type TEXT NOT NULL CHECK (subject_type IN ('article', 'event', 'roundup')),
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
    scheduled_at TEXT,
    UNIQUE (site_id, network, subject_type, subject_id)
);
INSERT INTO social_posts_new(post_id, site_id, network, subject_type, subject_id, message, link, image_url, status,
    external_id, error, created_by, created_at, posted_at, scheduled_at)
SELECT post_id, site_id, network, subject_type, subject_id, message, link, image_url, status, external_id, error,
    created_by, created_at, posted_at, created_at FROM social_posts;
DROP TABLE social_posts;
ALTER TABLE social_posts_new RENAME TO social_posts;
CREATE INDEX idx_social_posts_status ON social_posts(status, site_id, network);
CREATE INDEX idx_social_posts_scheduled ON social_posts(status, scheduled_at);
