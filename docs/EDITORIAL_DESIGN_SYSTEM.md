# Editorial design system (design 2.0) — Event Universe

Design Phases D1 (foundation), D2 (component library) and D2.1 (visual direction), 2026-11-15. Direction: **Editorial
/ Premium**, refined in D2.1 to a **Contemporary Urban Culture Magazine** (§ 11) — Event sites read like a living
digital culture medium and premium city guide, not an event calendar, library or archive. Reference site: EventCPH.
The system is shared by every Event Universe site; no site has its own design code.

Status: **component library complete, not in use on public pages**. Design version `2.0` is `development`: it is
visible only in the local component showcase (`/_design`) and cannot be selected for a site. Every site stays on its
current design version (1.0) and renders byte-identically to before. A later phase builds the public pages from
these components and, after separate approval, makes 2.0 a `preview` version.

Approved brand decisions (D2): the global editorial accent is terracotta `#A44C3F`; EventCPH keeps its blue
`#234FDB` (to be set as `tokens.color.accent` on EventCPH before it moves to 2.0 — not automatically); typefaces
remain system fonts.

| Layer | Where | Changed by |
|---|---|---|
| Token schema and defaults | `src/event_universe/design_tokens.py` | Code (design version) |
| Brand overrides (`tokens` in the brand profile) | `config_revisions` kind `brand`, scopes global / group / site | Control Center → Site configuration → Brand profiles |
| Component markup | `src/event_universe/public/editorial.py` | Code |
| Component styles | `src/event_universe/public/static/editorial.css` | Code |
| Style guide | `src/event_universe/public/styleguide.py`, `static/styleguide.css`, route `/_design` | Code |

This extends the existing design system (`design_system.py`, `DESIGN_SYSTEM_ARCHITECTURE.md`); it is not a second
one. Brand profiles, design versions, validation, revisions, impact preview and rollback are the Phase 8.0
mechanisms.

## 1. Design principles

1. **Content before frame.** Typography, images and white space carry the page. Boxes, shadows, gradients and
   rounded cards are exceptions. Cards are unboxed: an image, a label, a serif title, a metadata line.
2. **One voice, many cities.** All sites share components and tokens. A brand changes palette, typefaces, type
   scale and radius — never structure.
3. **Rhythm over repetition.** Every section uses its own composition and card variant (six event cards, four story
   cards, three heroes, asymmetric splits, staggered rows). No page is a uniform card grid.
4. **Honest information.** Only verified data is shown; an unknown time is stated; synthetic and demo content is
   labelled.
5. **Accessible by default.** WCAG AA contrast is a validation rule (activation is refused otherwise), touch targets
   are 48 px, everything works without JavaScript, motion respects `prefers-reduced-motion`.
6. **Finished without images.** The typographic hero and the designed fallbacks look intentional. This matters:
   EventCPH has no image with documented rights yet.
7. **Energy without new colours (D2.1).** Scale, contrast, composition and photography carry the energy: mega
   type, ink and accent bands, posters, date stamps. Never a new hue; at most one accent band in view at a time.

What to avoid (and how the system prevents it): SaaS dashboard look (no panels-on-grey, no pill navigation, no
icon-heavy UI); Bootstrap-like layouts (12-column editorial compositions instead of equal columns); round cards
(`radius.media` and `radius.surface` are 0); shadows (none — one `inset` hairline for placeholders); gradients (one
functional scrim on the cover hero only); too many colours (five base colours, everything else derived); dense
layouts (fluid section spacing 64–136 px, row gap 40–72 px); identical cards everywhere (variants per section).

## 2. Design tokens

104 tokens in 15 groups: D1's 98 (unchanged) and 6 shared tokens added in D2.1 (§ 11). Each has a name
(`group.name`), a CSS custom property (`--eu-group-name`), a default and a description. Components and stylesheets
use only the custom properties; tests assert that `editorial.css` and `styleguide.css` contain no colour or font
literal and reference no custom property that is not a token.

Kinds: **base** tokens hold a value; 13 of them are **overridable** per brand scope. **Derived** tokens (12 colours)
are computed from the resolved base palette and cannot be set directly. Everything else is **shared**: spacing,
grid, breakpoints, line heights, ratios and component dimensions are the same on every site.

The complete list with live values and sources for any site is in the style guide (section *Alle tokens*). Summary:

