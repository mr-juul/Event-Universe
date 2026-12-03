# Phase 6 report: autonomous editorial engine, automatic approval and site exception governance

Scope: Event Universe only, on the local Windows machine. EventCPH was inspected read-only; Firstserved.dk and
Motels.dk were not touched. No Node, Git, deployment, publishing, social media, AI calls or paid services were used.
Shadow Mode stayed on.

## 1. What was implemented

| Area | Implementation |
|---|---|
| Decision log | `editorial_decisions`: every central decision with status, mode (automatic/human), actor, reasons and note; backfilled from `audit_log` |
| Automatic approval | the existing 11 checks and verdict function, plus stricter-only uncertainty gates in `content.decide` (`editorial_governance.py`) |
| Human review | only held drafts reach the queue and show decision controls; reopening an approved draft is an explicit exception with a note |
| Distribution eligibility | `eligibility.py`: five results per (article, site), with explained checks; calculated, never stored |
| Site exceptions | `site_exceptions.py`: request, review lifecycle, escalation, history, membership and site-bound service tokens; `/api/site-exceptions` |
| Providers | `agents/provider_registry.py`: profiles, per-role routing, limit wrapper; Orchestrator routes per role; all model profiles inactive |
| Control Center | draft decision panel, governance labels, eligibility table, exceptions section, monitoring page, read-only providers page, dashboard and overview figures |
| CLI | `web site member-add/members/token-issue/tokens/token-revoke`, `web providers` (read-only) |
| Docs | `docs/PHASE6_AUDIT.md`, `docs/PHASE6_IMPLEMENTATION_PLAN.md`, this report, `EVENT_UNIVERSE_EDITORIAL_GOVERNANCE.md`, `EVENT_UNIVERSE_SITE_EXCEPTIONS.md`, `EVENT_UNIVERSE_PROVIDER_ARCHITECTURE.md`, `EVENT_UNIVERSE_DISTRIBUTION_ELIGIBILITY.md`; updated Control Center, target architecture, migration plan, review workflow; ADR-0043…0048 |

## 2. Existing editorial rules preserved

The rules were not changed: the 11 mandatory checks (`editorial_checks`), `verdict_from_checks` (fail → revise,
SEO/GEO major → revise, all events cancelled or past → reject), a reviewer who differs from the author, AI review
that may only be stricter, image licence evidence, and `max_revisions` → hold. The only addition is gates that
can turn an "approve" into a hold. They can never turn a failure into an approval (tested).

## 3. Automatic approval behaviour and test results

- A draft that passes every check, with no gate triggered, is approved by `agent:editor-in-chief` and gets one
  `editorial_decisions` row: `approved / automatic / no reasons`. No human decision exists (test
  `test_passing_draft_is_approved_automatically_without_a_person`).
- An unverified date → `unresolved` with reason `unverified_material_fact`. A source conflict and an
  Editor-in-Chief judgement request give `source_conflict` and `eic_human_judgement`.
- Failed checks → `revision_requested`; at the revision limit → `unresolved` with `revision_limit`.
- No setting can require human approval for every article (test).
- Real data: all 6 approved articles are recorded as automatic approvals; 0 human approvals.

## 4. When a person is needed

`failed_check` (after the revision limit), `revision_limit`, `stalled_revision`, `unverified_material_fact`,
`source_conflict`, `eic_human_judgement`, `human_hold`, `site_exception_escalation`. See
`EVENT_UNIVERSE_EDITORIAL_GOVERNANCE.md`.

## 5. Site exception behaviour

- An exception blocks only the requesting site (`blocked_exception`). Other sites stay eligible and the central
  status stays `approved` (tested with three sites).
- The explanation must be meaningful (≥ 40 characters, ≥ 6 distinct words, not just the category label). Only one
  open exception is allowed per pair, and every review action needs a note of at least 10 characters.
- Lifecycle: requested → under review / awaiting info → resolved block / resolved allow / escalated / withdrawn.
  Escalation reopens the article centrally, which blocks all sites until it is decided again.
- Who may request:
  - Administrators, for any site.
  - Editors, only for sites they are members of.
  - Viewers may not request (403).
  - Services, with a site-bound token. A different site id is refused (403); an invalid or revoked token gives 401.

## 6. Eligibility examples

| Situation | eventcph.dk | roskilde.dk | aarhus.dk |
|---|---|---|---|
| Approved article (event in Valby) | eligible | eligible | blocked_requirements |
| roskilde.dk inactive | eligible | blocked_site | blocked_requirements |
| Open exception from roskilde.dk | eligible | blocked_exception | blocked_requirements |
| Exception resolved "allow" | eligible | eligible | blocked_requirements |
| Article held / reopened | blocked_central | blocked_central | blocked_central |
| Event cancelled | blocked_requirements | blocked_requirements | blocked_requirements |

Real data: 6 approved articles × 1 site (eventcph.dk) = 6 pairs, all `eligible` ("all requirements met").

## 7. Provider architecture: inactive

- Profiles: `deterministic` (active, no model), `mock` (tests only; refused outside them), `copilot-cli` and
  `copilot-actions` (inactive).
