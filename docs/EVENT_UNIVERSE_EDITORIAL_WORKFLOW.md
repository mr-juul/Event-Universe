# Event Universe — Editorial Workflow

Date: 2026-11-13. Phase 3 ends with **approved drafts stored locally**. Nothing is published; approval is not
permission to publish. Content is site-neutral (no destination branding, URLs or layout) so any event site can
reuse it later.

```mermaid
flowchart TD
    A[Event discovered / updated<br/>event_site_linked, event_updated] --> B[Verify<br/>event-research]
    B --> C[Enrich<br/>event-enrichment]
    C --> D{Assess opportunity<br/>editorial-director}
    T[Daily trend scan<br/>trend-intelligence] --> S{Select guides/features<br/>editorial-director}
    D -->|individual_article, selected| P
    D -->|no_article / weekend cluster / cap| X[recorded with reasons]
    S -->|selected| P[Content production workflow]
    P --> R[Research / reuse<br/>event-research]
    R --> W[Draft<br/>journalist]
    W --> I[Image research]
    W --> SEO[SEO review]
    W --> GEO[GEO review]
    I --> E{Editor-in-Chief}
    SEO --> E
    GEO --> E
    E -->|approve| OK[Approved draft, local]
    E -->|revise, cycles left| W2[Revision task → SEO → GEO → EIC]
    W2 --> E
    E -->|max cycles or identical revision| U[Unresolved queue for a person]
    E -->|reject| RJ[Rejected, reasons kept as knowledge]
```

## Opportunity scoring (explainable)

Each dimension is a value in [0, 1] **with its reason**, stored in `opportunities.dimensions_json`:

| Dimension | Weight | Basis (no invented statistics) |
|---|---|---|
| relevance | 0.15 | upcoming, not cancelled, inside a site's area |
| public_interest | 0.15 | number of independent sources listing it; editorial register selection |
| local_relevance | 0.10 | distance from the site centre |
| uniqueness | 0.10 | single date vs repeated title |
| timeliness | 0.15 | days until the event (3–21 days ideal) |
| search_potential | 0.10 | named title, venue, official page |
| existing_coverage | 0.10 | already covered by a draft |
| research_completeness | 0.10 | verified / partially verified / unverified / conflict |
| originality | 0.05 | similar recent content |

Recommendations: `individual_article`, `weekend_guide`, `weekly_roundup`, `artist_feature`, `venue_feature`,
`thematic_guide`, `trend_article`, `local_news`, `no_article`. Rules: past, cancelled, already covered or
insufficiently verified events get `no_article`; weekend events with two or more other weekend events go into
the weekend guide unless they are standout (score ≥ 0.9); individual stories need score ≥ 0.65; at most N
stories are selected per week (default 5) and the rest are deferred and reconsidered daily; guides need ≥ 2
verified events (≥ 60 %); overlapping guides (> 50 % shared events) are superseded by the better one.

## Content model

`content_items` (type, opportunity, status, revision count, language) and immutable `content_revisions` with:
headline, introduction, body, sections, related event and venue ids, research references, source references,
claims (sentence → fact ids → sources), image references (licensed only), SEO metadata, GEO metadata,
generation (`deterministic` or `ai`), author agent and run, change note. Reviews (`content_reviews`) store each
reviewer's verdict, findings and actionable feedback per revision. Statuses: drafting, in_review,
revision_requested, approved, rejected, unresolved.

Types: event_article, weekend_guide, weekly_roundup, artist_feature, venue_feature, thematic_guide,
trend_article, local_news.

## Mandatory quality checks (Editor-in-Chief)

| Check | Fails when | Feedback tells the writer |
|---|---|---|
| unsupported_claims | a claim cites no resolvable fact, or a factual sentence (with numbers/dates) is not a claim | which sentences to remove or rewrite |
| dates | a date in the text is not an event date | the wrong dates and the correct ones |
| times | a time is not a verified start time | the valid times |
| venue_names | the event's venue is missing or another venue is named | exact venue names |
| duplicate_content | ≥ 40 % (warn) / ≥ 60 % (fail) overlap with other content | the overlapping content id |
| missing_sources | no source references | attach sources |
| image_rights | an attached image lacks licence evidence | which images to detach |
| repetitive_language | clichés or repeated sentence openings | which phrases |
| popularity_claims | "udsolgt", "populær", "største", "rekord"… without a verified fact | remove |
| process_language | "faktatjek", "ifølge hjemmesiden"… | write facts directly |
| editorial_value | too short, < 2 sections, or missing what/where/when | minimum value required |

SEO or GEO reviews with major findings add feedback. Revision cycles are limited (`max_revisions`, default 2);
a revision identical to the previous one goes straight to the unresolved queue. AI output gets exactly the
same checks.

## Operating it

```powershell
python -m event_universe editorial queue                    # drafts by status
python -m event_universe editorial show <content_id>        # draft, reviews, images
python -m event_universe editorial provenance <content_id> --report docs\reports\x.md
python -m event_universe editorial opportunities --status proposed
python -m event_universe review list                        # agent proposals to canonical data
```