| Group | Tokens | Overridable |
|---|---|---|
| Colour | `color.paper`, `surface`, `ink`, `stone`, `accent` + 12 derived | the five base colours |
| Typography | `font.display`, `font.text`, `type.scale` | all three (scale 0.9–1.15) |
| Font size | `display-xl`, `display`, `heading`, `title-lg`, `title`, `title-sm`, `lede`, `body`, `body-long`, `small`, `caption`, `label`, `numeral` | via `type.scale` |
| Line height | `display` 1.02, `heading` 1.1, `title` 1.22, `lede` 1.42, `body` 1.6, `long` 1.72, `label` 1.35 | — |
| Letter spacing | `display` −0.022em, `heading` −0.012em, `label` 0.09em | — |
| Font weight | `display` 400, `heading` 500, `title` 600, `body` 400, `strong` 600, `label` 600 | `font-weight.display` (300–700) |
| Spacing | `space.1`–`space.10` (4–128 px), `section`, `section-tight`, `gutter` (fluid) | — |
| Content width | `layout.content-max` 1320px, `wide-max` 1680px, `measure` 66ch, `measure-lede` 44ch, `measure-title` 20ch | `layout.content-max` (1040–1600 px) |
| Grid | `grid.columns` 12, `columns-md` 8, `columns-sm` 4, `gap`, `row-gap` (fluid) | — |
| Breakpoint | `breakpoint.sm` 600px, `md` 900px, `lg` 1200px | — |
| Border | `border.hairline` 1px, `rule` 2px, `focus` 2px | — |
| Radius | `radius.media` 0, `surface` 0, `control` 2px | all three (0–24 px; control 0–999 px) |
| Image ratio | `ratio.panorama` 21/9, `wide` 16/9, `landscape` 3/2, `portrait` 4/5, `square` 1/1 | — |
| Component dimension | `header-height` 72px, `logo-height` 32px, `touch-target` 48px, `button-height` 48px, `button-height-sm` 40px, `input-height` 48px, `hero-min-height`, `thumb` 96px, `date-column` 88px, `focus-offset` 3px | — |
| Motion | `motion.duration` 180ms, `motion.ease` | — |

Breakpoints are written literally in media queries (custom properties cannot be used there); a test asserts every
`@media` in the stylesheets uses exactly `min-width: 600px | 900px | 1200px` or `prefers-reduced-motion`.

Generated CSS (`design_tokens.css(resolved)`): one rule with every token, plus aliases from the 1.x token names
(`--eu-primary`, `--eu-bg`, `--eu-text`, `--eu-font-heading`, …) to editorial tokens, so a site on 2.0 can still
render 1.x markup while D2 migrates pages. Values are validated per kind and checked once more against a strict
character set before they are written (no `;`, `{`, `}`, `<`).

## 3. Typography system

Serif for display and titles, sans-serif for reading and interface — the classic magazine pairing.

| Role | Class | Size token | Face | Use |
|---|---|---|---|---|
| Editorial display | `.ed-display-xl` | `font-size.display-xl` (44–96 px) | display, weight 400, tight leading | Hero and cover headlines |
| Page / article title | `.ed-display` | `font-size.display` (36–68 px) | display | Article and listing titles |
| Section heading | `.ed-heading` | `font-size.heading` (28–44 px) | display, 500 | Under a 2 px ink rule with a kicker |
| Event title, lead | `.ed-title-lg` | `font-size.title-lg` (22–30 px) | display, 600 | Feature cards, event pages |
| Event / article title | `.ed-title` | `font-size.title` (20 px) | display, 600 | Standard cards, rows |
| Small title | `.ed-title-sm` | `font-size.title-sm` (17 px) | display, 600 | Compact and brief cards |
| Standfirst | `.ed-lede` | `font-size.lede` (19–24 px) | display, 400 | Under titles, max 44ch |
| Body | `.ed-prose` | `font-size.body-long` (17–19 px) | text, 1.72 leading, 66ch | Articles |
| Caption | `.ed-caption` | `font-size.caption` (13 px) | text, muted | Captions, credits |
| Metadata | `.ed-meta` | `font-size.small` (15 px) | text, muted, tabular figures | Date · time · venue · distance |
| Label / kicker | `.ed-label`, `.ed-kicker` | `font-size.label` (12.5 px) | text, uppercase, +0.09em | Categories, section labels (kicker in accent) |

Roles are classes, not element styles, so heading levels follow the document outline while the look follows the
role. Display sizes are fluid (`clamp()`), headlines use `text-wrap: balance`, Danish hyphenation (`lang="da"`) and
`overflow-wrap: break-word`, so long Danish compounds never overflow a phone.

**Typefaces — system fonts only, no external font service.** New stacks in `design_system.FONT_STACKS` (also
available to 1.x brands):

- `editorial-serif`: Iowan Old Style (macOS/iOS), Sitka Heading / Sitka Text (Windows 8.1+, optical sizes),
  Charter, Palatino, `ui-serif` (New York in Safari), Noto Serif, Georgia.
