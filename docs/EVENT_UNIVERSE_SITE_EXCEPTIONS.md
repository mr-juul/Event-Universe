# Event Universe site exceptions

A destination site may ask for human review of **one article for that site**. The request blocks distribution to
that site only. The central editorial status never changes because of it; other sites stay eligible.

## Request

| Field | Rule |
|---|---|
| content_id | an existing article |
| site | from the user's membership or the service token (never trusted from the client alone) |
| reason | local_factual, geographic_relevance, legal_regulatory, reputational, sensitive_subject, conflicting_local_information, other |
| explanation | at least 40 characters and six distinct words; not just the category label |
| severity | low, medium, high, critical |
| evidence | optional |

Only one open exception per (article, site). The eligibility at the time of request is stored
(`distribution_at_request`).

## Who may request

- **Users**: administrators for any site; editors only for sites they are members of (`site_members`, managed with
  `web site member-add USER SITE`). Viewers cannot request or act.
- **Internal services**: `POST /api/site-exceptions`, form-encoded, `Authorization: Bearer <token>`. The token is
  issued per site with `web site token-issue SITE --label ...`, shown once, stored as SHA-256 and revocable
  (`web site token-revoke ID`). The site is taken from the token. A different `site_id` in the body → 403; missing,
  unknown or revoked token → 401; validation errors → 400; success → 201 `{"exception_id", "site_id", "status"}`.
- **Rate limits (Phase 7.0)**: a valid token's site may make 5 requests per minute and 50 per day (all outcomes
  count, only that site's own requests); unknown or revoked tokens are limited to 10 per 10 minutes per client
  address and never consume a site's allowance. Over a limit → 429 with `Retry-After`. Requests are recorded in
  `site_api_requests` (site, client, outcome, time).

## Statuses and actions

| Action | Side | From | To |
|---|---|---|---|
| start_review | reviewer | requested, awaiting_review | under_review |
| request_info | reviewer | requested, under_review | awaiting_review |
| add_info | requester | awaiting_review | awaiting_review |
| accept_concern / keep_blocked | reviewer | any open | resolved_block |
| reject_concern / allow_distribution | reviewer | any open | resolved_allow |
| escalate | reviewer | requested, awaiting_review, under_review | escalated (+ central reopen) |
| withdraw | requester (or admin) | any open | withdrawn |

Open = requested, awaiting_review, under_review, escalated. Every action needs an explanation of at least 10
characters and is written to `site_exception_events` and the audit log (`site_exception.<action>`).

## Effect on eligibility

Open statuses and `resolved_block` → `blocked_exception` for that site. `resolved_allow` and `withdrawn` → the site
is evaluated normally again. Escalation reopens the article centrally (status `in_review`), which blocks all sites
via `blocked_central` until the central engine or a person decides again.

## Control Center

- Draft page: "Site exceptions" card with existing requests and, for members, a request form limited to their sites.
- `/exceptions`: list by status (open first, by severity), with current distribution result.
- `/exceptions/{id}`: request, central status (shown as independent), distribution then and now, history, and a
  decision form for editors.
