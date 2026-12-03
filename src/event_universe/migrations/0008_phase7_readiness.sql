-- Phase 7.0: decision provenance and site-exception API rate limiting.

-- recorded: written when the decision was made; backfilled: copied from audit_log in 0007 without reasons;
-- reconstructed: reasons added later from stored evidence; legacy_missing: evidence insufficient, reasons unknown.
ALTER TABLE editorial_decisions ADD COLUMN provenance TEXT NOT NULL DEFAULT 'recorded'
    CHECK (provenance IN ('recorded', 'backfilled', 'reconstructed', 'legacy_missing'));
UPDATE editorial_decisions SET provenance = 'backfilled' WHERE note LIKE 'reconstructed from the audit log%';

-- One row per API request (authenticated per site, or refused per client address). Used only for rate limits.
CREATE TABLE site_api_requests (
    request_id INTEGER PRIMARY KEY,
    site_id TEXT REFERENCES sites(site_id),
    client TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('accepted', 'invalid', 'unauthorized', 'forbidden', 'limited')),
    requested_at TEXT NOT NULL
);
CREATE INDEX idx_site_api_requests_site ON site_api_requests(site_id, requested_at);
CREATE INDEX idx_site_api_requests_client ON site_api_requests(client, outcome, requested_at);
