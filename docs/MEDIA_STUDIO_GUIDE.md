# Media Studio guide (Phase 8.2)

Control Center → **MEDIA → Media Studio** (`/media-studio`). Start the Control Center as usual
(`python -m event_universe web serve`), sign in.

## Pages

| Page | What it shows |
|---|---|
| Overview | Counts by rights status, upcoming events without image, articles without image, missing documentation, unattached images, open suggestions; recently changed images; upload form (editor). |
| Library | Search (title, source, creator, URL) and filters (rights status, attached, missing documentation); tiles with thumbnail and status. |
| Detail | Image, full documentation, attached events/articles, sites using the image (shown or why not), variants, history; forms for rights decision, attach, metadata (editor). |
| Review | Pending review, attached-but-unknown images (quick reject with reason), suggestions (accept/dismiss). |
| Events and sites | Upcoming events without an approved image (with their sites and ids) and images ranked by number of sites. |

Reference-only images (URL, not uploaded) are shown as a placeholder: the studio never fetches third-party images.

## Typical workflow

1. **Upload** (Overview): JPEG/PNG/WebP up to 15 MB, title, alt text, source. Rights start as *Unknown*.
2. **Document rights** (Detail → Rights decision): licence type and name, licence URL, evidence, attribution,
   optional expiry and site restriction → *Approved*. Refusals and revocations need a reason.
3. **Attach** (Detail → Attach): event or article id (from *Events and sites* or the event page), role primary or
   gallery, caption. One primary per target; a new primary demotes the old one to gallery.
4. Check **Sites using this image**: every site that shows the event/article and whether the image is shown there.

## CLI equivalents

```
python -m event_universe media add photo.jpg --title "…" --alt "…" --source "…"
python -m event_universe media rights <id> --status approved --license-type licensed --license-name "Presseaftale" --evidence "…" --attribution "Foto: …"
python -m event_universe media link <id> --event <event_id> [--role gallery]
python -m event_universe media import-legacy
python -m event_universe media sweep
python -m event_universe media stats
```
