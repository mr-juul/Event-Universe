-- Phase 8.1: public website engine. Time-limited preview tokens for inactive sites (only SHA-256 digests are
-- stored) and indexes for the public read paths.

CREATE TABLE site_preview_tokens (
    token_hash TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX idx_site_preview_tokens_site ON site_preview_tokens(site_id, expires_at);

CREATE INDEX IF NOT EXISTS idx_links_site_event ON event_site_links(site_id, active, event_id);
CREATE INDEX IF NOT EXISTS idx_events_start ON events(start_datetime);
CREATE INDEX IF NOT EXISTS idx_ticket_links_event ON ticket_links(event_id, status);
CREATE INDEX IF NOT EXISTS idx_image_candidates_event ON image_candidates(event_id);
