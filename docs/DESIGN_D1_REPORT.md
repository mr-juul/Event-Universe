# Design D1 report — Editorial / Premium design foundation

Date: 2026-11-15. Stopped after D1; D2 not started. No deployment, no publication, no external actions, no changes
to the real database (read once, read-only), no migrations, no change to EventCPH or any external website. Windows
Scheduled Task `EventUniverse-Scheduler` is Disabled, Shadow Mode is on, OpenAI is locked (no agent or provider code
touched). Phase 8.6 was running in parallel during D1 and was neither interrupted nor changed: none of its files
(`site_config.py`, `web/app.py`, `cli.py`, `ops_*`, `readiness.py`, `notifications.py`, `recovery.py`, `quotas.py`,
`capacity.py`, `tests/test_phase8_6.py`, `var/phase8_6/`, `docs/ADR.md`) was edited.

Main document: [`EDITORIAL_DESIGN_SYSTEM.md`](EDITORIAL_DESIGN_SYSTEM.md) (the ten deliverables: principles, tokens,
typography, colour, spacing and grid, responsive rules, images, brand overrides, component principles, versioning).

## Architecture reviewed

| Area | Found | Used in D1 |
|---|---|---|
| Site Brand Profiles | `design_system.BASE_BRAND`, `validate_brand` (hex, WCAG AA), `config_revisions` kind `brand`; real DB: only EventCPH, one site-scope brand from migration 0010, no global or group brand, no design revision | Brand gains an optional `tokens` mapping; same validation, revisions, impact preview, rollback |
| Shared Design Components | Phase 8.0 `design_system` components (Control Center brand preview) and Phase 8.2 `public/components.py` + `static/site.css` (token-only, no colour literals, tested) | Same contract for the new `public/editorial.py` + `static/editorial.css` |
| Website Rendering Engine | `public/app.py` `PublicEngine.render()` (also used in-process by the Control Center), `site_engine.context_for_site` | `theme.css` dispatch by token set; gated `/_design` routes |
| Website Preview | `web/views_website.py` (status, SEO, preview tokens, links to the local server) | New *Design system 2.0* card |
| Media Engine | `media/public.py` (rights per site and render, `SIZES`, variants thumb/card/hero, WebP+JPEG), `components.picture()` | Reused; ratio → variant mapping documented |
| Event card types | standard (1.0/1.1), featured, compact, editorial | Six new editorial variants (2.0) |
| Editorial blocks | mosaic, rail, category tiles, editorial block, pull quote, fact box, figure | Story cards, pull quote, facts, three heroes |
| Site configuration | `site_config.ConfigStore`: default ← global ← groups (priority) ← site, `sources`, validation per affected site, `impact`, `rollback`, `clear`, groups | Unchanged; the token model rides on it |
| Docs | PHASE8_0–8_5 reports, DESIGN_SYSTEM_ARCHITECTURE, VISUAL_DESIGN_SYSTEM, WEBSITE_COMPONENTS, PUBLIC_WEBSITE_ENGINE, WEBSITE_SECURITY, SITE_CONFIGURATION_MODEL, MEDIA_ENGINE_ARCHITECTURE | Updated where directly related |

## Design decisions

ADR entries were not added to `docs/ADR.md` to avoid colliding with Phase 8.6's ADR numbering; they are recorded
here and can be transcribed after 8.6.

