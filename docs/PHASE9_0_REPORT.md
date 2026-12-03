# Phase 9.0 — GitHub & Cloudflare foundation

Date: 2026-11-16. Preparation only. No GitHub repository was created, nothing was uploaded, no hosting or domain was
bought, no DNS or Cloudflare setting was changed, nothing was deployed, the real database was not opened, migrated or
changed, and no server was restarted. Stopped after Phase 9.0; Phase 9.1 not started.

Goal: a safe, concrete plan for the first Event Universe-run EventCPH test website on the internet, without risk
to the existing installation, and a repository upload that is simple: one checked export, five batches, one manifest.

## 1. GitHub readiness

| Item | Result |
|---|---|
| Repository content | 313 files, 3.9 MB: `src` 158, `tests` 45, `docs` 97, `tools` 5, `data` 2, `deploy` 2, root 4 |
| Upload rules | `.gitignore` rewritten as an allowlist (§ 4) |
| Upload method | Git cannot be installed on the work computer → manual browser upload from checked export folders |
| Check | `tools/export_repository.py`: no database, WAL/SHM, backup, `.env`, key, log, secret, local user path or file over 1 MB |
| Clean checkout | the exported files, merged into an empty folder outside the project (no `var/`), run the full test suite: see § 14 |
| Absolute paths | none needed. One test used a hard-coded path to EventCPH's register; it is now relative to the project folder (override `EVENTCPH_REGISTER_CSV`) and skips when absent |
| Personal data | none in the upload. 9 docs contained the local user path, the account name or the employer name; replaced by neutral wording |
| Root folder | 22 loose architecture documents moved into `docs/` (references are by file name only; nothing broke) |
| Tests independent of the machine | `tests/__init__.py` removes `EVENT_UNIVERSE_AUTO_MIGRATE`, so the owner's setting (§ 6) cannot change test results |
| Docs | new `README.md`, `docs/SETUP.md` (installation + safe migration), `docs/REPOSITORY_SECURITY.md`, `docs/STAGING_DEPLOYMENT.md` |
| `git status` | not run: Git is not available on this machine. The export tool applies the same `.gitignore` rules (tested) and checks every file again independently. When Git is available: `git status --ignored` once before the first push |

**Recommended first commit structure** (`var/github_upload/MANIFEST.txt` lists every file with size and SHA-256):

| Commit | Batch folder | Files | Message |
|---|---|---:|---|
| 1 | `01-project-setup` | 13 | Project setup: README, configuration templates, data, tools and deployment templates |
| 2 | `02-source-code-1` | 100 | Source code: the event_universe package (part 1 of 2) |
| 3 | `03-source-code-2` | 58 | Source code: the event_universe package (part 2 of 2) |
| 4 | `04-tests` | 45 | Tests |
| 5 | `05-documentation` | 97 | Documentation |

Then a release/tag `phase-9.0` on commit 5 (GitHub → Releases): the baseline every later deployment refers to.
Repository: **private**, name `event-universe`, created empty (no README/licence/.gitignore template).

## 2. Files that may be uploaded

| Entry | Contents |
|---|---|
| `README.md`, `pyproject.toml`, `.gitignore`, `.env.example` | Entry point, package metadata, upload rules, list of settings without values that matter |
| `src/event_universe/` | All application code, 14 migrations, CSS/JS/SVG (own icons only; no photos) |
| `tests/` | 38 Python files (35 test modules, helpers) + 7 small HTML fixtures (excerpts of public listing pages) |
| `docs/` | Architecture, ADRs, guides, phase reports, `docs/reports/` (generated reports on public event and venue data) |
| `data/` | `venues_seed.json` (public venue data), `agents/catalog.json` |
| `tools/` | `run_tests.py`, `export_repository.py`, `scheduled_run.py`, `eventcph_test_baseline.py`, `shadow_stats.py` |
| `deploy/` | `github/event-universe-agent.yml` (inactive template: GitHub only runs `.github/workflows/`), `staging/run-staging.cmd` (template) |

