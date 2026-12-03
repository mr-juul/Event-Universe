# Event Universe — Control Center Security Model

Date: 2026-11-13. Scope: the local Control Center (`src/event_universe/web/`). Related: ADR-0032, ADR-0033,
`EVENT_UNIVERSE_PERMISSION_MODEL.md` (agents).

## 1. Assets and threats

| Asset | Threat | Main control |
|---|---|---|
| Operational database (events, drafts, decisions, audit) | unauthorised change, forged requests from other sites, injection | authentication, roles, CSRF + Origin, parameterised SQL, domain validation |
| Editorial integrity | approving unchecked drafts, publishing | approval requires a passed Editor-in-Chief review; no publish path exists; Shadow Mode is read-only in the UI |
| Image rights | using images without permission | 7-status model, evidence required for usable statuses, NC/ND refused, unknown never usable, images never downloaded |
| Credentials | password theft, session theft, brute force | PBKDF2, hashed session tokens, HttpOnly + SameSite=Strict cookies, throttling |
| The machine | remote access | loopback binding enforced at startup |
| Secrets in logs and tool arguments | disclosure in the UI | redaction of token/password/secret/authorization/api-key values |

Untrusted content shown in the UI (scraped titles, agent output, research excerpts) is always escaped; it is data,
never markup or instructions.

## 2. Network exposure

- `web serve` accepts only loopback hosts (`127.0.0.1`, `::1`, `localhost`); any other host raises an error before
  binding. Remote access needs TLS, a reverse proxy and a new review (documented, not built).
- Plain HTTP on loopback; cookies therefore omit `Secure`.

## 3. Authentication

- Users are created only with the CLI (`web user add`), so no web session can create or promote an administrator.
- Passwords: PBKDF2-HMAC-SHA256, 390 000 iterations, 16-byte random salt, constant-time comparison. Policy: at
  least 12 characters, at least 6 distinct characters, not equal to the username.
- Unknown usernames are verified against a dummy hash to keep timing similar.
- Throttling: 5 failed attempts per 15 minutes per username **or** address blocks further attempts; every failure
  is written to `login_attempts` and the audit log.
- Disabling a user or changing a password deletes that user's sessions.

## 4. Sessions

- 256-bit random token in cookie `eu_session` (`HttpOnly; SameSite=Strict; Path=/`). Only its SHA-256 digest is
  stored, so a database copy cannot be replayed as a session.
- Idle timeout 8 hours (sliding, refreshed at most once a minute), absolute lifetime 7 days, new token on every
  login (no fixation), logout deletes the server-side session.

## 5. Request forgery

- Every state change is a POST. Each session has its own CSRF token, embedded in every form and compared in
  constant time.
- POSTs whose `Origin` (or `Referer`) does not match the `Host` are refused.
- The login form uses a double-submit token (cookie scoped to `/login` + hidden field).
- `SameSite=Strict` prevents the session cookie from being sent by other sites at all.
- Redirect targets are restricted to local paths (`/…`, not `//…`); `next` after login is sanitised.

## 6. Authorisation

Each route declares a minimum role, enforced in `app.py` before the handler runs; templates additionally hide
controls the user may not use.

| Role | May |
|---|---|
| viewer | read every page |
| editor | + review queue decisions, draft decisions, image rights, event corrections/verification/duplicates/review flags, venue verification/dispute/address |
| admin | + sources, agents (enable, versions, instructions, pause), tasks (cancel, retry, approve), scheduler, sites, settings, backups |

No role can publish, post to social media, deploy, switch Shadow Mode off, enable an AI provider or create users.

## 7. Browser hardening

Headers on every response: `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self';
img-src 'self' https: data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'`,
`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
`Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy` (camera, microphone, geolocation off),
`Cache-Control: no-store` for pages. No inline scripts or styles exist, so the CSP needs no exceptions. External
links use `rel="noopener noreferrer nofollow"`. Image previews load only on click with `no-referrer`.

## 8. Input handling

- Forms must be `application/x-www-form-urlencoded`, at most 512 KB; query and field values are length-limited.
- Path parameters are restricted to `[A-Za-z0-9_:.@-]{1,120}`; static files to a whitelist pattern in one folder.
- All SQL is parameterised; dynamic ORDER BY values come from fixed maps.
- Domain services validate content (review fields, coordinates, radius, settings types, instruction length, rights
  rules, dates).

## 9. Audit and error handling

- Every command records `actor = user:<username>` through the domain service in the same transaction as the
  change (`audit_log` is append-only by trigger). Sign-ins, failures, user changes, backups, scheduler pause/resume,
  review decisions, rights decisions and settings changes are all audited.
- Unhandled errors are logged with a traceback to the log file; the browser gets a generic page. Database work
  runs in transactions, so an interrupted command is rolled back.

## 10. Residual risks and follow-ups

- Any local process running as the same Windows user can reach `127.0.0.1:8765`; credentials and CSRF still apply.
- No multi-factor authentication (acceptable for loopback-only use; required before any remote exposure).
- `wsgiref` is not hardened for hostile networks; replace with a production server behind TLS before remote use.
- The log file is readable by the Windows user; it contains no passwords or tokens (redacted) but does contain
  operational detail.
