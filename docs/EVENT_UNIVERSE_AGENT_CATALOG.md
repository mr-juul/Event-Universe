# Event Universe — Agent Catalog

Date: 2026-11-13. Source of truth: `data/agents/catalog.json` (loaded with `python -m event_universe agents sync`,
also on `init` and at the start of every `agent_cycle`). Each change to a definition creates a new immutable
version; the active version and enabled flag are visible in `agents list` and `agents show <id>`, and a
version can be re-activated with `agents activate <id> <version>`. Performance history (runs, completions,
failures, waits, denials, tool calls, AI calls, cost, average duration) is computed from `agent_runs`.

Every definition carries: id, name, role, description, responsibilities, versioned instructions (used as the
AI prompt preamble), input and output JSON schemas, tools, permissions, limits (tool calls, web reads, AI
calls, timeout, attempts), provider configuration (`execution`: deterministic / ai_optional / ai_required,
optional model and credit cap) and enabled status.

| Agent | Role | Execution | Task types | What it does deterministically | What AI adds (when approved) |
|---|---|---|---|---|---|
| `platform-director` | operations | deterministic | operations_review | Daily health summary: open tasks per agent, waiting reasons, failures, provider health, quality counts, alerts; bottlenecks and ≤5 recommendations; stored as `operational_summary` knowledge. | — |
| `editorial-director` | editorial strategy | deterministic | assess_event, select_opportunities | Explainable scoring of each event (9 dimensions, each with a reason); weekend clustering; weekly story cap; selects/defers/declines guide and feature opportunities; reconsiders deferred stories daily. | — (rules are explicit by design) |
| `event-research` | research | deterministic | verify_event, research_story | Classifies sources (official / secondary / unverified); reads the official event page; confirms title, date, time, venue, ticket link; detects cancellation signals near the event's own title; stores research with provenance; proposes cancellations and ticket links via the review queue; reuses research while valid. | — |
| `event-enrichment` | enrichment | deterministic | enrich_event | Infers category (with basis), performers (venue stripped), related events at the same venue or with the same performer; venue knowledge; proposes missing category via review. | — |
| `trend-intelligence` | trends | deterministic | scan_trends | Weekend clusters, weekly roundup, busy venues, recurring performers (counted dates, never popularity), seasonal themes (e.g. Christmas), new-event activity change. | — |
| `journalist` | writing | ai_optional | draft_content, revise_content | Factual Danish briefs and guides composed only from verified facts; every sentence is a claim with sources; "also at this venue" context from verified events; varied phrasing; revision variant on duplicate feedback. | Original prose and angles; must cite fact ids; output re-bound to facts and checked like any draft. |
| `image-research` | images | deterministic | research_images | Candidate images from official pages (og:image, JSON-LD, page images); rights `unknown` unless a JSON-LD licence for that image exists; restrictive licences marked `restricted`; unrelated/logo images flagged; never downloads. | — |
| `seo` | seo | deterministic | seo_review | Headline length and entity, meta description, structure, search intent, internal link candidates, slug; metadata proposal only. | — |
| `geo` | geo | deterministic | geo_review | Entity coverage, direct answers (when/where), source attribution, factual consistency, schema.org `Event` JSON-LD from verified facts only. | — |
| `editor-in-chief` | editorial quality | ai_optional | editorial_review | Mandatory checks (unsupported claims, dates, times, venue names, duplicates, sources, image rights, clichés/repetition, popularity, process language, editorial value); actionable feedback; bounded revisions; stalled revisions to the unresolved queue; independent of the author. | A stricter second opinion only; AI can never approve over failed checks. |
| `geo-distribution` | distribution | deterministic | distribute_events (hourly) | Full coordinate-based recalculation of event-site links after bulk imports; town-level placement of events without coordinates (town centre from `data/dk_towns.json`, only for known towns); removes town placements that no longer fit; reports events outside every site by nearest town (coverage gaps) and active sites without events. Never changes event data. | — |
| `site-design` | design | deterministic | design_sites (every 6 hours, and when a site is created) | Keeps every site on the house style (design 2.0, the EventCPH D2.1 design, accent `#234fdb`): global design and accent, removes site design overrides and colour tokens that fail the contrast rules, sets wordmark and tagline when missing; reports sites with too few approved images. Every change is a versioned configuration revision. | — |

### Review 2026-12-03

All agents were checked against what their implementation actually calls. Tools nothing uses were removed with
their permissions (least privilege): `editorial-director` knowledge.write; `event-research` knowledge.read and
venue.get; `event-enrichment` knowledge.read; `journalist` knowledge.read and research.get; `image-research`
web.read_page (it works from stored research; web reads 6 → 0); `seo` content.related; `geo` event.get and
venue.get; `editor-in-chief` content.similar, research.get and venue.get. The Editorial Director's tool-call
limit went from 400 to 200. `geo` is renamed "GEO Agent (AI search)": it optimises drafts for generative search
and is unrelated to geography, which is the new `geo-distribution` agent's job. Periodic workflows
(`geo_distribution`, `site_design`) start from the agent cycle; START.cmd runs a scheduler cycle every 5 minutes
while the system is running.

## Versions in the local operational database (2026-11-13)

| Agent | Version | Change |
|---|---|---|
| journalist | 2 | added `event.list_upcoming` for the "also at this venue" section |
| editorial-director | 2 | larger tool budget for reconsidering deferred stories |
| all others | 1 | initial |

## Instructions

Full, versioned instructions are in the catalog and returned by `agents show <id>` with their SHA-256 hash.
They are written for AI execution (role, evidence rules, untrusted-input rule, structured output contract) and
are mirrored by the deterministic implementations, so behaviour is the same whether or not AI is enabled.
