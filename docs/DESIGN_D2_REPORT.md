# Design D2 report — Editorial component library

Date: 2026-11-15. Stopped after D2; D3 not started. No deployment, no publication, no external actions, no change
to any production database (the real database was only read, read-only), no migrations, no change to EventCPH's
production site. Design 2.0 remains `development`; every site is still on design 1.0.

Main document: [`EDITORIAL_DESIGN_SYSTEM.md`](EDITORIAL_DESIGN_SYSTEM.md) §9 (component library) and the component
showcase at `/_design`.

## 1. Baseline and parallel work

| Check | Result |
|---|---|
| Test baseline before D2 | **541 tests OK** (185 s) |
| Phase 8.6 at the start (13:01) | Not formally finished (no `PHASE8_6_REPORT.md`, no 8.6 ADRs; last ADR is 0090) and idle: no 8.6 source change since 12:06, last simulation output 12:20, no 8.6 process. Reported to the owner, who decided to proceed while staying out of all 8.6 files. |
| Phase 8.6 during D2 | Active again **13:03–13:18**: `capacity.py`, `var/phase8_6/run_sims.py`, `docs/RECOVERY_ACTIVATION.md`, simulation databases. Its own test run (13:03–13:06) finished 541 OK, before any D2 component change. Idle since 13:18. |
| Conflicts | None. D2 and 8.6 touched disjoint files. `site_config.py` (11:44), `web/app.py` (12:02) and `docs/ADR.md` (11:05) were not changed by D2 (nor by 8.6 during D2). |
| Housekeeping | The D1 preview server on port 8811 was still running; stopped (pid 30672, started by D1). Your servers on 8767/8800/8801 were left alone. |

## 2. Architecture reviewed

- `public/editorial.py` (D1 API: 6 event variants, 4 story variants, 3 heroes, masthead, footer, utilities) and
  `editorial.css`; the D1 showcase (`styleguide.py`, `styleguide.css`, `/_design` in `public/app.py`).
- `public/data.py`: `attach_media` (Media Engine images first, then legacy approved candidates; ticket links only
  when verified and https), `_event` (times only with `time_precision = datetime`, addresses only when verified, town,
  distance), `categories`, `list_events` (`WHEN`, `SORTS`, `q`, `category`), articles (`type`, `image(s)`,
  `subheadline`, `fact_box`).
- `media/public.py` and `media/registry.py`: `for_targets` and `usability` (status, documentation, expiry, site
  permission), image dict shape (alt, width/height, srcset, credit); `components.picture()`.
- Website Preview card (`views_website.py`), test fixtures (`MediaFixture`, `Network`, `WebTestCase`).

Result: the data layer already enforces every publication rule the components need (rights, expiry, verified
tickets and addresses), so components stay pure renderers and never decide rights themselves.

## 3. New components

| Group | Components (function in `public/editorial.py`) |
|---|---|
| A Navigation | header layouts `centered` and `compact`, secondary navigation, search link and in-menu search, image logo, monogram (`masthead`); `breadcrumbs`; footer with `social`, `secondary`, `contact_email`; `social_links` |
| B Heroes | `hero("editorial")` (full-width image with an overlapping copy block; typographic without image); `event_hero` (cover, split, or a date poster without image; verified ticket as secondary action) |
| C Events | event variants `editorial` (4:5 + standfirst), `horizontal` (intrinsic: stacks in narrow containers), `image` (image-led, ink panel); aliases `featured`, `image-led` |
| D Editorial | `story_card(…, "compact")`, `article_list`, `article_hero`, `fact_box`, `gallery`, `figure` (editorial image), `related_articles`, `related_events`, `intro` (with drop cap), `pull_quote(variant="centered")`, `article_label` |
| E Discovery | `category_tiles`, `featured_categories`, `search_field`, `date_selection`, `event_filters`, `location_info`, `collection` (grid, rail, rows, mosaic, empty state) |
| F Utilities | `date_label` (short, long, multi-day range, block), `venue_info`, `location_label`, `location_parts`, `ticket_link`, `link`, `submit_button`, `divider` (hairline, rule, ornament), `empty_state`, `href_ok` |

48 public functions in total (about 20 after D1); the showcase documents 41 component entries.

## 4. Existing components improved (backwards compatible)

- **All D1 signatures still work** (tested); new options are keyword-only.
- `event_card`: three new variants, aliases, `level` (h2–h4), verified ticket link raised above the card link,
  town only when it differs from the site's city, distance, multi-day dates; no "Event" filler kicker when the
  category is missing; a card without a valid address shows its title without a link.
- `story_card`: `compact` variant, label from the content type (Weekendguide, Portræt, …), `level`, `horizontal`.
- `hero`: `editorial` layout, `size` large/small, `subtitle`, `cta`/`secondary_cta`, `image_position`, `overlay`
  (gradient, full 68 % tint, ink panel), `mobile` (overlay or stacked), levels h1–h3.
- `masthead`/`footer`/`section_head`/`pull_quote`/`facts`: options above; `facts` drops rows without a value;
  `fallback` no longer emits an empty element.
