# Event Universe provider architecture

Status: **no AI provider is active.** Every agent role resolves to the deterministic profile. Nothing in the Control
Center can activate a profile.

## Model

- `provider_profiles`: profile_id, kind (`none`, `mock`, `copilot-cli`, `copilot-actions`), model, capabilities,
  config, `auth_ref` (name of an environment variable, never a secret), timeout, max_retries (0–3),
  rate_limit_per_minute, max_input_tokens, max_output_tokens, cost per 1k input/output tokens, active, note.
- Seeded profiles: `deterministic` (active, kind none), `mock` (tests only), `copilot-cli`, `copilot-actions`
  (inactive).
- `provider_routes`: role → profile. Roles: research, enrichment, writing, editorial_review, seo, geo,
  image_research, planning, operations. Agents map to roles in `ROLE_OF_AGENT`.

## Resolution (`ProviderRegistry.resolve`)

1. Look up the agent's role and the routed profile.
2. Kind `none` → deterministic.
3. Profile inactive → deterministic ("profile is inactive").
4. Kind not in `EVENT_UNIVERSE_AI_APPROVED` (mock exempt) → deterministic ("not approved by the owner").
5. Otherwise the profile is used. `build_for_profile` refuses the mock outside tests
   (`EVENT_UNIVERSE_TEST_PROVIDER=1`).

The Orchestrator resolves per task when it created its own manager (`_manager_for`); an injected manager (tests,
CLI) keeps full control. Route changes are audited (`provider.route`).

## Limits (`ProfiledProvider`)

- Input cap: estimated prompt tokens (characters / 4) above `max_input_tokens` → refused before sending.
- Rate limit: calls for the provider in the last minute ≥ `rate_limit_per_minute` → unavailable (retry later).
- Retries: only `ProviderUnavailable` (never reached the provider), at most `max_retries`. Model failures are never
  retried.
- Output cap: responses above `max_output_tokens` are rejected.
- Cost: estimated from declared prices when the provider reports no actual cost.
- Existing `ProviderManager` budgets, approval and the `provider_calls` ledger still apply on top.

## Availability

`availability()` runs no health check for inactive profiles (no process start, no network). Visible read-only at
`/settings/providers`, on `/editorial/monitoring`, and via `python -m event_universe web providers`.

## Activating a provider later (not done)

Phase 7.0 evaluated the options (`docs/PHASE7_PROVIDER_EVALUATION.md`): recommended the OpenAI API with a prepaid
cap (needs a new `openai-api` provider kind); alternative Copilot CLI under the existing Copilot Pro if the owner
confirms the licence. GitHub Models is retired (30 July 2026); Copilot Actions is excluded (Git, EventCPH pattern).
Awaiting owner approval.

Requires an owner decision, installation/credentials outside the database, `EVENT_UNIVERSE_AI_APPROVED`, a budget,
setting `active = 1` on the profile and routing a role to it — a deliberate, audited change outside the Control
Center.

## Phase 7.1: OpenAI API (connectivity only)

Profile `openai` (kind `openai-api`, model `gpt-6.1-terra`, `auth_ref = OPENAI_API_KEY`) added by migration
0009, inactive. The adapter is `agents/openai_provider.py` (Responses API, stdlib HTTPS, strict structured output,
independent validation). Every request is reserved and reconciled in `ai_requests` against hard ceilings
(`ai_budget.py`). `ai_authorizations.agent_calls = 0`: the registry resolves every role to deterministic,
`set_route` refuses OpenAI and the agent path refuses. Provider state is derived (not configured, credentials
missing, configured, connection verified, active, disabled, budget exhausted, error). See
`EVENT_UNIVERSE_OPENAI_INTEGRATION.md`, `EVENT_UNIVERSE_AI_BUDGET.md`, `EVENT_UNIVERSE_AI_COST_MODEL.md`,
ADR-0053 to ADR-0056.