## 3. Files that must be excluded

Audit of the whole project folder (sizes on 2026-11-16). Everything here lives in `var/` except where noted:

| Category | Where | Decision |
|---|---|---|
| Real database | `var/event_universe.sqlite3` (8.3 MB) + `-wal` (4.1 MB) + `-shm` | never |
| Database backups with real data | `var/backups/` (21 files, 82 MB), `var/backup_before_phase*.sqlite3` (7 files) | never |
| Synthetic / demo / shadow databases | `var/demo_*.sqlite3*`, `var/shadow.sqlite3`, `var/site_management_m1/demo.sqlite3` | never (rebuilt by code when needed) |
| Simulations, load and capacity tests | `var/phase8_4/`, `phase8_5/`, `phase8_6/` (≈2.7 GB), `var/loadtests/`, `var/capacity/` | never |
| Logs | `var/log/`, `var/*.log`, `var/site_management_m1/log/` | never |
| Session data, password hashes, service tokens | inside the databases | never |
| Secrets | none found in any file; no API key in the user environment | never in files |
| Environment configuration | no `.env` exists; `.env.example` only lists names | `.env*` excluded except the example |
| Demo credentials | `var/site_management_m1/demo_admin_password.txt` | never |
| Design and demo assets | `var/mockups/` (40 files, 41 MB, photos hotlinked or licensed for mockups only), `var/demo_sites_media/`, `var/*/screenshots/` | never (rights not approved for publication) |
| Temporary and generated files | ≈100 `var/*.txt|json|py` probe/debug outputs, `__pycache__/` (10 folders), `var/github_upload/` | never |
| Phase 3–8 local helper scripts | `var/*.py` (check/probe/demo scripts) | never (one-off) |

## 4. Git-ignore strategy

`.gitignore` is an **allowlist**: `/*` excludes everything at the root, then `!/src/`, `!/tests/`, `!/docs/`,
`!/data/`, `!/tools/`, `!/deploy/` and four files are allowed back. A second block excludes, anywhere: `var/`,
`__pycache__/`, `*.py[cod]`, databases (`*.sqlite*`, `*.db*`), `*.bak`, `*.log`, `*.zip`, `.env`/`.env.*` (except
`.env.example`), keys and certificates, editor folders. A new stray file or folder in the project root is therefore
never included. The browser upload ignores `.gitignore`, so `tools/export_repository.py` applies the same rules and
then checks every file independently of the ignore file (SQLite content by header, forbidden names, known secret
formats including Cloudflare tunnel tokens, local user paths, credentials with values in templates, size).
If anything is found, nothing is exported. Tests cover allowlist, independence from `.gitignore`, batching and
refusal of unsafe output folders, and that the project itself passes.

## 5. Secrets

- The code keeps no secrets in configuration, database or files; credentials are read from the variable named in
  a provider profile at the moment of use (unchanged). Site configuration refuses credentials (M1).
- `.env.example` documents every variable; credentials appear only as names in comments. The application reads no
  `.env` file.
- The test website needs no credential; `run-staging.cmd` clears the AI variables. The Cloudflare tunnel token lives
  only in the `cloudflared` service on the host.
- Leak procedure: revoke at the provider first, then remove from GitHub (history needs a re-created repository).

## 6. Migration 0014 safety

**How auto-migration is enforced.** Only one code path migrates implicitly: `cli._prepare()`, run by `cli.main()`
before every command except `config`, `health`, `migrate` and `backup`. That includes `web serve`, `site serve`,
`run` (the scheduled task) and `init`. The decision is `Settings.auto_migrate`, from `EVENT_UNIVERSE_AUTO_MIGRATE`
(default on for `local`, off for `staging`/`production`). Running servers never migrate (only at start-up). The
demo/simulation builders migrate only their own new databases and refuse the real path.

**Gaps found and closed.**

