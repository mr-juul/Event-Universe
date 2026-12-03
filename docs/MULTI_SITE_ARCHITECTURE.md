# Multi-site architecture

Phase 8.0 (2026-11-14). One Event Universe platform drives any number of EventXXX sites from one code base, one
central event database, one design system and one editorial strategy.

## Principles

- **One canonical event, many sites.** Events live once in `events`. A site receives an event through a row in
  `event_site_links` (calculated by `Distributor` from geography). Several sites may link the same event; no copy is
  ever made.
- **A site is data, not code.** A site is a row in `sites` (domain, name, city, coverage, status, version) plus
  versioned configuration (`config_revisions`). Adding a site never needs a deployment or new code.
- **Global first, explicit exceptions.** Code defaults → global revision → site groups (by priority) → site.
  Every override is an audited revision with an author, a note and validation.
- **No change reaches a site unchecked.** Drafts are validated against every affected site and previewed before
  activation; activation can be rolled back.

## Components

| Concern | Module | Status |
|---|---|---|
| Site registry (domain, name, city, coverage, status, version) | `sites.py`, migration 0010 | Implemented |
| Coverage (radius; polygon stored and honoured by distribution) | `coverage.py`, `distribution.py` | Implemented |
| Geographic administration (map data, overlap, coverage report, previewed changes, history, rollback) | `geography.py` | Implemented |
| Configuration (features, settings, brand, design; global/group/site; revisions) | `site_config.py` | Implemented |
| Design system (versioned shared components, brand tokens, theme CSS) | `design_system.py` | Implemented |
| Website engine (host → site → brand/features/settings → events → shared components) | `site_engine.py` | Foundation: resolution and rendering; not served publicly |
| Control Center | `web/views_platform.py`, `app.js` map | Implemented |
| Public web server per domain, caching, SEO pages, sitemaps | — | Not built (later phase; publication not approved) |

## Request flow of the future public engine

```
Host: www.eventvejle.dk
  → site_engine.host_to_domain → "eventvejle.dk"
  → sites (active)                → SiteContext
  → ConfigStore.effective_all      → brand, design version, features, settings
  → site_engine.events_for         → event_site_links ⋈ events (central DB)
  → design_system components       → HTML with the site's theme CSS (/sites/{id}/theme.css today)
```

One process can serve every domain (virtual hosting by the `Host` header behind one TLS proxy with one certificate
per domain, e.g. Caddy on-demand TLS). No per-site deployment is needed.

## Limits of the current Python architecture

- The Control Center server (`wsgiref`, loopback only) is not a public web server. A public engine needs a hardened
  WSGI server behind a proxy, response caching (or static pre-rendering) and per-domain TLS — see
  `ONLINE_ARCHITECTURE.md`.
- SQLite allows one writer at a time. Public pages are reads; pre-rendering or a read cache keeps writes off the
  request path. Many concurrent writers would need PostgreSQL.
- Polygon coverage is supported by distribution but has no editor; overlap areas are exact only for circles.

## Adding a new Event site (no code, no deployment)

1. Control Center → Sites → *Add a site*: domain, name, city, center latitude/longitude, radius; status *Inactive*.
   (CLI: `site add --domain eventaalborg.dk --name EventAalborg --city Aalborg --lat 57.0488 --lon 9.9217
   --radius-km 40 --inactive`.)
2. Geography → select the site → adjust center/radius on the map → *Preview consequences* → *Save change*.
3. Site configuration → *Brand profiles* → scope = the new site → colours, fonts, logo → draft → review validation
   (contrast) and impact → *Activate*.
4. Optional: feature flags, local settings, group membership (e.g. *jylland*), design version.
5. Sites → the site → *Brand preview* to see it rendered by the shared engine.
6. Activate the site when reviewed. Events in its area are linked immediately; none are copied.
