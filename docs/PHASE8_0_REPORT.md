# Phase 8.0 report — multi-site platform and geographic Control Center

Date: 2026-11-14. Stopped after Phase 8.0: no deployment, no OpenAI, no publication, no external changes.

## Implemented
- **Site registry** extended (migration 0010): name, city, coverage (radius; polygon stored), groups. Existing site
  migrated without loss (eventcph.dk → EventCPH, København; radius, links and version unchanged).
- **Versioned configuration** (`site_config.py`): features, local settings, brand, design version for global, group
  and site scopes; drafts, validation against every affected site, impact preview, activation with optimistic
  locking, immutable history, rollback, audit. Features needing third-party services or personal data are blocked.
- **Design system** (`design_system.py`): versioned shared components (1.0 stable, 1.1 preview), brand tokens, scoped
  theme CSS, WCAG contrast checks, system fonts only. EventCPH brand migrated read-only from its stylesheet.
- **Website engine foundation** (`site_engine.py`): host → site → configuration → linked events → shared
  components. Used by the Control Center brand preview; not served publicly.
- **Geography** (`geography.py`, `coverage.py`): map data, overlap analysis (lens areas, shared events), coverage
  report and gaps, previewed changes mirroring the distributor, version-checked saves, append-only history,
  rollback. Distribution honours polygons.
- **Control Center**: Sites overview and detail, Geographic dashboard (interactive map with drag-to-edit centre and
  radius and live preview, server-rendered fallback), preview/save/cancel, history and restore, overlap and coverage
  cards; Site configuration (feature matrix, settings, brand profiles, design versions, groups, version history,
  revision detail with validation and impact); brand preview and theme CSS. Viewer reads; admin changes; CSRF and
  audit on every change. Navigation: Platform → Geography, Site configuration.
- **CLI**: `site add --name --city`, `site preview`, `site update` (recorded in the history), `site config`,
  `site overlaps`.

## Architecture design only
- Public multi-domain web serving, caching, sitemaps, SEO pages (`MULTI_SITE_ARCHITECTURE.md`).
- Polygon editor and boundary imports; base-map tiles.

## Missing / limitations
- No public frontend; no base map (needs approval); no polygon editor; overlap area exact for circles only;
  favourites, recommendations, newsletters and map view blocked pending approval.

## External dependencies
None added. Optional later (approval): a tile provider or self-hosted tiles; a map library; a boundary dataset.

## Decisions for the owner
1. Base map: none / OpenStreetMap tiles / self-hosted tiles (data processing and attribution in
   `GEOGRAPHIC_CONTROL_CENTER.md`).
2. Which new sites to create, with centres and radii (none were added to the real database).
3. Brand profiles for new sites; whether design 1.1 should become the global default.
4. Whether features needing personal data or third-party services may ever be enabled.
5. Group structure (e.g. regions) and priorities.

## Verification
- Tests: 26 new (`tests/test_phase8_0.py`); **full suite 362 OK** (336 before). Phase 7.2 tests were made
  independent of the migration count (no assertion weakened).
- Database: verified backup before the change (`event_universe-20261114-082042-before_phase8_0.sqlite3`) and
  automatic pre-migration backup; `integrity_check` ok; foreign keys ok; schema 0001–0010.
- Scheduler: task disabled during the work, re-enabled, one run at 08:38 with result 0; heartbeat fresh; health ok.
- Shadow Mode on; live external actions 0. OpenAI locked: `agent_calls` 0, all roles deterministic, `ai_requests` 0.
- No external changes: EventCPH only read (its `styles.css` colours); no Git, Node, deployment or paid service.
- Demo: a separate database `var/demo_phase8.sqlite3` (copy of a backup + 5 demo sites, demo admin) was used to
  exercise the dashboard in a local browser: EventVejle 40 → 55 km showed +1 event, 1 venue, larger overlaps with
  Aarhus and Odense, was saved and recorded in the history. The real database has no demo sites.

## ADRs
ADR-0061 to ADR-0065.
