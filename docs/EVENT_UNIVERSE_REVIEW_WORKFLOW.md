# Event Universe — Review Workflow

Date: 2026-11-13 (Phase 5). Code: `review_workflow.py`, `web/services.py` (`review_queue`, `review_page`,
`queue_health`), `review.py`, `events.py`; UI: `/review`, `/review/item?key=…`, `/review/health`.

There is one review queue. It is derived from the records that need a person; it is not a second store of work.

## 1. Item sources and decisions

| Kind | Key | Source record | Accept | Reject |
|---|---|---|---|---|
| Ticket URL, title, event status, correction | `review:<id>` | pending `review_items` | `ReviewQueue.resolve` applies the value through `EventStore` | proposal rejected |
| Duplicate | `duplicate:<id>` | pending `duplicate_candidates` | confirmed (never merged) | rejected |
| Venue coordinates | `venue:<venue_id>` | venues not verified and not disputed | `mark_verified` (note required) | `mark_disputed` (note required) |
| Coordinate correction | `proposal:<id>` | pending `venue_coordinate_proposals` | pin moves, stays unverified | proposal rejected |
| Draft | `draft:<content_id>` | held or in-review drafts | decided on the draft page | — |
| Image rights | `image:<image_id>` | images of approved drafts without usable rights | recorded on the image page | rights set to rejected |
| Low-confidence research | `research:<id>` | current unverified/conflict research for upcoming events | re-verification requested | dismissed |

Every item can be deferred for 7 days. Deferred and dismissed items are hidden from the open list but stay visible
with "Include deferred", in queue health and in the "decided" list; a deferral is never counted as resolved.

## 2. Priority

Priority only orders the list. It never hides, accepts, rejects or resolves anything. Factors
(`review_workflow.priority`):

| Points | Factor |
|---|---|
| +30 / +15 | the related event starts within 7 / 30 days |
| +10 | ticket link for an upcoming event |
| +10 / +5 | event within 5 / 15 km of an active site centre |
| +5 each, max +15 | event lacks an official URL, venue or start time |
| +5 each, max +25 | upcoming events depending on the venue |
| +15 | blocks an approved or held draft |
| +15 / +10 | waiting more than 30 / 7 days |

Bands: high ≥ 40, medium ≥ 20, low otherwise. Each row shows the band, score and the reasons ("why").

## 3. Working the queue

- Filters: type (tabs), priority band, age (> 7 / > 30 days), site, related event, related venue, assignee or
  unassigned, free-text search, include deferred. Sort: priority (default), oldest, newest, event date. 30 per page.
- Notes: append-only (`review_notes`), any number per item, shown in the item history.
- Assignment: one assignee per item, chosen from active Control Center users; changes are audited.
- History: decisions (`review_decision_history`, including Phase 4 decisions copied by the migration), notes and
  assignments, newest first.
- Reopen (note required): deferred or dismissed items; rejected review items (`ReviewQueue.reopen` → pending again);
  rejected duplicate candidates (`EventStore.reopen_duplicate`). Accepted changes, verified venues and recorded
  rights are not reversed in the queue; they have their own controlled workflows (correction proposals, venue
  dispute, a new rights decision). Drafts are reopened on the draft page (`ContentStore.reopen`: approved, rejected
  or held → in review, note required, earlier approver kept in the audit).

Every action is attributed to `user:<name>` and written to the audit log in the same transaction.

## 4. Specialised workspaces

- Venue verification (`/venues/<id>`): local map with current pin, pending proposals and nearby venues; address
  evidence from the geocoder cache; affected events; confirm, dispute, propose a correction, defer, correct the
  address; proposal accept/reject.
- Ticket links (`/tickets`, `/tickets/<event>/<key>`): candidates with origin and discovery path, safe check with
  stored evidence, decision with note. Decisions in the queue keep the ticket-link status in step.
- Drafts (`/drafts/<id>`): quality assessment, audience and geography, research facts and claims, decisions
  including reopen.
- Images (`/media/<id>`): full rights evidence and decision history.

## 5. Queue health

| Metric | Definition |
|---|---|
| Open items | queue items not currently deferred or dismissed |
| By type / by band | counts of open items |
| Oldest / average age | from each item's creation time (for derived items: the record's last update) |
| Approaching event date | open items whose related event starts within 7 days |
| Blocked drafts | approved, held or in-review drafts with an open image or draft item, or an open ticket/title/correction/research item for one of their events |
| Deferred (not resolved) | items deferred until a future date |
| Created per day | new review items, duplicate candidates and venue proposals |
| Resolved per day | resolved review items and duplicate candidates, decided proposals, and accept/reject/dismiss decisions on derived kinds; deferrals excluded |

## Phase 6 changes

- **Drafts in the queue are exceptions only.** A draft item appears only when the central engine held the draft
  (`unresolved`); its reasons come from the latest `editorial_decisions` entry. Automatically approved drafts no
  longer appear, even with open image or ticket items (those items keep their own queue entries).
- **Human decisions on held drafts**: approve (blocked while a check fails), request revision, reject; reopen of an
  approved or rejected draft is an explicit exception with a note. All are logged with mode `human`.
- **Site exceptions** have their own section (`/exceptions`) and lifecycle; see `EVENT_UNIVERSE_SITE_EXCEPTIONS.md`.
  They are not review-queue items because they concern one site, not the central record.