- All 9 roles route to `deterministic`. A routed profile is used only if it is active and owner-approved.
- Limits are enforced by `ProfiledProvider`: input/output token caps, a per-minute rate limit, bounded retries of
  unreachable submissions only, and cost estimates. The Orchestrator uses per-role routing (tested with the mock).
- Availability runs no health check for inactive profiles. No activation exists in the Control Center (tested).

## 8. Migrations and backup

- Backup `var/backup_before_phase6.sqlite3` (7,110,656 bytes), taken before any change. The scheduled task was
  disabled during the work and re-enabled at the end (status Ready).
- Migration `0007_editorial_governance` was applied with `init`. The database grew to 7,180,288 bytes.
- The agent definitions are unchanged (10 agents).

## 9. Actual database statistics (after 0007)

| Figure | Value |
|---|---|
| Schema | 0001–0007 |
| Events | 115 |
| Articles generated / revisions | 8 / 12 |
| Automatically approved / approved by a person | 6 / 0 |
| Held (automatic) / rejected / revision requests | 2 / 0 / 4 |
| Average hours to first decision / revision cycles | 0.01 / 0.5 |
| Failed checks (all reviews) | editorial_value 3, duplicate_content 3 |
| Eligible articles / exception-blocked articles | 6 / 0 |
| Sites | 1 (eventcph.dk, 40 km, active) |
| Site exceptions / members / tokens | 0 / 0 / 0 |
| Active provider profiles | 1 (deterministic) |
| Provider calls / external actions | 0 / 0 |

The 2 held drafts used both revision cycles. Because they were backfilled from the audit log, their decisions carry
no structured reasons.

## 10. Tests

- Original: **244**, all passing throughout.
- New: **28** in `tests/test_phase6.py`, covering:
  - automatic approval and gates
  - eligibility
  - site exceptions and authorization
  - service tokens
  - Control Center pages for all roles and CSP (no inline style)
  - monitoring against the database
  - the provider registry, limits and routing
  - the CLI
- Total: **272, OK**.

## 11. Security review

- **Authorization:**
  - Every new POST in the UI needs a session, a CSRF token, a same-origin check and the editor role.
  - Viewers get 403.
  - Editors act only for their member sites.
  - Only the requester or an administrator may withdraw or add information.
- **Service API:**
  - Accepts a bearer token only; no cookie session.
  - The site comes from the token; a mismatched site is refused.
  - Tokens are 256-bit random, stored as SHA-256, length-capped, revocable and audited.
- **Input handling:**
  - Inputs are validated (reasons and severities from fixed lists) and length-limited.
  - Output is escaped with `ui.h`. There are no inline styles or scripts, so the CSP is unchanged.
- **Data:**
  - Profiles hold credential references only, never secrets.
  - No profile can be activated from the web.
  - The mock is refused outside tests.
- **Audit:** every exception action, membership, token, route change and decision is audited.
- **Temporary UI account:** the demo user `phase6demo` was disabled after the browser check. Its password was
  passed through a pipe and never written to disk.
- Remaining risks are listed in section 13.

## 12. Confirmation

Zero AI calls (`provider_calls` = 0), zero external actions (`external_actions` = 0), nothing published or
distributed, no social activity. AI journalism and distribution are **not** operational: drafts are deterministic,
and eligibility is informational only.

## 13. Remaining limitations

- Historical holds (before Phase 6) have no structured reasons.
- The site exception API has no request rate limit of its own and relies on the loopback-only server.
- Eligibility is calculated on read; at large volumes the draft list should cache it.
- Only one site is configured for real, so multi-site behaviour is verified in tests only.
- The uncertainty gate for material facts covers dates only; venue and price verification are not yet gates.
- The `needs_human_judgement` path is active only once an AI review is enabled.
- No email or notification goes out to sites when an exception is resolved.

## 14. Start and usage

```powershell
cd "<project folder>"
$env:PYTHONPATH = 'src'; $env:EVENT_UNIVERSE_DB = 'var\event_universe.sqlite3'
python -m event_universe init                                   # applies migrations (0007 already applied)
python -m event_universe web serve                              # http://127.0.0.1:8765/
python -m event_universe web site member-add <user> eventcph.dk # let an editor raise exceptions for a site
python -m event_universe web site token-issue eventcph.dk --label "desk service"   # token shown once
python -m event_universe web site tokens; python -m event_universe web site token-revoke <id>
python -m event_universe web providers                          # read-only provider status and routing
python -m unittest discover -s tests -t .                       # 272 tests
```

Service request example (form-encoded, loopback):
`POST /api/site-exceptions` with header `Authorization: Bearer <token>` and the fields `content_id`, `reason`,
`severity`, `explanation` and `evidence` (optional).

In the Control Center:
- **Editorial overview:** automatic approvals and holds.
- **Article drafts:** labels and distribution readiness.
- **Draft page:** the decision panel, the decision log, eligibility per site and site exceptions.
- **Site exceptions:** the review section for site requests.
- **Editorial monitoring:** the editorial figures.
- **AI providers:** read-only.
