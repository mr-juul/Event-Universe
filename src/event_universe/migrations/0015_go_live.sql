-- Go live: messages from the public contact form and the link between imported items and their origin.
--
-- contact_messages holds personal data (name, e-mail, message). It is kept only as long as the privacy policy says:
-- a handled message is deleted by the scheduler after the retention period; nothing is ever sent anywhere.
CREATE TABLE contact_messages (
    message_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'handled')),
    received_at TEXT NOT NULL,
    handled_at TEXT,
    handled_by TEXT
);
CREATE INDEX idx_contact_messages_site ON contact_messages(site_id, status, received_at);

-- One row per imported item (event, article, image) from an outside website, so a new import updates instead of
-- duplicating, and old addresses of that website can be redirected to the new pages.
CREATE TABLE import_links (
    importer TEXT NOT NULL,
    site_id TEXT NOT NULL,
    external_key TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN ('event', 'article', 'media')),
    target_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL DEFAULT '',
    old_path TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (importer, site_id, external_key, target_type)
);
CREATE INDEX idx_import_links_path ON import_links(site_id, old_path);