- `neo-grotesk`: Segoe UI Variable Text (Windows 11), Segoe UI, San Francisco (`-apple-system`), Helvetica Neue,
  Roboto, Noto Sans, Arial.

Self-hosted fonts later: add a stack whose first family is the self-hosted face, serve the files from the site
(`font-src 'self'` is already in the CSP), document the licence (SIL OFL candidates: Source Serif 4, Newsreader,
Fraunces for display; Inter, Instrument Sans, IBM Plex Sans for text). No token or component changes are needed.

## 4. Colour system

Five base colours (the proposed palette, used as defaults):

| Token | Default | Role | Contrast on Ivory |
|---|---|---|---|
| `color.paper` | Ivory `#F5F2EC` | Page background | — |
| `color.surface` | White `#FFFFFF` | Inputs, menus, panels on tinted bands | — |
| `color.ink` | Ink `#20201E` | Text, headlines, strong rules, dark bands | 14.6:1 |
| `color.stone` | Stone `#88847D` | Hairline art, control borders, large secondary text | **3.3:1 — not for small text** |
| `color.accent` | Accent `#A44C3F` | Link underlines, kickers, focus, one highlight per view | 5.1:1 |

Finding: Stone on Ivory is 3.3:1, below WCAG AA for normal text (4.5:1). Stone is therefore kept for non-text and
large text (≥ 3:1 is enough there), and metadata uses the derived `color.text-muted` (`#64615C`, 5.5:1).

Derived colours (computed in `design_tokens.derive`, re-computed for every brand):

| Token | Rule | Default |
|---|---|---|
| `color.text` | = ink | `#20201e` |
| `color.text-muted` | stone moved toward ink in 5 % steps until 5:1 on paper, surface and paper-deep | `#64615c` |
| `color.rule` | ink 14 % into paper (decorative hairlines) | `#d7d5cf` |
| `color.control` | stone moved toward ink until 3:1 on paper and surface (WCAG 1.4.11) | `#88847d` |
| `color.paper-deep` | ink 5 % into paper (alternate bands, placeholders) | `#eae7e2` |
| `color.on-accent` | white or ink, whichever contrasts more with accent | `#ffffff` |
| `color.accent-strong` | accent 80 %, ink 20 % (hover) | `#8a4338` |
| `color.inverse` / `on-inverse` | ink / paper (dark bands) | |
| `color.on-inverse-muted` | paper 70 % into ink, raised until 5:1 on ink | `#b5b3ae` |
| `color.accent-on-inverse` | accent lightened toward paper until 4.5:1 on ink | `#b8766a` |
| `color.focus` | = accent | |

`mix()` reproduces CSS `color-mix(in srgb, …)`, so what is validated is what is rendered.

Contrast rules (`design_tokens.CONTRAST_RULES`): ink on paper and surface, accent on paper and surface, text on
accent buttons, metadata on paper and deep paper, metadata and accent on dark bands — 4.5:1, errors; control borders
on paper — 3:1, warning. Errors block activation of a brand revision for every affected site.

Usage rules: accent at most once as a fill per view (the `accent` button), otherwise as thin underline, kicker or
focus ring. Dark bands (`.ed-inverse`) at most once or twice per page. No gradients except the cover hero's scrim.

## 5. Spacing and grid

- **Spacing scale** `space.1`–`space.10`: 4, 8, 12, 16, 24, 32, 48, 64, 96, 128 px. Fluid: `space.section`
  (64–136 px between sections), `space.section-tight` (40–72 px), `space.gutter` (20–48 px page margin).
- **Container** `.ed-container`: `min(layout.content-max, 100% − 2 × gutter)`; `.ed-container--wide` up to
  `layout.wide-max` for full-bleed media; reading column `layout.measure` (66ch).
- **Grid** `.ed-grid`: 4 columns on phones, 8 from 600 px, 12 from 1200 px; column gap `grid.gap` (16–40 px), row gap
  `grid.row-gap` (40–72 px).
- **Compositions** (asymmetric by default):
  - `.ed-split` — main/aside 8/4 (lg), 5/3 (md), stacked on phones; `--wide-aside` 7/5; `--reverse` puts the aside
    first from md.
  - `.ed-cards` — every child spans 4 columns: 1 per row on phones, 2 on tablets, 3 on desktop; `--four` 4 per row,
    `--two` 2 per row; `--stagger` drops the middle column (magazine rhythm).
  - `.ed-stack` (vertical stack), `.ed-rows` (hairline-separated list), `.ed-card--horizontal` (image beside text
    from md).
- **Section head**: 2 px ink rule, kicker, serif heading, optional intro and "more" link aligned right from md.

## 6. Responsive rules

Mobile first. Typography and spacing scale fluidly between breakpoints; layout changes at three breakpoints.

