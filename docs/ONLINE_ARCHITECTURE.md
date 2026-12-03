# Event Universe — online architecture

Phase 7.2 (2026-11-14). Recommendation and alternatives only. Nothing has been deployed, ordered or configured
outside this machine. Prices are indicative, excluding VAT, and must be checked before ordering.

## 1. Current architecture (audit)

| Area | Today | Online assessment |
|---|---|---|
| Code | Python 3.11, standard library only, ~18,000 lines, 336 tests | Portable as is; no Windows dependency except `wintask.py` (scheduled-task wrapper) and `msvcrt` locking (already has an `fcntl` branch) |
| Database | One SQLite file (7.3 MB), WAL, `BEGIN IMMEDIATE` transactions, 9 checksummed migrations | Fits one server for years at this size. Single writer at a time; every writer serializes on the file lock (busy timeout 30 s). Not shareable across servers |
| SQLite-specific SQL | JSON1 (`json_valid` 57, `json_extract` 27, `json_each` 12), `strftime` 16, `ON CONFLICT` 17, `rowid` 10, triggers, `BEGIN IMMEDIATE` | A PostgreSQL port is a bounded but real job: JSON1 → `jsonb`, triggers → PL/pgSQL, `BEGIN IMMEDIATE` → row locks / `SELECT … FOR UPDATE SKIP LOCKED` |
| Media | No binary files are stored; images are references with rights records | No object storage needed yet |
| Scheduler | Windows Task Scheduler runs `run` every 15 min; `run --loop` exists; OS file lock guarantees one instance; schedules → idempotent jobs | `run --loop` under systemd replaces the Windows task without code changes |
| Job queue | Durable SQLite queue: idempotent keys, leases, exponential retry, crash recovery, watchdog | Safe with several worker processes on one host (leases + `BEGIN IMMEDIATE`). Multi-host needs PostgreSQL |
| Agents | 10 agents, deterministic, task leases, provider registry per role | Unchanged online. Parallel agents = more worker processes on one host |
| Control Center | WSGI app on stdlib `wsgiref` threaded server, bound to loopback only | Keep loopback binding; put a TLS reverse proxy in front on the same host. `wsgiref` is not hardened for direct internet exposure |
| Auth | PBKDF2 passwords, server-side sessions (hashed tokens, 8 h idle / 7 d max), per-session CSRF, Origin check, login throttling, roles, CSP and security headers | Good. Needed online: `Secure` cookies (added), real client IP behind the proxy (added), an access layer in front (VPN or SSO) because there is no MFA |
| Site API | Per-site bearer tokens (SHA-256 stored), rate limits per site and per client | Ready to expose through the proxy on its own path |
| Secrets | None stored; profiles hold variable names; OpenAI key read from the environment at call time | Online: systemd `EnvironmentFile` (root, mode 600) or `systemd-creds`; never in the repository or database |
| AI | OpenAI adapter ready, inactive; agent calls locked by a database trigger; hard budget | Unchanged. Activation is a separate owner decision |
| Logging | Rotating file `var/log/event-universe.log`, audit log in the database, run records | Online: same file + journald; the new `health` command for monitors |
| Backup | Control Center button (online backup API) | Now: manifests, verify, restore, prune, pre-migration and pre-restore copies (added). Online: nightly timer + off-site copy |
| Sites | Site registry with geography (lat/lon/radius), distribution links, per-site eligibility and exceptions | Already multi-site from one central database. Public sites need a read-only publishing interface (not built; publication is not approved) |

## 2. Recommended hosting: one EU virtual server, same Python code

```
Internet ──HTTPS──> Caddy (TLS, HSTS, Let's Encrypt)
                      ├── /api/site-exceptions  → 127.0.0.1:8765 (token API)
                      ├── /healthz              → 127.0.0.1:8765 (public up/down only)
                      └── everything else       → only via Tailscale/WireGuard (Control Center)
systemd services (user `eventuniverse`):
  eu-web.service        python -m event_universe web serve         (loopback)
  eu-scheduler.service  python -m event_universe run --loop        (single instance by lock)
  eu-backup.timer       backup create → prune --keep 14 → off-site copy (rclone/rsync to Storage Box)
  eu-health.timer       health → push to an uptime monitor
Disk: /srv/eventuniverse/{app, data/event_universe.sqlite3, log}; backups on /mnt/backup (separate volume)
Secrets: /etc/eventuniverse/env (root:eventuniverse 0640) → EVENT_UNIVERSE_ENV=production, paths, later OPENAI_API_KEY
```

Why: the code already runs here unchanged; SQLite on a local SSD is faster and simpler than a managed database at
this volume; one server keeps governance (single scheduler, transactional budget, audit) exactly as tested.
Environment profile `production` enforces explicit migrations, Secure cookies and a separate backup folder.