| Gap | Fix |
|---|---|
| The variable was not set anywhere on the machine | Set for the owner's Windows user (`setx`, verified in `HKCU\Environment`) |
| `init` migrated even with auto-migration off | `init` now only creates a new database; an existing one needs `migrate apply` |
| The scheduled task inherits whatever environment it gets | `tools/scheduled_run.py` forces `EVENT_UNIVERSE_AUTO_MIGRATE=0` |
| 5 existing tests silently depended on the developer's environment | `tests/__init__.py` removes the variable for the test process |

**Verified.** Tests: with `AUTO_MIGRATE=0` and a pending migration, `site serve`, `web serve`, `run`, `status` and
`init` refuse (exit 2, no backup, schema unchanged); `config` shows `auto_migrate: false`; `migrate status` lists
the migration; `migrate apply` applies it with a pre-migration backup; `init` still creates new databases.
Real database: migrations 0001–0013 applied with matching checksums, **0014 pending** — read from the database
file's bytes (as the fingerprint hash does), never opened by SQLite. No Event Universe server was running
(ports 8767/8800/8801 free), so none had to be or was restarted.

**Important:** a user environment variable reaches only processes started afterwards. VS Code and terminals that
were already open when it was set (2026-11-16) do not have it: close VS Code completely and reopen it before starting
any Event Universe server, and check with `python -m event_universe config` (`"auto_migrate": false`).

**Later safe migration** (exact steps in `docs/SETUP.md` § 4): stop everything → new terminal → `config` and
`migrate status` (pending must be exactly `0014_site_management`) → `backup create --label before-0014` + `backup
verify` → rehearsal on a copy of that backup via `EVENT_UNIVERSE_DB` → `migrate apply` → `migrate status`, `health
--deep`, check Control Center and sites → rollback with `backup restore … --yes` plus the previous code version.

## 7. Cloudflare architecture

Cloudflare provides what the engine should not do itself; the Python engine keeps rendering every page:

| Cloudflare service | Role | Plan |
|---|---|---|
| DNS | test domain's zone (name servers at Cloudflare) | Free |
| Proxy + TLS | HTTPS with a Universal SSL certificate (apex and first-level subdomains only) | Free |
| Tunnel (`cloudflared`) | outbound-only connection from the host to Cloudflare; no open ports; maps one hostname to `127.0.0.1:8800` | Free |
| Access (Zero Trust) | login (e-mail one-time code) in front of the test site, named testers only | Free up to 50 users |
| Cache / WAF / DDoS | default protection; HTML is not cached by default (the engine sets its own headers) | Free |

Diagram and settings: `docs/STAGING_DEPLOYMENT.md` § 1 and § 4.

## 8. Hosting options and prices

| Criterion | Cloudflare Workers (Python) | Cloudflare Pages | Cloudflare Tunnel + own Windows PC | Small EU VPS + Cloudflare DNS/proxy/Tunnel |
|---|---|---|---|---|
| Python | Pyodide (WebAssembly); stdlib mostly, no threads; Worker entry point instead of WSGI | build step only; Functions run JavaScript | unchanged CPython | unchanged CPython |
| SQLite | no file-backed SQLite; D1 instead (rewrite of the data layer) | none | unchanged file | unchanged file |
| Files / media | in-memory only; R2 for storage | static files only | local disk | local disk |
| Image optimisation | Media Engine pipeline cannot run | none at runtime | Media Engine as today | Media Engine as today |
| Server rendering | only after porting to the Workers model | no (static snapshot would need a new export tool; filters and search lost) | yes, unchanged | yes, unchanged |
| SEO controls | would need re-implementation | static only | unchanged (canonical, schema, robots, noindex) | unchanged |
| Performance | edge, but 10 ms CPU per request on Free | edge, static | home connection + Cloudflare edge | data centre + Cloudflare edge |
| Price (excl. VAT) | Free tier too small for Python; Workers Paid from about USD 5/month | free | 0 kr. (electricity) | Hetzner CX23 €5.99, CPX02 €5.49 (Helsinki), CAX11 €6.49 per month; OVHcloud VPS-1 from ≈€3.81 with 12-month commitment |
| Security | managed | managed | no open ports; Access in front; depends on the PC | no open web ports with Tunnel; OS updates are the owner's job |
| Scaling | high, after rewrite | high, static only | one PC, not always on | resize the server; later PostgreSQL if several hosts write (`ONLINE_ARCHITECTURE.md`) |
| Changes to Event Universe | rewrite (weeks) | new static export + loss of dynamic features | none | none |