| Breakpoint | From | Columns | Changes |
|---|---|---|---|
| (phone) | 0 | 4 | One column; navigation in a `<details>` menu (no JavaScript) with large serif items; heroes stack; cards full width; row cards put the category under the title |
| `sm` | 600 px | 8 | Two cards per row; fact lists in two columns |
| `md` | 900 px | 8 | Desktop navigation; splits 5/3; section-head link right; horizontal feature cards; row cards with category column; lead stories switch to 21:9 |
| `lg` | 1200 px | 12 | Splits 8/4 and 7/5; three or four cards per row; staggered rhythm; split hero 5/7 |

Also: 48 px touch targets (navigation, buttons, tags, menu items, footer links); no horizontal overflow at 360 px
(verified in a browser); `prefers-reduced-motion` removes all transitions and the image zoom; focus ring 2 px
accent with 3 px offset (paper on dark bands).

## 7. Image guidelines

| Ratio token | Format | Use | Media Engine variant (`sizes`) |
|---|---|---|---|
| `ratio.panorama` | 21:9 | Article covers, cover hero, lead stories from md | hero (1920 px) |
| `ratio.wide` | 16:9 | Feature event cards, lead stories on phones | hero / wide |
| `ratio.landscape` | 3:2 | Standard event and story cards, split hero | card (960 px) |
| `ratio.portrait` | 4:5 | Portrait cards | card (960 px) |
| `ratio.square` | 1:1 | Compact cards (96 px thumbnail) | thumb (480 px) |

- Images are shown only with documented rights (Media Engine, re-checked per site at render time). Unknown,
  pending, rejected, revoked or expired rights, or an image not allowed on the site, reach the components as no
  image, and they render the designed fallback (tested in D2).
- `picture()` from the 1.x components is reused: WebP + JPEG `srcset`, intrinsic width/height, lazy loading
  (hero eager with `fetchpriority=high`), alt text from the media record, `referrerpolicy=no-referrer` for external
  references.
- Cropping: `object-fit: cover`, centred. Choose images whose subject survives a centre crop to 4:5 and 21:9.
- Credit: small caption on a dark tint in the bottom-right corner (`.ed-credit`).
- No image: the designed fallback (`.ed-fallback`) — deep paper, hairline frame, serif date numeral, month label,
  category in accent, one thin circle; no gradients, no stock imagery.
- Brand `image_style` (`natural`, `monochrome`, `duotone`) applies to editorial media too.
- Image treatment by brand never alters the file; filters are CSS only.

## 8. Brand override model

```
design-version defaults (code, design_tokens.py)
   ← global brand revision  "tokens": {...}
   ← group brand revisions  (ascending priority)
   ← site brand revision
   → derived colours → contrast safety net → CSS
```

- Overrides live in the existing brand profile as `tokens` (a mapping of token name → value) and are merged key by
  key by `ConfigStore.effective`, exactly like colours or layout. The Control Center shows the source scope of
  every value (`tokens.color.accent: site`).
- **Global defaults**: a change to a code default or to the global revision reaches every site that has no explicit
  override of that token. A site or group override wins over global; a site override wins over its groups.
- **No unintended brand change**:
  - Token overrides affect only editorial design versions. On 1.x they are inert: `theme.css` stays byte-identical.
  - The 1.x brand colours are **not** mapped onto the editorial palette implicitly. Moving a site to 2.0 is an
    explicit design revision; its editorial colours are an explicit `tokens` override (decided in D2 for EventCPH).
  - Every revision is validated for every affected site before activation (types, ranges, allowed tokens, palette
    contrast); a global change that would make any site unreadable is refused for all.
  - The Control Center brand form pre-fills the scope's own `tokens` and posts them back, so saving a brand never
    drops or materialises token overrides.
- **Allowed overrides** (13): the five base colours, `font.display`, `font.text` (system stack keys), `type.scale`
  (0.9–1.15), `font-weight.display` (300–700), `layout.content-max` (1040–1600 px), `radius.media`,
  `radius.surface` (0–24 px), `radius.control` (0–999 px). Everything else is shared so that sites keep one
  structure and rhythm.
- **Fallbacks at render time** (for stored data that predates a rule or bypassed validation): an invalid or unknown
  value is ignored and the default used; a palette that fails a contrast error falls back to the default palette as
  a whole; non-colour overrides survive. Problems are listed in the style guide and the Website Preview card.

Example (EventCPH keeps its blue as the editorial accent, D2 decision):

```json
{"tokens": {"color.accent": "#234fdb"}}
```

## 9. Component library and design principles

