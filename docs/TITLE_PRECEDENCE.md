# Title precedence

Date: 2026-11-13 (Phase 2.1). Code: `src/event_universe/titles.py`, `events.py` (`_title_decision`,
`_display_decision`), `review.py`, migration `0003_quality_operations.sql`. Tests: `tests/test_titles.py`.
Decision record: ADR-0017 (now Accepted).

## The problem

Venue scrapers (trust 80) outrank the editorial EventCPH register (trust 70). In the Phase 2 shadow
run they replaced 3 register titles. Example: *"Mikael Simpson – ekstrakoncert i VEGA"* became
*"Mikael Simpson - Ekstrakoncert"*.

## Three titles, kept separately

| Field | Meaning | Who may set it |
|---|---|---|
| `event_source_records.source_title` | The **original title** exactly as each source sent it. One per source; never overwritten by another source. | each source, for its own record |
| `events.canonical_title` (+ `title_source_id`) | The **canonical title**, used for matching and as the default. | the precedence rules below |
| `events.display_title` (+ `display_title_source`) | The **editorial display title** shown to readers. | editorial sources (`source:<id>`) or a person (`manual`) |

`effective_title(event)` returns `display_title`, falling back to `canonical_title`.

## Precedence (configurable)

The priority of a source for a field is resolved in this order:

1. `field_precedence(field, source_id)`: an explicit per-field priority (0–100).
2. `field_precedence('default', source_id)`.
3. `event_sources.trust_rank`.

Configure it with `python -m event_universe source precedence <source_id> --field title --priority 95`.
Fields: `title`, `timing` (start, end, precision), `default` (coordinates, cancellation, everything
without its own entry) and the individual event fields.

## Canonical title rules (`_title_decision`)

| Incoming title is from… | Result |
|---|---|
| the source that currently owns the title | applied, **unless** it is less descriptive (then flagged) |
| a source with priority ≤ the owner's | **provenance only**: stored in `source_title`, canonical unchanged |
| a higher-priority source, and the change is *cosmetic* (case/punctuation) or *more descriptive* (adds words) | applied; `title_source_id` updated |
| a higher-priority source, and the change is *less descriptive* or *different* | **not applied**; a `review_items` row is created |

`assess_title_change(current, proposed)` classifies the change:

- If the normalised word sets are equal, the change is `cosmetic`.
- If the proposed words are a superset of the current ones, it is `more_descriptive`.
- If they are a subset, or the proposed title is under 80 % of the current length, it is `less_descriptive`.
- Otherwise it is `different`.

## Display title rules (`_display_decision`)

- Only **editorial** sources (`event_sources.editorial = 1`, the default for `kind = manual`, such as
  the EventCPH register) set the display title.
- A **manual** display title (`set-display-title`) is never overwritten. An editorial source proposing
  a different one creates a review item instead.
- Scrapers never touch the display title.

## Review queue

- `review_items` stores the entity, field, current value, proposed value, source, reason and status.
- A pending proposal is unique, so repeated scraper runs do not flood the queue.
- `review list`, `review accept <id> [--note]` and `review reject <id> [--note]`.
  - Accepting applies the change through the normal write path, which bumps the version, writes the
    change log and an audit entry, and triggers redistribution notifications.
- Disputed cancellations from lower-trust sources are reviewable too (`event_status`).

## Migration of existing data

Migration `0003` backfills the existing data:

- `title_source_id` from `primary_source_id`
- `source_title` from each record's payload
- `display_title` from editorial-source records (`source:eventcph-register`)
- `editorial = 1` for manual sources

The 77 register events therefore keep their descriptive titles as display titles, even where a scraper
had already changed the canonical title in Phase 2.

## Observed on live data (2026-11-13)

| Event (register title) | Scraper title | Phase 2 shadow DB (old rules) | Operational DB (Phase 2.1 rules) |
|---|---|---|---|
| Mikael Simpson – ekstrakoncert i VEGA | Mikael Simpson - Ekstrakoncert (vega) | canonical replaced | `less_descriptive`: **not applied**, review item 1 |
| Danmark – Norge | Danmark-Norge (parken) | canonical replaced | `cosmetic` (same words): canonical updated, display title stays "Danmark – Norge" |
| F.C. København – FC Midtjylland | F.C. København-FC Midtjylland (parken) | canonical replaced | `cosmetic`: canonical updated, display title unchanged |

In both databases all 77 register events have `display_title_source = source:eventcph-register`.
Readers therefore always see the editorial title.

## Regression tests (tests/test_titles.py)

- Change classification
- An editorial display title survives a terse scraper title, and provenance is kept per source
- A more descriptive, higher-priority title is applied
- A lower-priority title is recorded as provenance only
- Configurable per-field precedence, including invalid input
- Per-field precedence for timing
- A manual display title is never overwritten
- Review accept and reject, including that a decision is final
- No duplicate review items
- Untrusted cancellation goes to review
- Migration backfill on a pre-0003 database
