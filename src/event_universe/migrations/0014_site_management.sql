-- Site Management M1: central website administration. Four new configuration kinds in the existing versioned
-- configuration (legal & compliance, advertising & affiliates, public files, SEO & metadata) and an append-only record
-- of explicit approvals. Changes to these kinds must be approved (bound to the exact revision data) before activation.
--
-- SQLite cannot change a CHECK constraint in place, so config_revisions is rebuilt: renamed, recreated with the wider
-- kind list, every row copied with its id, the old table dropped, then the index and the two protective triggers are
-- recreated exactly as in 0010. No revision is changed or lost.

ALTER TABLE config_revisions RENAME TO config_revisions_before_m1;

CREATE TABLE config_revisions (
    revision_id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL CHECK (scope = 'global' OR scope GLOB 'group:?*' OR scope GLOB 'site:?*'),
    kind TEXT NOT NULL CHECK (kind IN ('features', 'settings', 'brand', 'design', 'legal', 'ads', 'files', 'seo')),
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

INSERT INTO config_revisions(revision_id, scope, kind, version, data_json, status, note, based_on, validation_json,
                             created_by, created_at, activated_by, activated_at)
SELECT revision_id, scope, kind, version, data_json, status, note, based_on, validation_json, created_by, created_at,
       activated_by, activated_at
FROM config_revisions_before_m1 ORDER BY revision_id;

DROP TABLE config_revisions_before_m1;

CREATE UNIQUE INDEX ux_config_revisions_active ON config_revisions(scope, kind) WHERE status = 'active';
CREATE TRIGGER config_revisions_frozen BEFORE UPDATE ON config_revisions
    WHEN OLD.status != 'draft' AND (NEW.data_json != OLD.data_json OR NEW.scope != OLD.scope
        OR NEW.kind != OLD.kind OR NEW.version != OLD.version)
    BEGIN SELECT RAISE(ABORT, 'activated configuration revisions are immutable'); END;
CREATE TRIGGER config_revisions_no_delete BEFORE DELETE ON config_revisions
    BEGIN SELECT RAISE(ABORT, 'configuration history cannot be deleted'); END;

-- One explicit approval per draft, bound to the SHA-256 of its data. Approving never activates anything and never
-- states that a legal text is compliant; it records that a person reviewed the final content.
CREATE TABLE config_approvals (
    approval_id INTEGER PRIMARY KEY,
    revision_id INTEGER NOT NULL UNIQUE REFERENCES config_revisions(revision_id),
    data_sha256 TEXT NOT NULL CHECK (length(data_sha256) = 64),
    statement TEXT NOT NULL CHECK (length(statement) BETWEEN 1 AND 500),
    approved_by TEXT NOT NULL,
    approved_at TEXT NOT NULL
);
CREATE TRIGGER config_approvals_no_update BEFORE UPDATE ON config_approvals
    BEGIN SELECT RAISE(ABORT, 'approvals are append-only'); END;
CREATE TRIGGER config_approvals_no_delete BEFORE DELETE ON config_approvals
    BEGIN SELECT RAISE(ABORT, 'approvals are append-only'); END;
