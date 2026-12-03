# Phase 6 implementation plan

Constraints: local Windows, Python stdlib, no Node/Git/deploy/publishing/social/AI calls/paid services, Shadow
Mode on, backup before migration, extend domain services rather than replacing them, keep the 244 existing tests.

| Step | Work | Where |
|---|---|---|
| 0 | Backup, disable scheduled task, audit | `var/backup_before_phase6.sqlite3`, `docs/PHASE6_AUDIT.md` |
| 1 | Migration 0007: `editorial_decisions` (+ backfill), `site_exceptions`, `site_exception_events`, `site_members`, `site_service_tokens`, `provider_profiles`, `provider_routes` | `migrations/0007_editorial_governance.sql` |
| 2 | Decision log and hold reasons in `ContentStore.decide/human_decide/reopen`; uncertainty gates in `content.decide`; `needs_human_judgement` in the EIC AI schema | `agents/editorial.py`, `agents/tools.py`, `agents/implementations.py`, `editorial_governance.py` |
| 3 | Distribution eligibility per (article, site) | `eligibility.py` |
| 4 | Site exceptions: request, review actions, escalation, members, service tokens | `site_exceptions.py` |
| 5 | Provider profiles, per-role routing, limits wrapper; Orchestrator uses routing | `agents/provider_registry.py`, `agents/orchestrator.py` |
| 6 | Control Center: draft decision panel, labels, eligibility table, exceptions section, monitoring, providers page, API | `web/services.py`, `web/views_governance.py`, `web/views_editorial.py`, `web/app.py`, `web/ui.py` |
| 7 | CLI: site members, tokens, providers (read-only) | `web/cli.py` |
| 8 | Tests | `tests/test_phase6.py` |
| 9 | Apply 0007 to the operational DB, collect statistics, browser check with a temporary user | — |
| 10 | Docs and ADR-0043…0048, re-enable task, final test run, report | `docs/`, root docs |

Acceptance: passing drafts approved automatically with a recorded automatic decision; holds only for documented
reasons; exceptions block only the requesting site; site identity cannot be spoofed; no provider active; zero AI
calls, external actions and publications; all old and new tests pass.
