# Phase 7.1 implementation plan — OpenAI API integration and secure provider activation

Written before coding (2026-11-13). Scope is set by the Phase 7.1 master prompt and the owner's authorization
of the OpenAI API. Phase 7.2 (agent use) is not part of this plan.

## Audit findings

- `agents/providers.py` defines the provider protocol (`health/submit/poll`), the exception taxonomy
  (`ProviderUnavailable`, `ProviderFailed`, `LimitReached`, `ProviderConfigError`) and `ProviderManager`, which
  records `provider_calls` for agent work. `agents/provider_registry.py` maps the 9 routed roles (10 agents) to
  profiles; every role is routed to `deterministic`.
- `provider_profiles.kind` has a CHECK constraint without `openai-api`; `provider_routes` references it. Adding a
  kind needs a table rebuild that preserves routes and foreign keys.
- There is no persistent money budget: limits are per day and per workflow, in estimated units.
- Credential check (presence only, value never read into output): `OPENAI_API_KEY` is **not set** in the process,
  user or machine environment. The smoke test is therefore not run in this phase; everything is implemented and
  tested against a mocked transport.

## Model

`gpt-6.1-terra` (Responses API, structured outputs, 1,050,000-token context, 128,000 max output, reasoning effort
`none`..`max`). Prices checked 2026-11-13 on the model page: input $1.00, cached input $0.05, cache writes $1.25,
output $5.00 per 1M tokens; prompts above 272K input tokens cost 2x input and 1.5x output. Chosen because it is the
model OpenAI describes for "clear, natural writing" — the later journalist workload — while a connectivity test with
it costs well under one cent. `gpt-6-luna` ($0.10 / $0.50) is documented as the cheaper alternative for
high-volume classification. Model and prices live in the provider profile, never in agent code.

## Design

1. **Migration 0009** — rebuild `provider_profiles` with kind `openai-api`; seed inactive profile `openai`
   (model, `auth_ref = OPENAI_API_KEY`, pricing with source and date, 60 s timeout, 0 retries, 4,000 input /
   1,200 output token caps); `ai_budget_limits` (2.00 / 0.10 / 0.05 USD, triggers forbid raising or deleting);
   `ai_authorizations.agent_calls = 0` (trigger forbids granting — a later migration must lift it);
   `ai_requests` ledger (no payloads, no credentials).
2. **`ai_budget.py`** — pricing parsed fail-closed; worst-case reservation in `BEGIN IMMEDIATE`; concurrency 1;
   unknown costs block everything until reconciled; stale reservations released, stale sends become
   `outcome_unknown`; idempotency keys; `lower_limit` (down only) and `reconcile` (audited, note required).
3. **`agents/openai_provider.py`** — stdlib HTTPS transport with separate connect/read timeouts and a bounded body;
   the key read from the environment at call time; `X-Client-Request-Id` = application request id; `store: false`;
   strict `json_schema`; independent Python validation; error mapping (401/403/429/4xx/503 = no charge;
   timeout after send, connection lost, 5xx other than 503 = `outcome_unknown`); redaction of the key value and
   key-shaped strings. `submit()` (the agent path) always refuses in Phase 7.1.
4. **Registry** — `openai-api` profiles are built by the registry with the ledger; `resolve()` falls back to
   deterministic unless agent calls are authorized; `set_route()` refuses OpenAI.
5. **State** — derived, never stored: not_configured, disabled, credentials_missing, budget_exhausted, error,
   active, connection_verified, configured.
6. **CLI** — `web providers [status | openai test [--again] | openai activate | openai disable | usage |
   budget [--lower KEY USD] | reconcile ID --cost USD --note TEXT]`. No command raises or resets a budget.
7. **Control Center** — read-only `/settings/providers/openai`: state, model, credential present/missing, last
   test, counts, tokens, cost, remaining budgets, recent requests and errors; "connectivity is not agent
   activation" notice; no activation controls.
8. **Tests** — `tests/test_phase7_1.py`, all HTTP mocked.
9. **Docs** — PHASE7_1_REPORT, OPENAI_INTEGRATION, AI_BUDGET, AI_COST_MODEL, architecture updates, ADR-0053–0056.

## Safety

Backup `var/backup_before_phase7_1.sqlite3` taken and the scheduled task disabled before migrating; the task is
re-enabled at the end. No Node, Git, deployment, publishing or social actions. Shadow Mode unchanged.
