# Event Universe distribution eligibility

`eligibility.evaluate(conn, content_id, site, today)` decides, deterministically and with explanations, whether an
article *could* be distributed to a site. It only calculates. Nothing is distributed or published, and the result is
not stored.

## Checks (in order of precedence)

| Check | Passes when | Result if not |
|---|---|---|
| central_approval | `content_items.status = 'approved'` | blocked_central |
| site_active | the site is active | blocked_site |
| site_exception | no exception for this pair in requested, awaiting_review, under_review, escalated or resolved_block | blocked_exception |
| geographic_relevance | every event of the article has an active `event_site_links` row for the site (existing Distributor radius) | blocked_requirements |
| article_current | at least one event upcoming and none cancelled | blocked_requirements |
| mandatory_restrictions | no current ticket URL judged invalid; no attached image without usable rights | blocked_requirements |

All checks pass → `eligible`.

## Examples (test world: event in Valby; sites eventcph.dk 50 km, roskilde.dk 40 km, aarhus.dk 30 km)

| Situation | eventcph.dk | roskilde.dk | aarhus.dk |
|---|---|---|---|
| Approved article | eligible | eligible | blocked_requirements (0 of 1 events within 30 km) |
| roskilde.dk deactivated | eligible | blocked_site | blocked_requirements |
| Exception from roskilde.dk open | eligible | blocked_exception | blocked_requirements |
| Exception resolved "allow" | eligible | eligible | blocked_requirements |
| Article held / reopened centrally | blocked_central | blocked_central | blocked_central |
| Event cancelled | blocked_requirements | blocked_requirements | blocked_requirements |

## Where it is shown

Draft page (table per site), draft list ("Ready for distribution: N site(s)" and exception sites), exception pages
(distribution then and now), Editorial overview and Dashboard (eligible articles, exception-blocked articles).
