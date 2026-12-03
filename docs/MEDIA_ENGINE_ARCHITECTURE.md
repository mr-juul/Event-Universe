# Media Engine architecture (Phase 8.2)

One central media library serves every Event site. Sites never own images; they show images that are linked to
events or articles they display, and only when the rights allow it on that site at render time.

## Components

| Module | Responsibility |
|---|---|
| `media/store.py` | `LocalMediaStore`: content-addressed files under `<db stem>_media/` (`originals/ab/<sha256>.<ext>`, `variants/ab/<sha256>/<variant>.<ext>`). Strict key grammar, atomic writes, path containment. Same interface (`put/get/exists/delete`) can be implemented on object storage later. |
| `media/pipeline.py` | Validation (magic bytes JPEG/PNG/WebP only, 15 MB, 40 MP, min 200×120), dimensions via stdlib parsers, SHA-256. Processors: `PillowProcessor` (optional; verify, EXIF transpose, strip metadata, WebP q80 + JPEG q82 at 480/960/1920 px, never upscales) and `StdlibProcessor` (no variants). |
| `media/registry.py` | `MediaRegistry`: register file (dedupe by SHA-256) or URL reference (nothing downloaded), metadata, rights decisions, revoke, expiry sweep, links, sites using an image, search, stats, legacy import, suggestions. Every change → `media_history` (append-only) + `audit_log`. |
| `media/public.py` | Read model for rendering: `for_targets()` (usable images per event/article, primary first, responsive sources) and `servable()` (file served only if usable on this site and linked to something this site shows). |
| `public/data.py`, `public/pages.py`, `public/components.py` | Use the read model; legacy Phase 5 approved images remain a fallback. |
| `web/views_media.py` | Media Studio in the Control Center. |
| `cli.py` | `media stats/add/rights/link/import-legacy/sweep`; scheduler runs `sweep_expired` after each cycle. |

## Data model (migration 0012)

- `media_assets` — one row per image: identity (`media_id`, `sha256` unique), descriptive fields (title,
  description, alt text, tags), provenance (source name/page, original URL, creator, `provenance_json`), rights
  (`license_type`, licence name/URL, evidence, attribution, `rights_status`, expiry, `allowed_sites_json`, reviewer,
  note), file (`storage_key`, format, width, height, size), `legacy_image_id`. A CHECK makes an undocumented approval
  impossible at database level.
- `media_variants` — (media, variant thumb/card/hero, format webp/jpeg/png) → storage key and dimensions.
- `media_links` — (media, event|article, target) with role primary/gallery, position, caption. One primary per target.
- `media_history` — append-only (UPDATE/DELETE triggers abort).
- `media_suggestions` — proposals (people now, image-research agent later); never approve anything.

## How an image reaches several sites

```mermaid
flowchart LR
  U[Upload / CLI add] --> R[(media_assets)]
  R -->|editor approves documented rights| A[approved]
  A --> L1[link: event X]
  A --> L2[link: article Y]
  L1 --> D{event_site_links}
  L2 --> D
  D --> S1[EventCPH render]
  D --> S2[EventVejle render]
  S1 -->|usability check per site| P1[/media/id/card.webp/]
  S2 -->|usability check per site| P2[/media/id/card.webp/]
```

The same record and the same files serve every site. Distribution decides which sites show the event; the rights
check (`usability(row, today, site_id)`) decides whether the image may appear there. Revoking or expiry changes the
cache fingerprint, so every site drops the image on the next request.

## Public delivery

`/media/{uuid}/{thumb|card|hero|original}.{webp|jpg|png}` on each site domain. Rules: strict path regex, extension
must match the stored format, `servable()` re-checks rights and site linkage, files read through the store only,
`Cache-Control: public, max-age=3600` (preview: `private, no-store`), ETag, no page cache, same CSP as pages.

## Storage locations

Real database `var/event_universe.sqlite3` → `var/event_universe_media/`; demo database → `var/demo_sites_media/`.
`EVENT_UNIVERSE_MEDIA_DIR` overrides. Moving to object storage = implement the store interface and copy keys.
