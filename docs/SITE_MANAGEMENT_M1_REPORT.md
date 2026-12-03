# Site Management M1 report — Centralized website administration

Everything the websites share (legal pages, advertising and affiliate partners, public files, SEO metadata, brand
identity) is now administered centrally in the Control Center, on top of the existing versioned site configuration.
No website has its own files or settings; the one public website engine reads the active configuration on every
(uncached) request. Nothing was deployed, activated on a real installation, or published. The real database was not
opened.

## 0. Starting point and baseline

* Parallel work: Phase 8.6 finished on 15-11 17:08 (report, 26 tests); Design D2.1 and both owner revisions finished
  15-11 20:07. No source file changed between then and the start of M1 (checked by modification time), so no other
  track was active. `site_config.py`, `web/app.py` and `docs/ADR.md` were changed in M1 (documented below);
  `capacity.py` was not.
* **Actual test baseline: 612 tests, all OK** (measured 16-11 at the start of M1 with `var/run_tests.py`, i.e. with
  `EVENT_UNIVERSE_PROTECTED_DB` set to the real database). The different figures in earlier reports are snapshots of
  the same, growing suite:

| Report | Figure | What it counted |
|---|---|---|
| Phase 8.6 (before) | 483 | suite before 8.6 |
| Phase 8.6 / Design D1 | 541 | 483 + 26 (8.6) + 32 (D1, run in the same period) |
| Design D2 | 571 | + 30 (D2) |
| Design D2.1 | 602 → 606 → 612 | + 31, + 4 (revision 1), + 6 (revision 2) = 41 D2.1 tests |
| **M1 baseline** | **612** | measured, protected DB |
| **After M1** | **642** | + 30 (`tests/test_site_management_m1.py`) |

## 1. Existing architecture reused

| Existing part | Used for |
|---|---|
| Site Registry (`sites.py`) | every site, its domain, name and city (legal variables `site_name`, `domain`, `city`) |
| Versioned site configuration (`site_config.ConfigStore`) | all new settings: scopes global → groups → site, drafts, validation of the revision and of the merged result for every affected site, impact preview, no-lost-update check, rollback, immutable and undeletable history, `audit_log` |
| Brand profiles (`brand` kind, `design_system.validate_brand`) | Brand & Identity as `brand.identity`; colours, fonts and D1 tokens unchanged |
| Website rendering engine (`public/app.py`, `pages.py`, `components.py`, `seo.py`) | legal and information pages, ads.txt, security.txt, verification files, robots.txt, sitemap, SEO metadata and footer — server-rendered, same `render()` as the Website Preview |
| Page cache fingerprint (`public/cache.py`) | unchanged: it already includes every active configuration revision, so any activation refreshes the pages |
| Media Engine (`media/public.py`, rights checks) | the SEO social image is a Media Engine asset, re-checked for rights on every request |
| Website Preview (`web/views_website.py`) | in-process rendering and the SEO check reused by the dashboard; its configuration check now covers all kinds |
| Control Center (`web/`: router, roles, CSRF, `ui.py`, revision page) | the Site Management area; drafts are reviewed, approved and activated on the existing revision page |
| D2.1 ad architecture (`public/editorial.AD_FORMATS`) | the formats of ad placements |
| Readiness pattern (Phase 8.6: "ready" only with evidence) | dashboard status |

## 2. New modules

| Module | Purpose |
|---|---|
| `site_management/__init__.py` | the four kinds, defaults, validation dispatch, cross-kind legal warnings, secret detection, fail-safe shaping of active data |
| `site_management/common.py` | shared validation (text, addresses, domains) and credential detection |
| `site_management/legal.py` | page types, variables, template/page validation, version rule, final document per site, rendering, template usage |
| `site_management/advertising.py` | partner database, assignments, placements, ads.txt records, placement plan, runtime lock |
| `site_management/public_files.py` | robots.txt, ads.txt, verification files, security.txt |
| `site_management/seo.py` | SEO defaults (= existing output), validation, title/site name/canonical host/robots helpers |
| `site_management/identity.py` | Brand & Identity validation and footer/social helpers |
| `site_management/status.py` | per-site status with evidence; open changes |
| `web/views_management.py` | the Control Center area (7 pages, 5 draft forms, legal preview) |
| `migrations/0014_site_management.sql` | wider kind list for `config_revisions`; `config_approvals` |

