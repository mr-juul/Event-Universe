# Website security

| Threat | Control |
|---|---|
| Host header injection / spoofing | Host validated by pattern; only registered domains render; canonical, OG and sitemap URLs use the registered domain, never the Host header |
| Unknown or inactive domain | Identical generic 404; no list of sites (the development index exists only on the local `site serve` engine for `localhost`) |
| Style guide (`/_design`, Design D1) | Answers only on the local `site serve` engine or with a valid preview token; elsewhere the generic 404. Synthetic content only (no database content), `no-store`, `noindex`, not in the sitemap, same CSP (no scripts, no inline styles, images as `data:` SVG) |
| Access to inactive sites | Preview tokens: 32-byte random, SHA-256 digest stored, bound to one site, 60 minutes, revocable, created only by Control Center admins (audited); cookie `HttpOnly; SameSite=Lax` (+`Secure` online); preview responses `no-store` + `noindex` and never cached |
| XSS | Every value HTML-escaped; JSON-LD escapes `<`, `>`, `&`; external links only `https://` (official, ticket, image); no inline scripts or styles; CSP `default-src 'none'; style-src 'self'; img-src 'self' https: data:` (no scripts at all) |
| Clickjacking | `frame-ancestors 'none'`, `X-Frame-Options: DENY` |
| Path traversal / odd paths | `..`, `//`, `\`, NUL refused; route segments limited to `[A-Za-z0-9-]` |
| Methods | GET and HEAD; POST only to `/kontakt` on sites with the contact form switched on (405 otherwise) |
| Contact form (go live) | Max 20 kB, urlencoded only, cross-origin `Origin` refused, hidden trap field, 5 messages per address per hour and 200 per site per day, length limits per field; stored locally only (Control Center inbox), handled messages deleted after 183 days by the scheduler |
| Admin exposure | Separate application and server from the Control Center; no shared routes, sessions or cookies |
| Cross-site leakage | Every query scoped by site id; cache keys start with the site id (tested with concurrent requests) |
| Error leakage | Exceptions logged server-side; visitors get a generic 500 with `no-store` |
| Log leakage | The local server logs paths without query strings (preview tokens, searches) |
| Privacy | No cookies except the preview cookie; no analytics; images loaded with `referrerpolicy=no-referrer` |
| Indexing during Shadow Mode | `X-Robots-Tag: noindex`, `<meta name="robots" content="noindex">`, robots.txt `Disallow: /` — except a site the owner has put live (Local settings `public_status = live`, set by the go-live guide); Shadow Mode still keeps the agents' external actions off |
| Indexing of staging, preview and noindex sites (M1) | The same three controls on staging installations, preview responses and sites set to noindex in SEO & Metadata; `/_preview` is always disallowed in robots.txt and cannot be allowed by configuration |
| Credentials in site configuration (M1) | Refused before storage (key names like `api_key`, `token`, `secret`, `password`; known key formats); audit entries record scope, kind and version only, never data |
| Ad scripts (go live) | Only Google AdSense, only on a live site with an approved partner, a publisher id and a documented Google-certified TCF v2.2 consent solution (`advertising.runtime`). Only those pages (front page, calendar, articles, privacy and cookie pages) get the wider ad CSP (`script-src`/`frame-src https:`) and `Cross-Origin-Opener-Policy: same-origin-allow-popups`; every other site and page keeps the strict policy without scripts. Slots are always labelled "Annonce" |
| Verification files (M1) | Exact configured paths only, reserved names refused, plain text without markup characters, so a file can never carry script into the site's origin |

Headers on every response: CSP, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-
origin`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, and HSTS when the profile uses Secure cookies.

The Control Center keeps its own authentication, CSRF tokens, Origin checks and roles. Website Preview pages are
Control Center pages (viewer to read, admin to create/revoke preview links).
