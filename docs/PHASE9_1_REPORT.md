# Phase 9.1 – Lite Dashboard, staging and security status

## Summary

- Lite Dashboard is the default after login (`/`). Advanced Control Center is at `/advanced`.
- Sites box: one row per site (name/domain, status, city, radius, upcoming events, "Detaljer" link). Summary: "Aktive sites: X af Y i alt".
- Site detail: edit information, radius, local hints, site events and articles.
- Create-site flow: preview is POST `/sites/new/preview`, add is through the normal Site Management flow.
- Event8000.dk exists in the **staging database only** (Aarhus centre 56.1572 / 10.2107, radius 30 km, active). It was created through the UI flow, not by hardcoding or manual SQL. EventCPH, EventVejle and EventAarhus were not changed.
- Shadow Mode is ON (`EVENT_UNIVERSE_SHADOW_MODE=1`). `EVENT_UNIVERSE_AUTO_MIGRATE=0`.
- Scheduler not activated. No OpenAI calls. No Facebook publishing. No DNS, tunnel or GitHub actions.

## Tests

- Full suite: **658 OK** (baseline 655 + 3 new: start guard, online login text and Secure cookies, API refused via proxy header).
- Targeted run (`tests.test_web`, `tests.test_phase6`, `tests.test_phase5`): 86 OK.
- Stderr lines in the output (pending migrations, "real database refused") are expected messages from tests that check those refusals.

## Database and disk (before / after)

| | Before | After |
|---|---|---|
| Files in `var/` | 717 | 644 |
| Size of `var/` | ~1,040 MB | ~197 MB |

- 73 generated load/sim/smoke databases deleted (843 MB). Real database and backups kept.
- Real database `var/event_universe.sqlite3`: contains only eventcph.dk, **not migrated to 0014**. Not changed.
- Staging database `var/staging/event_universe_staging.sqlite3`: persistent, migrations up to 0014, contains Event8000.
- Cause of many databases: every web request called `connect()`, which created missing DB files. The DB guard now returns 503 if the DB is missing, and the dashboard never creates or copies a database.

## Security analysis

Strong (already in place):
- PBKDF2 with 390k iterations, dummy hash on unknown users.
- Lockout after 5 failures per 15 minutes.
- Server-side sessions with hashed tokens; 8 h idle, 7 d maximum.
- Cookies HttpOnly and SameSite=Strict; Secure on online profiles.
- Per-session CSRF token (constant-time compare) and Origin check.
- Bind to loopback only; public engine is a separate server.
- CSP and nosniff headers.

Fixed in this phase:
1. **Start guard**: `web serve` refuses to start on a non-local profile if `settings.problems()` is non-empty (e.g. Shadow Mode off, missing Secure cookies, missing backup dir).
2. **Site-exceptions API**: `POST /api/site-exceptions` returns 404 when the request carries `X-Forwarded-For` or `CF-Connecting-IP` and `trust_proxy` is on. The API is bearer-token only, and this blocks it from the public tunnel.
3. **Login text**: online profiles show "Restricted access" instead of "Local access only".

Remaining gaps (owner action needed):
- **No MFA in the app.** Put Cloudflare Access in front of the admin hostname, limited to the owner's email. Free tier may count as a paid service: confirm before enabling.
- **Proxy trust**: `trust_proxy` uses the last `X-Forwarded-For` value. Only enable it when cloudflared is the only route to the server. Not yet verified that cloudflared sets these headers.
- Origin check is skipped when both `Origin` and `Referer` are missing (SameSite and CSRF still apply). Accepted.
- The username-or-IP lockout can lock the admin for 15 minutes. Accepted.
- No HSTS in the app: set it in Cloudflare.

## Online setup (not done – needs approval)

- Control Center online needs: `EVENT_UNIVERSE_ENV=staging`, `EVENT_UNIVERSE_COOKIE_SECURE=1`, `EVENT_UNIVERSE_TRUST_PROXY=1`, `EVENT_UNIVERSE_BACKUP_DIR` on a separate disk or mount, Shadow Mode on, and the staging database path.
- The start guard refuses to start without the Secure cookie and backup dir settings.
- `deploy/staging/run-staging.cmd` starts the **public** site only. It does not start the Control Center.
- Planned hostnames: root domain → public site (127.0.0.1:8800), admin hostname → Control Center (127.0.0.1:8765) through a Cloudflare Tunnel with Access.

## Not done

- `cloudflared` cannot be installed on this PC (organisation policy blocks winget, exit 1625). Install on the hosting PC.
- GitHub: upload declined on this PC. Export for manual upload is in `var/github_upload/` (314 files, MANIFEST.txt). The check passed: no `var/`, logs, backups or SQLite files.
- Facebook and analytics: not connected. Cards show "Ikke tilsluttet" or "Ingen data".
- DNS for event8000.dk: not changed. Requires approval.
- Migration 0014 on the real database: not applied. Requires approval.
- Visual check of the sites layout in a browser: not performed.

## Owner actions

1. Install cloudflared on the hosting PC and set up the tunnel and Cloudflare Access (after approval).
2. Set `EVENT_UNIVERSE_COOKIE_SECURE=1`, `EVENT_UNIVERSE_TRUST_PROXY=1` and a backup dir on a separate disk for the Control Center start script.
3. Decide whether to publish event8000.dk (DNS change) and whether to migrate the real database.
4. Upload `var/github_upload/` manually if GitHub is wanted.
