# Site configuration model

## Site record (`sites`)

| Field | Meaning |
|---|---|
| `site_id` | UUID, unique, never reused |
| `domain` | Unique, normalised (`eventvejle.dk`) |
| `name`, `city` | Display name (e.g. EventVejle) and city; ≤ 80 characters |
| `latitude`, `longitude`, `radius_km` | Geographic centre and radius (1–1000 km) |
| `coverage_json` | `{"type": "radius"}` (default) or a polygon |
| `active` | Inactive sites receive no events |
| `version` | Increments on every change of the record (`site_changes` keeps each change) |

Migration 0010 added `name`, `city`, `coverage_json`; existing rows kept every value (name defaults to the domain;
eventcph.dk became *EventCPH*, *København*).

## Configuration revisions (`config_revisions`)

| Kind | Content | Override |
|---|---|---|
| `features` | on/off per feature | per key |
| `settings` | language, time zone, days ahead, page size, weekend-guide minimum, tagline, contact e-mail | per key |
| `brand` | name, logo, colours, typography, image style, variant, `tokens` (editorial design-token overrides, D1), `identity` (Site Management M1: short description, footer text, social profiles, standard links, phone and postal address) | deep merge (per token, per identity field) |
| `design` | design system version (`stable` or `preview` versions only; `development` versions are refused) | single value |
| `legal` (M1) | legal variables (company, CVR, address, data controller), consent solution, page templates (version, title, sections), pages per site (enabled, extra sections, local overrides) | deep merge; a template is replaced as a whole |
| `ads` (M1) | partner database, partner assignments per site, ad placements per page type | deep merge per partner, assignment and placement |
| `files` (M1) | robots.txt rules, ads.txt settings, domain verification files, security.txt | deep merge per rule and file |
| `seo` (M1) | site name, title template, front-page title, default description, social image (Media Engine id), X account, robots directives, canonical host, Organization data, info pages in the sitemap | deep merge |

Scopes: `global`, `group:<id>`, `site:<site_id>`. Effective value = code default ← global ← groups (ascending
priority, then id) ← site. The Control Center shows each value and where it is set.

Lifecycle: `draft` → (validate + impact preview) → `active` (previous becomes `superseded`) or `discarded`.
Activated revisions are immutable (trigger); revisions cannot be deleted (trigger); one active revision per scope and
kind (unique index). A draft records the active revision it was based on; if another revision was activated
meanwhile, activation is refused (no lost updates). Rollback = activate a copy of an earlier revision as a new
version. Removing an override = activate an empty revision.

Site Management kinds (`legal`, `ads`, `files`, `seo`; migration 0014) add one step: **explicit approval**. An
administrator approves a valid draft after reviewing its per-site preview; the approval is stored in the
append-only `config_approvals` table, bound to the SHA-256 of the draft's data, and never activates anything.
Activation of these kinds is refused without a matching approval. Their rollback and override removal create a
draft that is approved and activated like any change. A revision containing anything that looks like a credential
(key names such as `api_key`, `token`, `secret`, or known secret formats) is refused before it is stored, because
history cannot be deleted. Control Center: *Site Management* (see `SITE_MANAGEMENT_M1_REPORT.md`).

## Features

| Feature | Default | Can be enabled now |
|---|---|---|
| Event calendar, search, category filters, event detail pages, ticket links, editorial articles | on | yes |
| Weekend guides | off | yes |
| Map view | off | no — external map tiles need approval |
| Favourites | off | no — visitor accounts / personal data |
| Personal recommendations | off | no — profiling of visitors |
| Newsletters | off | no — e-mail service and subscriber data |

## Site groups

`site_groups` (id, name, priority) and `site_group_members`. Use for regions (e.g. *jylland*) or staged rollouts.
Adding a site to a group is refused if the site's merged configuration would become invalid.

## Validation before activation

Each revision is validated on its own, then the merged result is validated for every site the scope affects. Any
error blocks activation for all sites; warnings are shown. Validation results are stored with the revision. A
settings or advertising change that would leave an enabled legal page incomplete is reported as a warning: the page
is then withheld (404), never shown incomplete.

## Roles

| Action | Role |
|---|---|
| View sites, geography, configuration, previews, history, Site Management | viewer |
| Add/rename/activate sites, change coverage, roll back geography | admin |
| Create/activate/discard/restore configuration revisions, groups | admin |
| Draft, approve and activate Site Management changes | admin |

All changes need a valid session CSRF token and same-origin POST and are written to `audit_log`.
