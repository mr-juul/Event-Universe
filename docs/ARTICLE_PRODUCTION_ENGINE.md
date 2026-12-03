# Article production engine (Phase 8.3)

## From brief to article

1. **Brief** (planning): format, title idea, angle, audience, geography, events, sources, timeliness, editorial value,
   priority, suggested sites, similarity result.
2. **Commission**: an approved brief becomes a selected opportunity and a `content_production` workflow (orchestrator).
   Agent-selected opportunities pass the same planning guard before production.
3. **Research** (event-research, reusing current research) → dossiers refreshed.
4. **Draft** (journalist): deterministic composer now; every sentence is a claim bound to research facts. Phase 8.3
   adds the **underrubrik** and a **fact box** of confirmed dossier facts (with fact ids and sources).
5. **SEO / GEO reviews**, **image research** (optional; never blocks).
6. **Editor-in-Chief**: 12 mandatory checks, then hold gates; pass = automatic approval.
7. **Revisions** on failed checks, at most `max_revisions` cycles; stalled revisions and the limit lead to a hold.

## Structure supported

Headline, underrubrik (`subheadline`), introduction, body, sections (subheads), fact box (`fact_box_json`), quotes
(sections with `quote` + `source_ref`), related events, sources, image suggestions (image research), SEO title and
meta description (SEO agent; `production.seo_proposal`), alt texts (image candidates).

## Quality rules

| Rule | Where enforced |
|---|---|
| Clear angle, real reader value | planning value guard; `editorial_value` check |
| Natural Danish, no generic AI language, no repetition | `repetitive_language` check; `production.language_notes` (advisory) |
| No undocumented superlatives / popularity | `popularity_claims` check |
| No invented quotes or expert statements | **new** `fabricated_quotes` check: quotes must be verbatim from a stored source excerpt |
| No invented facts | `unsupported_claims`, `dates`, `times`, `venue_names` checks; fact gates |
| Clear sources | `missing_sources` check |
| Facts vs. assessments | claims carry fact ids; assessments carry none and may not contain digits/dates |
| No keyword stuffing, no mass production | `seo_proposal` flags stuffing; planning similarity guard; `duplicate_content` check |

## Revisions

All revisions are kept (`content_revisions`). Each has a reason (`change_note`), generation and author; the record
adds append-only comments (`content_comments`: comment, revision_reason, source_change) and the source diff between
revisions (`production.revision_history`). Editorial Studio → article shows it all.

## AI later

When the owner unlocks a provider, only the Journalist's text generation changes; the fact binding, structure,
quote rule and every check stay deterministic.
