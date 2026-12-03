# Geographic Control Center

Control Center → Platform → **Geography** (`/geography`). Viewer role reads; admin changes.

## Map

- Own Web Mercator map in `app.js` (no third-party code): pan (drag), zoom (wheel, +/−), *Fit*. A server-rendered
  SVG of the same map (`static_map`) is shown when JavaScript is off.
- Layers: latitude/longitude grid, every site's coverage (geodesic circle, 72 points, or polygon) in its own colour,
  dashed for inactive sites, site centres and names, events (blue; amber = on several sites; red = outside every
  active site), venues (grey; red = uncovered).
- Click an area (or a site in the list) to select it and see its settings and history.
- **No base map by default.** Tiles come from a third-party server that sees the administrator's IP address and has
  its own licence and usage policy. The integration is provider-neutral: set `EVENT_UNIVERSE_MAP_TILES` to an https
  template with `{z}/{x}/{y}` and `EVENT_UNIVERSE_MAP_ATTRIBUTION` to the required credit, and the map draws tiles
  under the overlays. Without it positions, distances and areas are still exact. Options needing approval:

| Option | Cost | Data processing | Licence / attribution | Dependency |
|---|---|---|---|---|
| OpenStreetMap standard tiles (`tile.openstreetmap.org`) | Free, light use only (tile usage policy) | Browser IP and referrer to the OSM Foundation | ODbL data; "© OpenStreetMap contributors" | External service |
| Self-hosted tiles (e.g. a Denmark extract served by Event Universe) | Free software; disk ~0.1–0.5 GB | None external at runtime | ODbL attribution | One-time data download; a vector renderer (third-party JS) or raster pre-rendering |
| Danish Dataforsyningen basemaps | Free | Requires a personal token (a secret) | Danish public data terms | External service + token |
| Leaflet/MapLibre libraries | Free (BSD) | — | Licence notice | Third-party JavaScript (not used now) |

## Editing a radius (EventVejle 40 → 55 km)

1. Select EventVejle. Admins see the editor: centre latitude/longitude, radius field and slider.
2. Drag the centre or the white radius handle on the map, or type values. The dashed circle and a live preview
   (`/geography/api/preview`) update: linked events before → after, entering/leaving, venues.
3. *Preview consequences* (`/geography/preview`, writes nothing): entering and leaving events, venues, overlaps
   after the change, inactive-site notice.
4. *Save change* (POST, CSRF, admin, confirmation) applies it through `SiteRegistry` (redistribution) with the
   previewed site version — if the site changed meanwhile, the save is refused.
5. *Cancel* returns without changes.

No JSON, TOML or Python editing is needed. `site preview` / `site update` do the same from the CLI.

## Consequences and guarantees

- Calculation mirrors `Distributor.for_site`: distributable events inside the new area enter; linked distributable
  events outside leave; cancelled/completed/archived links are untouched; inactive sites receive nothing.
- Events stay in the central database; only `event_site_links` of that site change; other sites' rows and links are
  not touched (tested with EventVejle vs. EventCPH).
- The result is compared with the preview and recorded as `applied` or `applied; distribution differed from
  preview` (e.g. an import ran in between).

## History and rollback

`site_geography_history` (append-only; triggers forbid update/delete): time, user, old and new centre/radius/coverage,
site version before/after, linked before/after, entered, left, result, note. *Restore previous* (admin) re-applies
the old geometry as a new `rollback` entry; nothing is erased. Every geometry change (map, `/sites/update`, CLI
`site update`) goes through this path. `site_changes` and `audit_log` continue to record all site changes.

## Overlap and coverage

- Overlap table: every pair of active sites with overlapping circles — centre distance, lens area (exact to < 1 %
  for radii below a few hundred km), share of each site's area, events linked to both, examples. Polygon pairs show
  shared events only.
- Coverage report: per site area, linked events and venues inside; events and venues outside every active site;
  events without coordinates; events on several sites.

## Polygons

`sites.coverage_json` may hold `{"type": "polygon", "coordinates": [[lon, lat], …]}`. Distribution honours it
(point-in-polygon), the map draws it, validation rejects degenerate polygons. There is no polygon editor; the radius
editor refuses polygon sites. A municipality-boundary import would need an approved data source.
