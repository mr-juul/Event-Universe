# Event Universe — Data Quality

Date: 2026-11-13 (Phase 5). Code: `quality_engine.py`, `venue_quality.py`, `ticket_links.py`, `media_rights.py`,
`draft_assessment.py`; UI: Data quality (`/quality`), Geographic quality (`/coverage`), Ticket links (`/tickets`),
Rights and attribution (`/media/rights`), draft pages, dashboard.

Principles: deterministic, explainable, no AI, no automatic repair of canonical data, no automatic decisions, every
figure traceable to records.

## 1. Data-quality engine

`QualityEngine.scan(actor)` recomputes every finding from the database, then:

| Situation | Effect |
|---|---|
| finding not seen before | insert (`first_detected_at` = `last_detected_at` = now, status `open`) |
| finding already open | update severity, explanation, evidence, action, `last_detected_at`, `last_run_id` |
| finding was resolved and is detected again | same row reopened (`status` open, `resolved_at` cleared, `first_detected_at` kept) |
| open finding no longer detected | `status` resolved, `resolved_at` = now |

The key is `finding_type:entity_type:entity_id` (unique), so repeated runs never duplicate findings. Every run is
recorded in `quality_runs` (actor, start, finish, counts) and in the audit log (`quality.scan`).

Runs: Data quality page (button, editor role), `python -m event_universe quality-scan`, and automatically after a
scheduler `run` when the last scan is older than 6 hours (a failure is logged and never breaks the scheduler run).

The engine does **not** create review items. The unified review queue already derives its items from the same
records (pending proposals, unverified venues, held drafts, images without rights, low-confidence research), and
`review_items` requires a concrete proposed value. Creating items from findings would duplicate the queue.
Findings link to the record, where the queue item and its decision live.

### Finding types

"Upcoming" means start date today or later and not cancelled; "soon" means within 14 days.

| Type | Entity | Severity | Detected when | Recommended action |
|---|---|---|---|---|
| `missing_event_date` | event | critical | the event has no start date | correct via source or review proposal |
| `missing_start_time` | event | info | upcoming and `time_precision = date` | request verification |
| `missing_official_url` | event | warning if soon, else info | upcoming without official URL | add the URL via a proposal or source |
| `missing_venue` | event | warning | upcoming without a venue record | link the venue |
| `unverified_venue` | venue | warning | official DAR position, not manually verified, with upcoming events | confirm or dispute |
| `approximate_coordinates` | venue | critical if unknown or disputed, else warning | non-verified, non-DAR position with upcoming events | propose a correction, then verify |
| `conflicting_dates` | event | warning | current research found other dates on the official page | check and propose a correction |
| `possible_duplicate` | duplicate | warning | pending duplicate candidate | decide in the queue (no merge) |
| `cancelled_event` | event | warning if non-rejected drafts mention it, else info | upcoming cancelled event | reject or revise drafts |
| `inconsistent_lifecycle` | event | critical / info | cancelled event with an approved draft (critical); status `published` while publishing does not exist (critical); past event not completed (info) | as stated |
| `low_confidence_research` | event | warning if soon, else info | upcoming event not researched, or verdict unverified/conflict | request verification |
| `weak_provenance` | event | critical / info | no source record (critical); a single source with trust < 50 (info) | find the source / verify |
| `invalid_ticket_link` | event | critical | the event's current ticket URL was judged invalid by a person | propose a correct URL or removal |
| `draft_unresolved_claims` | content | critical if approved and the factual-accuracy dimension fails, else warning | the draft's factual-accuracy assessment is not "pass" | revise or hold |
| `image_rights_insufficient` | image | critical / warning | an attached image without usable rights (critical); expired permission on an approved draft (warning) | record rights or remove |

## 2. Venue coordinate statuses

Derived from stored provenance only (`venue_quality.venue_status`):

| Status | Rule |
|---|---|
| Unknown | no coordinates |
| Approximate | coordinates from a curated seed, a source, or an accepted correction proposal, not yet verified |
| Official address resolved (DAR), not manually verified | `coordinate_source` starts with `geocoder:dar` |
| Manually verified | `verification_status = verified`, set only by a person (`VenueRegistry.mark_verified`) |
| Disputed | a person rejected the position |

A correction proposal records the proposed position, its distance from the current pin and the evidence.
Accepting it moves the pin (`source = manual:proposal`) but resets verification to unverified, so verification
remains a separate human act. The geographic report lists verification progress, upcoming events at unverified
venues, coverage gaps (events without coordinates or venue, venues outside every active site radius, pending
proposals), venue pairs within 50 m (identical pins flagged) and clusters of three or more venues within 150 m.
Nothing is corrected automatically.

