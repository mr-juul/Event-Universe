# Content distribution model (Phase 8.3)

One central article; evaluated for every site; calculation only.

## Eligibility per (article, site)

From the Phase 6 engine (`eligibility.evaluate`), in order: central approval → site active → site exception →
requirements (geography: every event inside the site; currency: upcoming and not cancelled; restrictions: no invalid
ticket link, no attached image without usable rights). Phase 8.3 adds the site's **local rules**: a site with
`editorial_articles` switched off is `blocked_requirements`. Results are stored in `content_distribution`
(snapshot with checks and the active variant) by the Editor-in-Chief follow-up and the `editorial:distribution`
schedule.

## No copies

One article serves every eligible site. Planning merges duplicate ideas into the existing article instead of producing
another; an idea no site can show completely is rejected (plan per region instead).

## Local variation

`content_variants`: an explicit editorial variation for one site – angle, headline and introduction, with a reason.
Facts stay the central article's: a variant may not add numbers, dates or times that the central article does not
contain, and it can only be made for a site that shows at least one of the article's events. Variants never change
the central approval.

## Site exceptions

Unchanged from Phase 6: an exception blocks only its own site (`blocked_exception`); the central approval and other
sites are unaffected.

## Nothing is published

Distribution readiness = approved + at least one eligible site. Publication remains switched off (Shadow Mode).
