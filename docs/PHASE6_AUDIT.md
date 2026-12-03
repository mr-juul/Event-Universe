# Phase 6 audit: editorial engine, approval and site governance (before changes)

Date: Phase 6 start. Scope: Event Universe only. EventCPH was inspected read-only; Firstserved.dk and Motels.dk were
not touched. Backup: `var/backup_before_phase6.sqlite3` (7,110,656 bytes); scheduled task
`EventUniverse-Scheduler` disabled for the duration of the work.

## 1. The existing editorial rules (all preserved)

Pipeline per opportunity (`content_production`): research → journalist draft → image desk → SEO → GEO →
Editor-in-Chief. The Editor-in-Chief (`agents/implementations.py: editor_in_chief`) runs `editorial.check`, which
returns 11 deterministic checks (`agents/editorial.py: editorial_checks`):

| Check | Fails when |
|---|---|
| unsupported_claims | a claim references no verified research fact |
| dates | a date in the text does not match the events |
| times | a time does not match the events or a verified fact |
| venue_names | a venue is misnamed or an unrelated venue is named |
| duplicate_content | overlap ≥ 0.6 with other content (warn ≥ 0.4) |
| missing_sources | the draft or a claim has no source reference |
| image_rights | an attached image lacks licence evidence |
| repetitive_language | clichés or repeated sentence openings |
| popularity_claims | popularity/sell-out wording without a verified source |
| process_language | process wording ("this article was generated …") |
| editorial_value | too short, fewer than two sections, unclear what/where/when |

`verdict_from_checks`: any fail → revise; SEO/GEO "revise" verdicts (major findings) → revise; all events cancelled or
past → reject; otherwise approve. An optional AI review may only make the verdict stricter. The reviewer must differ
from the author. Images are attached only with licence evidence; NC/ND licences are restricted.

`content.decide` → `ContentStore.decide`: approve → `approved`; reject → `rejected`; stalled revision or
`revision_cycles ≥ max_revisions` (default 2) → `unresolved` (held for a person); otherwise `revision_requested`.

## 2. Findings

1. **Automatic approval already existed** and was the real path: all 6 approved drafts in the operational DB were
   approved by `agent:editor-in-chief`. The UI did not say so: the draft page showed "Your decision" with an
   Approve button for every draft, which implied that people approve everything.
2. **No explicit uncertainty gate.** A draft whose date was not verified on an official page, or whose research
   showed a source conflict, could pass the 11 checks (claims cite facts, but the facts were not verified on an
   official source). There was no way for the Editor-in-Chief to ask for human judgement.
3. **Decision history only in `audit_log`**, as free-form actions without a mode (automatic or human) or reasons.
4. **The review queue listed approved drafts with open items**, mixing normal output with exceptions.
5. **No distribution eligibility.** `distribution.py` computes geographic event–site links; nothing combined the
   central status, site status, geography, currency and restrictions per article and site.
6. **No site exceptions** and no notion of who may speak for a site.
7. **Providers**: `providers.py` has `NoAIProvider`, `MockProvider`, `CopilotCliProvider`, `CopilotActionsProvider`
   and a `ProviderManager` with budgets and approval (`EVENT_UNIVERSE_AI_APPROVED`). One global provider per
   process (`EVENT_UNIVERSE_AI_PROVIDER`); no per-role routing, profiles, token caps or rate limits per profile.

## 3. Operational data at the start

| Item | Value |
|---|---|
| Schema | 0006 |
| Content items | 8 (6 approved, 2 unresolved) |
| approved_by | `agent:editor-in-chief` × 6 |
| audit_log content.* | approved 6, revision_requested 4, unresolved 2 |
| content_reviews (editorial) | approve 6, revise 6 (plus advisory SEO/GEO/image reviews) |
| provider_calls / external_actions | 0 / 0 |

## 4. Conclusions for the implementation

- Keep the 11 checks and the verdict function untouched; add gates that can only make an approval stricter.
- Record every central decision with mode and reasons; backfill history from `audit_log`.
- Show automatic approval as the normal path; show decision controls only for held drafts.
- Add per-site eligibility (calculated, not stored) and site exceptions that never change central status.
- Add profiles and per-role routing around the existing provider classes instead of a parallel system.
