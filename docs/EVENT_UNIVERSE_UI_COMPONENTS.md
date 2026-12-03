# Event Universe — UI Components

Date: 2026-11-13. Source: `src/event_universe/web/ui.py` (markup helpers), `static/app.css` (classes),
`static/app.js` (behaviour). Every helper returns an HTML string; every dynamic value passes through `h()`.

## 1. Rules for page code

1. Escape everything that comes from the database or the request with `h()` (or a helper that does it).
2. Never write `style=` or `<script>`; the CSP blocks them. Use classes from `app.css`.
3. State-changing actions are `POST` forms built with `post_form`/`action_button` (they include the CSRF token).
4. Render controls only for roles that may use them (`can(req, "editor")`), and still rely on the server-side
   route role.
5. Numbers come from `ControlCenter`; components never compute business figures.

## 2. Primitives

| Helper | Output | Notes |
|---|---|---|
| `h(value)` | escaped text | `None` → empty |
| `label(value)` | human label | `revision_requested` → "revision requested", `unresolved` → "held" |
| `icon(name, cls)` | `<svg class="icon"><use href="/static/icons.svg?v=…#name">` | `sm`, `lg` sizes |
| `badge(value, tone=None, text=None)` | `.badge.<tone>` | tone from `TONES` when omitted |
| `tag(text)` | `.tag` | neutral label (category, kind) |
| `num(value)` | formatted integer | thin-space thousands |
| `link(href, text)` / `ext_link(href, text)` | internal / external link | external: new tab, `noopener noreferrer nofollow`, icon |
| `fmt_time(iso)` / `ago(iso, now)` / `fmt_date(iso)` / `event_when(start, precision)` | `<time>` with exact value in `title` | local time zone; date-only events show "time n/a" |

## 3. Layout

| Helper | Purpose |
|---|---|
| `layout(req, title, body, crumbs, counts, shadow_mode)` | full shell: sidebar navigation (`NAV`), top bar, notices, content |
| `bare_page(title, body)` | login and error pages |
| `page_head(title, eyebrow, text, actions)` | page header |
| `card(title, body, sub, actions, flush, cls)` | `.card` with optional header; `flush` removes body padding for tables |
| `tabs([(text, href, active)])` | underline tabs |
| `kv([(label, html)])` | definition list for detail panels |
| `empty(title, text, icon)` | empty state |
| `notices(req)` | success/error banners from `?notice=` / `?error=` |

CSS layout classes: `.grid.cols-2|3|4`, `.grid.metrics`, `.split`, `.stack`, `.section-gap`, `.span-2`.

## 4. Data display

| Helper | Purpose |
|---|---|
| `metric(title, value, icon, hint, href, cls)` | KPI card; `accent` and `alert` variants; links to the underlying list |
| `table(headers, rows, empty_text, empty_hint)` | `.table` with sticky header and empty state; header tuples `(label, "right")` align columns |
| `title_cell(href, title, sub)` | primary column with secondary line |
| `pager(req, total, page, per_page)` | "1–25 of 115" with previous/next keeping filters |
| `column_chart(points)` | SVG columns with gridlines and date labels |
| `bar_list(items, tone, href)` | horizontal bars with values; optional link per item |
| `stacked_list(items, href)` | completed vs failed per agent with legend |
| `progress(done, total)` | slim progress bar |

Page-specific renderers: workflow graph (`.flow .layer .node.<status>`), coverage map (`_mini_map`, `.map .pt.<quality>`),
calendar (`.calendar .day a.ev.opp|draft`), media cards (`.media-grid .media-card .thumb`), article view
(`.article`), checks list (`.checks .mark.pass|warn|fail`), log lines (`.log-line`).

## 5. Forms and actions

| Helper | Purpose |
|---|---|
| `post_form(req, action, inner, confirm, cls)` | POST form with hidden CSRF field; `confirm` adds a confirmation dialog |
| `action_button(req, action, text, kind, icon, confirm, fields, allowed)` | one-button form; renders nothing when `allowed=False` |
| `button(text, kind, icon, name, value, small, disabled)` | submit button; `name/value` for multi-action forms (approve/revise/hold/reject) |
| `field(name, title, value, kind, help_text, required, placeholder)` | labelled input or textarea |
| `select(name, title, options, value, autosubmit, blank)` | labelled select |
| `filter_bar(req, inner)` | GET filter form with Apply and Reset |

Button kinds: default (outline), `primary` (accent), `good` (green, approve/verify), `danger` (destructive),
`danger solid`, `ghost`; `sm` for table rows.

## 6. Behaviour (`app.js`, progressive enhancement)

| Attribute | Behaviour |
|---|---|
| `data-theme-toggle` | switches light/dark; remembered in `localStorage` |
| `data-menu-toggle` | opens the off-canvas sidebar on small screens |
| `data-preview="url"` | replaces the placeholder with the remote image only when clicked, `referrerPolicy=no-referrer`; nothing is stored |
| `form[data-confirm]` | confirmation dialog before submit |
| submit | disables the submit button to prevent double submission |
| `data-autosubmit` | submits a filter form on change |
| `/` key | focuses the global search |

All pages work without JavaScript; only the image preview needs it.
