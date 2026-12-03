-- Phase 8.0: multi-site platform. Site identity, groups, versioned configuration (features, settings, brand,
-- design) with global/group/site scopes, and an append-only history of geographic coverage changes.

ALTER TABLE sites ADD COLUMN name TEXT NOT NULL DEFAULT '';
ALTER TABLE sites ADD COLUMN city TEXT NOT NULL DEFAULT '';
-- Radius (center + radius_km) is the default coverage; a polygon may be stored for future use.
ALTER TABLE sites ADD COLUMN coverage_json TEXT NOT NULL DEFAULT '{"type": "radius"}' CHECK (json_valid(coverage_json));
UPDATE sites SET name = domain WHERE name = '';
UPDATE sites SET name = 'EventCPH', city = 'København' WHERE domain = 'eventcph.dk';

CREATE TABLE site_groups (
    group_id TEXT PRIMARY KEY CHECK (group_id GLOB '[a-z0-9]*' AND length(group_id) <= 40),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 100,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE site_group_members (
    group_id TEXT NOT NULL REFERENCES site_groups(group_id),
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (group_id, site_id)
);

-- Every configuration change is a new revision. Only drafts can be edited; activation supersedes the previous
-- active revision of the same scope and kind; rollback activates a copy of an older revision as a new version.
CREATE TABLE config_revisions (
    revision_id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL CHECK (scope = 'global' OR scope GLOB 'group:?*' OR scope GLOB 'site:?*'),
    kind TEXT NOT NULL CHECK (kind IN ('features', 'settings', 'brand', 'design')),
    version INTEGER NOT NULL CHECK (version > 0),
    data_json TEXT NOT NULL CHECK (json_valid(data_json)),
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'superseded', 'discarded')),
    note TEXT NOT NULL DEFAULT '',
    based_on INTEGER REFERENCES config_revisions(revision_id),
    validation_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(validation_json)),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    activated_by TEXT,
    activated_at TEXT,
    UNIQUE (scope, kind, version)
);
CREATE UNIQUE INDEX ux_config_revisions_active ON config_revisions(scope, kind) WHERE status = 'active';
CREATE TRIGGER config_revisions_frozen BEFORE UPDATE ON config_revisions
    WHEN OLD.status != 'draft' AND (NEW.data_json != OLD.data_json OR NEW.scope != OLD.scope
        OR NEW.kind != OLD.kind OR NEW.version != OLD.version)
    BEGIN SELECT RAISE(ABORT, 'activated configuration revisions are immutable'); END;
CREATE TRIGGER config_revisions_no_delete BEFORE DELETE ON config_revisions
    BEGIN SELECT RAISE(ABORT, 'configuration history cannot be deleted'); END;

-- EventCPH's brand, taken read-only from the production EventCPH stylesheet (styles.css :root variables).
INSERT INTO config_revisions(scope, kind, version, data_json, status, note, created_by, created_at, activated_by,
    activated_at)
SELECT 'site:' || site_id, 'brand', 1,
    '{"name": "EventCPH", "logo_text": "EventCPH", "logo_url": "",
      "colors": {"primary": "#234fdb", "secondary": "#d9ff67", "background": "#f4f6f3", "surface": "#e7ece9",
                 "text": "#152b36", "muted": "#4e6067", "border": "#bbc7c8"},
      "typography": {"body": "system", "heading": "system", "scale": 1.0},
      "image_style": "natural", "variant": "default"}',
    'active', 'Migrated from the EventCPH stylesheet', 'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'),
    'migration', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')
FROM sites WHERE domain = 'eventcph.dk';

CREATE TABLE site_geography_history (
    history_id INTEGER PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(site_id),
    action TEXT NOT NULL CHECK (action IN ('change', 'rollback')),
    rollback_of INTEGER REFERENCES site_geography_history(history_id),
    site_version_before INTEGER NOT NULL,
    site_version_after INTEGER NOT NULL,
    old_latitude REAL NOT NULL,
    old_longitude REAL NOT NULL,
    old_radius_km REAL NOT NULL,
    old_coverage_json TEXT NOT NULL CHECK (json_valid(old_coverage_json)),
    new_latitude REAL NOT NULL,
    new_longitude REAL NOT NULL,
    new_radius_km REAL NOT NULL,
    new_coverage_json TEXT NOT NULL CHECK (json_valid(new_coverage_json)),
    linked_before INTEGER NOT NULL,
    linked_after INTEGER NOT NULL,
    entered INTEGER NOT NULL,
    left_count INTEGER NOT NULL,
    result TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL,
    changed_at TEXT NOT NULL
);
CREATE INDEX idx_site_geography_history_site ON site_geography_history(site_id, history_id);
CREATE TRIGGER site_geography_history_no_update BEFORE UPDATE ON site_geography_history
    BEGIN SELECT RAISE(ABORT, 'geographic history is append-only'); END;
CREATE TRIGGER site_geography_history_no_delete BEFORE DELETE ON site_geography_history
    BEGIN SELECT RAISE(ABORT, 'geographic history is append-only'); END;