Common costs: domain about 72.50 kr./year for .dk at the registry price (registrars ≈75–100 kr.); Cloudflare's
registrar does not sell .dk. Hetzner showed several plans as temporarily unavailable on 2026-11-16. All prices must
be checked before ordering.

Sources (read 2026-11-16): developers.cloudflare.com — Python Workers, Python Workers standard library, Pages limits,
Universal SSL limitations, Cloudflare One account limits; cloudflare.com/plans/zero-trust-services; hetzner.com/cloud
(cost-optimized, regular-performance); punktum.dk (prices and fees 2026); docs.github.com (adding files in the
browser: 100 files and 25 MB per file per upload); secondary comparisons for OVHcloud.

## 9. Recommended hosting

**Now: Cloudflare Tunnel + Cloudflare Access in front of the unchanged engine on the owner's own Windows PC**
(the owner's stated preference: Cloudflare or the own Windows PC). It needs no code change and no hosting cost, and
no port is opened. The test site sits behind a login, and the host is a different computer from the work machine
with the real database.
Not the work computer: it is a managed device, and staging would share its disk with the real database.

**Later (always-on or production): the same model on a small EU VPS** (e.g. Hetzner Helsinki/Nuremberg, ≈€5.50–6.50
a month excl. VAT), with `cloudflared` and a systemd service instead of the `.cmd` launcher.

**Not recommended:** Cloudflare Workers or Pages for the engine. Both require rewriting the data layer and request
model, or giving up server rendering.

## 10. Test environment architecture

| Requirement | How | Status |
|---|---|---|
| Own database | `C:\EventUniverse\data\staging.sqlite3` on the hosting PC | designed; verified with a temporary staging database |
| Own configuration | `run-staging.cmd`: `EVENT_UNIVERSE_ENV=staging`, own paths, Shadow Mode on, auto-migrate off | template ready |
| Own domain | `eventcph-test.<test domain>` (first-level subdomain) | owner decision (§ 12) |
| Design 2.0 | style guide `/_design` works on staging today; the public **pages** in Design 2.0 need **D3** (page templates in the engine, version `development` → `preview`, selected only in the staging database) | dependency |
| Synthetic or approved data | synthetic EventCPH builder in Phase 9.1, or an owner-approved export of public event data; `site demo-db` must not be used (it copies the real database) | Phase 9.1 |
| No production credentials | none needed; launcher clears AI variables | ready |
| No ad scripts | `RUNTIME_LOCKED` in code; verified: no `<script>`, no ad/affiliate hosts, CSP without `script-src` | verified |
| No AI calls | provider `none`, no key, Shadow Mode, agent lock in the database | ready |
| No Control Center | not started on the host; the public engine has no Control Center routes (verified 404) | verified |
| Cannot write the real database | other computer; `EVENT_UNIVERSE_PROTECTED_DB` in the launcher as defence in depth | ready |
| noindex | staging profile: header, meta and `robots.txt Disallow: /` (verified) | verified |
| Access restriction | Cloudflare Access login (testers by e-mail); public-page tests run behind it (temporary bypass policy only if an external validator must see a page) | designed |

Verification run (2026-11-16): fresh staging database by `init` + `site add` for a test domain, `health` without
configuration problems, `site serve` on loopback, requests with the test domain as Host — the results are listed in
`STAGING_DEPLOYMENT.md` § 1. The temporary database and server were removed afterwards.

## 11. Deployment strategy

| Requirement | How |
|---|---|
| GitHub holds approved code | manual upload of the checked export after the manifest is approved |
| Build from a specific commit | GitHub Release with tag `staging-YYYYMMDD-N` on the approved commit; download *Source code (zip)* |
| Separate database | staging database on the host; never copied from the real one |
| Repeatable | runbook in `STAGING_DEPLOYMENT.md` § 5; `deployments.txt` records each deployment |
| Rollback | releases kept side by side; `current` junction switched back; pre-migration backup restored if a migration ran (older code refuses newer schemas) |
| Logs and errors | engine log, `health`, Cloudflare tunnel status and Access logs |
| Production and staging separated | different host, database, profile, domain and Access application; no shared credentials |
| No automatic deployment | none: no workflows, no webhooks; every deployment is a manual, tagged step |

## 12. Domain proposal

1. **Recommended:** a neutral platform domain the owner registers (e.g. `eventuniverse.dk` if available, ≈75–100
   kr./year at a Danish registrar, DNS at Cloudflare), test site at `eventcph-test.eventuniverse.dk`; later
   `vejle-test.…`, `aarhus-test.…`. Availability has not been checked (no external lookups).
2. Alternative: a `.com` through Cloudflare Registrar (at cost, DNS automatically at Cloudflare).
3. Not now: `test.eventcph.dk` (changes eventcph.dk's DNS) and deeper names such as `eventcph.test.<domain>` (not
   covered by the free certificate). Not suitable: `*.trycloudflare.com` quick tunnels (random address, no Access).

## 13. New and changed files

New:

| File | Purpose |
|---|---|
| `README.md` | Entry point: what, folders, quick start, tests, safety rules |
| `.env.example` | Every setting with safe defaults; credentials only named |
| `docs/SETUP.md` | Installation from a clean copy; safe migration procedure (§ 4) |
| `docs/REPOSITORY_SECURITY.md` | Allowlist, exclusions, manual upload, secrets, GitHub settings |
| `docs/STAGING_DEPLOYMENT.md` | Test website architecture, separation, Cloudflare setup, deploy, rollback, logs |
| `docs/PHASE9_0_REPORT.md` | This report |
| `tools/export_repository.py` | Checked export for the browser upload (batches + manifest) |
| `tools/run_tests.py` | Test runner for any checkout (real database protected) |
| `deploy/staging/run-staging.cmd` | Launcher template for the test website |
| `tests/test_phase9_0.py` | 7 tests (§ 14) |

Changed:

| File | Change |
|---|---|
| `.gitignore` | allowlist (§ 4) |
| `src/event_universe/cli.py` | `_prepare`: `init` only creates new databases when auto-migration is off; clearer refusal message |
| `tools/scheduled_run.py` | forces `EVENT_UNIVERSE_AUTO_MIGRATE=0` |
| `tests/__init__.py` | removes `EVENT_UNIVERSE_AUTO_MIGRATE` for the test process |
| `tests/test_import.py` | EventCPH register path relative to the project folder (+ `EVENTCPH_REGISTER_CSV`) |
| 21 `EVENT_UNIVERSE_*.md` + `EVENTCPH_TEST_BASELINE.md` | moved from the root to `docs/` |
| `docs/WINDOWS_SCHEDULER_SETUP.md`, `PHASE4/5/6_REPORT.md`, `WEBSITE_PREVIEW_GUIDE.md`, `EVENTCPH_TEST_BASELINE.md`, `EVENT_UNIVERSE_ARCHITECTURE_AUDIT.md`, `reports/eventregister_import_report.md`, `reports/shadow_comparison.md` | local paths, account and employer names removed; scheduler doc notes the migration rule |
| `docs/ADR.md` | ADR-0098 (allowlist + checked export), ADR-0099 (no implicit migration on the owner's machine; amends ADR-0057), ADR-0100 (test website via Cloudflare Tunnel) |
| `docs/ONLINE_ARCHITECTURE.md`, `ONLINE_MIGRATION_PLAN.md`, `SITE_MANAGEMENT_M1_REPORT.md` | Phase 9.0 updates/pointers |

Outside the repository: user environment variable `EVENT_UNIVERSE_AUTO_MIGRATE=0`; export folders in
`var/github_upload/` (local, regenerated by the tool).

## 14. Test results

| Run | Result |
|---|---|
| Baseline (end of M1) | 642 OK |
| Full suite with `EVENT_UNIVERSE_AUTO_MIGRATE=0` set (as on the owner's machine), before the test fix | 642 run, 5 failures: existing CLI tests relied on the developer environment → fixed in `tests/__init__.py` |
| `tests/test_phase9_0.py` | 7 OK |
| Full suite in the project (protected real database, `AUTO_MIGRATE=0`) | **649 OK** (642 + 7 new) |
| Full suite in the clean checkout (exported files only, no `var/`, `AUTO_MIGRATE=0`) | **649 OK**, 1 skipped (EventCPH's register is not next to the copy, as intended) |

New tests: serve/scheduler/status/init refuse a pending migration with auto-migration off (no backup, schema
unchanged) and `migrate apply` still works; `init` creates new databases; the scheduled-task launcher forces
auto-migration off and Shadow Mode on; export allowlist; checks independent of `.gitignore` (SQLite by content,
secret, local path, template credential, `__pycache__`, keys, logs); batching, manifest and refusal of unsafe output
folders; the project itself passes the upload check. All offline.

## 15. Known limitations

- **Design 2.0 pages need D3.** Today a test site would show the design 1.0 pages plus the Design 2.0 style guide.
- **No staging data yet.** A synthetic EventCPH builder (or an approved export) is Phase 9.1 work. Until then the
  test site would be empty.
- `git status` could not be run (no Git). The export tool replaces it for browser uploads.
- The browser upload creates five commits. Without Git, history can only be cleaned by re-creating the repository.
- Hosting on the owner's PC: available only while that PC is on. The stdlib server is acceptable behind Cloudflare
  and Access for testing; production needs the review planned in `ONLINE_MIGRATION_PLAN.md` (Phase B6).
- The user variable reaches only newly started processes (restart VS Code; see § 6).
- Prices come from web pages on 2026-11-16, some via secondary sources, and change. Domain availability was not
  checked.
- Observation, not Event Universe: an unrelated `python -m http.server 8765 --directory dist` listens on all
  interfaces. Port 8765 is the Control Center's default, so `web serve` would fail to start until the port is free
  or `--port` is used. The process was left alone.

## 16. Requires the owner's action or approval

1. **Approve the file list:** `var/github_upload/MANIFEST.txt` (313 files in 5 batches). Re-run
   `python tools/export_repository.py --out var/github_upload` after any change.
2. **Create the private repository** `event-universe` on GitHub (empty), upload the five batches in order with
   the given commit messages, then create release/tag `phase-9.0`.
3. **Restart VS Code** before starting any Event Universe server; check `python -m event_universe config`.
4. **Decide when to apply migration 0014** to the real database (`docs/SETUP.md` § 4). Until then the Control
   Center and website server refuse to start with this code version.
5. **Choose and buy the test domain**, create the Cloudflare account and pick the hosting PC (§ 9, § 12).
6. **Approve Phase 9.1:** staging data builder, Cloudflare Tunnel + Access setup, first deployment by the runbook.
   **Approve D3** for the Design 2.0 pages.
7. Optional: decide whether the legacy helpers `tools/eventcph_test_baseline.py` and `tools/shadow_stats.py` stay.

## Confirmations

| Item | Status |
|---|---|
| Real database unchanged | Yes — not opened by SQLite; files byte-identical to the Phase 8.4 fingerprint (checked at the end) |
| No migration of the real database | Yes — 0014 still pending |
| Scheduled task | Disabled (checked) |
| OpenAI | locked — no provider or agent code changed; no AI request |
| Shadow Mode | on |
| Ads | none activated; no ad script anywhere |
| GitHub | no repository created, nothing uploaded |
| Hosting, domain, DNS, Cloudflare | nothing bought, created or changed |
| Deployment | none |
| Existing servers | none was running; none restarted. Temporary verification servers (port 8831) stopped by PID |
| External actions | none — only reading public documentation and price pages |