| # | Decision | Why |
|---|---|---|
| DD-1 | Extend the existing design system: a token module used by `design_system.py`, overrides inside the brand profile, versions in `DESIGN_VERSIONS` | No parallel design system; reuse validation, revisions and rollback |
| DD-2 | New design version **2.0** with new status **`development`**: style guide only, refused by `validate_design`, hidden from the design form | D1 ships no half-built pages; no site can switch by accident |
| DD-3 | Each design version names a token set (`legacy`, `editorial`); `/assets/theme.css` dispatches; 1.x output is byte-identical (tested) | Zero visual change for existing sites |
| DD-4 | Editorial colours are an explicit opt-in (`tokens`), not derived from the 1.x `colors` | The Control Center brand form saves all seven 1.x colours explicitly, so an implicit mapping would let any global brand save silently override the editorial defaults on every site |
| DD-5 | Stone (3.3:1 on Ivory) is not used for small text; metadata uses a derived `color.text-muted` (5.5:1) | WCAG AA; the proposed palette is kept unchanged as defaults |
| DD-6 | Derived colours are computed in Python (`mix()` = CSS `color-mix(in srgb)`) and emitted as values | What is validated is exactly what is rendered; works for every brand |
| DD-7 | 13 overridable tokens (palette, two typefaces, type scale, display weight, content width, three radii); spacing, grid, breakpoints, ratios and dimensions are shared | Brands differ in identity, not in structure or rhythm |
| DD-8 | System font stacks `editorial-serif` (Iowan Old Style / Sitka / Charter …) and `neo-grotesk` (Segoe UI Variable / SF / Roboto …) | No external font service; self-hosting path documented |
| DD-9 | Breakpoints 600/900/1200 px as tokens, written literally in media queries, enforced by a test | Custom properties cannot be used in media queries |
| DD-10 | `ed-` class prefix; base element rules inside `:where(.ed)` | Coexists with 1.x CSS; component classes always win (a real bug found and fixed in the browser check) |
| DD-11 | Style guide served by the public engine (same renderer, same CSP) at `/_design`, only on the local server or with a preview token; Control Center card renders it in-process | Uses the existing Website Preview system without a new Control Center route (`web/app.py` belongs to Phase 8.6 right now) |
| DD-12 | Synthetic illustrations are generated SVG `data:` URIs in the site's own palette, labelled *SYNTETISK ILLUSTRATION* | Image-driven preview without downloads, rights questions or real content |
| DD-13 | The typographic hero and the hairline fallback are first-class designs | EventCPH has no image with documented rights yet |
| DD-14 | Render-time fallbacks: invalid stored values → default; unreadable palette → default palette | Bad data can never break a page; validation blocks it earlier anyway |
| DD-15 | The brand form pre-fills and posts back only the scope's own `tokens` | Saving a brand never drops or materialises overrides |

## New files

| File | Content |
|---|---|
| `src/event_universe/design_tokens.py` | 98 tokens (schema, defaults, CSS names), derivation, contrast rules, validation, resolution with fallbacks, CSS emission with 1.x aliases |
| `src/event_universe/public/editorial.py` | Editorial component library: event cards (6 variants), story cards (4), heroes (3), masthead, footer, buttons, metadata, flags, tags, facts, pull quote, media and fallback |
| `src/event_universe/public/styleguide.py` | Style guide page with synthetic events, articles and SVG illustrations |
| `src/event_universe/public/static/editorial.css` | Editorial stylesheet, tokens only, mobile first |
| `src/event_universe/public/static/styleguide.css` | Style-guide-only presentation (swatches, specimens, breakpoint indicator, column overlay) |
| `tests/test_design_d1.py` | 32 tests |
| `docs/EDITORIAL_DESIGN_SYSTEM.md` | The documented design system |
| `docs/DESIGN_D1_REPORT.md` | This report |

## Changed files