Scaling path without a rewrite:
1. Vertical: bigger server. Today `run --loop` holds the single-instance lock, so there is one scheduler/worker
   process. More parallel workers need a small worker-only command (the queue already supports concurrent claims
   through leases and `BEGIN IMMEDIATE`); not built in this phase.
2. Read replicas for public sites: export/static generation from the central DB (publication phase).
3. When several hosts must write, or write contention shows up in the run records and busy timeouts: move to
   PostgreSQL behind a small data-access layer; the queue becomes `FOR UPDATE SKIP LOCKED`. Effort: medium
   (SQL dialect, triggers, tests).

## 3. Alternatives

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| A. One VPS (Hetzner/Scaleway/OVH, EU) + SQLite (recommended) | Cheapest, no rewrite, full control, GDPR in EU | You operate OS updates; single point of failure (mitigated by backups + documented restore) | Recommended |
| B. VPS + managed PostgreSQL | Managed backups/PITR, multi-host later | PostgreSQL port first; ~€15–30/mo extra | Later, when needed |
| C. PaaS (Render, Fly.io, Railway) | Less OS work | Ephemeral disks fight SQLite; needs volumes or Postgres; costs rise with workers; cron limits | Not now |
| D. Hyperscaler (Azure/AWS/GCP) | Key vaults, managed everything | Highest cost and complexity for this size | Not now |
| E. Keep Windows PC, expose via tunnel | €0 | PC uptime, power, home network; not production | Interim only |

## 4. Security online

- Control Center not on the public internet: VPN (Tailscale free tier or WireGuard) or an identity-aware proxy;
  the app's own login stays as the second factor of defence. MFA is not implemented in the app.
- Caddy terminates TLS and adds HSTS; the app sets `Secure`, `HttpOnly`, `SameSite=Strict` cookies and trusts
  `X-Forwarded-For` only from loopback (`EVENT_UNIVERSE_TRUST_PROXY=1`).
- Host firewall: 22 (key-only SSH, or only via VPN), 80/443. Unattended security upgrades.
- Secrets only in the root-owned environment file or systemd credentials; rotation = replace file + restart.
- Shadow Mode stays on; `health` fails if it is off or any live external action exists.

## 5. Backup and recovery

- Nightly `backup create` (consistent online copy + SHA-256 manifest), `prune --keep 14`, off-site copy.
- Before every migration and every restore an automatic labelled safety copy.
- Restore: stop scheduler → `backup verify` → `backup restore FILE --yes` → `health --deep` → start services.
  Refuses copies made by newer code, copies whose checksum changed, and runs only while the scheduler lock is free.
- Targets: RPO 24 h (nightly), RTO about 1 h on a new server. Test the restore quarterly.

## 6. Estimated costs (indicative, excl. VAT; verify before ordering)

Recurring per month:

| Item | Estimate |
|---|---:|
| VPS, 2–4 vCPU / 4–8 GB / 80+ GB SSD (EU) | €6–16 |
| Provider snapshot backups (≈20 % of server) | €1–3 |
| Off-site backup storage (Storage Box / object storage, ≤100 GB) | €3–5 |
| Domain (≈€10–15 per year) | ≈€1 |
| TLS (Let's Encrypt), Caddy, Tailscale free tier, uptime monitor free tier | €0 |
| **Total infrastructure** | **≈ €11–25 / month** |
| OpenAI (when authorized; separate budget) | Phase 7 ceiling USD 2.00 total; production depends on volume (`EVENT_UNIVERSE_AI_COST_MODEL.md`) |

One-off:

| Item | Estimate |
|---|---|
| Server setup, hardening, Caddy, systemd units, VPN | 1–2 working days (own time) or a consultant |
| First migration of data + restore rehearsal | 0.5 day |
| PostgreSQL port (only if option B is chosen later) | 1–3 weeks |
| Paid software licences | none required |

## 7. Update, Phase 9.0 (2026-11-16): public test website through Cloudflare

The first online step is a public test website for EventCPH, not the central system. The Control Center stays on
the owner's machine. Plan and runbook: `STAGING_DEPLOYMENT.md`; comparison and prices: `PHASE9_0_REPORT.md` ? 7?9.

- Cloudflare Workers (Python) and Pages cannot run this engine without a rewrite: Workers run Python in WebAssembly
  without a persistent file system or SQLite file, without threads and with a different request model; Pages
  Functions run JavaScript only. Cloudflare is used for DNS, TLS, Access (login) and the Tunnel.
- First host: the owner's own Windows PC (option E above), reached only through Cloudflare Tunnel (no open ports),
  behind Cloudflare Access, with the `staging` profile and its own synthetic database. Later the same model moves to
  a small EU server (option A).
