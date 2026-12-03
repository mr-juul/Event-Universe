# Design D2.1 report — Visual direction refinement ("Contemporary Urban Culture Magazine")

Date: 2026-11-15. Stopped after D2.1; D3 not started. No deployment, no publication, no external actions, no change
to any production database (the real database was only read, read-only, for the mockups), no migrations, no change
to EventCPH's production site or any brand profile. Design 2.0 remains `development`; every site is still on design
1.0.

Main document: [`EDITORIAL_DESIGN_SYSTEM.md`](EDITORIAL_DESIGN_SYSTEM.md) § 11. Mockups:
`var/mockups/eventcph-d21/index.html`. Component showcase: `/_design` (local server or preview token).

## 0. Starting point and parallel work

| Check | Result |
|---|---|
| Phase 8.6 | **Finished** before D2.1 started: `PHASE8_6_REPORT.md` written 17:08, final 8.6 test run 17:10 (571 OK), "Phase 8.7 has not been started". No 8.6 process running. |
| Files changed since D2 | Only Phase 8.6 documents (`ADR.md`, `CAPACITY_PLANNING.md`, `PRODUCTION_READINESS_GAPS.md`, `PHASE8_6_REPORT.md`). No design file changed after D2. |
| Shared files | `site_config.py` (11:44), `web/app.py` (12:02), `docs/ADR.md` (17:08) and `capacity.py` were **not** changed by D2.1 (timestamps verified at the end). No conflicts. |
| Test baseline | **571 tests OK** (170 s) before any change. |
| Data basis for the mockups | Confirmed with the owner: the same as the D2 mockups (EventCPH's events read read-only, example texts labelled). |

## 1. What changed

The editorial foundation (tokens, brand override model, serif display identity, system fonts, legibility, air,
responsive design, Media Engine integration, component architecture) is kept. On top of it D2.1 adds energy from
**scale, contrast, composition and photography** — never from new colours:

- mega headlines (`display-xxl`) that step down by length and by longest word;
- colour bands in ink and the site's own accent (`.ed-on-accent` is new), with every text, chip, button, link and
  focus ring switching to derived colours that keep WCAG AA;
- solid category chips, ticket-stub date stamps and a heavy 6 px bar;
- poster cards (title over the photo, or an ink/accent poster with the date as a numeral when no approved image
  exists) and a clear split between featured events (posters) and ordinary events (compact agenda rows);
- new compositions: xl cover hero with an »i aften« panel, stage hero, spotlight, poster rails, agenda by day, day
  columns, numbered guides with a statement band, mosaic gallery, categories set over photos.

Workflow, as required: **mockups first**. The new direction was drawn as working copies of `editorial.py` and
`editorial.css` in `var/mockups/eventcph-d21/proto/`, verified on desktop and mobile, and only then ported into the
library. After the port the library rendered the five mockup pages **byte for byte identical** to the prototype
(verified by hash), so the prototype copies were removed. Further fixes found in the style guide were made in the
library and the mockups rebuilt from it.

## 2. New mockups (unpublished design proposals)

`var/mockups/eventcph-d21/` (var/ is not versioned): `index.html` (overview and comparison links to the D2
mockups), `forside.html`, `events.html`, `event-eva-dahlgren.html`, `guide-jul.html`; generator `build.py`
(library only); `mockup.css` (proposal banner and credit list only); `screenshots/` with full-page desktop (1440 px)
and mobile (375 px) shots of all five pages. Every page carries the banner "Designforslag D2.1 · ikke publiceret".

| Page | Composition |
|---|---|
| Front page | Ink masthead with search as an accent button → compact xl cover hero (Tivoli photo, mega headline, »I aften og i morgen« on an ink panel; two picks on phones) → accent strip with three period buttons (I aften, Denne weekend, Næste 7 dage) → *Ugens udvalgte* spotlight (landscape lead poster, tall side poster, four briefs) → concert poster rail on ink (incl. two colour-band posters without photos) → latest articles (lead + accent numerals) → categories on the accent band (names over photos, colour posters, chips) → next weekend as day columns → compact agenda (today, tomorrow, the day after) with search |
| Listing | Compact page head ("Events i København", 75 events · 22 venues, a »Filtrér« button that folds out periods, category, search and sort) → *Udvalgt lige nu* poster rail → agenda grouped by day ("I dag", "I morgen", weekday) — every new day starts with a heavy bar across the full width and the day numeral in the accent — with start times; first 32 of 75 events, "Vis flere" |
| Event detail | Stage hero (photo beside an ink panel; breadcrumbs, stamp, chip, mega title, organiser CTA) → practical box first on phones, sticky on desktop → approved article text with dropcap → venue photo → same-venue posters on ink → related articles |
| Guide | Cover article hero (photo behind the headline, dropcap standfirst below) → numbered stops 01–03 with event cards and a sticky date box → statement quote on the accent band → stops 04–05 → mosaic gallery on ink → poster rail |

Data and images: titles, dates, times, venues, categories and the Eva Dahlgren article text from EventCPH's database
(read-only, `mode=ro`); short event descriptions and the guide text are example copy. Photos: 18 of the 21 freely
licensed Wikimedia Commons images vetted for the D2 mockups (CC0, CC BY, CC BY-SA; no NC/ND), credited on the image
and in a per-page credit list; not
registered in the Media Engine. No event has an approved image or a verified ticket link today, so the pages show no
ticket buttons and several events appear as colour-band posters.

## 3. Visual design decisions

| # | Decision | Why |
|---|---|---|
| V1 | Energy from scale, contrast, composition and photography; no new hues | Brief: "Brug ikke flere farver alene for at skabe energi" |
| V2 | Ink and the site's accent as full bands; at most one accent band in view | More active brand colour without a second palette |
| V3 | Mega type at the display weight (400) with tight leading/tracking | Keeps the elegant serif identity; scale gives the energy |
| V4 | `fit()` chooses xxl / xl / display by headline length and longest word | Long titles and Danish compounds never break a layout; no JavaScript, no measuring (browsers lack Danish hyphenation) |
| V5 | Event kickers become solid accent chips; article labels stay accent text | Stronger category marking; events and articles stay distinguishable |
| V6 | Featured = posters (photo or colour band), ordinary = agenda rows | Larger visual difference; no images where none are approved |
| V7 | Colour-band fallback tone per item (CRC-32 of id + title) | Deterministic variety without randomness or new colours |
| V8 | Functional ink toning behind text on photos only (≥ 80 % ink where text sits) | Legible over any photo; no decorative gradients |
| V9 | Guides look different from event articles: cover hero + numbered stops vs. stage hero + practical box | Brief § 7 |
| V10 | Phones get their own rhythm: portrait images, sideways strips (quick links, chips, poster rails), stacked days, compact rows | Brief § 8: no long uniform columns of small text cards |

## 4. Components changed or added (`public/editorial.py`, `public/static/editorial.css`)

All new options are keyword-only; every D1/D2 call renders as before unless an option is used (tested).

| Component | Change |
|---|---|
| `masthead` | `tone="ink"` (dark bar, search as an accent button) |
| `section_head` | `size="display"` (display-size heading on a 6 px bar) |
| `hero` | `size="xl"`, `tone="ink" \| "accent"`, `crumbs=`, `stamp_html=`; cover takes `aside_html`; **new layout `stage`** |
| `event_hero` | `layout="stage"`, `tone=`, `crumbs=`, `official=`, `image_position=` |
| `event_card` | **new variant `poster`**; `row` with `column="time"` (agenda rows); colour-band fallbacks on image variants |
| `story_card` | colour-band fallbacks for `lead` and `standard` |
| `article_hero` | `layout="cover" \| "stage"`, `tone=` |
| `pull_quote` | `variant="statement"` |
| `gallery` | `layout="mosaic"` |
| `media`, `fallback` | `tone="ink" \| "accent"` |
| `tag` | `solid=True` (chip) |
| `date_label` | style `"stamp"` |
| `category_tiles` | `layout="chips"` |
| `featured_categories` | names over photos, colour posters without images, balanced 4-item layout |
| `event_filters` | `collapsed=True` (`<details>` behind a button, open and with a count when a filter is active), `periods=True` (period chips first, the chosen period carried as a hidden field) |
| `collection` | **new layouts `spotlight`, `agenda`, `days`**; `card=`, `size=`, `today=`; revision 2: `inserts=`, `insert_every=` |
| New | `event_practical`, `guide_list`, `quick_links` (buttons), `stats`, `page_head` (revision 2: `tone=`, `image=`), `tone_for`, `fit`, `day_name`; revision 2: `ad_slot` |

Library: 57 public functions after revision 2 (D2: 48). CSS: a D2.1 block of token-only rules plus additions to the
600, 900 and (revision 2, ad sizes) 1200 px breakpoints; no new breakpoint, no colour or font literal. Also fixed with
real photos: credits on card images stay on one line; gallery figures are no longer capped at the text measure.

Style guide (`public/styleguide.py`, `static/styleguide.css`): 51 entries (D2: 41) — new *Xl-hero og farvede bånd*,
*Stage hero*, *Poster event*, *Agendarække med tid*, *Praktisk boks*, *Guide*, *Spotlight, plakat-rail, agenda og
dagkolonner*, *Genvejsknapper og nøgletal*, *Kompakt sidetop med filterknap*, *Farvebånd*; extended header (ink),
article hero (cover, stage), gallery (mosaic), category tiles (chips), filters (collapsed, periods), date labels
(stamp), tags (chips), fallbacks (tones); a
seventh principle; every new page-level rule mirrored in the 375 px phone frame. Synthetic content only, no external
resources, `no-store`, `noindex`.

## 5. New design tokens

D1's 98 tokens are unchanged (names, defaults, overridability). Six shared tokens were added (not overridable):

| Token | Default | Use |
|---|---|---|
| `font-size.display-xxl` | `clamp(3rem, 1rem + 6.2vw, 7.25rem)` (48–116 px) | mega headlines |
| `line-height.tight` | `.92` | mega headlines, numerals |
| `letter-spacing.tight` | `-0.035em` | mega headlines |
| `border.bar` | `.375rem` (6 px) | display section heads, day and guide heads, accent bars |
| `component.stamp` | `4.25rem` (68 px) | date stamp, agenda time column |
| `component.hero-stage-min-height` | `clamp(26rem, 62vh, 38rem)` (416–608 px) | xl cover, stage and cover-article heroes |

Total 104 tokens. Brand override model unchanged: 13 overridable tokens, merge global ← groups ← site, revisions and
rollback as before.

## 6. Desktop and mobile tests

Real browser (integrated Chromium), every mockup page in an iframe of exact width:

| Check | 375 px | 768 px | 1024 px | 1440 px |
|---|---|---|---|---|
| Horizontal overflow (5 pages) | 0 | 0 | 0 | 0 |
| Overflow with the mobile menu open | 0 | 0 | — | — |
| Broken images | 0 | 0 | 0 | 0 |
| One h1, no skipped heading levels, no duplicate ids, every image with alt | yes | yes | yes | yes |
| Space between date stamp and poster text | ≥ 70 px | ≥ 72 px | ≥ 68 px | ≥ 78 px |

- Keyboard (real Tab keystrokes): focus visible everywhere — white ring on the accent band, light ring on ink bands
  and the ink header, accent ring on paper; card focus rings follow the band.
- Spotlight balance: side poster = lead poster height (569/569 px at 1440, 409/409 px at 1024); poster rails equal
  height.
- Style guide on a temporary local server (copy of the demo database in the session folder, port 8813; stopped and
  deleted afterwards): 50 entries, one h1, no skipped levels, no duplicate ids, no overflow, `no-store`, `noindex`;
  public EventCPH page still `data-design="1.0"` without editorial markup.
- Problems found and fixed during the tests: visually hidden chip labels widened phone pages to 2,065–2,492 px
  (scrollers are now positioned); poster text ran into the stamp with long content (posters grow instead); stage
  headlines overflowed narrow containers (width now from the component via container units, `min-width: 0` lets long
  words break); uneven day columns left gaps on phones (stacked below 600 px); a lighter ink fill for posters on ink
  bands would have pushed `accent-on-inverse` to 3.5:1 (replaced by a hairline frame).

## 7. Test results

| Run | Result |
|---|---|
| Baseline before D2.1 | 571 OK |
| D1 + D2 + D2.1 design tests | 97 OK |
| Full suite after D2.1 | 602 OK (571 existing + 31 new) |
| Full suite after revision 1 (§ 10) | 606 OK (571 existing + 35 new) |
| Full suite after revision 2 (§ 11) | **612 OK** (571 existing + 41 new) |

New: `tests/test_design_d21.py` (35 tests) — token count and preservation, type scale and phone values; poster with
and without an image; deterministic tones; stamp and time rows; long titles and venues; escaping in every new
component; xl, toned and stage heroes (ticket and official actions, unsafe links, no image); cover and stage article
heroes; practical box (verified actions only, missing data, insecure links); guide numbering and semantics; mosaic
gallery; agenda grouping and relative day names; days, spotlight, poster rails; chips, quick links, stats, collapsed
filters; featured categories; ink masthead; unknown and expired image rights through the Media Engine; WCAG AA for
five accents on every band pairing; band focus rings; mobile-first rules; positioned scrollers; clickable posters;
component-relative mega type; phone-frame mirrors; the showcase entries; public sites on 1.0 and unchanged brand
revisions.

Existing tests: unchanged except one line — the D2 variant table `SHOWS` in `tests/test_design_d2.py` gained the
entry for the new `poster` variant (the D2 test deliberately iterates over every variant; nothing was weakened).

## 8. Known limitations

- Mockup photos are hotlinked from Wikimedia Commons and not registered in the Media Engine; they need documented
  approval (licence, credit) before public use. Artist photos carry Commons' personality-rights note (editorial use
  only, no endorsement).