| File | Change |
|---|---|
| `src/event_universe/design_system.py` | Two font stacks; `tokens` key per design version; version 2.0 (`development`); `SELECTABLE_STATUSES`; `validate_brand` accepts and validates `tokens` and the editorial palette; `validate_design` refuses `development`; `token_set()`, `theme_tokens_css()` |
| `src/event_universe/public/app.py` | `theme.css` and its cache-busting hash via `theme_tokens_css`; `_design()` routes behind `dev_hosts or preview`; style-guide link in the local site index |
| `src/event_universe/web/views_platform.py` | Brand form: *Design tokens* JSON field (scope's own overrides), parsed and validated; design form lists only selectable versions; brand matrix shows token overrides with their source |
| `src/event_universe/web/views_website.py` | *Design system 2.0 (editorial)* card |
| `docs/DESIGN_SYSTEM_ARCHITECTURE.md`, `PUBLIC_WEBSITE_ENGINE.md`, `WEBSITE_SECURITY.md`, `SITE_CONFIGURATION_MODEL.md`, `WEBSITE_PREVIEW_GUIDE.md`, `WEBSITE_COMPONENTS.md`, `EVENT_UNIVERSE_DESIGN_SYSTEM.md` | Token layer, `development` status, `/_design` route and its security, brand `tokens`, style guide usage, scope note |

Not changed: `site_config.py`, `site_engine.py`, `public/components.py`, `public/pages.py`, `public/static/site.css`,
`web/app.py`, `cli.py`, migrations, databases.

## Design tokens

98 tokens in 15 groups (colour 17, typography 3, font size 13, line height 7, letter spacing 3, font weight 6,
spacing 13, content width 5, grid 5, breakpoint 3, border 3, radius 3, image ratio 5, component dimension 10,
motion 2). Defaults: Ivory `#F5F2EC`, White `#FFFFFF`, Ink `#20201E`, Stone `#88847D`, Accent `#A44C3F`; serif
display / sans text; fluid type 12.5–96 px; spacing 4–128 px plus fluid section spacing 64–136 px; content width
1320 px; 4/8/12-column grid; breakpoints 600/900/1200 px; radius 0 (media, surfaces) and 2 px (controls); ratios
21:9, 16:9, 3:2, 4:5, 1:1; 48 px touch targets. Full tables: `EDITORIAL_DESIGN_SYSTEM.md` §2 and the style guide.

## Brand override model

Design-version defaults ← global ← groups ← site, merged per token by the existing `ConfigStore`, then derived
colours and a contrast safety net. Global changes reach every site without an explicit override; group and site
overrides win and survive later global changes; activation is refused for all sites if any affected site would fail
contrast; token overrides are inert on 1.x designs; rollback and clearing work like every brand revision (all
tested). Example for D2: `{"tokens": {"color.accent": "#234fdb"}}` keeps EventCPH's blue as its editorial accent.

## Preview

- Local server, any site: `http://<domain>.localhost:<port>/_design` (site brand) and `…/_design?tokens=defaults`
  (global defaults); linked from `http://localhost:<port>/`.
- Control Center → Website preview → *Design system 2.0 (editorial)*.
- Shows: principles, palette with contrast and source, derived colours, contrast table, typography and font stacks,
  buttons and links (also on a dark band), metadata, flags, tags, facts panel, six event-card variants, four
  story-card variants, cover/split/typographic heroes, image ratios and fallbacks, live breakpoint indicator,
  column overlay, compositions, responsive rules, spacing, radius, component dimensions, all tokens.
- Synthetic content only, clearly marked (banner, *Syntetisk* flags, "(fiktiv)" venues, labelled illustrations).
- Browser check (integrated browser, temporary copy of the demo database in the session folder, port 8811): desktop 1440 px and
  phone 375 px; no horizontal overflow; `<details>` menu opens without JavaScript; breakpoint indicator and column
  overlay switch correctly. Two issues found and fixed during the check: base element rules outweighed component
  classes (invisible primary button text), and the cover hero's buttons used paper-band colours.
- Independent code review (escaping, CSS injection, `/_design` gate and caching, 1.x byte-identity, precedence,
  fallbacks, brand form): one finding, fixed — an integer with hundreds of digits in the tokens JSON raised
  `OverflowError` (HTTP 500 for an admin) instead of a validation message; now a normal validation error (tested).

## Test results

```powershell
$env:PYTHONPATH = "src"; python -m unittest discover -s tests -t .
```

| Run | Result |
|---|---|
| Before D1 (baseline) | 509 tests OK (213 s) |
| After D1 (final run, including the review fix) | **541 tests OK**: 509 existing unchanged + 32 new (154–426 s; the spread is CPU load from Phase 8.6 simulations running at the same time) |

New tests (`tests/test_design_d1.py`): token resolution and defaults; derived colours and contrast; CSS emission and
aliases; numeric/font overrides; legacy versions; invalid overrides (unknown, shared, type, range, NaN/∞, non-mapping)
with clear messages; CSS-injection attempts refused and never emitted; stored invalid values and unreadable palettes
fall back; brand validation; global defaults on every site; global → group → site precedence surviving global
changes; site override isolation; refusal for all sites; rollback and clear; tokens inert on 1.x; 2.0 cannot be
selected; 1.x `theme.css` byte-identical; staged switch once 2.0 is selectable (patched) and back; stylesheets free
of colour and font literals; every custom property is a token; media queries only on token breakpoints; responsive
rules (mobile menu, 4/8/12 columns, touch targets, reduced motion, fluid type); component escaping, variants,
fallbacks, flags; style guide only on the local server or with a preview token, `no-store`, `noindex`, CSP, synthetic,
no external resources, no database content, site vs default tokens, not in sitemap or public pages; Control Center
card; brand form keeps, validates and pre-fills tokens; 2.0 absent from the design form. No test needs network.

## Known limitations

- Public pages still use the 1.x components; 2.0 cannot be selected until D2.
- The 1.x → editorial aliases let 1.x markup render with editorial tokens, but that mix is not a designed state and
  should not be shipped.
- `theme-color` meta and the generated logo SVG still use the 1.x brand colours (D2).
- System fonts render differently per OS (Sitka on Windows, Iowan Old Style on Apple, Noto/Georgia elsewhere); no
  self-hosted font yet.
- Images are centre-cropped; the Media Engine has no focal point or art direction.
- The brand form edits tokens as JSON (no per-token controls yet).
- Contrast messages are English (shared with the Control Center validation).
- The style guide repeats `data:` illustrations (≈110 KB HTML); fine locally.
- Group overrides are supported and tested, but no group exists in the real database.
- `text-wrap: balance`, `overflow-x: clip` and `color-mix()` need current browsers; older ones degrade gracefully.

## How D2 should be implemented

1. **Owner decisions first**: EventCPH's editorial brand (`tokens`: accent — keep `#234fdb` or adopt the default
   terracotta; typefaces; radius), and whether self-hosted fonts are wanted (licence).
