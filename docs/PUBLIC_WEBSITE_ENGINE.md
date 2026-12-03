# Public website engine

Phase 8.1. One Python WSGI application (`event_universe.public.app.PublicEngine`) renders every Event site from the
central database. No site has its own code, templates, database or deployment.

## Request flow

1. **Method and path**: only `GET`/`HEAD`; paths with `..`, `//`, backslashes or NUL are refused (400).
2. **Host**: validated against `^[a-z0-9.-]+(:port)?$`, lower-cased, port and `www.` removed. On the local server
   (`site serve`) the suffix `.localhost` is also removed, so `eventvejle.dk.localhost:8800` → `eventvejle.dk`.
3. **Site**: looked up in the registry. Unknown and inactive domains get the same 404 page (nothing reveals that an
   inactive site exists). Inactive sites are reachable only with a preview token (see `WEBSITE_SECURITY.md`).
4. **Configuration**: `site_engine.context_for_site` → effective brand, design version, features and settings
   (Phase 8.0 versioned configuration).
5. **Data**: `public/data.py`, always scoped by the site's active `event_site_links` (the geographic distribution),
   so radius changes in the Control Center take effect on the next request.
6. **Rendering**: shared components (`public/components.py`), shared stylesheet (`public/static/site.css`), the
   site's brand tokens (`/assets/theme.css`), SEO metadata (`public/seo.py`).
7. **Response**: per-site cache, ETag/304, gzip, cache headers, strict security headers.

The same `render()` method is used by the Control Center's Website Preview (in-process), so preview and public
output cannot diverge.

## Routes (per site)

| Path | Content | Feature flag |
|---|---|---|
| `/` | Hero with search, upcoming events, this weekend, popular categories, articles, highlights | — |
| `/events` | Listing: search, category, period, sort, pagination | `event_calendar` (+ `search`, `category_filters`) |
| `/events/{id}/{slug}` | Event detail; wrong slug → 301 | `event_details` |
| `/weekend` | This weekend | `weekend_guides` |
| `/articles`, `/articles/{id}/{slug}` | Approved, site-eligible articles | `editorial_articles` |
| `/sitemap.xml`, `/robots.txt` | Per site; robots.txt from the central rules (Site Management → Public files) | — |
| `/ads.txt` | Authorised sellers from approved partners enabled for the site, plus validated extra lines; 404 when there is none or it is switched off (Site Management M1) | — |
| `/.well-known/security.txt` | RFC 9116 file from the central configuration; 404 when not configured or expired | — |
| configured verification paths | Domain verification files (`/name.html`, `/name.txt`, optionally under `/.well-known/`), plain text only | — |
| `/privatlivspolitik`, `/cookiepolitik`, `/vilkaar`, `/affiliate-oplysning`, `/annonceoplysning`, `/redaktionel-politik`, `/om-os`, `/kontakt` | Legal and information pages generated from the active central template and the site's variables; only when enabled, approved, active and complete (otherwise 404). Linked in the footer and listed in the sitemap | — |
| `/assets/site.css`, `/assets/theme.css`, `/assets/logo.svg` | Shared CSS, brand tokens (legacy tokens for 1.x, editorial tokens for 2.x; `design_system.theme_tokens_css`), generated logo | — |
| `/_preview?token=…` | Sets a preview cookie for an inactive site | — |
| `/_design`, `/_design/tokens.css`, `/_design/editorial.css`, `/_design/styleguide.css` | Component showcase of the editorial design system (Design D1/D2): synthetic content, the site's resolved tokens (`?tokens=defaults` for the global defaults, `?accent=legacy` to preview the site's current brand colour as accent without storing it). Only on the local server (`site serve`) or with a preview token; `no-store`, `noindex`, not in the sitemap | — |

Anything else is 404. There are no administrative, API or Control Center routes.

## Publication rules (enforced in `data.py`)

- Times only when `time_precision = 'datetime'`; otherwise “Tidspunkt ikke bekræftet”.
- Addresses only for venues verified by a person or matched to the official address register.
- Ticket links only from `ticket_links` with status `verified`; prices and availability are never shown.
- Images only with human-confirmed usable rights (`image_rights`), https only, with attribution.
- Cancelled events are not listed; their detail page states “Aflyst”. Archived events are not shown.
- Articles only when centrally approved **and** eligible for the site (Phase 6 eligibility: site exceptions,
  geographic relevance, currency, restrictions). The engine never changes editorial status.

## Geographic filtering

Events reach a site only through `event_site_links` maintained by the `Distributor`. One event may be linked to
several sites; there is never a copy. Each listing shows the distance from the site centre.

## SEO and GEO

Unique titles, meta descriptions, canonical URLs (always `https://<registered domain>`, never the request Host),
Open Graph tags, `lang="da"`, semantic HTML (header/nav/main/article/footer, breadcrumbs), JSON-LD `WebSite` (with
SearchAction), `Event` (verified fields only, no offers/prices), `Article`, `BreadcrumbList`. Search result pages
are `noindex`. Sitemaps contain only the site's own URLs (active site, upcoming linked events, eligible articles).
While Shadow Mode is on, every response carries `X-Robots-Tag: noindex` and robots.txt disallows everything.

Site Management M1 (`SiteContext.legal/ads/files/seo`, read on every uncached request): the title template, site
name, front-page title and description, X account, social image (Media Engine asset, rights re-checked per request),
Organization JSON-LD, canonical host (registered domain or `www.` + it) and robots directives come from the `seo`
configuration; the defaults reproduce the output above exactly. Staging installations (`EVENT_UNIVERSE_ENV=staging`)
and sites set to noindex are never indexed (robots.txt `Disallow: /`, meta robots, `X-Robots-Tag`). The footer adds
the site's active legal and information pages and Brand & Identity (footer text, contact details, social profiles,
standard links) when configured. Ad placements are planned centrally but nothing is loaded: ad and affiliate scripts
are locked in code and the CSP still allows no third-party script or frame. Malformed configuration switches the
feature off (404 or no footer column), never breaks a page.

## Caching and performance

- In-process LRU cache (500 entries, 5 min). Key = (site id, fingerprint, path, query). The fingerprint combines
  the site record, active configuration revisions, group memberships, the site's links, events, venues, articles,
  site exceptions, ticket checks, image rights, the date and Shadow Mode. Any change by any process changes the
  key, so invalidation is automatic and a page of one site can never be served for another.
- ETag + `If-None-Match` → 304; `Cache-Control: public, max-age=60` for pages, 1 year for versioned assets,
  `no-store` for previews and errors; gzip for text responses over 1 KB.
- Indexes added in migration 0011: links by (site, active, event), events by start, ticket links by event,
  image candidates by event.
- One SQLite connection per request; the threaded server handles concurrent requests.

## Limits and future deployment

- `site serve` uses the standard-library threaded server bound to loopback, as the Control Center. Online, run
  the same `PublicEngine` behind Caddy (TLS per domain, HSTS) with a hardened WSGI server, e.g. `waitress`
  (needs approval as the first external dependency), or keep the loopback server behind the proxy for low traffic.
- With several processes each has its own cache; correctness is unaffected (fingerprints), only hit rates.
- Static pre-rendering to a CDN is possible later (same `render()` call per URL).
- See `ONLINE_ARCHITECTURE.md` for hosting.