- CSS: D1's viewport-based horizontal card became intrinsic (`flex-wrap`), base element rules stay in `:where()`.

## 5. Changed files

| File | Change |
|---|---|
| `src/event_universe/public/editorial.py` | Component library extended (rewritten with all D1 functions kept) |
| `src/event_universe/public/static/editorial.css` | D2 component styles; intrinsic layouts; md/lg rules for new page-level compositions |
| `src/event_universe/public/styleguide.py` | Component showcase (catalogue, entries, phone frames, accent comparison, `accent=legacy`) |
| `src/event_universe/public/static/styleguide.css` | Catalogue layout, phone frame, accent samples |
| `src/event_universe/public/app.py` | `_design`: `accent=legacy`, extended token sheet |
| `src/event_universe/web/views_website.py` | Website Preview: brand-colour notice with the exact revision |
| `tests/test_design_d2.py` | 30 tests (new) |
| `docs/EDITORIAL_DESIGN_SYSTEM.md`, `PUBLIC_WEBSITE_ENGINE.md`, `WEBSITE_PREVIEW_GUIDE.md`, `WEBSITE_COMPONENTS.md` | Updated; this report is new |

Not changed: `design_tokens.py` (98 tokens kept), `design_system.py`, `site_config.py`, `web/app.py`, `cli.py`,
`public/components.py`, `public/pages.py`, `public/data.py`, `public/static/site.css`, migrations, `docs/ADR.md`.

## 6. Style guide (component showcase)

`/_design` (local server or preview token; `no-store`, `noindex`, not in the sitemap, synthetic content only):

- **Component overview** by group with links and function names.
- **41 entries**, each with name, description, function, variants, relevant tokens, a usage example and a live
  demonstration; navigation, cards, discovery and editorial entries also in a **375 px frame**. Inside the frame the
  page-level rules are forced to their phone form and the fluid tokens take their phone values (generated from the
  tokens, so they cannot drift); the authoritative check is a real 375 px viewport (§8).
- **Accent comparison**: global terracotta, the site's own brand colour (EventCPH: #234FDB), and a sample green —
  each with recomputed derived colours and contrast figures.
- **`?accent=legacy`**: the whole showcase with the site's current brand colour as accent (preview only; tested
  that nothing is stored). `?tokens=defaults` shows the global defaults.
- Demonstrations of missing data, long titles and venues, cancelled events, image fallbacks in every ratio, and the
  Media Engine rights outcomes.

## 7. Accessibility

- Semantic HTML: `header`/`nav`/`main`/`footer`/`article`/`aside`/`section` with labelled landmarks; `time`
  elements with machine-readable dates; `ol` for numbered lists; `figure`/`figcaption`; labelled `aside`s.
- Heading levels configurable on every card, collection, related block and hero (`level`); the showcase has one
  `h1` and no skipped levels (tested with an HTML checker).
- Keyboard: one link per card (focus ring drawn around the whole card), verified ticket link reachable separately;
  `<details>` menu opens with Enter/Space without JavaScript; rail is a focusable scroll region. Verified in the
  browser at 375 px: skip link → wordmark → Menu → Enter → menu links, each with the 2 px focus ring.
- Contrast: WCAG AA through the tokens (small text uses the derived darker Stone); accent samples recomputed and
  tested; cancelled flags on dark panels fixed during review (1.6:1 → ≥ 4.5:1).
- Links vs buttons: links are underlined text (accent underline); buttons are filled or outlined boxes; external
  links carry ↗ and the hidden text "åbner ekstern side".
- Forms: every control has a label (visible or screen-reader only); GET forms, no JavaScript.
- Touch targets 48 px (navigation, buttons, tags, ticket, social, menu); breadcrumbs 32 px (above WCAG 2.2's 24 px).
- HTML checker in the tests: well-formed nesting, no block elements inside `<p>`, unique ids, no nested links, alt on
  every image, labelled controls — on every component and on the whole showcase.

## 8. Responsive test

Real viewports in the integrated browser against a temporary copy of the demo database (session folder, port 8812):

| Width | Result |
|---|---|
| 375 px | No horizontal overflow; compact header, `<details>` menu works by keyboard; cards, heroes and filters stack |
| 768 px | No horizontal overflow; 8-column grid, two cards per row; poster hero stacked |
| 1024 px | No horizontal overflow; desktop navigation; splits 5/3 |
| 1440 px | No horizontal overflow; 12-column compositions; editorial overlap |

Found and fixed during the check: the rail collection's scroll list blew out its grid track (+196 px at 1440 — a
component bug, now `min-width: 0`); the editorial hero overlap was rebuilt as a full-width image with the copy
block cutting into its lower edge; the image-led card's overlap and credit position were adjusted.

## 9. Media Engine integration

- Components only render what `public/data.py` + `media/public.py` deliver: approved, documented, unexpired images
  allowed on the site. Unknown, pending, rejected, revoked, expired or site-restricted images arrive as no image and
  get the designed fallback — tested with real Media Engine records (unknown rights → fallback; rights expiring
  tomorrow → shown today, fallback three days later).