2. **Pages**: build editorial compositions for home (typographic hero without approved image, cover/split with one),
   listing (rows + restyled filters), event detail (hero, facts panel, related), articles index (lead + text +
   standard) and article (prose, figures, pull quotes, fact box) from `public/editorial.py`, selected when
   `ds.token_set(ctx.design_version) == "editorial"`. Reuse `public/data.py` unchanged.
3. **Frame**: for editorial versions `_frame` links a hashed `/assets/editorial.css` instead of `site.css`, sets
   `body class="ed …"`, uses `editorial.masthead/footer`, and derives `theme-color` and the logo from tokens. Add
   `ed-field` / `ed-input` form components (tokens `component.input-height`, `color.control`).
4. **SEO and security unchanged**: same `seo.head`, canonical, JSON-LD, breadcrumbs, sitemap, CSP. Add a test that
   compares title, description, canonical, robots and schema per page between 1.0 and 2.0.
5. **Versioning**: set 2.0 to `preview`; activate it for EventCPH only (site design revision) on the demo database,
   review in Website Preview and the style guide, then — with approval — on the real database. Widen to groups, then
   the global default; retire the 1.x aliases when no site uses 1.x.
6. **Tests**: page-level rendering for every page type in 2.0, no inline styles, no horizontal overflow at 360 px,
   keyboard focus order, and the existing suite unchanged.
7. Transcribe DD-1 … DD-15 as ADRs once Phase 8.6 has taken its numbers.
