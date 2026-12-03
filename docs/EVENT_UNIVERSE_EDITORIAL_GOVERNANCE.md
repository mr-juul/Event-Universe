# Event Universe editorial governance

## Principle

Articles are approved automatically when they satisfy the existing editorial rules. Human approval is the
exception. Approval is an editorial status only: it makes an article *eligible* for future distribution and never
publishes anything (publishing does not exist).

Three concepts are kept separate:

| Concept | Where | Values |
|---|---|---|
| Central editorial status | `content_items.status` | drafting, in_review, revision_requested, approved, unresolved (held), rejected |
| Distribution eligibility | calculated by `eligibility.py` per (article, site) | eligible, blocked_central, blocked_site, blocked_exception, blocked_requirements |
| Publication | not implemented | — |

## Automatic approval

The Editor-in-Chief agent records an editorial review with the 11 mandatory checks (`editorial_governance.
MANDATORY_CHECKS`, computed by `agents/editorial.py: editorial_checks`) and a verdict from `verdict_from_checks`:

1. Any failed check → revise.
2. An SEO or GEO "revise" verdict (major finding) → revise.
3. All events cancelled or past → reject.
4. Otherwise → approve. An optional AI review may only make this stricter.

`content.decide` then applies the documented uncertainty gates (`uncertainty_gates`). Only if none applies is the
draft approved, by `agent:editor-in-chief`, recorded in `editorial_decisions` with mode `automatic`.

## When a person is needed (hold reasons)

| Code | Condition |
|---|---|
| failed_check | a mandatory check still fails after the revision limit |
| revision_limit | `revision_cycles ≥ max_revisions` (default 2) |
| stalled_revision | a revision is identical to the previous one |
| unverified_material_fact | an essential fact (performer/title, date, venue) is not verified on an official source, or a stated time, end date, price or sold-out claim is unverified (see Fact verification) |
| source_conflict | sources of equal or higher authority disagree on an essential fact or on a stated fact |
| eic_human_judgement | the Editor-in-Chief (AI review, when ever enabled) set `needs_human_judgement` |
| human_hold | a person held the draft |
| site_exception_escalation | a site exception was escalated (central review via reopen) |

Held drafts have status `unresolved` and are the only drafts in the review queue. There is no setting that
requires human approval for all articles.

## Human decisions

On a held draft an editor can approve (only if no check fails and an editorial review exists), request a revision
or reject; notes are required for anything but approval. An approved or rejected draft can be reopened for central
review only through an explicit "Exception: reopen for central review" disclosure with a required note. Every
decision is written to `editorial_decisions` (mode `human`) and to the audit log.

## Decision log

`editorial_decisions(decision_id, content_id, revision, status, mode, actor, reasons_json, note, decided_at,
provenance)`. Mode is `automatic` when the actor is `agent:*`. History before Phase 6 was backfilled from
`audit_log` (provenance `backfilled`). Phase 7.0 reconstructed the reasons of the two legacy holds from stored evidence
(provenance `reconstructed`, each reason with its evidence); where evidence is insufficient a decision is marked
`legacy_missing` instead. Run `python -m event_universe web legacy-holds` (dry run) or `--apply`.

## Fact verification (Phase 7.0)

`fact_verification.event_facts(conn, event_id)` gives one record per material fact, derived from stored research,
source records and ticket-link decisions:

| Field | Meaning |
|---|---|
| type | date, time, venue, ticket_price, ticket_availability, performer, other |
| claim | the value |
| source / authority | the best source (url, publisher) and its authority: official > secondary > unverified (aggregator) > internal |
| status | verified (official source), unverified, conflict, missing |
| observed_at | when the source was observed |
| conflict / variants | disagreements from equal-or-higher authority (conflict) or lower authority (recorded only) |
| provenance | research id, agent, basis |

Gate rules (`article_fact_gates`): essential facts (title/performer, date, venue) must be verified and
conflict-free; time, end date, price and sold-out must be verified only when the article states them; any other
stated fact (ticket URL, official URL, address) holds only on conflict. Missing optional facts never hold an
article. The draft page shows a "Fact verification" table.

## Monitoring

`/editorial/monitoring` and `editorial_metrics()` report from the decision log and content records: articles
generated, revisions, automatic approvals, human approvals, automatic holds, rejections, revision requests,
average hours to first decision, average revision cycles, failed checks by name, hold reasons, site exception
requests and resolution time, provider calls, failures, tokens and estimated cost per profile, and external actions.