- `fit()` is a heuristic on characters, not a measurement. Chromium on Windows has no Danish hyphenation, so long
  compound words step the size down instead of hyphenating.
- Poster titles are clamped to three lines visually; the full title stays in the HTML and the link's accessible name.
- Container query units (`cqi`), `:is()` and `color-mix()` need browsers from 2023 on; older browsers fall back to the
  uncapped token size.
- Colour-band tones are per item; two neighbours can share a tone.
- Sideways strips (chips, poster rails) on phones show the next item cut off as the only scroll hint.
- The front page's »i aften« panel shows two picks on phones and no category tags (a deliberate quick glance; the
  full list is one link away).
- There is no "Denne uge" listing window; the period buttons use the existing ones (I aften, Denne weekend, Næste 7
  dage).
- Day columns from 600 px can leave space under a short day; agenda heads stick on desktop only.
- The organiser link appears in both the stage hero and the practical box; on phones they are close together.
- Editorial selections in the mockups (*Ugens udvalgte*, the guide) are hand-picked; there is no selection data yet.
- Category names in the data are not normalised (`kultur`, `teater`/`Teater`), which shows in chips and tiles.
- The style guide's 375 px frame is a simulation; the authoritative checks are the real-width mockup tests.

## 9. Recommended next step (not started)

