# Website preview guide

## Real sites (real database)

```powershell
cd "<project folder>"
$env:PYTHONPATH = "src"
python -m event_universe site serve --port 8800
```

Open `http://localhost:8800/` (list of sites) or `http://eventcph.dk.localhost:8800/`. Chromium-based browsers
(Edge, Chrome) resolve every `*.localhost` name to this computer; no hosts-file change is needed.

## Demo sites (separate demo database)

```powershell
python -m event_universe site demo-db --output var\demo_sites.sqlite3 --replace
$env:EVENT_UNIVERSE_DB = "var\demo_sites.sqlite3"
python -m event_universe site serve --port 8801
```

The demo database is a consistent copy of the real database (EventCPH with its real configuration and events) plus
EventVejle (green, serif headings, editorial layout) and EventAarhus (red/black, geometric type), 16 fictitious
fixture events from the source `demo_fixture` (titles start with “[Demo]”, cards show *Demo-data*) and one demo
guide. The builder refuses to write to the real database. Then open:

- `http://eventcph.dk.localhost:8801/`
- `http://eventvejle.dk.localhost:8801/`
- `http://eventaarhus.dk.localhost:8801/`

Use port 8800 for the real database and 8801 for the demo database to keep them apart.

## Control Center

Platform → **Website preview** (`/website-preview`): status per site (configuration, brand, distribution,
rendering, sitemap, critical errors), brand, design version and features of the selected site, links to the front
page, listing, an event, articles, sitemap and robots.txt, and an SEO check of each page rendered in-process by
the same engine. Set `EVENT_UNIVERSE_PUBLIC_URL` (e.g. `http://{domain}.localhost:8801`) if the server runs on
another port.

Inactive sites: an admin clicks *Create preview link (60 min)*; the link is shown once and works only for that site.
*Revoke preview links* ends all of them. Preview never activates or publishes anything.

## Mobile view

The layout is responsive (breakpoints 900 px and 520 px). Use the browser's device toolbar (F12 → device mode).

## Design system style guide (Design D1, component showcase since D2)

On the local server every site has a showcase of the editorial design system 2.0 with synthetic content:

- `http://eventcph.dk.localhost:8800/_design` — EventCPH's brand tokens applied to the editorial components.
- `http://eventcph.dk.localhost:8800/_design?tokens=defaults` — the global defaults (Ivory, White, Ink, Stone,
  terracotta accent).
- `http://eventcph.dk.localhost:8800/_design?accent=legacy` — preview with EventCPH's current blue (#234FDB) as
  accent. Nothing is stored; the site keeps design 1.0.
- The local site index (`http://localhost:8800/`) links each site's showcase.

It starts with a component overview and shows every component (navigation, heroes, event cards, editorial,
discovery, utilities) with description, function, variants, tokens, a usage example and a live demonstration,
several also in a 375 px frame. Foundations: palette and contrast, an accent comparison, typography, images and
rights, layout with a live breakpoint indicator, and every token with its value and source. Inactive sites need a
preview link first. Control Center → Website preview shows a *Design system 2.0 (editorial)* card for the selected
site: its overridable tokens and where each is set, contrast and fallback checks, whether the showcase renders, and
— if the site has its own brand colour — the exact brand revision that keeps it in 2.0. Nothing here changes a
site; 2.0 cannot be selected. See `EDITORIAL_DESIGN_SYSTEM.md`.