## 3. New and changed files

New: the ten files above, `tests/test_site_management_m1.py`, this report, `var/site_management_m1/build_demo.py`
(demo builder; its database, media, password file and screenshots are in `var/`, which is not versioned).

Changed:

| File | Change |
|---|---|
| `site_config.py` | `CORE_KINDS`/`KINDS` (unchanged generic page) and `ALL_KINDS`; `effective_managed`, `site_checks`, per-site validation of the new kinds incl. warnings, legal version rule, cross-kind warnings for settings/ads changes; `approve`, `approval`, `approved`, `pending`; activation refuses unapproved Site Management drafts; rollback/clear only draft for them; credentials refused before storage; group membership validates all kinds |
| `design_system.py` | brand field `identity` (validated by `site_management.identity`) |
| `site_engine.py` | `SiteContext` carries `legal`, `ads`, `files`, `seo` (shaped fail-safe) and the resolved social image |
| `public/app.py` | routes `/ads.txt`, `/.well-known/security.txt`, verification files, 8 information pages (fail-safe); robots.txt from central rules; staging and noindex sites never indexed (`X-Robots-Tag`); title template, site name, canonical host, default description, X account, social image, Organization data; sitemap with information pages on the canonical host |
| `public/pages.py` | structured data on the canonical host; `info_page` |
| `public/seo.py` | `head(robots=, twitter_site=)`, `organization_schema` (defaults unchanged) |
| `public/components.py`, `public/static/site.css` | footer: Information column, footer text, phone, address, social profiles — only when configured |
| `media/public.py` | `site_image`; the configured social image may be served for its site |
| `web/app.py`, `web/ui.py` | 13 routes; navigation group *SITE MANAGEMENT* |
| `web/views_platform.py` | revision page: approval card and action, per-site preview of drafts, readable impact values, kind labels; the brand form keeps a scope's identity; rollback message for drafted rollbacks |
| `web/views_website.py` | configuration check over all kinds; canonical check accepts `www.` |
| `docs/SITE_CONFIGURATION_MODEL.md`, `docs/PUBLIC_WEBSITE_ENGINE.md`, `docs/WEBSITE_SECURITY.md`, `docs/ADR.md` (ADR-0094–0097) | documentation |

Existing tests: none changed.

## 4. Configuration model