`public/editorial.py` keeps the 1.x component contract: inputs are the read model of `public/data.py` and
`media/public.py`; every value is escaped; output uses only `ed-` classes; components carry
`data-component`, `data-design="2.0"` and, where they have variants, `data-variant`. D2 completed the library;
D1 signatures are unchanged (new options are keyword-only).

**A · Navigation**

| Component | Function | Variants / options |
|---|---|---|
| Header (desktop and mobile) | `masthead(brand, nav, active, secondary=, search=, layout=, compact=, monogram=, search_id=)` | `split`, `centered`, `compact`; text logo, image logo (height token, any width), monogram; secondary navigation; search link and in-menu search |
| Mobile navigation | same, below breakpoint.md or `compact=True` | `<details>` menu: primary (large serif), secondary, search field; no JavaScript |
| Breadcrumbs | `breadcrumbs(items)` | last item `aria-current`, not a link; pairs with the BreadcrumbList schema |
| Footer, social links | `footer(…, secondary=, social=, contact_email=)`, `social_links(items)` | social links only when configured and https; text links, no icon fonts or widgets |

**B · Heroes** — all work without images; images must come from the data layer.

| Component | Function | Options |
|---|---|---|
| Editorial hero | `hero("editorial", …)` | full-width image (21:9 from 1200 px) with the copy block cutting into its lower edge; `image_position` left/right; without image → typographic (`ed-hero--no-image`) |
| Featured event hero | `event_hero(event, layout=, size=, overlay=, mobile=)` | cover or split with an approved image; poster with the date as a large numeral without one; verified ticket link as secondary action |
| Typographic hero | `hero("typographic", …)` | issue line, `size` large/small, subtitle, lede, two actions, side column |
| Cover, split (D1) | `hero("cover" \| "split", …)` | `overlay` gradient / full (68 % tint) / panel (ink box, untinted image); `mobile` overlay / stack; `image_position` |

Common hero options: `size`, `subtitle`, `lede`, `meta_html`, `cta`, `secondary_cta` (`(text, href[, "external"])`),
`level` (h1–h3).

**C · Event cards** — `event_card(event, variant, city=, level=, horizontal=, ticket=)`

| Variant | Use | Shows |
|---|---|---|
| `feature` (alias `featured`) | lead | 16:9, kicker, large title, lede, metadata, flags, ticket |
| `standard` | lists | 3:2, date label, title, venue/town/distance, flags, ticket |
| `compact` | asides | square thumbnail, title, date |
| `editorial` | editorial selections | 4:5, kicker, large title, standfirst, metadata, ticket |
| `horizontal` | lists | image beside text; stacks by itself in narrow containers |
| `image` (alias `image-led`) | visual sections | 4:5 image, title on an overlapping ink panel (no gradient) |
| `portrait`, `brief`, `row` (D1) | rails, dense lists, calendar | as D1; row adds category, flags and ticket in its aside |

Every card handles title, date (multi-day ranges, unknown times never shown), venue, town (only when it differs from
the site's city), distance, category, image (or the designed fallback) and a verified ticket link (https;
`rel="nofollow noopener"`, ↗ and hidden "åbner ekstern side"). Missing data leaves no element behind; a card
without an address shows its title without a link.

**D · Editorial**

| Component | Function |
|---|---|
| Article card, featured article | `story_card(article, "standard" \| "lead" \| "text" \| "numbered" \| "compact", label=, horizontal=, level=)`; label from the content type |
| Article list | `article_list(articles, variant="numbered" \| "text" \| "compact")` — `ol`/`ul` |
| Article hero | `article_hero(article, crumbs=)` — breadcrumbs, label, title, subheadline, intro, byline, 21:9 cover with caption, or typographic opening |
| Pull quote | `pull_quote(text, cite, variant="rule" \| "centered")` |
| Fact box | `fact_box(title, rows, note=)` — labelled `aside`; rows without value are dropped |
| Image gallery | `gallery(images, layout="grid" \| "feature")` — approved images only, captions and credits |
| Editorial image | `figure(image, size="text" \| "wide" \| "full", ratio=, caption=)` — nothing without an approved image |
| Related articles / events | `related_articles(…)`, `related_events(…)` — sections with heading; nothing when empty |
| Section heading, introductory text | `section_head(…, anchor=, level=)`, `intro(text, dropcap=)` |

**E · Discovery** — existing data and GET parameters only; no new endpoints.

| Component | Function | Uses |
|---|---|---|
| Category tiles, featured categories | `category_tiles(items, images=, active=)`, `featured_categories(items, images=)` | `data.categories`, `/events?category=` |
| Search field | `search_field(action=, value=, size=, field_id=)` | `/events?q=` |
| Date selection | `date_selection(active, params=)` | `data.WHEN`, `?when=` (keeps q, category, sort) |
| Event filters | `event_filters(categories=, category=, q=, when=, sort=)` | the listing's parameters and labels (`data.WHEN`, `data.SORTS`) |
| Location information | `location_info(event, city=)` | venue, verified address or town, distance; no map service |
| Event collections | `collection(title, events, layout="grid" \| "rail" \| "rows" \| "mosaic", empty_text=)` | any event list; rail scrolls without JavaScript (`role=region`, focusable) |

