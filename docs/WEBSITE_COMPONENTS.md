# Website components

All components are shared by every site (`public/components.py`, `public/static/site.css`). They use only brand
tokens (`--eu-primary`, `--eu-on-primary`, `--eu-secondary`, `--eu-on-secondary`, `--eu-bg`, `--eu-surface`,
`--eu-text`, `--eu-muted`, `--eu-border`, `--eu-font-body`, `--eu-font-heading`, `--eu-scale`). A test asserts the
shared stylesheet contains no colour value.

| Component | Where | Notes |
|---|---|---|
| Header + navigation | `header()` | Logo (generated mark or approved logo URL), desktop nav, search, mobile menu (`<details>`, no JavaScript) |
| Hero | engine `_home` | Site name, city, tagline, search, category chips, live counts |
| Event card | `event_card()` | Versioned: 1.0 (kicker + meta) and 1.1 (category chip, venue line); image or designed fallback |
| Media fallback | `media()` | Six brand-coloured patterns chosen by category; date badge; never a broken image |
| Event grid | `event_grid()` | Responsive grid; `three`, `four` variants |
| Category chips / tiles | `category_chips()`, home | Real database categories with counts |
| Filters | listing | Search, category, period, sort (GET form, works without JavaScript) |
| Pagination | `pagination()` | `rel=prev/next` |
| Event detail | engine `_event` | Facts list, official link, verified ticket link, related events |
| Article card / article | `article_card()`, engine `_article` | Headline, standfirst, approval date, sections, sources, related events |
| Breadcrumbs | `breadcrumbs()` | Also as BreadcrumbList JSON-LD |
| Footer | `footer()` | Navigation, tagline, data note, contact e-mail from settings |
| Badges | `badges()` | *Aflyst*, *Demo-data* (sources with id `demo_…`) |

Brand-driven variations: colours, fonts (system stacks), type scale, logo text/URL, image style (`natural`,
`duotone`, `monochrome` → CSS filters) and layout variant (`default`, `compact`, `editorial`).

## Changing a shared component

Edit the component or `site.css`; every site changes on its next request (the stylesheet URL carries a content
hash). Brand tokens are untouched, so each site keeps its colours (tested by patching the footer component and
checking all three sites). For larger changes add a design version (`design_system.DESIGN_VERSIONS`) and roll it
out per site/group first, as described in `DESIGN_SYSTEM_ARCHITECTURE.md`.

## Accessibility

Skip link, semantic landmarks, labelled form controls, focus outlines in the secondary colour, WCAG AA contrast
enforced on brand activation, `prefers-reduced-motion`, responsive breakpoints at 900 px and 520 px.

## Editorial components (design 2.0, Design D1–D2.1)

`public/editorial.py` and `public/static/editorial.css` hold the editorial component library, styled only with
design tokens from `design_tokens.py`: navigation (header in three layouts and an ink tone, mobile menu, breadcrumbs,
footer with social links), heroes (editorial, featured event, typographic, cover, split, xl, stage), event cards in
ten variants (D2.1: poster), editorial components (article cards, lists, article hero incl. cover and stage, pull
quote incl. statement, fact box, practical box, guide stops, gallery incl. mosaic, editorial image, related articles
and events, section heading, intro), discovery (category tiles and chips, featured categories, search, date
selection, filters, quick links, stats, page head incl. a photo band, location, collections incl. spotlight, agenda
with inserts and day columns), colour bands and utilities (incl. date stamps, solid chips and reserved, labelled ad
slots for AdSense, Stay22 and Tradedoubler that load nothing themselves). They appear only in the component showcase
(`/_design`) and in the unpublished design mockups (`var/mockups/`); the pages above still use the 1.x components. See
`EDITORIAL_DESIGN_SYSTEM.md`.
