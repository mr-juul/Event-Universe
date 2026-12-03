# Event Universe — online migration plan

Plan only. Every step marked **[approval]** needs the owner's decision first. No step has been executed.
This plan moves the central system (Control Center, scheduler, database) online. The first online step is smaller:
a public test website with its own synthetic database, while everything else stays local — see
`STAGING_DEPLOYMENT.md` (Phase 9.0).

## Phase A — local preparation (done in Phase 7.2)
- Environment profiles `local` / `staging` / `production` (`EVENT_UNIVERSE_ENV`).
- Explicit migrations online (`migrate status|apply`), automatic safety backup before migrations.
- Backups with manifests: `backup create|list|verify|restore|prune`.
- `health [--deep]` (exit 1 on failure) and public `/healthz` (up/down only).
- Secure cookies and proxy-aware client address for online profiles.

## Phase B — decisions **[approval]**
1. Hosting option (recommended: one EU VPS + SQLite; see `ONLINE_ARCHITECTURE.md`).
2. Provider and region (EU), server size, budget ceiling for infrastructure.
3. Domain/subdomain for the Control Center and the site API.
4. Control Center access method (VPN such as Tailscale/WireGuard, or identity-aware proxy).
5. Off-site backup target and retention (proposal: 14 nightly + 6 monthly).
6. Whether `wsgiref` behind Caddy is acceptable or a hardened WSGI server (e.g. `waitress`, pure Python) may be
   added as the first external dependency.
7. Who holds root access and where the recovery runbook is kept.

## Phase C — staging server **[approval]**
1. Create the server (Debian/Ubuntu LTS), SSH keys only, firewall 22/80/443, automatic security updates.
2. Install Python 3.11+, create user `eventuniverse`, copy the code (zip/rsync — no Git required).
3. `/etc/eventuniverse/env`: `EVENT_UNIVERSE_ENV=staging`, absolute `EVENT_UNIVERSE_DB`,
   `EVENT_UNIVERSE_BACKUP_DIR`, `EVENT_UNIVERSE_LOG_DIR`, `EVENT_UNIVERSE_TRUST_PROXY=1`. No AI key.
4. Copy a verified backup: locally `backup create --label transfer` + `backup verify`; upload the `.sqlite3` and its
   `.json`; on the server `backup verify` → place as the database → `migrate status` → `health --deep`.
5. systemd units for web, scheduler loop, backup timer, health timer; Caddy with TLS; VPN for the Control Center.
6. Stop the Windows scheduled task before the server's scheduler starts (never two schedulers on two copies).

## Phase D — verification on staging
- Full test suite on the server.
- `health --deep` = ok; `/healthz` = 200; login over the VPN; Secure cookies present.
- Shadow Mode on; `external_actions` live = 0; `ai_requests` = 0; all roles deterministic.
- Restore rehearsal: restore yesterday's backup onto a scratch path, `health --deep`, compare counts.
- Run 7 days in parallel with the local system read-only, compare counts with the comparison tooling.

## Phase E — production cut-over **[approval]**
1. Freeze local: disable `EventUniverse-Scheduler`, final `backup create --label cutover`, verify.
2. Upload, verify, `EVENT_UNIVERSE_ENV=production`, `migrate apply` if needed, `health --deep`.
3. Start services; watch the first scheduler runs and the watchdog.
4. Keep the local copy read-only for 30 days as fallback.

## Phase F — later (separate approvals)
- OpenAI: set `OPENAI_API_KEY` in the server's environment file only; run the Phase 7.1 smoke test there.
- Agent AI use (Phase 7.x): requires the reviewed migration that unlocks `ai_authorizations`.
- Publication to sites: requires a publishing design and turning off Shadow Mode per site — not planned yet.
- PostgreSQL: only if several hosts must write.

## Rollback
At any step before cut-over: nothing changes locally. After cut-over: stop server services, take a server backup,
re-enable the local task with the newest verified backup restored locally (`backup restore … --yes`).
