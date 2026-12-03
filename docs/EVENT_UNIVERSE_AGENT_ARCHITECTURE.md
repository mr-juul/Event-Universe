# Event Universe — Agent Architecture (Phase 3)

Date: 2026-11-13. Status: implemented and tested (194 tests), running locally in shadow mode. No AI provider is
active; agents run in deterministic no-AI mode (see `EVENT_UNIVERSE_PROVIDER_ASSESSMENT.md`).

Code: `src/event_universe/agents/`. Definitions: `data/agents/catalog.json`. Schema:
`migrations/0004_agents.sql`.

## 1. Principles

1. **One organization, one orchestrator.** Agents never start work; every task is created, ordered, limited and
   recorded by the orchestrator. There is no second scheduler: the existing persistent scheduler (Phase 2) and
   Windows scheduled task (Phase 2.1) drive the `agent_cycle` job.
2. **Agents see the system only through tools.** No database handle, no shell, no files, no network except the
   safe page reader. Every tool call is checked against the agent's permissions and logged, including denials.
3. **Structured in, structured out.** Inputs and outputs are JSON validated against each agent's schema. Text is
   never the only channel.
4. **Deterministic first.** Simple work (verification, scoring, checks, SEO/GEO analysis) is deterministic. AI is
   optional per agent, and is used only when an approved provider is configured. A configured but unavailable
   provider makes tasks *wait*; output is never simulated.
5. **Proposals, not writes.** Canonical events change only through the existing review queue. Drafts stay local;
   approval is not publication.
6. **Everything is traceable.** Workflows, tasks, runs, tool calls, provider calls, research sources, knowledge
   provenance, reviews and decisions are persisted and visible through the CLI.

## 2. Components

```mermaid
flowchart TB
    subgraph Triggers
      N[event_site_linked / event_updated notifications]
      D[daily: trend scan, operations review]
      M[manual CLI]
    end
    S[Existing Scheduler + Windows task] -->|agent_cycle job| O
    N --> O
    D --> O
    M --> O
    O[Orchestrator<br/>workflows, tasks, dependencies, leases, retries, limits] --> R[Agent Registry<br/>versioned definitions]
    O --> X[Agent implementations]
    X -->|ToolBox: permission check + log| T[Tool Registry]
    X -->|optional| P[Provider Manager<br/>approval, health, limits, usage, idempotent calls]
    P --> PV[none / mock / copilot-cli / copilot-actions]
    T --> DB[(SQLite: events, venues, research, knowledge,<br/>opportunities, content, reviews)]
    T --> W[Safe Page Reader<br/>public HTTPS, robots, throttle]
    T --> Q[Review queue<br/>proposals only]
```

| Module | Responsibility |
|---|---|
| `registry.py` | Validates and versions agent definitions (immutable versions keyed by content hash; enable/disable and rollback survive updates). |
| `permissions.py` | Permission vocabulary, forbidden capabilities, tool → permission map. |
| `tools.py` | Tool implementations, `ToolBox` (per-run gateway: permission, call and web-read limits, logging). |
| `orchestrator.py` | Workflow plans, task persistence, dependency resolution, claiming with leases, retries/backoff, waiting, approvals, follow-up workflows, notification intake, daily workflows. |
| `implementations.py` | The ten agents (deterministic logic + optional AI). |
| `providers.py` | Provider interface, `NoAIProvider`, `MockProvider`, `CopilotCliProvider`, `CopilotActionsProvider`, `ProviderManager`. |
| `research.py` | Research store with provenance, reuse, expiry; page fact-matching helpers. |
| `knowledge.py` | Structured knowledge with provenance and expiry (never instructions). |
| `editorial.py` | Content model, opportunity scoring, deterministic composer, mandatory checks, SEO/GEO analysis. |
| `web.py` | Safe page reader and HTML-to-data parser. |
| `settings.py` | Resource limits and editorial settings (owner-editable only). |
| `cli.py` | Observability and control commands. |

## 3. Task model

`agent_tasks`: stable `task_id`, `task_type`, description, priority, status, assigned `agent_id` + `agent_version`,
`input_json` (references), `output_json` + `output_refs_json`, dependencies (`task_dependencies`), timestamps
(created/started/completed/updated), `attempts`/`max_attempts`, `error`, `wait_reason`, estimated/actual cost,
lease owner/expiry, `idempotency_key` (`workflow:step`).

| Status | Meaning |
|---|---|
| `pending` | waiting for dependencies |
| `planned` | ready to run (`run_after` reached) |
| `assigned` | claimed with a lease |
| `running` | executing |
| `waiting` | provider unavailable/pending, daily limit, agent disabled; resumes automatically, attempt not consumed |
| `awaiting_approval` | per-workflow AI budget exceeded; owner runs `tasks approve` |
| `completed` / `failed` / `cancelled` | terminal; dependents of failed/cancelled tasks are cancelled |

**Restarts:** tasks live in SQLite; expired leases are recovered on the next run. **No duplicate output on
retry:** every write is keyed by task (`content_revisions.task_id`, `content_reviews.task_id`, research per
task+subject, opportunities per key, image candidates per URL+content); AI calls are keyed by task+prompt and a
completed call is reused, never repeated; a failed AI call is not retried automatically.

## 4. Workflows

| Workflow | Trigger | Steps (agent) |
|---|---|---|
| `event_intake` | new/updated linked event (notification), CLI | verify (event-research) → enrich (event-enrichment) → assess (editorial-director) |
| `trend_scan` | daily, CLI | scan (trend-intelligence) → select (editorial-director) |
| `content_production` | a selected opportunity | research (event-research, reuse) → draft (journalist) → images (image-research), seo, geo → review (editor-in-chief) → revision cycles |
| `operations_review` | daily, CLI | review (platform-director) |

Relevance is decided at planning time: past, cancelled, removed or out-of-area events produce a completed,
skipped workflow with the reason. Unchanged events are not reprocessed (workflow key includes the event's
content hash). Superseded notifications are skipped.

## 5. Execution limits

Central settings (`limits list|set`): tasks per batch (25), retries (3), concurrent tasks (1), new workflows per
cycle (10), AI calls per workflow (6) and per day (20), estimated cost per workflow (0.50) and per day (1.00),
research TTL, revision cycles (2), weekly story cap. Per agent: tool calls, web reads, AI calls, attempts.
Limits never fail silently: tasks wait or await approval with the reason recorded.

## 6. Phase 3.0 implementation plan (as executed)

| Sub-phase | Delivered |
|---|---|
| 3.0 Architecture & provider investigation | EventCPH runtime read (not modified); provider assessment; this document; permission model. |
| 3.1 Agent foundation | Migration 0004; registry; catalog of 10 agents; orchestrator; dependencies; leases; logging; CLI. |
| 3.2 AI provider | Provider interface; no-AI mode; mock; Copilot CLI and Actions adapters; approval gate; limits; usage; health. |
| 3.3 Research intelligence | Safe page reader; research store with provenance and reuse; verification and enrichment; review-queue proposals. |
| 3.4 Editorial intelligence | Explainable scoring; clustering (weekend guides vs individual stories); content model; drafting. |
| 3.5 Editorial quality | SEO, GEO, image research with rights evidence; Editor-in-Chief checks; bounded revisions; unresolved queue. |
| 3.6 Operational integration | `agent_cycle` via existing scheduler; recovery; monitoring; real end-to-end run on local data. |
