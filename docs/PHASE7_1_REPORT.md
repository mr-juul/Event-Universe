# Phase 7.1 report — OpenAI API integration and secure provider activation

Date: 2026-11-13. Stopped as instructed: Phase 7.2 not started.

## Status at a glance

| | |
|---|---|
| Implemented | OpenAI Responses adapter, persistent budget, request ledger, provider states, CLI, Control Center page |
| Tested | 26 new tests, all HTTP mocked; full suite 316 OK (290 before) |
| Connected | **No.** `OPENAI_API_KEY` is not set (process, user and machine scopes checked; presence only) |
| Activated | **No.** Profile `openai` inactive; activation requires a successful smoke test |
| Not authorized | Agent use of OpenAI: `ai_authorizations.agent_calls = 0`, locked by trigger; all 9 roles deterministic |

## 1. Approval and scope
The owner approved the OpenAI API (prepaid credits, auto-recharge off, key stored locally). Plan written first:
`docs/PHASE7_1_IMPLEMENTATION_PLAN.md`.

## 2. Credential
Read only from `OPENAI_API_KEY` at call time. Missing on this machine, so per the instructions the smoke test was
not run. Configure: Start → "Edit environment variables for your account" → New user variable
`OPENAI_API_KEY` → restart VS Code/terminals → `python -m event_universe web providers status` shows "present".

## 3. Adapter
`src/event_universe/agents/openai_provider.py`: stdlib HTTPS (`http.client`), connect 10 s / read 60 s, 2 MB body
cap, Bearer auth, `X-Client-Request-Id`, `store: false`, strict `json_schema`, Python re-validation, `x-request-id`
and usage captured. Details: `EVENT_UNIVERSE_OPENAI_INTEGRATION.md`.

## 4. Model
`gpt-6.1-terra`; $1.00 / $0.05 cached / $1.25 cache writes / $5.00 output per 1M tokens; 1.05M context, 128K max
output; structured outputs; checked 2026-11-13. Alternative `gpt-6-luna`. `EVENT_UNIVERSE_AI_COST_MODEL.md`.

## 5. Budget
`src/event_universe/ai_budget.py`, tables `ai_budget_limits` (2.00 / 0.10 / 0.05 USD, down-only by trigger) and
`ai_requests`. Worst-case reservation in `BEGIN IMMEDIATE`, concurrency 1, fail closed on unknown pricing,
reconciliation from actual usage. `EVENT_UNIVERSE_AI_BUDGET.md`.

## 6. Ambiguous outcomes
Timeouts after sending, lost connections, 5xx (except 503), and missing usage → cost unknown; never retried; every
further request blocked until `web providers reconcile`. Idempotency keys refuse duplicates.

## 7. Provider states
Derived: not_configured, credentials_missing, configured, connection_verified, active, disabled,
budget_exhausted, error. Current real state: **credentials_missing**.

## 8. Routing
Unchanged: all 9 roles → `deterministic`. `set_route` refuses OpenAI; `resolve` falls back even if a route is forced
in the database; the agent path refuses; the scheduler never calls OpenAI (tested).

## 9. Control Center
Read-only `/settings/providers/openai` with state, model, credential presence, last test, counts, tokens, cost,
remaining budgets, recent requests/errors and the "connectivity is not agent activation" notice. No controls.

## 10. CLI
`web providers [status | openai test [--again] | openai activate | openai disable | usage | budget [--lower] |
reconcile]`. No command raises or resets a budget.

## 11. Migration
`0009_openai_provider` applied to the real database after backup `var/backup_before_phase7_1.sqlite3`
(integrity ok, foreign keys ok, routes preserved). Schema 0001–0009.

## 12. Tests
`tests/test_phase7_1.py`: missing key, redaction, no credential storage, auth success/failure, timeout, rate
limit, quota, unavailable, server error, valid structured output, invalid JSON, schema violations, refusal,
incomplete, missing usage, pricing, reservation, per-request / Phase 7.1 / Phase 7 ceilings, input cap,
concurrency, idempotency, stale sweep, ambiguous timeout without retry, request-id recording, states, CLI
redaction, smoke test via CLI, read-only page, routing unchanged, scheduler never calls OpenAI, no drafts created.

## 13. Smoke test result
Not run (credential missing). Auth result, model, request id, tokens, cost: none. Spend: **$0.00**.

## 14. Remaining budgets
Phase 7.1 tests $0.10 of $0.10; Phase 7 $2.00 of $2.00; per request $0.05.

## 15. Security
No credential in the database, logs, docs, browser or tests (tests use a fake `sk-proj-TESTONLY...` value and
assert it never appears in the database dump, CLI output or page). HTTPS only; certificate verification on.

## 16. Real system
Content unchanged (6 approved, 2 held); `provider_calls` 0, `external_actions` 0, `ai_requests` 0. Shadow Mode on.
Scheduled task `EventUniverse-Scheduler` re-enabled (Ready).

## 17. Docs and ADRs
New: `EVENT_UNIVERSE_OPENAI_INTEGRATION.md`, `EVENT_UNIVERSE_AI_BUDGET.md`, `EVENT_UNIVERSE_AI_COST_MODEL.md`,
this report. Updated: provider, Control Center and target architecture. ADR-0053–0056.

## 18. Owner actions
1. Set the project spend limit in the OpenAI dashboard (Settings → project → Limits) and confirm auto-recharge off.
2. Set `OPENAI_API_KEY` as a user environment variable; restart VS Code.
3. Run `python -m event_universe web providers openai test` once. If it fails ambiguously, reconcile before anything
   else. Optionally `web providers openai activate` afterwards (no agent is affected).

## 19. Next
Phase 7.2 (agent use) needs a separate decision and a reviewed migration lifting `agent_calls`. Not started.
