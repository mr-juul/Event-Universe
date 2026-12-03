# Phase 8.3 report — Editorial Intelligence & Content Engine

Date: 2026-11-14. Stopped after Phase 8.3: no deployment, publication, AI activation or external changes.

## Implemented
- **One production line on the existing orchestrator** (ADR-0077): follow-up hooks after each agent step, a planning
  gate before production, scheduled jobs for non-agent steps, and a stage trace per article (10 stages: discovery,
  research, verification, trends, planning, image research, production, Editor-in-Chief, eligibility, readiness).
- **Discovery read model**: new events, material changes, cancellations, duplicates, source credibility (existing
  sources and policies; nothing scraped).
- **Research dossiers** (migration 0013): versioned, provenance per fact, five statuses, changes since the previous
  version and since research, confidence with reasoning.
- **Fact verification** extended through the dossier statuses; new hold `outdated_research`.
- **Trend Intelligence findings**: global/region/site, counted (≥ 2 observations enforced by the database),
  evidence, sources, period, priority and angle; initial imports are not "new venues".
- **Editorial planning**: briefs with all requested fields; similarity, duplicate, earlier-coverage, geography and
  value guards; merge into the existing central article; commission to production (idempotent).
- **Article production**: underrubrik and fact box of confirmed facts; quote rule; SEO/language helpers; revision
  record with reasons, source changes and append-only comments.
- **Editor-in-Chief**: the 11 checks unchanged plus `fabricated_quotes` (ADR-0078); automatic approval unchanged.
- **Image research workflow** on the Media Engine: needs, requests, candidates (references), source checks, rights
  review, human decision, link.
- **Content distribution**: per-site snapshot incl. local feature rules; local variants with shared facts.
- **Editorial Studio** (`/studio`): dashboard, article trace, dossiers, discovery, trends, planning, image research,
  distribution, exceptions, AI readiness.
- **Scheduler**: `editorial:*` schedules (dossiers, trends, planning, images, distribution) via the existing
  scheduler/worker; CLI `pipeline …`.
- **Demo database** `var/demo_editorial.sqlite3` (`pipeline demo-db`): fixture events/pages marked DEMO FIXTURE, the
  rest is production code.

## Missing / prepared only
- AI generation and AI research (locked); auto-commission of trend briefs exists but is off.
- Venue/section images are recorded but not rendered publicly.
- Region scope uses site groups; none are defined in the real database yet.

## Verification
- Tests: **434 OK** (405 before; 29 new in `tests/test_phase8_3.py`; three Phase 8.2 assertions now count stored
  uploads only, because image research legitimately registers URL references in the test world).
- Database: backup `event_universe-20261114-095007-before_phase8_3.sqlite3` and the automatic pre-migration copy;
  migration 0013 applied; integrity ok; foreign keys ok.
- Real database: only eventcph.dk; no demo sources, events, articles, media or users.
- Scheduler re-enabled; run 10:41 result 0; all five editorial jobs succeeded; health ok on every check.
- Shadow Mode on; external actions 0; AI authorization not granted, `ai_requests` 0, `provider_calls` 0, all 9
  roles deterministic. EventCPH not touched.

ADRs: ADR-0077 to ADR-0083. Documents: `EDITORIAL_INTELLIGENCE_ARCHITECTURE.md`, `RESEARCH_DOSSIER_MODEL.md`,
`ARTICLE_PRODUCTION_ENGINE.md`, `IMAGE_RESEARCH_WORKFLOW.md`, `EDITORIAL_STUDIO_GUIDE.md`,
`CONTENT_DISTRIBUTION_MODEL.md`.

## Decisions for the owner
1. Turn on `auto_commission_briefs` (trend briefs commissioned automatically within the weekly cap)?
2. The 12th mandatory check and the `outdated_research` hold (stricter rules; ADR-0078).
3. Define regions (site groups) for regional trends and planning.
4. Thresholds: trend minimums, similarity (60 %/40 %), minimum editorial value (0.35).
5. When and for which agents AI may be unlocked (see the AI readiness table).
