# Phase 7.2 report — online readiness and deployment architecture

Date: 2026-11-14. Stopped as instructed: no deployment, no external systems, no OpenAI activation, no AI calls.

## 1. Examined
Configuration, SQLite/migrations, job queue and scheduler, agents and provider registry, Control Center (server,
auth, sessions, CSRF, headers), site API and site registry, secrets handling, logging, backups, media handling.
Findings in `docs/ONLINE_ARCHITECTURE.md` §1. Main gaps for online use: implicit migrations on every command,
backups without verification/restore, no health command or probe, cookies without `Secure`, client IP behind a
proxy, Windows-only scheduling (but `run --loop` already exists).

## 2. Implemented (no new dependencies, no migration, local behaviour unchanged)
| Change | Where |
|---|---|
| Environment profiles `local`/`staging`/`production`, folders for backups/logs, `config` command | `config.py`, `cli.py` |
| Migration control: `migrate status|apply`; online profiles never migrate implicitly; refuse databases from newer code; safety backup before any pending migration | `db.migration_status`, `cli._prepare` |
| Backups with SHA-256 manifest; `backup create|list|verify|restore|prune`; guarded restore with pre-restore copy and scheduler-lock check; Control Center backups now get manifests | `backup.py`, `web/services.py` |
| `health [--deep]` (exit 1 on failure) and public `/healthz` (up/down only) | `health.py`, `web/app.py` |
| `Secure` cookies and trusted-proxy client address for online profiles | `web/app.py` |
| Configurable log folder used by scheduler, server and log viewer | `cli.py`, `web/cli.py`, `web/services.py` |

Real database: schema unchanged (0001–0009, current); backups `var/backup_before_phase7_2.sqlite3` and
`var/backups/event_universe-20261114-080417-phase7_2.sqlite3` (verified); `health --deep` = ok on all 10 checks.
Scheduled task disabled during the work and re-enabled (Ready).

## 3. Still missing
- Any server, domain, TLS, VPN, off-site backup target (needs approval and money).
- systemd unit files and Caddy configuration (written when a host is chosen).
- A worker-only command for several parallel worker processes.
- MFA for the Control Center (mitigated by the VPN recommendation).
- Publication interface for sites (publication not approved; Shadow Mode stays on).
- OpenAI smoke test (key not configured) and agent AI authorization (locked).
- PostgreSQL port (only if multi-host writes become necessary).

## 4. Recommended hosting
One EU VPS with the existing Python code and SQLite; Caddy (TLS) in front of the loopback-bound Control Center;
systemd for web, scheduler loop, nightly backup and health timers; Control Center via VPN only; site API and
`/healthz` public through the proxy; secrets in a root-owned environment file. Details and alternatives:
`docs/ONLINE_ARCHITECTURE.md`; steps: `docs/ONLINE_MIGRATION_PLAN.md`.

## 5. Costs (indicative, excl. VAT)
Recurring: about €11–25 per month (VPS €6–16, snapshots €1–3, off-site storage €3–5, domain ≈€1; TLS, Caddy, VPN
and uptime-monitor free tiers €0). AI is separate and capped (Phase 7 ceiling USD 2.00).
One-off: 1–2 days server setup and hardening, 0.5 day data move and restore rehearsal; no licences. A later
PostgreSQL port would be 1–3 weeks.

## 6. Decisions needing your approval
1. Hosting option and provider/region (recommended: EU VPS + SQLite).
2. Monthly infrastructure budget.
3. Domain/subdomain.
4. Control Center access method (VPN recommended).
5. Off-site backup target and retention.
6. `wsgiref` behind Caddy versus adding `waitress` (first external dependency).
7. Timing of cut-over and retirement of the Windows scheduled task.
8. Separately, later: OpenAI key on the server, agent AI authorization, publication.

## 7. Tests
`tests/test_phase7_2.py`: 20 tests — profiles and Shadow Mode in every profile, migration status
(current/pending/changed/unknown), no implicit migration in production, local implicit migration with safety
backup, refusal of newer databases, invalid profile, scheduler `run` as before and blocked online until migrated,
config/health commands, backup create/verify/tamper/prune, restore round trip, restore refused while the scheduler
runs or for newer copies, health report and liveness, no AI path without activation (environment, routing, full
agent cycle with a key present), public `/healthz`, Secure cookies and proxy address, local cookies unchanged.
**Full suite: 336 tests, all OK** (316 before).

ADRs: ADR-0057 to ADR-0060.