**F · Utilities**: `meta`, `event_meta`, `date_label(event, "short" | "long" | "block")`, `time_tag`, `venue_info`,
`location_label`, `tag`, `flags`, `button` (+ `external`), `submit_button`, `link`, `more`, `divider("hairline" |
"rule" | "ornament")`, `empty_state`, `media`/`fallback` (server-rendered, loading-independent), `facts`. Links and
buttons accept only site paths, fragments or https (external); `javascript:`, `http:` and `//` never become links.

Rules: one link per card (plus a verified ticket link raised above the card link); no nested interactive elements;
heading level configurable (`level`) so components fit any outline; no inline styles or scripts (CSP); no colour,
size or font in markup; new variants are added in code under a design version, never per site; the same data
shapes as 1.x so pages switch by composition, not by queries.

**Responsive model**: page layout responds to the three breakpoints (media queries); component internals are
intrinsically responsive — horizontal cards, galleries, category tiles, filters and search wrap with `flex-wrap` /
`auto-fit` according to the space they get, so a component behaves correctly in a narrow aside on a wide screen.

## 10. Design versioning

| Version | Status | Token set | Components | Meaning |
|---|---|---|---|---|
| 1.0 | stable | legacy | 1.0 | Code default (sites the Site Design agent has not reached yet) |
| 1.1 | preview | legacy | event card 1.1 | Staged rollout example |
| 2.0 | **stable** (2026-12-03) | editorial | 2.0 | The house style on every site: public pages in `public/editorial_pages.py`, set globally by the Site Design agent |

Update 2026-12-03: design 2.0 is released as the house style (the EventCPH D2.1 design with accent `#234fdb`). The
public pages (front page, listing, weekend, event, articles, article, information pages, 404) are composed from the
editorial components in `public/editorial_pages.py`, following the D2.1 mockups; `/assets/editorial.css` serves
`editorial.css` plus the page compositions in `editorial-pages.css` (tokens only). The code default stays 1.0, so
the move is an ordinary global configuration revision made by the Site Design agent (`site_design.py`) and can be
rolled back in Site configuration.

- New status `development`: shown in the style guide, refused by `validate_design`, hidden from the Control Center
  design form (`SELECTABLE_STATUSES = stable, preview`).
- `/assets/theme.css` dispatches on the version's token set (`design_system.theme_tokens_css`): legacy versions
  produce exactly the previous output; editorial versions produce the token CSS with 1.x aliases.
- Brand token changes are brand revisions: draft → validation for every affected site → impact preview (lists
  `tokens.*` keys per site) → activation → rollback by restoring an earlier revision or clearing the override.
- Rollout (after separate approval): mark 2.0 `preview` → activate EventCPH's accent revision
  `{"tokens": {"color.accent": "#234fdb"}}` → select 2.0 for EventCPH only (site design revision) → compare in the
  showcase and Website Preview → widen to a group → move the global default → retire 1.x when unused.

## 11. Visual direction D2.1 — Contemporary Urban Culture Magazine

D2.1 keeps the D1/D2 foundation (tokens, brand override model, serif display identity, system fonts, legibility,
air, responsiveness, Media Engine integration, component architecture) and adds energy: a modern international
culture magazine crossed with a premium city guide. Energy comes from **scale, contrast, composition and
photography** — never from new colours. Report: `DESIGN_D2_1_REPORT.md`; mockups: `var/mockups/eventcph-d21/`.

**Visual language**

