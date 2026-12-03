# Research dossier model (Phase 8.3)

Table `research_dossiers` (migration 0013); code `intelligence/dossiers.py`.

## Content

| Part | Content |
|---|---|
| Identity | event id, title, category, start, city, status, official URL, event version |
| Official source | the first official source with a URL (venue, organiser, ticketing, official page) |
| Sources | research sources (ref, kind, URL, publisher, observed, excerpt) and every source listing (trust rank) |
| Facts | date, time, venue, address, performers, price, ticket link, availability, cancellation |
| Confirmed / unconfirmed | values by status (never mixed) |
| Conflicts | facts with disagreeing sources of equal or higher authority |
| Changes | since the previous dossier version and since the research (from `event_changes`) |
| Research time | `researched_at` |
| Confidence | 0–1 with a written reason |

Every fact has `status`, `value`, `sources`, `basis` and `observed_at` (provenance).

## Statuses

| Status | Rule |
|---|---|
| Bekræftet (confirmed) | An official source documents it (Phase 7 "verified"), a person verified the venue address, or the event record itself is authoritative (cancelled) |
| Delvist bekræftet (partial) | Stated by an official or secondary source but not confirmed on an official page; performers derived from a confirmed title |
| Ukendt (unknown) | No source states it, or only the internal event record does. Missing values are never filled in |
| Modstridende (conflicting) | Sources of equal or higher authority disagree, the research found a date conflict, or a cancellation is proposed but not decided |
| Forældet (stale) | The event record changed (date, time, venue, address, title, price, ticket, status) after the research that confirmed the fact |

Availability is never assumed; price and availability are only facts when a source states them.

## Versions

`Dossiers.refresh()` computes the dossier and stores a new version only when its fingerprint (identity, facts,
research id) differs; the previous version becomes `superseded` (one `current` per event, enforced by a unique index).
Refreshes happen after every research task and on the `editorial:dossiers` schedule.

## Use

* The Journalist builds the underrubrik and the fact box from confirmed facts only (tool `dossier.facts`).
* The Editor-in-Chief holds an otherwise passing article when an essential fact is stale (`outdated_research`).
* Editorial Studio → Dossiers shows facts, sources side by side, changes and versions; editors can refresh.