- Alt text from the media record (escaped), intrinsic width/height, WebP/JPEG srcset via `components.picture()`,
  `loading="lazy"` (heroes eager with high fetch priority), credit from the record.
- Ratios come from the D1 tokens (21:9, 16:9, 3:2, 4:5, 1:1); editorial images may keep natural proportions.
- EventCPH has no image with documented rights; all heroes, cards and tiles are demonstrated with typographic
  fallbacks and synthetic SVG illustrations (generated in the site's palette, labelled synthetic). No downloads.

## 10. Test results

| Run | Result |
|---|---|
| Baseline | 541 OK |
| After D2 (final) | **571 tests OK** (145 s): 541 existing unchanged + 30 new |

New tests (`tests/test_design_d2.py`, 30): every event variant shows the data it has; missing data leaves no empty
or misleading element (incl. insecure ticket links); long titles and venues are kept whole; multi-day dates and
heading levels; hero options and image independence; featured event hero (image, poster, verified ticket);
navigation (secondary, search, centered, monogram, image logo, unsafe links dropped, breadcrumbs, social links,
contact); article components and empty inputs; discovery uses the existing parameters (`category`, `when`, `q`,
`sort`); utility link safety (incl. backslash tricks); unknown and expired image rights; approved image alt text,
dimensions, credit and loading; EventCPH accent override vs global terracotta; `accent=legacy` is never stored;
accent contrast incl. cancelled flags on dark panels; showcase token sheet (phone values, scoped accents);
intrinsic responsive CSS; touch targets and focus; compact header and mobile stacking; image-led card stays
clickable; phone-frame coverage; showcase well-formed, accessible, documented, synthetic and uncached; concurrent
renders keep their own catalogue; design 1.0 public pages unchanged; D1 calls still work; Website Preview notice
with the exact revision and no notice without a brand decision. Deterministic, no network.

Independent code review: five findings, all fixed with regression tests (cancelled flag contrast on dark panels,
`/\host` accepted as a relative link, breadcrumbs marking middle items current, image-led card image not clickable,
showcase catalogue not thread-safe).

## 11. Known limitations

- Public pages still use the 1.x components; design 2.0 is not selectable (by decision).
- EventCPH's blue is preserved as its current (1.x) brand and shown in previews; its editorial accent token is not
  stored (no production change allowed). Before EventCPH moves to 2.0, activate the site brand revision
  `{"tokens": {"color.accent": "#234fdb"}}` (shown verbatim in Website Preview).
- Social links have no configuration source yet: adding a `social_links` setting means changing `site_config.py`,
  which was left alone for Phase 8.6. The component is ready.
- No date picker: periods use the existing listing windows (today, weekend, 7 days, 30 days, all).
- Location shows no map (map tiles need approval as a third-party service).
- The 375 px frames simulate the phone layout of page-level rules; the real-viewport test is authoritative.
- Wrapped metadata lines can start with a separator dot; images are centre-cropped (no focal point in the Media
  Engine); system fonts render differently per OS.
- The showcase page is about 310 KB (repeated synthetic `data:` illustrations; gzip compresses it well).

## 12. Proposals for D3

1. Build the public pages from the library (home, listing, event detail, articles, article, weekend), selected by
   `ds.token_set(ctx.design_version) == "editorial"`, reusing `public/data.py` unchanged; `_frame` links a hashed
   `editorial.css`, derives `theme-color` and the logo from tokens.
2. Prove SEO parity: per page, identical title, description, canonical, robots and JSON-LD between 1.0 and 2.0.
3. After separate approval: activate EventCPH's accent revision, mark 2.0 `preview`, select it for EventCPH only,
   review, then widen.
4. When `site_config.py` is free: settings for social links (and a guard that refuses moving a site with its own
   brand colour to 2.0 without an explicit accent token).
5. Media Engine: focal point for crops; first images with documented rights for EventCPH.
6. Optional: self-hosted fonts after licence and performance review; transcribe DD-1…DD-15 (D1) and the D2
   decisions as ADRs once Phase 8.6 has taken its numbers.

## Confirmations

| Item | Status |
|---|---|
| EventCPH's blue accent #234FDB preserved | Yes — real database: EventCPH's brand revision (primary #234fdb) unchanged; previews show it; no automatic switch to terracotta |
| Global terracotta default #A44C3F preserved | Yes — `color.accent` default unchanged; sites without an override resolve to #a44c3f (tested) |
| System fonts still used | Yes — `editorial-serif` / `neo-grotesk` system stacks; no font service or font files |
| Existing sites still on design 1.0 | Yes — real database has no design revision; `DEFAULT_DESIGN_VERSION = 1.0`; 2.0 refused (tested) |
| No production database changed | Yes — real database last written 2026-11-14 10:35; read only with `mode=ro`; one config revision as before |
| Shadow Mode ON | Yes (`Settings.from_env` default) |
| OpenAI locked | Yes — no agent/provider code touched; `ai_requests` 0 |
| Windows Scheduled Task Disabled | Yes — `EventUniverse-Scheduler`: Disabled |
| No external actions | Yes — no network calls, no deployment, no downloads; previews on loopback only |
