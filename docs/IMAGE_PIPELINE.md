# Image pipeline (Phase 8.2)

```mermaid
flowchart LR
  B[bytes] --> S{sniff magic bytes}
  S -->|not JPEG/PNG/WebP| X[refuse]
  S --> I[inspect: size, dimensions, sha256]
  I -->|>15 MB, >40 MP, <200x120| X
  I --> D{sha256 known?}
  D -->|yes| H[history: duplicate_upload, return existing id]
  D -->|no| V[processor.verify]
  V --> O[store original unchanged]
  V --> P[variants: thumb 480, card 960, hero 1920 × WebP q80 + JPEG q82]
  O --> R[(media_assets, rights unknown)]
  P --> R
```

- **Originals** are stored byte-for-byte (`originals/…`), separate from **variants** (`variants/…`).
- **Pillow (optional)**: if installed (`PillowProcessor`) it fully decodes the image (rejecting corrupt or
  decompression-bomb files), applies EXIF orientation, strips metadata (EXIF/GPS) from variants and never upscales.
  Without Pillow (`StdlibProcessor`, or `EVENT_UNIVERSE_IMAGE_PROCESSOR=stdlib`) only the original is stored and
  served (`original.<ext>`), still with width/height.
- **Upload path**: Control Center `POST /media-studio/upload` is the only endpoint accepting `multipart/form-data`
  (16 MB body limit, ≤ 20 parts, one file per field, client filename reduced to a base name and used only as a label).
  Session, CSRF, same-origin and editor role are required.
- **Performance**: variants keep pages light (a card image is ~5–40 KB WebP); the page cache is unchanged; media
  responses carry `max-age=3600` and an ETag.
- **Research port (prepared, not active)**: `MediaRegistry.suggest()` and `media_suggestions` accept proposals from a
  future image-research agent (URL reference + reason + proposed alt + confidence). Nothing fetches, analyses or
  approves images automatically; accepting a suggestion leaves rights at `pending_review`.
