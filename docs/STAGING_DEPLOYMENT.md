# Event Universe — online test website (staging)

Plan for the first Event Universe-run EventCPH test website on the internet (Phase 9.0). Preparation only: no
domain, hosting, DNS or tunnel has been bought, created or changed. Every step marked **[owner]** needs the owner's
explicit go-ahead. The real installation (database, Control Center, scheduler) is not involved at any step.

## 1. Architecture

```
Tester's browser ──HTTPS──> Cloudflare (DNS, TLS certificate, Access login, cache, DDoS protection)
                                │  only signed-in testers get through (Cloudflare Access, e-mail one-time code)
                                ▼
                         Cloudflare Tunnel (outbound connection from the host; no open ports)
                                ▼
Hosting PC (owner's own Windows PC, not the work computer)
  cloudflared (Windows service)  ──>  http://127.0.0.1:8800
  run-staging.cmd  →  python -m event_universe site serve      (unchanged engine, loopback only)
                      EVENT_UNIVERSE_ENV=staging, Shadow Mode on, no AI, no credentials
  C:\EventUniverse\data\staging.sqlite3                          (own test database, synthetic data)
```

Why this shape: it needs no change to the engine (the public server already binds to loopback only; the tunnel
connects to it), costs nothing beyond a domain, keeps the host invisible on the internet, and puts a login in front
of the test site. Cloudflare Workers/Pages cannot run the engine without a rewrite (see `PHASE9_0_REPORT.md` § 7–9).

What the engine already guarantees in the `staging` profile (verified on 2026-11-16 with a fresh staging database
and a test domain, through the same loopback server the tunnel uses):

| Check | Result |
|---|---|
| Pages for the test domain | 200, canonical URLs on the test domain |
| Indexing | `X-Robots-Tag: noindex, nofollow` on every response, `<meta name="robots" content="noindex, nofollow">`, `robots.txt` = `Disallow: /` |
| Control Center | not part of this server: `/management`, `/login`, `/healthz` answer 404 |
| Ads and trackers | no `<script>` at all, no ad or affiliate hosts; CSP without `script-src` |
| Other domains | `eventcph.dk` answers 404 (it does not exist in the test database) |
| Design 2.0 | the style guide `/_design` is available (synthetic content) |
| Migrations | `init` creates the database; with a pending migration the server refuses to start |

## 2. Separation from the real installation and from production

| | Real installation (work computer) | Test website (hosting PC) |
|---|---|---|
| Database | `var/event_universe.sqlite3` | `C:\EventUniverse\data\staging.sqlite3`, synthetic data |
| Profile | `local` | `staging` (noindex, Secure cookies, no implicit migration) |
| Control Center | local only | not started, not published |
| Credentials | in the owner's user environment only | none; `run-staging.cmd` clears AI variables |
| Domain | — (eventcph.dk is untouched) | `eventcph-test.<test domain>` behind Cloudflare Access |
| Code | the working folder | a released commit from GitHub, never edited on the host |

The test site cannot write to the real database: it runs on another computer, and `EVENT_UNIVERSE_PROTECTED_DB` in
`run-staging.cmd` refuses that file should it ever be started on the work computer. Production does not exist yet;
when it does, it gets its own host, database, domain and Cloudflare application. Nothing is shared with staging.

## 3. Decisions and accounts **[owner]**