1. Owner review of the D2.1 mockups and showcase; approve or adjust the direction.
2. D3 — public page templates for design 2.0 from these patterns (front page, listing with day-grouped agenda and
   pagination, event detail, article/guide), rendered by the existing engine behind preview only; 1.0 stays the
   default.
3. With separate approval: mark 2.0 `preview`, activate EventCPH's accent revision
   `{"tokens": {"color.accent": "#234fdb"}}`, enable 2.0 for EventCPH in preview only.
4. Media rights: register and approve real photos in the Media Engine — posters and stage heroes depend on them.
5. Data: an editorial selection source for featured events and »i aften«; normalise category names.
6. Real-device and assistive-technology checks (iOS Safari, Android Chrome, VoiceOver/NVDA), performance budget for
   hero images, a listing with 1,000+ events.

## 10. Revision 1 — after the owner's review (2026-11-15, evening)

Feedback: the listing's top took too much space (no need for a giant headline, a search box or other elements);
filtering should open on demand; check the spacing between elements; *Udvalgt lige nu* and the day-by-day split are
very good but a new day needs a clear divider; the front page can save space, especially at the top; instead of
categories use I aften, Denne uge, Næste 7 dage — as buttons, not text links.

| Feedback | Change |
|---|---|
| Listing top too big | The ink intro (mega headline, stats, search) is replaced by `page_head`: "Events i København" at section-heading size, one line "75 kommende events · 22 spillesteder". *Udvalgt lige nu* now starts 367 px from the top at 1440 px (before: below an intro and a filter band). |
| Filters open on demand | `event_filters(collapsed=True, periods=True, summary="Filtrér")`: an outline »Filtrér +« button (top right from 600 px) folds out period chips and the form (search, category, sort); closed by default, open and with a count badge when a filter is active; works without JavaScript. |
| Spacing | Consecutive sections on the same paper background share one gap instead of two paddings (library rule); the listing uses tight sections. Poster rail → *Alle events*: about 100 px at 1440 px. |
| New day not clear enough | Every agenda day starts with a 6 px bar across the full width (date column and rows) and the day numeral set large in the accent beside the weekday; 64 px between days on desktop. Screen readers still hear "Fredag 20. november". |
| Front page top too big | `display-xxl` lowered to 48–116 px and `hero-stage-min-height` to 416–608 px (both D2.1 tokens; D1 tokens unchanged); tighter xl hero padding; one hero action; the »i aften« panel without category tags and with two picks on phones; a shorter mockup headline. Hero at 1440 px: 608 px (before 864); on phones 873 px (before 1080); the spotlight section starts tighter. |
| Period buttons instead of categories | `quick_links` now renders buttons (`ed-button--quick`, the band's button colours, wrap on phones). The strip shows I aften · Denne weekend · Næste 7 dage. *Denne uge* has no existing listing window (`data.WHEN`: today, weekend, week = next 7 days, month), so *Denne weekend* is used; a real "this week" window would be a new filter in the data layer. |

Re-checked: all five mockup pages at 375, 768, 1024 and 1440 px — no horizontal overflow (also with the filter and
the mobile menu open), one h1, no skipped heading levels, no duplicate ids, no broken images, every image with alt.
Style guide: new entry *Kompakt sidetop med filterknap*, updated genveje, filters and agenda entries, phone-frame
mirrors for the new rules. Tests: four new revision tests; the D2.1 tests follow the new token values and markup.

## 11. Revision 2 — listing heading, night photo, ad slots (2026-11-15, late evening)

Feedback: the listing is very good, but *Alle events* sat on the same bar as a day and read like one; use the front
page's method (a dark band) for *Udvalgt lige nu*; *Events i København* may be somewhat larger (not the earlier mega
size); perhaps a dark Copenhagen photo from Søerne with the neon signs as background. The front page is "perfect" —
must photos be credited? The sites will carry many ads (AdSense and Stay22 now, Tradedoubler campaigns coming): plan
for them and name the sizes to supply.

