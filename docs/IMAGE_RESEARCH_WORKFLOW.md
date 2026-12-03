# Image research workflow (Phase 8.3)

Built on the Media Engine (Phase 8.2) and its rights policy. Code `intelligence/image_research.py`; tables
`image_research_requests`, `image_research_candidates`.

| Step | What happens | Who |
|---|---|---|
| 1. Need | Upcoming site events and articles without a usable image get a request (idempotent; one open request per target) | scheduler `editorial:images`, editor |
| 2. Request | target (event, article, guide, venue, section), reason, status `open` | system |
| 3. Candidates | URL **reference** in `media_assets` (nothing downloaded), source page, creator, licence, documentation, relevance, proposed alt text | image-research agent (bridged from its findings), editor |
| 4. Source check | HTTPS, host vs. source page, Creative Commons NC/ND refused, documentation present → `blocked` / `needs_documentation` / `ready_for_review` | system |
| 5. Review | candidates → `rights_review`; media rights → `pending_review` (documentation kept) | editor |
| 6. Decision | approve through the Media Engine's validation (licence type, evidence, attribution, no NC/ND) or reject with a reason; **only a person** (`user:` actor) | editor/admin |
| 7. Link | approved image linked as primary to the event or article; request `resolved`; other candidates rejected | system |

Rules: no automatic approval; unknown rights are never usable; no download from unknown sources; images are reused
across sites when the licence allows (Media Engine site permissions); a missing image never blocks an article.

Venue and section targets are recorded and resolved; public rendering of venue/section images is prepared, not active.

AI later: the image-research agent may propose candidates; rights stay a human decision.
