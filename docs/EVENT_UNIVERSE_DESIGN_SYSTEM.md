# Event Universe — Design System

Date: 2026-11-13. Implementation: `src/event_universe/web/static/app.css` (tokens and components),
`icons.svg` (icon sprite), `ui.py` (markup). Status: Phase 4.

Scope: the Control Center interface only. The public Event sites have their own design system:
`docs/VISUAL_DESIGN_SYSTEM.md` (design 1.x) and `docs/EDITORIAL_DESIGN_SYSTEM.md` (editorial design 2.0, Design D1).

## 1. Principles

1. **Calm, information-first.** Light, quiet workspace; strong hierarchy through type weight and spacing, not
   colour. Colour is reserved for state.
2. **Honest data.** Every figure links to the list it summarises; unverified data is visibly unverified (hollow
   markers, "unverified" badges, "time n/a").
3. **Editorial dignity.** Draft reading uses a serif reading column so editors judge text as readers will see it.
4. **One way to say each thing.** One badge vocabulary, one table style, one action pattern (form + redirect +
   notice).
5. **No inline styles or scripts.** The Content-Security-Policy forbids them; everything is a class.

## 2. Tokens

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#f4f5f8` | `#0d1220` | page background |
| `--surface` / `-2` / `-3` | `#fff` / `#f8f9fb` / `#eef0f4` | `#141b2b` / `#182033` / `#1e2840` | cards, table heads, tracks |
| `--border` / `--border-strong` | `#e3e6ec` / `#cfd4dd` | `#253049` / `#33405e` | dividers, inputs |
| `--text` / `-2` / `-3` | `#141a26` / `#4a5468` / `#7b8597` | `#e8ecf4` / `#b0bacb` / `#7f8aa0` | primary, secondary, muted |
| `--accent` (+ soft, text) | `#4f46e5` indigo | `#8b8cff` | primary actions, active navigation, eyebrow labels |
| `--good`, `--warn`, `--bad`, `--info` (+ soft) | green, amber, red, blue | brighter variants | status only |
| `--nav-bg` | `#0b1424` → `#111d33` gradient | same | sidebar (always dark navy) |
| `--chart-1..4` | indigo, teal, amber, rose | same | data series |
| `--radius` / `--radius-sm` | 12 px / 8 px | | cards / controls |
| `--shadow-sm`, `--shadow` | subtle 1–16 px | none / deep | elevation |

Typography: Segoe UI Variable (Windows) with Inter/system fallbacks for the interface; Iowan Old Style / Palatino /
Georgia for the editorial reading view; Cascadia Mono / Consolas for identifiers and JSON. Base size 14 px / 1.5;
page titles 26 px/650; card titles 17 px/620; metric values 28 px/650 with tabular figures; table headers
11.5 px uppercase with letter spacing.

Spacing scale: 4, 6, 8, 10, 12, 14, 16, 18, 22, 28 px. Content max width 1480 px.

## 3. Layout shell

- **Sidebar** (264 px, dark navy): wordmark "EVENT UNIVERSE / CONTROL CENTER" with the orbit mark, grouped
  navigation (Overview, Event Intelligence, Agent Operations, Editorial Studio, Media, Operations, Platform), count
  badge on the review queue, "PLANNED" tag on unimplemented areas, Shadow Mode indicator in the footer.
- **Top bar** (60 px, sticky): breadcrumbs, global event search (`/` shortcut), theme toggle, user avatar with
  role, sign-out.
- **Page head**: eyebrow (section, uppercase accent), title, one-sentence explanation, primary actions on the right.
- **Content**: grids of cards (`cols-2/3/4`, `metrics` auto-fill), `split` (main column + 380 px side column) for
  detail pages, `stack` for vertical card sequences.

## 4. State semantics

| Tone | Meaning | Examples |
|---|---|---|
| ok (green) | done, confirmed, allowed | completed, approved, verified, licensed, enabled, active |
| warn (amber) | needs a person or is incomplete | waiting, held (unresolved), revision requested, partially verified, unverified, deferred, paused, awaiting permission |
| bad (red) | failed, refused, unsafe | failed, rejected, cancelled, conflict, disputed, expired, inactive, not usable |
| info (blue) | in progress or neutral fact | running, assigned, discovered, official (DAR, unverified) |
| neutral (grey) | unknown or plain | unknown rights, tags |

The mapping lives in one place (`ui.TONES`). Coordinate quality has a matching map vocabulary: filled green =
verified, hollow blue = official DAR, dashed amber = approximate/reported, red = disputed.

## 5. Data visualisation

Inline SVG, rendered on the server: column chart (events discovered per day, 30 days, labelled axis), horizontal
bar lists (categories, sources, editorial status, distance bands), stacked bars (agent completed vs failed),
workflow dependency graph (layers left to right, coloured left border per status), coverage map (equirectangular
projection around the site centre, radius ring). Every bar carries a `<title>` tooltip with the exact value.

## 6. Editorial view

The draft is shown as an article: kicker (content type), serif headline 34 px, lede 20 px, section headings and
paragraphs from the stored body, metadata footer (revision, generation, author, time). The side column holds the
decision panel and the Editor-in-Chief checklist (pass/warn/fail marks with the fix text).

## 7. Iconography

24 px line icons, 1.8 px stroke, round caps and joins, `currentColor`; defined once in `icons.svg` and referenced
with `<use>`. Logo: three orbits around a core ("a universe of events").

## 8. Motion, accessibility, responsiveness

- Motion is limited to the mobile sidebar slide; `prefers-reduced-motion` disables it.
- Visible focus rings (2 px accent), labelled controls, `aria-current` on active navigation, `role=status/alert`
  on notices, sufficient contrast in both themes, tables scroll horizontally instead of truncating data.
- Breakpoints: ≤ 1180 px (split collapses, 4-column grids become 2), ≤ 960 px (off-canvas sidebar via the menu
  button, single-column grids, search hidden, calendar two columns, login panel only).
- Theme: light by default; the toggle stores the choice in `localStorage` (`eu-theme`).