| Feedback | Change |
|---|---|
| *Alle events* reads like a day | The agenda's own heading has no bar (`.ed-collection--agenda > .ed-section-head`: no border, 64 px to the first day). Only days carry the 6 px bar, so the heading reads as the section's title (also on the front page's agenda). |
| *Udvalgt lige nu* on dark | The poster rail sits on an ink band (`ed-inverse`, tight), like the front page's concert rail; the page now goes night photo → ink picks → paper agenda. |
| Larger page title | `page_head` titles use `ed-display` (36–68 px): between a section heading (28–44 px) and the former mega intro (48–116 px). |
| Dark Copenhagen photo | *Copenhagen by night. Neon reflections.* — the neon signs over Sortedams Sø mirrored in the lake (Trine Syvertsen, Flickr, **CC BY 2.0**, via Wikimedia Commons; 3565 × 2673; added to `commons_metadata.json`). `page_head(…, tone="ink", image=)` renders it as a full-bleed band: the photo dimmed toward ink (darkest at the top on phones, from the left from 900 px), the credit bottom right, the filter button outlined in white, the open filter on a solid ink panel. |
| Image credits | Yes — see below. The mockups keep a short credit on every photo and the full list at the foot of the page. |
| Ads | New `ad_slot()` with six formats in standard sizes, `collection(inserts=, insert_every=)` for ads between agenda days, `.ed-sticky` for asides; placements on every mockup page (dashed frames with format, size and provider). |

**Ad slots** (`ed.ad_slot(placement, format=, provider=, label="Annonce", preview=)`): reserves the format's size per
breakpoint tier before anything loads (no layout shift), always shows its label, loads nothing (no script, iframe or
image), carries `data-ad-placement`, `data-ad-format` and `data-ad-provider` (adsense, stay22, tradedoubler; unknown
values are dropped) for the integration. Formats (phones and 600 px / from 900 px / from 1200 px): billboard 300 × 250
/ 728 × 90 / 970 × 250 (holds the Danish 930 × 180); leaderboard 320 × 100 / 728 × 90 / 728 × 90; inline 300 × 250 /
728 × 90 / 728 × 90; rectangle 300 × 250; halfpage 300 × 250 / 300 × 250 / 300 × 600; map 100 % × 380 / 450 / 450
(Stay22's default embed height is 380 px).

| Page | Placements |
|---|---|
| Front page | billboard after the spotlight (AdSense), billboard after the articles (Tradedoubler), inline after the second agenda day |
| Listing | billboard between the ink picks and *Alle events*, an inline ad after every third day (AdSense and Tradedoubler alternating) |
| Event | rectangle under the practical box (both sticky from 900 px; first on phones), Stay22 map after the article ("Annonce · Overnatning nær DR Koncerthuset"), billboard before the same-venue posters |
| Guide | sticky half page under the fact box, billboard before the photo mosaic |

Sizes to supply (Tradedoubler: choose these from the campaigns' creatives): **300 × 250** (works everywhere, most
important), **728 × 90**, **970 × 250** (or 930 × 180), **300 × 600**, and for phones **320 × 100** (320 × 50 also fits).
AdSense needs no files: responsive display, in-feed and in-article units go into the same reserved slots. Stay22 is a
map iframe sized by the slot.

**Image credits.** Ophavsretsloven § 3 entitles the photographer to be named as good practice requires, also for
bought or licensed photos; CC BY/BY-SA additionally require name, licence and source (CC 4.0 "in any reasonable
manner"). Recommendation kept in the mockups and the library: a short credit on the image (`Foto: Navn · licens`), the
full list with links at the foot of the page; own photos and press photos per their agreement; CC0 needs none.

Re-checked: all five mockup pages at 375, 768, 1024 and 1440 px — no horizontal overflow (also with the filter open
on the photo band), one h1, no skipped heading levels, no duplicate ids, no broken images; every ad frame at its
reserved size per width (e.g. billboard 300 × 250 / 728 × 90 / 970 × 250). Style guide (local server on a copy of the
database, stopped afterwards): updated *Kompakt sidetop* entry (photo band, accent band, phone frame) and a new entry
*Annoncepladser* (F Utility) with all formats, providers and a phone frame; phone-frame mirrors for the new rules. Two
fixes found on the way: an ad frame grew in a stretching grid cell (`align-content: start`), and strong numbers in a
metadata line on an accent band were ink on accent (now `on-accent`). Screenshots refreshed.

Tests: six new (`ListingBandAndAdsRevisionTests`: photo band and its fallbacks, band controls and overlay, agenda
heading and inserts, ad slot markup and sanitising, reserved sizes per breakpoint) plus additions to the phone-frame,
showcase and design 1.0 tests; the revision 1 page-head test follows the display-size title. Design tests 103 OK;
full suite **612 OK**.

Known limitations (revision 2):
- Ad slots are placeholders: no ad code, consent or CSP change in this phase. Going live needs a Google-certified
  consent platform (TCF v2.2) before any ad script in the EEA, `ads.txt`, the ad and Stay22 origins in the Content
  Security Policy (scripts, frames, images), `rel="sponsored"` on affiliate links and collapsing unfilled slots.
- A billboard belongs in full-width sections; in a narrower column a 970 creative would be clipped (the frame clips
  instead of widening the page).
- Sticky asides assume a desktop viewport of at least about 800 px height (practical box + rectangle).
- The night photo shows commercial neon signs incidentally as part of the cityscape; like every mockup photo it needs
  approval in the Media Engine before public use.
- The page-head band and the picks band are both dark; the white bar of *Udvalgt lige nu* separates them.

## Confirmations

| Item | Status |
|---|---|
| EventCPH's blue accent `#234FDB` preserved | Yes — the mockups resolve EventCPH's own brand colour (`#234fdb`); EventCPH's brand revision unchanged (1 config revision, as before) |
| Global terracotta default `#A44C3F` preserved | Yes — `color.accent` default unchanged; sites without an override resolve to `#a44c3f` (tested) |
| System fonts still used | Yes — no font files, no external font service; display and text remain the D1 system stacks |
| Existing sites still on design 1.0 | Yes — `DEFAULT_DESIGN_VERSION` 1.0, design 2.0 `development`; public pages without editorial markup (tested and checked on a local server) |
| No production database changed | Yes — real database last written 2026-11-14 10:35 (WAL 2026-11-14 21:07); read only with `mode=ro` |
| Shadow Mode ON | Yes (`Settings.from_env().shadow_mode` = True) |
| OpenAI locked | Yes — no agent or provider code touched; `ai_requests` = 0 |
| Windows Scheduled Task Disabled | Yes — `EventUniverse-Scheduler`: Disabled |
| No external actions | Yes — no deployment, no Git, no e-mail or webhooks; only the browser loaded the already chosen Commons photos for the local mockups; temporary server on loopback only, stopped. Revision 2: read-only lookups in the Wikimedia Commons API and public documentation (ophavsretsloven § 3, Danish banner formats, Stay22's embed); no ad network, account or script contacted |
| Phase 8.6 files untouched | Yes — `site_config.py`, `web/app.py`, `docs/ADR.md`, `capacity.py` unchanged |
