# Phase 3 report: Central Agent Engine and Editorial Intelligence

Date: 2026-11-13. Everything ran locally on the owner's Windows PC.

**Constraints held:**
- No Git, no repository, no push, deploy or publish, and no Node.js.
- No paid or AI provider was activated: 0 provider calls.
- Shadow mode stayed on: 0 external actions.
- EventCPH, FirstServed and Motels.dk were not modified. EventCPH was only read, for the provider assessment.

## Deliverables

| Deliverable | Location |
|---|---|
| Provider assessment (Phase 3.0, including the Copilot runtime investigation) | `EVENT_UNIVERSE_PROVIDER_ASSESSMENT.md` |
| Agent architecture and implementation plan | `EVENT_UNIVERSE_AGENT_ARCHITECTURE.md` |
| Agent catalog | `EVENT_UNIVERSE_AGENT_CATALOG.md`, source `data/agents/catalog.json` |
| Editorial workflow | `EVENT_UNIVERSE_EDITORIAL_WORKFLOW.md` |
| Permission model | `EVENT_UNIVERSE_PERMISSION_MODEL.md` |
| Updated target architecture, migration plan, ADRs | `EVENT_UNIVERSE_TARGET_ARCHITECTURE.md`, `EVENT_UNIVERSE_MIGRATION_PLAN.md`, `docs/ADR.md` (ADR-0023 to ADR-0030; ADR-0007 amended) |
| Real end-to-end evidence | `docs/reports/phase3_demo_provenance.md` (approved draft), `docs/reports/phase3_demo_unresolved.md` (draft held back by the Editor-in-Chief) |
| Inactive GitHub Actions template for a future provider | `deploy/github/event-universe-agent.yml` |

Code is in `src/event_universe/agents/` (13 modules) and `migrations/0004_agents.sql`. CLI integration is in `cli.py`, with `agent_cycle` added to the scheduled worker. Two small extensions:
- `review.py` and `events.py` now accept reviewed proposals for `ticket_url`, `category` and `organizer_name`.
- `operations.py` treats notifications as consumed by the agent cycle.

## Completion criteria

| # | Criterion | Evidence |
|---|---|---|
| 1 | Central agent registry works | 10 agents, versioned (journalist@2 and editorial-director@2 in the operational DB), enable/disable, rollback. Tests: `RegistryTests`. |
| 2 | Orchestrator coordinates multiple agents | 4 workflow types and 8 agents in one content chain. Real run: 344 tasks. Tests: `OrchestratorTests`, end-to-end tests. |
| 3 | Tasks persist across restarts | SQLite tasks with leases. An expired lease is recovered by a new orchestrator instance (test). |
| 4 | Dependencies | `task_dependencies`, pending→planned promotion, dependents cancelled on failure and resumed on retry (tests). |
| 5 | Permissions enforced | `ToolBox` checks and logs every call. A real catalog gap was caught by enforcement during development and fixed (see below). Tests: `ToolPermissionTests`. |
| 6 | Provider abstraction works | none, mock, copilot-cli and copilot-actions, with approval gate, health, limits, usage, idempotent calls (tests with fake subprocess and fake GitHub API). |
| 7 | Approved Copilot mechanism evaluated | Assessment: it cannot be reused without modifying EventCPH. Two independent adapters were built; both report unavailable until installed or approved. |
| 8 | Research stored and reused | 91 research records with sources. Content workflows reused intake research: 89 page reads in total for 107 events plus 8 stories. |
| 9 | Opportunities evaluated | 97 opportunities, every dimension with a recorded reason. Weekend clustering, weekly cap, deferral and daily reconsideration. |
| 10 | Drafts generated | 8 local drafts, each sentence a cited claim. |
| 11 | Editor-in-Chief reviews and rejects | 11 mandatory checks with actionable feedback, bounded revisions, unresolved queue. On real data: 6 approved, 2 unresolved. |
| 12 | SEO/GEO and image research integrated | Every draft has SEO metadata, GEO metadata with schema.org Event from verified facts, and image candidates with rights status. |
| 13 | Resource usage monitored | `usage`, `limits`, `agents history`; per-run tool, AI and cost counters; daily and per-workflow budgets. |
| 14 | Workflows observable through the CLI | `agents list/show/history`, `tasks list/show`, `workflows list/show`, `provider status`, `usage`, `editorial queue/show/opportunities/provenance`, `research list/show`, `tasks list --status failed`. |
| 15 | All tests pass | 195 of 195 (below). |

## Real end-to-end demonstration (operational DB `var/event_universe.sqlite3`)

The DB was backed up first to `var/backup_before_phase3_demo.sqlite3`. The run consumed the full notification backlog (110 jobs) through bounded agent cycles: at most 10 new workflows and 25 tasks per cycle.

