# Phase 8.1 report — public website engine

Date: 2026-11-14. Stopped after Phase 8.1: no deployment, publication, AI activation or external changes.

## Implemented
- **Public website engine** (`src/event_universe/public/`): one WSGI application for every domain — Host
  validation, registry lookup, active check (inactive = unknown), effective brand/design/features/settings,
  site-scoped data, shared components, SEO, per-site cache, gzip, ETags, strict security headers.
- **Pages**: front page (hero with search, upcoming, this weekend, popular categories, articles, highlights,
  footer), event listing (search, category, period, sort, pagination, distance), event detail (verified facts only,
  related events), weekend page, article listing and article (approved + site-eligible only, sources, related
  events), sitemap.xml, robots.txt, generated logo, 404/500 pages.
- **Shared design**: `site.css` (tokens only, responsive, accessible, image fallbacks), components with design
  versions (event card 1.0/1.1), brand-driven variants and image styles; system fonts only; no JavaScript.
- **Preview**: `site serve` (loopback, `*.localhost` host routing, development index), preview tokens for inactive
  sites (migration 0011), Control Center → Website preview (status per site, brand/design/features, links, SEO
  check rendered in-process by the same engine, admin-only preview links). The Phase 8.0 site preview now uses it.
- **Demo database**: `site demo-db` → `var/demo_sites.sqlite3` with EventCPH (real data and configuration),
  EventVejle and EventAarhus (own brands, 16 marked fixture events, one demo guide).

## Missing / design only
- Production serving (hardened WSGI server + TLS proxy per domain), CDN/static pre-rendering, analytics.
- Images: none of the real images has confirmed rights yet, so all real cards use the designed fallback.
- Ticket links: none verified yet, so none are shown. Addresses: no venue verified yet, so only venue and city.
- English locale, newsletter, favourites, map view (blocked pending approval), event-level OG images.

## Verification
- Tests: **381 OK** (362 before; 19 new in `tests/test_phase8_1.py`), none removed or weakened.
- Database: backup `event_universe-20261114-084702-before_phase8_1.sqlite3` plus the automatic pre-migration copy;
  migration 0011 applied; integrity ok; foreign keys ok.
- Real database: only eventcph.dk; no demo sources, events or articles; 0 preview tokens.
- Scheduler: disabled during the work, re-enabled; run 09:03 result 0; health ok.
- Shadow Mode on (pages `noindex`, robots.txt `Disallow: /`); live external actions 0.
- OpenAI locked: `agent_calls` 0, all roles deterministic, `ai_requests` 0.
- No external actions; EventCPH production files only read in Phase 8.0 (brand colours).

## Start locally
See `WEBSITE_PREVIEW_GUIDE.md`. Real: `python -m event_universe site serve --port 8800` →
`http://eventcph.dk.localhost:8800/`. Demo: `site demo-db --replace`, then with
`EVENT_UNIVERSE_DB=var\demo_sites.sqlite3` `site serve --port 8801` → `http://eventcph.dk.localhost:8801/`,
`http://eventvejle.dk.localhost:8801/`, `http://eventaarhus.dk.localhost:8801/`.

## Online deployment needs
Hosting decision (`ONLINE_ARCHITECTURE.md`), domains pointing to the server, TLS for each domain (Caddy on-demand or
listed certificates), a production WSGI server choice, Shadow Mode off per site only after approval, and the
`www.`/apex redirect policy. No code change per site.

## Decisions for the owner
1. Production WSGI server (`waitress` as first dependency, or stdlib server behind Caddy).
2. When and how Shadow Mode may be lifted for public indexing.
3. Image-rights workflow priority (pages look better with approved images).
4. Ticket-link verification priority.
5. Whether "Redaktionelt godkendt" should become a real publication date once publishing is approved.

ADRs: ADR-0066 to ADR-0070. Documents: `PUBLIC_WEBSITE_ENGINE.md`, `WEBSITE_COMPONENTS.md`, `WEBSITE_SECURITY.md`,
`WEBSITE_PREVIEW_GUIDE.md`.