## 3. Ticket-link statuses

Unknown (current event URL never assessed) · Awaiting verification (pending proposal) · Verified event-specific
ticket page · Generic ticket shop · Login wall · Broken link · Wrong event · Expired or unavailable · Rejected.

A check (`TicketLinks.check`) is user-triggered and only for URLs already under consideration. It reuses the safe
`PageReader`: public HTTPS hosts only (DNS must resolve to public addresses), robots.txt, 2 s per host, 12 s
timeout, 1.5 MB cap, HTML only, at most 3 redirects each re-validated. No forms, cookies, logins or media. The
evidence stored per check: final URL, redirect and host change, page title, share of the event title's words on the
page, whether the event date and venue appear, login and unavailability wording, path depth. The suggestion rules:

1. login wording and the title not on the page → login wall
2. title on the page and unavailable wording → expired
3. title (≥ 60 % of words) and date on the page → verified
4. title on the page, no date → awaiting verification
5. title not on the page and a shop front page (path depth ≤ 1) → generic shop
6. otherwise → wrong event; HTTP 404/410 → broken; 401/403 → login wall; robots or non-public host → blocked

The suggestion never changes anything. A person records the decision (note required unless a check was run).
Verifying a proposed link accepts its review item, so the event's ticket URL changes only through
`ReviewQueue.resolve` → `EventStore.set_reviewed_field`; a negative decision rejects the proposal. Judging the
current URL invalid records the status without touching the event (the quality engine then reports it).

## 4. Image rights

Statuses: unknown, awaiting permission, licensed, public domain, Creative Commons, rejected, expired. Usable means:
status licensed, public domain or Creative Commons **and** documented evidence **and** no passed `valid_until`.
Licensed and Creative Commons need a licence name and attribution (CC0 excepted from attribution). Creative Commons
also needs its licence URL (`https://creativecommons.org/...`); NC (non-commercial) and ND (no derivatives:
images are cropped and resized) licences are refused. A permission whose `valid_until` has passed is shown and
counted as expired. Each decision stores rights holder, licence, licence URL, attribution, evidence, permission
reference, contact, date checked, valid until, note, decider and time, plus an append-only snapshot in
`image_rights_history`. Images are never downloaded; previews load on click only.

## 5. Draft quality assessment

`draft_assessment.assess` returns ten dimensions with status (pass / attention / fail / not applicable), reasoning
and evidence; no numeric score.

| Dimension | Fail | Attention | Pass |
|---|---|---|---|
| Factual accuracy | Editor-in-Chief `unsupported_claims` failed | some claims do not resolve to verified research facts, or no review | every claim cites verified facts |
| Source quality | no research sources | sources but none official | at least one official source |
| Source diversity | no source host | one host | two or more hosts |
| Event relevance | an event is cancelled or all are past | some past / no events | all upcoming |
| Geographic relevance | no event inside an active site | some | all |
| Date accuracy | stored date differs from the verified date, or date/time check failed | a date not verified, or no review | all verified |
| Ticket-link quality | a current ticket URL judged invalid | missing or unverified ticket links | all verified |
| Duplicate-content risk | `duplicate_content` check failed | warned / not measured | passed |
| Editorial value | value, cliché, popularity or process checks failed | warned | passed |
| Completeness | an attached image lacks usable rights | headline, introduction, sections, SEO description, GEO data, venue or start time missing | complete |

## 6. Dashboard indicators

All from current records; no estimates.

| Indicator | Numerator / denominator |
|---|---|
| Upcoming events without critical or warning findings | upcoming events with no open critical/warning finding on the event or its venue / upcoming events |
| Venues manually verified | venues with status verified / all venues (other statuses listed beside) |
| Ticket links verified | candidates with status verified / all ticket-link candidates (pending proposals, current event URLs, earlier decisions) |
| Images with usable rights | usable images / image candidates (pending = awaiting permission, expired, unusable = unknown or rejected) |
| Approved drafts without a failed assessment dimension | approved drafts whose assessment has no "fail" / approved drafts |
| Upcoming events with critical issues | upcoming events with an open critical finding on the event or its venue |
| Missing or conflicting information | open findings of the missing/conflict types |
| Sources with ingestion problems | active sources whose last run failed or had errors, or a scraper without an enabled schedule |
| Review queue health | see `EVENT_UNIVERSE_REVIEW_WORKFLOW.md` |