| Step | Result |
|---|---|
| Discovery → intake | 107 `event_intake` workflows: 107 event_site_linked notifications consumed, plus 3 event_updated notifications |
| Verification | 89 official event pages read (robots.txt respected, ≥2 s per host), 2 unreachable. Research: 80 verified, 8 partially verified, 2 unverified, 1 date conflict |
| Enrichment | 91 relation records, 23 venue records, 22 source-reliability records |
| Opportunities | 8 individual stories selected and drafted; 56 deferred by the weekly cap and reconsidered daily; 27 recorded as `no_article` (weekend cluster or insufficient verification); guides and venue features deferred until enough research exists |
| Drafting, images, SEO, GEO | 8 drafts. 61 image candidates, all `unknown` rights (no licence evidence found), so none attached. SEO and GEO metadata on every revision |
| Editor-in-Chief | 6 approved; 2 unresolved (one too thin to have editorial value, one 72 % similar to another brief) |
| Proposals to canonical data | Ticket links and categories go to `review_items` for a person. False positives found on real pages were rejected with notes (see below) |
| Publication | none; external actions 0, AI calls 0 |

The approved example is in `docs/reports/phase3_demo_provenance.md`: *"Eva Dahlgren i DR Koncerthuset: onsdag d. 25. november"*. It traces:
- the event and its sources
- the research, with verified facts and their basis
- the opportunity score with nine reasons
- every claim, with its sources
- the SEO, GEO, image and editorial reviews
- the full task trail (agent@version, tool calls, decisions)

Operational integration was verified as follows:
- Schedule `agents:cycle` runs every 30 min.
- The Windows task was re-enabled.
- A triggered scheduled run completed: `agent_cycle` succeeded, 0 alerts.

## What the real data taught (all fixed, with regression tests)

| Finding on real pages | Fix |
|---|---|
| VEGA event pages embed a calendar where another event's "AFLYST" label sits right after this event's title, which produced 9 false cancellation proposals in total. They were proposals only, and none was applied. | Cancellation and sold-out signals now come only from structured data or the page's own title. The 9 proposals were rejected with an explanation. |
| Ticket links pointed to login walls, generic shop pages and general "ticket types" pages | Only vendor or event-specific ticket links are kept; 15 proposals were rejected. |
| Venue names leaked into performer names; national teams were treated as artists | Venue is stripped from performer names; sport is excluded from artist features. |
| Category was guessed from the venue alone ("VEGA Backstage" is a guided tour) | Only title-based categories are proposed; 2 proposals were rejected. |
| Date-only register events whose official page states "Koncertstart: 20.00" | That start time is now a verified research fact. The canonical record is unchanged. |
| Briefs were repetitive or thin; identical revisions looped | Varied phrasing; an "also at this venue" section built from verified events; identical revisions go straight to the unresolved queue; a revision drops shared sections after duplicate feedback. |
| Research-incomplete guides and capped stories were declined permanently | They are now deferred and reconsidered by the daily selection. |
| Missing tools for two agents (`review.record`, `opportunity.get`) | Caught by permission enforcement; catalog updated (new versions). |

## Honest assessment

- **Orchestration, provenance, permissions, limits and quality gates are working and tested.**
- **Deterministic drafts are factual event briefs, not journalism.** They are accurate, sourced and checked, but
  plain. Original angles, context and prose need an approved AI provider. The architecture is ready for one: the
  journalist and the Editor-in-Chief use it when configured, and the same checks apply to AI drafts.
- **No image is usable yet.** No official page documented a licence, so 61 candidates were recorded with rights `unknown`. This is the correct conservative outcome.
- **Research written by earlier code versions in the demo DB is not rewritten.** Each record shows the agent version that produced it. It is refreshed when the TTL expires (7 days) or the event changes.

## Test results

`python -m unittest discover -s tests -t .` gives **195 tests, OK**.

| Group | Tests |
|---|---|
| Existing Phase 1 to 2.1 tests, unchanged | 143 |
| `tests/test_agents_core.py`: registry, permissions, tools, settings, knowledge, schema, research, web reader, scoring, composer, checks | 27 |
| `tests/test_agents_orchestration.py`: tasks, dependencies, recovery, retry without duplicates, failures, limits, waits, approvals, providers (mock, CLI, Actions), usage, revision limits, stalled revisions, deferred stories, cancellation evidence, scheduler integration, shadow mode, audit, CLI | 22 |
| `tests/test_agents_e2e.py`: discovered event to approved draft with provenance; weekend guide instead of near-identical articles; start time from the official page | 3 |

No test makes network or AI calls. Mock providers are used, and the mock provider refuses to run outside tests. A real provider test is a separate manual command: `provider test --confirm`. It currently refuses because no provider is configured.

## Decisions for the owner

1. **AI provider.** Option A is a local Copilot CLI, which needs Node.js or WinGet and a login. Option B is copilot-actions, which needs an own private repository and a token. Either way, set `EVENT_UNIVERSE_AI_APPROVED` and the daily budget. See `EVENT_UNIVERSE_PROVIDER_ASSESSMENT.md`.
2. Work through `review list`: 44 ticket links and 1 title proposal.
3. Work through `editorial queue --status unresolved`: 2 drafts.
4. Weekly story cap: the default is 5. It was raised to 8 during the demo and has been restored.
5. Image rights: request press-kit permission from key venues, or accept publishing without images.

Phase 4 has **not** been started.
