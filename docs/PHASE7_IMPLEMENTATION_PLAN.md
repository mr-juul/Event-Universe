# Phase 7 implementation plan

Rules: local Windows, Python stdlib, no Node.js/npm, no Git, no deployment or publishing, no social media, no paid
service without explicit approval, Shadow Mode on, backup before each migration, all existing tests stay green.

## Phase 7.0 (done): readiness, no AI

| Step | Result |
|---|---|
| Provider evaluation | `docs/PHASE7_PROVIDER_EVALUATION.md` (recommendation D: OpenAI API with a prepaid cap; alternative A: Copilot CLI under Copilot Pro) |
| Legacy held drafts | Migration 0008 adds `editorial_decisions.provenance`. `web legacy-holds [--apply]` reconstructs reasons only from evidence, otherwise marks them `legacy_missing`. Both real holds were reconstructed; their status is unchanged |
| API rate limiting | `site_api_requests`; per site 5/min and 50/day, counted only on that site's token; unknown tokens limited per client address (10 per 10 min) without affecting valid tokens; 429 with `Retry-After` |
| Fact verification | `fact_verification.py`: per-event facts (date, time, venue, ticket price, ticket availability, performer, other) with claim, source, authority, status, timestamp, conflicts or variants, and provenance. The essential facts gate automatic approval; optional facts gate it only when an article states them. Shown on the draft page |
| Multi-site tests | `tests/test_phase7_readiness.py`: three sites, different geography and membership, an exception on one site, an inactive site, escalation and re-approval, independent eligibility |

**HARD STOP: approval of provider and cost model required.**

## Phase 7.1: provider integration (after approval)

- **Route D:**
  - Migration 0009 rebuilds `provider_profiles` with kind `openai-api` and the profile is seeded inactive.
  - `OpenAIProvider` uses stdlib `urllib`, JSON-schema output, request ID, exact usage and error classification (auth, rate limit, server, invalid).
  - The key is read from the environment variable named in `auth_ref`; it is never logged.
- **Route A:** install PowerShell 7 and Copilot CLI (WinGet). Harden `CopilotCliProvider`: empty working directory, no tools, `--no-ask-user`, measured overhead.
- **Activation:** the profile becomes active only through an audited CLI command, with the owner approval variable and a budget.

## Phase 7.2: role agents

Role prompts and schemas for research extraction, enrichment, journalist, trend, SEO, GEO, image research and the
Editor-in-Chief review. Deterministic fallbacks stay. AI output never becomes a verified fact without an official
source, and the Editor-in-Chief's 11 checks and fact gates remain authoritative. Prompts are documented in
`EVENT_UNIVERSE_AGENT_PROMPTS.md`.

## Phase 7.3: shadow pilot

5–10 real events across categories and venues, one article per event at most, through the existing workflow, with
a budget ceiling. No publishing.

## Phase 7.4: monitoring

Production dashboard and per-article traces (agent contributions, sources, facts, revisions, decisions, usage and
cost), cost per article, source diversity and duplicate warnings. Deterministic, AI-generated and human outputs are
labelled separately.

## Phase 7.5: scheduler

Use the existing scheduler and orchestrator: daily production limits, per-agent limits, budget limits, bounded
retries, idempotent request keys, recovery after restart, pause and resume.

## Phase 7.6: tests, security review, documentation

Add `PHASE7_REPORT.md`, `EVENT_UNIVERSE_AI_OPERATIONS.md`, `EVENT_UNIVERSE_AGENT_PROMPTS.md` and
`EVENT_UNIVERSE_AI_COST_MODEL.md`, plus updates to existing docs and ADRs.
