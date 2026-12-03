# Phase 7 audit (Phase 7.0: before AI integration)

Backup: `var/backup_before_phase7.sqlite3` (7,180,288 bytes, made with the SQLite online backup API, integrity
`ok`). The scheduled task `EventUniverse-Scheduler` was disabled during the work.

## 1. Provider architecture (as of Phase 6)

- Agents call `ctx.ai(...)` only when `ctx.use_ai` is true. Every agent has a deterministic path; AI output is
  validated against a schema; the Editor-in-Chief's AI opinion may only make a verdict stricter.
- `ProviderRegistry` routes roles to profiles. Every role routes to `deterministic`; `copilot-cli` and
  `copilot-actions` are inactive.
- Provider kinds are limited by a CHECK constraint: `none`, `mock`, `copilot-cli`, `copilot-actions`. A new kind
  such as `openai-api` needs a migration that rebuilds `provider_profiles`.
- Budgets (`max_ai_calls_per_day`, `max_estimated_cost_per_day`, per workflow), owner approval
  (`EVENT_UNIVERSE_AI_APPROVED`) and the `provider_calls` ledger with idempotent request keys already exist.
- `copilot-actions` depends on a GitHub repository, which the rules exclude because it means Git and resembles the
  EventCPH workflow. GitHub Models was retired on 30 July 2026. See `PHASE7_PROVIDER_EVALUATION.md`.

## 2. The two legacy held drafts (Phase 6 limitation 1)

| Draft | Evidence found | Result |
|---|---|---|
| Gregory Porter Christmas Wish i Tivoli (3497ca36…) | Editor-in-Chief review of revision 3: `editorial_value` failed (44 words). Run `53507a59…` recorded `revise -> unresolved` with no stall note. 2 earlier revision requests; `max_revisions` 2 and never changed | **reconstructed**: `failed_check:editorial_value` + `revision_limit` |
| almost monday … DR Koncerthuset (f01bcfed…) | Review of revision 3: `duplicate_content` failed (72 % overlap). Run `878662ab…` recorded "revision is identical to the previous one" and `revise -> unresolved` | **reconstructed**: `failed_check:duplicate_content` + `stalled_revision` |

Every reason carries its evidence (review id, run id and text, revision count, settings audit). Neither draft was
approved or changed: both stay `unresolved` for a person. If the evidence had been incomplete, the decision would
have been marked `legacy_missing` with reason `legacy_missing_provenance`; nothing was invented.

The new fact framework also shows that the second draft's event date is not verified on an official source. That
is one more reason a person must look at it.

## 3. Fact verification (Phase 6 limitation 3)

- Before: the gate checked only whether `date` was among the research's verified facts, plus a conflict flag.
- Research already records verified facts (official sources only), unverified claims with source references, and
  date conflicts. Source records carry price fields, and ticket links carry human decisions. Nothing combined these
  into per-fact records.
- Probe on the real database with the new framework (read-only): all 6 approved articles still pass the essential
  facts (date, venue, performer verified on official sources). Only the already-held "almost monday" draft has an
  unverified essential fact (the date). The first version of the gate also held articles for a stated ticket URL; it
  was corrected to key-level rules (see `EVENT_UNIVERSE_EDITORIAL_GOVERNANCE.md`) before any use.

## 4. Site-exception API (Phase 6 limitation 2)

Token-only and site-bound, but with no request limit: one service could flood requests, and invalid-token attempts
were unlimited.

## 5. Multi-site governance (Phase 6 limitation 4)

Only `eventcph.dk` exists in the real database. Phase 6 tests used three sites in some cases. Phase 7.0 adds a
dedicated three-site test fixture; no fictional site was added to the operational database.

## 6. What Phase 7.1–7.5 will need (after approval)

- A provider kind for the approved route (or installation of Copilot CLI and PowerShell 7 for route A).
- Role prompts and structured schemas for all agents. Today only the journalist (`DRAFT_SCHEMA`) and the
  Editor-in-Chief (`EIC_AI_SCHEMA`) have AI paths; research, enrichment, SEO, GEO, image and trend use deterministic
  logic only.
- Production traces per article (agent contributions, sources, facts, revisions, usage). The data exists in
  `agent_runs`, `tool_calls`, `provider_calls`, `content_reviews`, `editorial_decisions` and research, but there is no
  combined view yet.
