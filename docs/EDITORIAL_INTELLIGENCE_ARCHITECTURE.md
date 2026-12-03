# Editorial intelligence architecture (Phase 8.3)

Event Universe's editorial production line, from event discovery to distribution readiness. Everything below is
implemented and deterministic; AI stays locked (see "AI" at the end).

## One line, one engine

There is no second workflow engine. Workflow state – tasks, dependencies, retries, timeouts (leases), idempotency
keys, pause/resume and audit – stays in the Phase 3 orchestrator (`agents/orchestrator.py`). Phase 8.3 adds:

| Piece | Module | Role |
|---|---|---|
| Research dossiers | `intelligence/dossiers.py` | Versioned, provenance-bound facts per event (5 statuses) |
| Discovery read model | `intelligence/discovery.py` | New events, material changes, cancellations, duplicates, source credibility |
| Trend findings | `intelligence/trends.py` | Counted patterns per global / region (site group) / site scope |
| Planning | `intelligence/planning.py` | Briefs with similarity, duplicate, coverage, geography and value guards |
| Article production | `intelligence/production.py` | Underrubrik, fact box, quote rule, SEO fields, revision record |
| Image research | `intelligence/image_research.py` | Request → candidates → checks → review → human decision → link |
| Content distribution | `intelligence/distribution.py` | Eligibility snapshot per (article, site), local variants |
| Production-line view and glue | `intelligence/pipeline.py` | Stage trace, follow-up hooks, scheduled jobs, dashboard, exceptions |
| Editorial Studio | `web/views_studio.py` | Control Center pages (`/studio`) |

```mermaid
flowchart LR
  D[Discovery<br/>scheduled sources] --> R[Research<br/>event-research]
  R --> V[Fact verification<br/>dossier]
  V --> T[Trends<br/>trend-intelligence]
  T --> P[Planning<br/>editorial-director + planner]
  V --> P
  P --> W[Production<br/>journalist, seo, geo]
  W --> I[Image research<br/>optional]
  W --> E[Editor-in-Chief<br/>12 mandatory checks]
  I -.never blocks.-> E
  E -->|approved| X[Site eligibility]
  E -->|documented exception| H[Human]
  X --> Z[Distribution readiness<br/>calculated only]
```

## How the steps connect

* Agent steps run as orchestrator tasks. After each completed task the orchestrator calls
  `pipeline.after_task()`: research → dossiers refreshed; draft → brief linked, revision reason and source changes
  recorded; image research → candidates enter the image workflow; Editor-in-Chief → brief marked produced and
  distribution recalculated; trend scan → findings recorded. A failing follow-up is logged and audited
  (`pipeline.follow_up_failed`) and never undoes the step.
* Before a selected opportunity becomes a production workflow the orchestrator calls `pipeline.gate_production()`
  (planning guard). Duplicates are merged into the existing article, near duplicates and low-value or
  geographically incoherent ideas are rejected with a recorded reason.
* Steps that are not agent tasks run as scheduled jobs (`editorial:*` schedules) through the existing scheduler and
  worker: dossiers (6 h), trends (24 h), planning (24 h), image needs (12 h), distribution (6 h). Discovery and
  updates stay the `ingest:*` schedules; production and Editor-in-Chief stay the `agents:cycle` schedule.

## Guarantees

* **No skipped quality control.** Approval only happens in `ContentStore.decide()` after the Editor-in-Chief recorded
  its review with all 12 checks; the stage trace is derived from the records each step writes.
* **Idempotency and restarts.** Workflows and tasks have unique idempotency keys; dossiers store a new version only
  when the fingerprint changes; trend findings, briefs, image requests and distribution rows are keyed; a commission
  starts at most one workflow; schedule slots are part of job keys.
* **Pause/resume.** Scheduler pause (`scheduler_state.paused`) stops every scheduled step; the agent pause disables
  `agents:cycle`.
* **Audit.** Every new dossier version, finding, brief decision, comment, variant, image decision and failed follow-up
  is in `audit_log`; media changes also in `media_history`.

## Deterministic now, AI later

| Deterministic and must stay so | Deterministic now, may use AI later (after owner approval) |
|---|---|
| Source hierarchy, fact statuses, dossiers | Reading and summarising official pages (event-research) |
| Trend counting and thresholds | Wording of angles (trend-intelligence, editorial-director) |
| Planning guards (similarity, value, geography, caps) | Article text (journalist), bound to dossier facts |
| 12 mandatory checks and hold rules | Stricter-only second opinion (editor-in-chief) |
| Rights decisions (always a person) | Candidate search (image-research), never approval |
| Eligibility and distribution | Meta text proposals (seo) |

No agent can call a model in Phase 8.3: AI authorization is not granted, every role routes to `deterministic`, and
`agent_calls` stays locked (Phase 7.1).