| Device | What | Where |
|---|---|---|
| Mega type | `display-xxl` (48–116 px), tight leading and tracking; `fit()` steps down for long headlines or long (compound) words | xl and stage heroes, cover article heroes |
| Colour bands | `.ed-inverse` (ink) and `.ed-on-accent` (the site's accent as a surface); text, chips, buttons, links and focus rings switch to derived colours that keep WCAG AA | sections, strips, practical box, posters |
| Category chips | event kickers and `tag(solid=True)` as solid accent chips (inverted on accent bands) | cards, heroes |
| Date stamp | `date_label(event, "stamp")`: weekday, day numeral, month as a ticket stub | posters, stage heroes |
| Posters | image-led card with the title over a functional ink toning; without an approved image an ink or accent poster with the date as a numeral (`tone_for`: deterministic CRC-32) | spotlight, rails, featured picks |
| Heavy bar | `border.bar` (6 px) above display section heads, day heads, guide stops; accent bar on fact and practical boxes | sections |
| Asymmetry | spotlight 2:1, stage 5/7, mosaic gallery wide–tall–tall–wide, featured categories | compositions |

Featured and ordinary events are now clearly different: featured events are posters (photo or colour band),
ordinary events are compact agenda rows grouped by day.

**New tokens** (shared, not overridable): `font-size.display-xxl`, `line-height.tight`, `letter-spacing.tight`,
`border.bar`, `component.stamp`, `component.hero-stage-min-height`.

**New and extended components** (all options keyword-only; D2 calls unchanged)

| Component | Function / option |
|---|---|
| Ink masthead | `masthead(…, tone="ink")` — dark bar, search as an accent button |
| Display section head | `section_head(…, size="display")` |
| xl and toned heroes | `hero(…, size="xl", tone="ink" \| "accent", crumbs=, stamp_html=)`; cover heroes take `aside_html` (e.g. »i aften« rows on an ink panel) |
| Stage hero | `hero("stage", …)`, `event_hero(event, layout="stage", official=, crumbs=, image_position=)` — photo beside a colour panel (5/7 from 900 px, photo first on phones); verified tickets as the accent button, the organiser's https page as the second (or first) action; panel alone without an image. Mega type is capped by the component's width (`container-type: inline-size`, `cqi`), not the viewport |
| Poster card | `event_card(event, "poster")` |
| Agenda row | `event_card(event, "row", column="time")` — start time instead of the date; nothing when the time is unknown |
| Practical box | `event_practical(event, city=, note=, official=)` — ink panel: long date, venue and verified address, distance, actions; first on phones (`ed-split--aside-first`), sticky on desktop |
| Article heroes | `article_hero(article, layout="cover" \| "stage", tone=)` — guides: photo behind a mega headline and a dropcap standfirst below; event articles and portraits: stage |
| Guide | `guide_list(stops, start=, city=)` — ordered list: accent numeral, heading, text, optional horizontal event card; `pull_quote(…, variant="statement")` on an accent band between parts |
| Gallery | `gallery(images, layout="mosaic")` — two columns on phones, 3 tracks from 900 px |
| Category chips | `category_tiles(items, layout="chips", active=)` — scroll sideways on phones, wrap from 900 px |
| Collapsed filters | `event_filters(…, collapsed=True, periods=True, summary="Filtrér")` — a button that folds out the period chips (`?when=`) and the form (search, category, sort; the chosen period travels as a hidden field); closed by default, opens itself and shows a count when a filter is active |
| Page head | `page_head(title, meta_html=, tools_html=, tone=, image=)` — listing top: a page title at display size (36–68 px, far below a hero's mega type), one metadata line, the filter button top right from 600 px; no hero, no search box. Revision 2: `tone="ink" \| "accent"` makes it a full-bleed band with its own container (placed directly in `<main>`); an approved `image` is dimmed toward ink behind the text (darkest at the top on phones, from the left from 900 px) with its credit; an open filter sits on a solid ink panel. Pass `tone` with the image so the band stays (typographic) if the rights lapse |
| Quick links, stats | `quick_links(items, label=)` — large buttons (band button colours, wrap on phones; used for I aften · Denne weekend · Næste 7 dage), `stats(items)` |
| Collections | `collection(…, layout="spotlight" \| "agenda" \| "days", card=, size=, today=, inserts=, insert_every=)` — spotlight: landscape lead poster, tall side poster, briefs; agenda: every new day starts with a 6 px bar across the full width and the day numeral set large in the accent ("Fredag 20. november" in the text), heads stick on desktop, the agenda's own heading has no bar (it never reads as a day), `inserts` (e.g. ad slots) are placed one at a time after every `insert_every` days, never after the last; days: a column per day, stacked on phones, scrolling columns from 600 px; `card="poster"` for grids and rails |
| Ad slots | `ad_slot(placement, format=, provider=, label="Annonce", preview=)` — reserved, labelled space in standard sizes (see *Advertising* below); `.ed-sticky` keeps an aside block (practical box + rectangle, or a half page) in view from 900 px |
| Fallbacks | `media(…, tone=)`, `fallback(…, tone=)`; event and article cards use ink/accent posters by default |

**Page patterns** (shown in the mockups; pages adopt them when 2.0 is approved): front page — compact xl cover hero
(≤ 38rem) with »i aften« (two picks on phones), an accent strip with three period buttons (I aften, Denne weekend,
Næste 7 dage), spotlight, a billboard, concert poster rail on ink, articles, a billboard, categories on accent,
weekend day columns, compact agenda with an inline ad; listing — page head as a night-photo band with the count and
a »Filtrér« button (periods, category, search, sort fold out), featured posters on ink, a billboard, agenda by day
with an inline ad after every third day (built for hundreds of events); event — stage hero, practical box and a
rectangle first on phones and sticky on desktop, prose, venue photo, a Stay22 accommodation map, a billboard,
same-venue posters on ink, related articles; guide — cover hero, numbered stops beside the fact box and a sticky half
page, statement band, a billboard, mosaic on ink, poster rail. A guide and an event article now look different.

**Spacing**: consecutive sections on the same paper background share one gap (the second has no top padding);
listings use `ed-section--tight` sections, so the content starts high and sections sit closer together.

**Mobile rhythm**: big images where they add value (portrait cover and stage photos), compact agenda rows,
alternating bands, sideways strips for chips and poster rails (focusable items or `role=region` + `tabindex`),
wrapping period buttons, stacked day columns (no gaps from uneven days), 48 px touch targets.

**Advertising (revision 2).** The sites carry many ads (Google AdSense and Stay22 now, Tradedoubler campaigns
later), so ad space is part of the design instead of something dropped in afterwards. `ad_slot()` reserves the
format's size per breakpoint tier before anything loads (no layout shift), always shows its label (*Annonce*:
advertising must be recognisable as advertising), and loads nothing itself — no script, iframe or image; placement,
format and provider are data attributes for the integration. `preview=True` (style guide, mockups) draws the slot as
a dashed frame with format, size and provider.

| Format | Phones and 600 px | From 900 px | From 1200 px | Use |
|---|---|---|---|---|
| `billboard` | 300 × 250 | 728 × 90 | 970 × 250 (also holds 930 × 180) | between full-width sections |
| `leaderboard` | 320 × 100 | 728 × 90 | 728 × 90 | light slot at the top of a list |
| `inline` | 300 × 250 | 728 × 90 | 728 × 90 | between agenda days (`collection(inserts=)`), in articles |
| `rectangle` | 300 × 250 | 300 × 250 | 300 × 250 | asides, next to the practical box |
| `halfpage` | 300 × 250 | 300 × 250 | 300 × 600 | sticky aside of guides and articles |
| `map` | 100 % × 380 | 100 % × 450 | 100 % × 450 | Stay22 accommodation map on event pages |

Rules: a billboard only in full-width sections (a 970 creative does not fit a column; frames clip instead of widening
the page); at most one ad between two editorial sections, never inside a card, a hero or the practical box; the
label is never removed; sticky only for asides and only from 900 px. Going live needs, outside the design: a
Google-certified consent platform (TCF v2.2) before any ad script in the EEA, `ads.txt`, the ad and Stay22 origins in
the Content Security Policy (scripts, frames, images), `rel="sponsored"` on affiliate links, and collapsing slots
that stay unfilled.

**Image credits.** Every photo is credited: Danish copyright law (ophavsretsloven § 3) entitles the photographer to
be named as good practice requires, and CC BY/BY-SA licences require name, licence and source. Pattern: a short
credit on the image (`Foto: Navn · licens`), and for licences that ask for it a credit list with links at the foot of
the page; credits come from the Media Engine's attribution and are never left out of large images.

## Style guide (component showcase)

Local server (`site serve`, development hosts) and preview only — never on a production host without a preview
token; never cached (`no-store`), never indexed (`noindex`), not in the sitemap, not linked from public pages.

- `http://<domain>.localhost:<port>/_design` — the site's own brand tokens.
- `…/_design?tokens=defaults` — global defaults only.
- `…/_design?accent=legacy` — preview with the site's current (1.x) brand colour as accent; nothing is stored.
- `…/_design/tokens.css`, `…/_design/editorial.css`, `…/_design/styleguide.css` — its stylesheets. `tokens.css`
  also carries the phone values of the fluid tokens (`.sg-phone`) and three scoped accent samples.
- Control Center → Website preview → *Design system 2.0 (editorial)*: overridable tokens with source scope,
  contrast and fallback checks, in-process render check, links, and — when the site has its own brand colour and no
  editorial accent — a notice with the exact brand revision that keeps the colour.

Contents: a component overview (group, name, function, link) and one entry per component with name, description,
function, variants, relevant tokens, a usage example and a live demonstration; for intrinsically responsive and
navigation components also a 375 px frame (page-level rules are forced to their phone form inside the frame; the
authoritative check is a real 375 px viewport). Foundations: principles, palette and contrast, accent comparison
(global terracotta, the site's own colour, a sample), typography, images and Media Engine rights, layout, all
tokens. All content is synthetic and labelled (banner, *Syntetisk* flags, "(fiktiv)" venues, generated SVG
illustrations and logo in the site's palette).
