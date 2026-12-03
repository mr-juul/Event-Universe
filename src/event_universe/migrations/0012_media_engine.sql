-- Phase 8.2: central Media Engine. One registry for every image used on any site, with rights, files, variants,
-- links to events and articles, an append-only history and suggestions for a future image-research agent.

CREATE TABLE media_assets (
    media_id TEXT PRIMARY KEY,
    sha256 TEXT UNIQUE,                       -- NULL for references that have no stored file (never downloaded)
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    alt_text TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(tags_json)),
    source_name TEXT NOT NULL DEFAULT '',
    source_url TEXT,                          -- page where the image was found
    original_url TEXT,                        -- the image itself at its source
    creator TEXT NOT NULL DEFAULT '',
    license_type TEXT NOT NULL DEFAULT 'unknown' CHECK (license_type IN ('unknown', 'own_work', 'licensed',
        'public_domain', 'creative_commons')),
    license_name TEXT NOT NULL DEFAULT '',
    license_url TEXT,
    rights_evidence TEXT NOT NULL DEFAULT '',
    attribution TEXT NOT NULL DEFAULT '',
    rights_status TEXT NOT NULL DEFAULT 'unknown' CHECK (rights_status IN ('unknown', 'pending_review', 'approved',
        'rejected', 'expired', 'revoked')),
    rights_expires_at TEXT,
    allowed_sites_json TEXT CHECK (allowed_sites_json IS NULL OR json_valid(allowed_sites_json)),  -- NULL = all sites
    storage_key TEXT,
    format TEXT,
    width INTEGER,
    height INTEGER,
    file_size INTEGER,
    provenance_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(provenance_json)),
    legacy_image_id TEXT UNIQUE,
    reviewed_by TEXT,
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    -- an approval always carries documentation
    CHECK (rights_status != 'approved' OR (rights_evidence != '' AND license_type != 'unknown'))
);
CREATE INDEX idx_media_assets_status ON media_assets(rights_status, updated_at);

CREATE TABLE media_variants (
    media_id TEXT NOT NULL REFERENCES media_assets(media_id),
    variant TEXT NOT NULL CHECK (variant IN ('thumb', 'card', 'hero')),
    format TEXT NOT NULL CHECK (format IN ('webp', 'jpeg', 'png')),
    storage_key TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    file_size INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (media_id, variant, format)
);

CREATE TABLE media_links (
    media_id TEXT NOT NULL REFERENCES media_assets(media_id),
    target_type TEXT NOT NULL CHECK (target_type IN ('event', 'article')),
    target_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'primary' CHECK (role IN ('primary', 'gallery')),
    position INTEGER NOT NULL DEFAULT 0,
    caption TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (media_id, target_type, target_id)
);
CREATE INDEX idx_media_links_target ON media_links(target_type, target_id, role, position);

CREATE TABLE media_history (
    history_id INTEGER PRIMARY KEY,
    media_id TEXT NOT NULL REFERENCES media_assets(media_id),
    action TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json)),
    note TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX idx_media_history_media ON media_history(media_id, history_id);
CREATE TRIGGER media_history_no_update BEFORE UPDATE ON media_history
    BEGIN SELECT RAISE(ABORT, 'media history is append-only'); END;
CREATE TRIGGER media_history_no_delete BEFORE DELETE ON media_history
    BEGIN SELECT RAISE(ABORT, 'media history is append-only'); END;

-- Proposals (by people now, by the image-research agent later). A suggestion never makes an image usable.
CREATE TABLE media_suggestions (
    suggestion_id INTEGER PRIMARY KEY,
    media_id TEXT NOT NULL REFERENCES media_assets(media_id),
    target_type TEXT NOT NULL CHECK (target_type IN ('event', 'article')),
    target_id TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    proposed_alt TEXT NOT NULL DEFAULT '',
    confidence REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'accepted', 'dismissed')),
    decided_by TEXT,
    decided_at TEXT,
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_media_suggestions_status ON media_suggestions(status, created_at);