Precedence as before: code default ← global ← site groups (priority, then id) ← site. Each value shows where it is
set. Dictionaries merge per key (per partner, placement, template, robots rule, file); a template or a list is
replaced as a whole. An explicit lower-scope value is never overwritten by a wider change — the impact preview lists
exactly which sites and keys change (tested: a global title change leaves a site's own title untouched).

| Kind | Content |
|---|---|
| `legal` | `variables` (company name, CVR, address, data controller, controller e-mail), `consent` (solution, TCF v2.2, Google-certified, documentation), `templates` per page (version, title, sections), `pages` per page (enabled, extra sections, local overrides) |
| `ads` | `partners` (name, category, status, seller domain/name, publisher id, relationship, certification id, public identifiers, domain requirements, documentation, notes), `assignments` per partner (enabled, ads.txt, site-specific publisher id), `placements` (page type, position, format, partner, active, priority, devices, label) |
| `files` | `robots.rules` (path → disallow/allow/none), `ads_txt` (enabled, extra lines, contact), `verification` (path → content, purpose), `security_txt` |
| `seo` | site name, title template, front-page title, default description, social image, X account, `robots`, `canonical.host`, `structured_data.organization`, `sitemap.info_pages` |
| `brand.identity` | short description, footer text, social profiles, standard links, phone, postal address |

Every change: **versioning** (revision per scope and kind), **preview** (per-site legal pages and generated files on
the revision page), **validation** (revision + merged result per affected site), **audit log** (draft, approve,
activate, discard), **rollback** (copy of an earlier version as a new draft), **impact preview**. Site Management
kinds additionally need **approval** (ADR-0095). Concurrent drafts cannot overwrite each other (activation checks the
revision a draft was based on).

## 5. Dashboard (Control Center → Site Management)

| Page | Functions |
|---|---|
| Status by site | matrix site × item with state, detail and evidence: 8 legal/information pages, consent solution, advertising partners, ad loading (locked), ads.txt, security.txt, robots.txt, SEO (render check), contact details; open drafts with validation and approval state |
| Legal & Compliance | pages per site with preview links; template versions in use (version, scope, sites); variables per site; editors for variables and consent, a template (text format `## Heading` + paragraphs/lists; outline headings as a start), page settings (enabled, site-specific sections, local overrides) |
| Advertising & Affiliates | partner database; partners per site; active placements per page type with sizes; ad-loading gate with reasons; editors for partners (presets fill only public identity), assignments and placements |
| Public files | the exact files each domain serves (rendered in-process), ads.txt records left out and why, sitemap summary, version history; editors for robots rules, ads.txt, verification files, security.txt |
| SEO & metadata | effective settings with sources; metadata check of every front page; editor |
| Brand & identity | identity per site (logo, description, contact, social, links, footer text); editor (keeps colours and tokens) |
| Changes & publishing | the six-step flow, open drafts (validation, approval), approvals, recent revisions |

Edits accumulate: a new form submission for the same scope and kind builds on the open draft and replaces it. Status
"Ready" requires evidence (approval records of the active revisions, complete data, a passing render check) and never
means legal compliance; it is stated on the page.

## 6. Legal & Compliance

* Pages: privacy policy, cookie policy, terms and conditions, affiliate disclosure, advertising disclosure,
  editorial policy, about us, contact (Danish paths, e.g. `/privatlivspolitik`).
* Variables: `site_name`, `domain`, `site_url`, `city` (registry), `contact_email` (Local settings), company and
  controller fields (legal variables), `consent_solution`, `ad_partners`, `affiliate_partners` (approved partners
  enabled for the site). Unknown variables are errors.
* Required per page (validation error when missing for an affected site): privacy — company name, address,
  controller name and e-mail; cookies — consent solution; terms — company name; affiliate/advertising disclosure —
  the partners; contact — contact e-mail. A settings or advertising change that would leave an enabled page incomplete
  is a warning; the page is then withheld (404), never shown incomplete.
* No legal text is built in (ADR-0096); outlines contain headings only and fail validation until written. A
  template's text cannot change under the same version. Template usage: which sites use which version, and where it
  is set.
* Preview: the final page per site, also with a draft applied. Approval: explicit, with the statement that it does
  not declare compliance. Activation: separate. Nothing claims a page is compliant.

## 7. Advertising & Affiliates

* Central partner database with Google AdSense, Tradedoubler and Stay22 presets (public identity only; ids are always
  entered by the owner), categories advertising/affiliate, statuses proposed/approved/suspended/retired, seller data
  validated (domain, relationship, certification id, AdSense `pub-` + 16 digits).
* Assignments per site (or group) with site-specific publisher id and ads.txt switch; only approved partners count.
* Placements per page type (front page, listing, event, article) at the positions of the D2.1 plan, formats from
  `AD_FORMATS`, priority, devices, label that must start with "Annonce".
* **Locked**: no ad or affiliate script, iframe or pixel is rendered on any page, whatever the configuration
  (`RUNTIME_LOCKED`, CSP unchanged; tested). The gate lists what is missing (certified consent solution, CSP, approved
  partners).

## 8. Public Files

* **ads.txt** per domain from approved, enabled partners with seller data (`domain, id, DIRECT|RESELLER, cert id`),
  plus validated global/local extra lines and `contact=`; 404 when there is no record or it is off; the dashboard shows
  the exact file and what was left out; versions in the configuration history.
* **robots.txt** from central rules with site overrides; with the default rules the output is byte-identical to the
  previous file (tested). `/_preview` is always disallowed. Shadow Mode, preview, staging installations and noindex
  sites disallow everything.
* **Sitemap**: the existing generator, site's own domain (or `www.` when configured), plus active information pages.
* **Domain verification files** (`.html`/`.txt`, optionally under `/.well-known/`, plain text) and **security.txt**
  (RFC 9116: contacts, expiry ≤ 1 year, languages, policy, canonical; not served when expired).

## 9. SEO & Metadata

Title template (`{title}`, `{site}`), site name, front-page title, default description, social image (Media Engine,
rights re-checked), X account, robots directives (index/follow), canonical host (registered domain or `www.`),
Organization structured data (from Brand & Identity and the contact e-mail), information pages in the sitemap. The
defaults reproduce the previous metadata exactly (all existing SEO tests pass unchanged).

## 10. Website Engine integration

`context_for_site` loads the four kinds with the rest of the configuration (shaped by `site_management.safe`, so
malformed data switches a feature off). Legal pages come from the active template and the site's variables; ads.txt
from the partner configuration; footer links from legal pages and Brand & Identity; SEO from the `seo` kind; contact
details from Local settings and Brand & Identity; ad placements are read for the plan but never rendered. Public pages
remain server-rendered; no Node.js, npm, framework or runtime dependency was added.

## 11. Database migrations (test environment only)

`0014_site_management.sql`: renames `config_revisions`, recreates it with the kinds `legal`, `ads`, `files`, `seo`
added to the CHECK, copies every row with its id, drops the old table and recreates the unique active index and both
protective triggers; creates `config_approvals` (append-only triggers). Tested on isolated databases: rows identical
before and after, foreign-key and integrity checks clean, triggers and unique index effective, new kinds accepted,
unknown kinds refused, approvals immutable.

**Not applied to the real database.** Important for the owner: in the local profile the CLI applies pending
migrations automatically (after a `pre-migration` backup) on the next command against a database. The first
`web serve`, `site serve` or other command against `var/event_universe.sqlite3` with this code will therefore apply
0014 to it. To decide that deliberately: run `python -m event_universe migrate apply` (backup first), or set
`EVENT_UNIVERSE_AUTO_MIGRATE=0` until then (commands then refuse to run against the pending schema). The servers that
were already running during M1 still execute the previous code in memory; restart them only after that decision.

*Update, Phase 9.0:* `EVENT_UNIVERSE_AUTO_MIGRATE=0` is now set for the owner's Windows user, the scheduled-task
launcher forces it, and `init` no longer upgrades an existing database. 0014 is still pending; the procedure for
applying it is in `SETUP.md` § 4.

## 12. Test results

| Run | Result |
|---|---|
| Baseline before M1 (protected DB) | 612 OK (158 s) |
| `tests/test_site_management_m1.py` | 30 OK |
| Full suite after M1 (protected DB) | **642 OK** (461 s) |

Run time: the final runs took longer because the machine was busy (79 % CPU without any test running). Profiling the
heaviest module (`test_phase8_5`, load tests) showed 2.1 of 155 s in site configuration code, almost all of it the
pre-existing `ConfigStore.effective`; the new Site Management code took under 0.1 s. M1 adds no measurable cost.

New tests (all offline, temporary databases): migration 0014 (rows, triggers, approvals append-only); global/group/
site precedence and sources; a global change never overwrites a local override (impact + rendered output);
concurrent drafts; approval (explicit, bound to data, refuses invalid drafts, not for core kinds, audited); version
history and rollback through approval; unknown and malformed configuration fails safely (pages render, features off);
credentials refused before storage and absent from the audit log; legal templates per site with local sections and
overrides; missing required information and unknown variables; no built-in legal text; template version rule and
usage; settings change → warning → page withheld → status error; escaping; partner validation; ads.txt per domain,
extra lines, switch-off; no ad markup or third-party CSP on any page; robots default identical, central rules and
overrides, `/_preview` mandatory; staging and noindex sites; verification files and security.txt (incl. reserved
paths and markup refused); sitemap with information pages on the canonical host; SEO defaults unchanged; central SEO
settings; social image only with approved media rights (served, then withdrawn); brand identity in the footer and its
validation; dashboard status with evidence and pending changes; Control Center access control (viewer reads, viewer
and editor cannot draft), the full edit → validate → preview → approve → activate → rollback flow through the forms,
the brand form keeping identity and the identity form keeping colours, a credential typed into a form refused.

Demonstration (isolated): `var/site_management_m1/build_demo.py` builds a synthetic database (3 sites, 1 group, 20
fictitious events, synthetic legal texts marked "[SYNTETISK DEMOTEKST – ikke juridisk gennemgået]", fake partner ids)
entirely through the workflow, leaving one approved pending draft and one invalid draft. A temporary Control Center
and public engine on loopback ports 8821/8822 against that database were used for the screenshots in
`var/site_management_m1/screenshots/` (overview, legal, advertising, files, SEO, identity, changes, approved draft,
invalid draft, legal preview with a draft, public privacy pages, footer); both were stopped afterwards. All pages
rendered without horizontal overflow; the served files were checked per domain.

## 13. Known limitations

* An administrator may approve their own draft (no four-eyes rule or separate legal-approver role yet).
* Brand & Identity changes use the brand kind's existing flow (validation and impact, no separate approval step).
* Legal text is plain text (paragraphs and lists); no links or rich formatting; outlines are headings only.
* Template versions are labels per scope (shown with their scope); there is no global version registry.
* ads.txt is built from configured seller data only; it is not checked against partners' `sellers.json`; no
  `app-ads.txt`.
* Ad placements are configuration only: nothing is rendered in design 1.0 or 2.0 pages until ads are unlocked.
* Verification files are limited to plain-text `.html`/`.txt` (no XML files such as `BingSiteAuth.xml`).
* A `www.` canonical host needs the server and TLS to answer on `www.` (shown as a warning).
* The social image must be a Media Engine asset; the logo is still the brand's `logo_url` (existing behaviour).
* The status page renders every front page for the SEO check; with many sites this becomes slow (no caching yet).
* Changes to a site's name or domain in the registry are not cross-checked against legal pages (they re-render).
* The consent solution is documentation only; no consent platform is integrated.
* Site Management has no CLI; forms edit one part (one partner, placement or file) per submission.
* The real database still has schema 0013 (see § 11).

## 14. Proposed next phase (not started)

1. Owner decisions: legal texts written or reviewed by counsel; choice of a Google-certified consent platform (TCF
   v2.2); real partner and publisher ids; when to apply migration 0014 to the real database.
2. Four-eyes approval and a legal-approver role.
3. Consent-gated ad loading behind an owner decision: CSP for the chosen partners, the D2.1 `ad_slot` rendered from
   the central placements in design 2.0 pages, labelled "Annonce".
4. `sellers.json` check and `app-ads.txt`; expiry reminders for security.txt through the Phase 8.6 alerts.
5. A "new website" wizard that creates a site from group defaults with a readiness checklist.
6. Status caching; publication of public files to the chosen hosting/CDN once hosting is decided.

## Confirmations

| Item | Status |
|---|---|
| Real database unchanged | Yes — never opened by SQLite (every test and helper ran with `EVENT_UNIVERSE_PROTECTED_DB`; the demo database was built from scratch); `event_universe.sqlite3`, `-wal` and `-shm` byte-identical to the Phase 8.4 fingerprint (size, mtime, SHA-256 checked at the end) |
| Scheduler Disabled | Yes — Windows task `EventUniverse-Scheduler`: Disabled (checked at the end) |
| OpenAI locked | Yes — no provider or agent code changed; no AI request in any test or demo; the lock state lives in the unchanged real database |
| Shadow Mode ON | Yes — `Settings.from_env().shadow_mode` = True; robots.txt and `noindex` behaviour unchanged |
| No ads activated | Yes — no ad or affiliate script, iframe or pixel can be rendered (`RUNTIME_LOCKED`, CSP unchanged, tested); no partner contacted |
| No legal changes published | Yes — legal configuration exists only in temporary test databases and the isolated demo database; nothing deployed |
| No external actions | Yes — no deployment, Git, e-mail, webhook, ad network, partner or network call; temporary servers on loopback only (8821/8822), stopped; the owner's servers (8767, 8800, 8801) were not touched |

M2 has not been started.