1. Test domain: a neutral platform domain, for example `eventuniverse.dk` if it is free (about 75–100 kr. a year at a
   Danish registrar; Cloudflare's registrar does not sell .dk), or a `.com` through Cloudflare Registrar. The test
   site uses a first-level subdomain such as `eventcph-test.<domain>`, because the free certificate covers only one
   level. Not `test.eventcph.dk`: that would change eventcph.dk's DNS.
2. Hosting PC: the owner's own Windows PC with Python 3.11+, switched on while the test site should be reachable.
   Not the work computer: it holds the real database and is a managed device.
3. Cloudflare account (Free plan) with the test domain's name servers pointed to Cloudflare.
4. Testers: the e-mail addresses allowed by Cloudflare Access (free up to 50 users).

## 4. One-time setup **[owner]**

On Cloudflare:
1. Add the test domain (Free plan) and set the registrar's name servers to the two Cloudflare name servers.
2. SSL/TLS → Edge Certificates: *Always Use HTTPS* on.
3. Zero Trust → Access → Applications → *Self-hosted*: hostname `eventcph-test.<domain>`; policy *Allow* for the
   testers' e-mail addresses (one-time PIN login). Create this **before** the tunnel's public hostname.
4. Zero Trust → Networks → Tunnels → *Create a tunnel* (cloudflared) named `event-universe-staging`; install it on the
   hosting PC with the command shown (Windows service; the token stays in that service, never in a file in the
   repository). Public hostname `eventcph-test.<domain>` → service `HTTP` `127.0.0.1:8800`. Do not override the
   HTTP Host header. No other hostnames, no catch-all to other ports.

On the hosting PC:
1. Folders: `C:\EventUniverse\releases`, `data`, `backups` (ideally on another disk), `log`.
2. Copy `deploy\staging\run-staging.cmd` from the first release to `C:\EventUniverse\run-staging.cmd`.
3. Test database: after placing the first release (§ 5, steps 1, 2 and 5), and until a synthetic EventCPH test-data
   builder exists (Phase 9.1), create an almost empty one: open `cmd`, run the `set` and `cd` lines of
   `run-staging.cmd`, then `python -m event_universe init` and
   `python -m event_universe site add --domain eventcph-test.<domain> --name EventCPH --city København --lat 55.6761 --lon 12.5683 --radius-km 40`.
4. Start: double-click `run-staging.cmd` (or a Task Scheduler task *At log on* that runs it).

## 5. Deploying a version (repeatable)

Only approved commits are deployed, by hand, never automatically:

1. On GitHub: **Releases → Draft a new release**, tag `staging-YYYYMMDD-N` on the approved commit, publish.
2. On the hosting PC: download *Source code (zip)*, extract it to `C:\EventUniverse\releases\staging-YYYYMMDD-N`
   (the folder that contains `src`, `tests`, `docs`).
3. Stop the test site (close the `run-staging.cmd` window).
4. Check the database with the **new** code: open `cmd`, run the `set` lines of `run-staging.cmd`, then
   `set PYTHONPATH=C:\EventUniverse\releases\staging-YYYYMMDD-N\src`, `cd /d` into that folder and run
   `python -m event_universe migrate status`. If something is pending:
   `python -m event_universe backup create --label pre-staging-YYYYMMDD-N`, then `migrate apply`.
5. Point `current` to the new release: `rmdir C:\EventUniverse\current` and
   `mklink /J C:\EventUniverse\current C:\EventUniverse\releases\staging-YYYYMMDD-N` (a junction; no admin rights).
6. Start `run-staging.cmd`. Smoke test from the hosting PC:
   `curl -s -D - -o NUL -H "Host: eventcph-test.<domain>" http://127.0.0.1:8800/` → `200` and
   `X-Robots-Tag: noindex, nofollow`; then the public address in a browser (Access login first).
7. Append one line to `C:\EventUniverse\deployments.txt`: date, tag, commit, migrations, result.

## 6. Rollback

1. Stop the test site; point `current` back to the previous release folder (step 5 above).
2. If the failed release applied a migration: `python -m event_universe backup restore pre-staging-YYYYMMDD-N… --yes`
   (older code refuses a database migrated by newer code, so this step cannot be forgotten silently).
3. Start, smoke test, note the rollback in `deployments.txt`. Old release folders stay until the next one is proven.

## 7. Logs and errors

- Engine: `C:\EventUniverse\log\event-universe.log` (rotating; query strings are never logged) and the console window.
- `python -m event_universe health` with the staging variables: database, migrations, Shadow Mode, configuration.
- Tunnel: Cloudflare Zero Trust → Networks → Tunnels (status, connections); `cloudflared` service in Windows Services.
- Access: Zero Trust → Logs → Access (who signed in). Visitors see a Danish error page, never a traceback.

## 8. Design 2.0 and test data

- Design 2.0 is in status `development`: today only the style guide (`/_design`) and the mockups use it. The public
  pages (front page, listing, event, article) still render design 1.0. A test site *with* Design 2.0 pages needs
  **D3**: Design 2.0 page templates in the engine and the version moved to `preview`, then selected for the test
  site's own database only. No existing site changes.
- Test data: synthetic EventCPH events (clearly marked) from a builder in Phase 9.1, or an owner-approved export of
  public event data. `site demo-db` is not used for staging: it copies the real database.
- Images appear only with approved rights in the Media Engine; until then pages show the designed typographic fallback.

## 9. Later

- A small EU server (for example Hetzner, about €5.50–6.50 a month excl. VAT) uses the same model: `run-staging.cmd`
  becomes a systemd service, `cloudflared` runs there, `current` is a symlink. See `ONLINE_ARCHITECTURE.md`.
- Remote access to the Control Center is not part of this plan. Options (Cloudflare Access in front of a separate
  tunnel hostname, or a VPN such as Tailscale) need their own security analysis first: the application has no MFA,
  and its CSRF/Origin checks, Secure cookies and proxy settings must be reviewed for that setup.
