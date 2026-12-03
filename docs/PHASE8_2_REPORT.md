# Phase 8.2 report — Visual Experience & central Media Engine

Date: 2026-11-14. Stopped after Phase 8.2. No deployment, publication, AI activation, downloads or external changes.

## Implemented
- **Visual audit and redesign** (`VISUAL_DESIGN_SYSTEM.md`): section vocabulary (mosaic, rail, image tiles,
  editorial block, compact list, ink section), card variants standard/featured/compact/editorial, brand hero layouts
  (image/split/minimal), card styles (rounded/sharp/outline), backgrounds (plain/tinted/pattern). New front page,
  event detail (full-width hero or brand art, sticky *Praktisk*, gallery, articles about the event, related rail) and
  article page (cover, figures/gallery, pull quotes, fact box, sources, related events, recommendations). Mobile
  breakpoints, no horizontal overflow at 375 px.
- **Media Engine** (migration 0012, `media/`): registry with dedupe by SHA-256, type/size/dimension validation,
  content-addressed local store (originals separate from variants), optional Pillow variants (WebP + JPEG at
  480/960/1920, metadata stripped, no upscaling), links to events/articles (primary/gallery), append-only history,
  audit, expiry sweep in the scheduler, legacy import, suggestions port. Public `/media/...` delivery with per-site
  rights checks; responsive `<picture>` with width/height, lazy loading and alt text; absolute `og:image`/schema URLs.
- **Rights control** (`MEDIA_RIGHTS_POLICY.md`): six statuses, documented approvals only (DB CHECK), CC NC/ND refused,
  attribution where required, expiry and site restriction, re-checked at every render.
- **Media Studio** (`MEDIA_STUDIO_GUIDE.md`): overview, library with search/filters, detail with documentation,
  sites and history, review (decide/reject with reason, suggestions), events-without-image and multi-site views,
  multipart upload (only endpoint allowing it). Viewer read-only; editor/admin change; everything audited.
- **CLI**: `media stats/add/rights/link/import-legacy/sweep`.
- **Demo database**: 11 generated, documented own-work demo graphics (8 approved, 1 expired, 1 unknown, 1 pending);
  one image shared by EventVejle and EventAarhus; demo guide with cover, gallery, quote and fact box.
- **Real database**: migration 0012 applied (automatic pre-migration backup); 61 Phase 5 candidates imported as URL
  references with rights *unknown* (nothing downloaded, nothing shown).

## Missing / not done
- No real image has documented rights yet → EventCPH still uses designed fallbacks.
- Image-research agent: only the data model/port; no agent, crawler, download or AI.
- Object storage/CDN, image cropping/focal point, bulk upload, deleting files.

## Verification
- Tests: **405 OK** (381 before, 24 new in `tests/test_phase8_2.py`); none removed or weakened.
- Database: integrity ok, foreign keys ok; backup `event_universe-20261114-091035-before_phase8_2.sqlite3` and
  automatic `event_universe-20261114-092808-pre-migration.sqlite3`.
- Real database: only eventcph.dk; 0 demo sources/events/articles/media/users; real media folder empty.
- Scheduler: disabled during the work, re-enabled; run 09:45 result 0; health ok on all checks.
- Shadow Mode on, live external actions 0; OpenAI locked (authorization not granted, `ai_requests` 0, all 9 routes
  deterministic); EventCPH production files not touched.

ADRs: ADR-0071 to ADR-0076. Documents: `MEDIA_ENGINE_ARCHITECTURE.md`, `MEDIA_RIGHTS_POLICY.md`,
`MEDIA_STUDIO_GUIDE.md`, `VISUAL_DESIGN_SYSTEM.md`, `IMAGE_PIPELINE.md`.

## Decisions for the owner
1. Approve Pillow as optional dependency (ADR-0073).
2. Who documents rights for real images, and which sources (press kits, own photos, agencies) to start with.
3. Whether approved URL-only references may be hotlinked, or images must always be uploaded.
4. Default brand layouts for EventCPH (currently image/rounded/plain).
5. Retention policy for files of revoked/rejected images.
6. When to build the image-research agent on the prepared port.
