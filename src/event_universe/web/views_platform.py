"""Phase 8.0 Control Center pages: sites overview and detail, the geographic dashboard (map, overlap, coverage,
previewed radius changes, history, rollback), versioned site configuration (features, settings, brand, design,
groups, revisions) and a brand preview rendered by the shared website engine. Reading needs the viewer role;
every change needs the admin role, a CSRF token and is audited."""
from __future__ import annotations

import json
import math
import re

from . import ui
from .base import act, actor, can, cc, render
from .http import HTTPError, Request, Response
from .services import ServiceError
from .ui import h
from .. import design_system as ds, design_tokens as dt, geography, hosting, site_config as sc, site_engine
from .. import site_design
from .. import site_management as sm
from ..sites import SiteError, SiteRegistry


def _conn(req: Request):
    return cc(req).conn


def swatch(color: str) -> str:
    """Colour sample as an SVG fill attribute (inline styles are forbidden by the CSP)."""
    fill = color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else "#999999"
    return (f'<svg class="swatch" viewBox="0 0 10 10" aria-hidden="true"><rect width="10" height="10" rx="2" '
            f'fill="{fill}"/></svg>')


def _number(raw: str, name: str) -> float:
    try:
        value = float((raw or "").strip().replace(",", "."))
    except ValueError:
        raise ServiceError(f"{name} must be a number") from None
    if not math.isfinite(value):
        raise ServiceError(f"{name} must be a number")
    return value


def _site_or_404(req: Request, site_id: str):
    try:
        return SiteRegistry(_conn(req)).get(site_id)
    except SiteError:
        raise HTTPError(404) from None


def _tiles(req: Request) -> dict | None:
    """Base-map tiles are off unless the owner configures a provider (a third-party service sees the browser's IP)."""
    env = cc(req).env
    url = (env.get("EVENT_UNIVERSE_MAP_TILES") or "").strip()
    if not url.startswith("https://") or not all(k in url for k in ("{z}", "{x}", "{y}")):
        return None
    return {"url": url, "attribution": (env.get("EVENT_UNIVERSE_MAP_ATTRIBUTION") or "").strip()[:200]}


# -- sites -----------------------------------------------------------------------------------------------------------

def sites_overview(req: Request) -> Response:
    conn = _conn(req)
    store = sc.ConfigStore(conn)
    data = geography.coverage_report(conn)
    colors = {s["id"]: s["color"] for s in geography.map_data(conn, max_events=0)["sites"]}
    rows = []
    for s in SiteRegistry(conn).list():
        eff = store.effective_all(s.site_id)
        enabled = sum(1 for v in eff["features"]["data"].values() if v)
        report = next(r for r in data["sites"] if r["site_id"] == s.site_id)
        rows.append([
            swatch(colors.get(s.site_id, ""))
            + ui.title_cell(f"/sites/{s.site_id}", s.name or s.domain, h(s.domain)),
            h(s.city or "—"), ui.badge("active" if s.active else "inactive"),
            f'{s.radius_km:g} km' + ("" if report["kind"] == "radius" else ' <span class="tag">polygon</span>'),
            ui.num(report["events"]), ui.num(report["venues"]), h(eff["brand"]["data"]["name"]),
            h(eff["design"]["data"]["version"]), f"{enabled} / {len(sc.FEATURES)}", f"v{s.version}"])
    table = ui.table(["Site", "City", "Status", "Coverage", ("Events", "right"), ("Venues", "right"), "Brand",
                      "Design", "Features on", "Version"], rows, empty_text="No sites yet")
    add = ""
    if can(req, "admin"):
        add = ui.card("Add a site", ui.post_form(
            req, "/sites/add",
            '<div class="form-grid">' + ui.field("domain", "Domain", required=True, placeholder="eventvejle.dk")
            + ui.field("name", "Name", placeholder="EventVejle") + ui.field("city", "City", placeholder="Vejle")
            + ui.field("latitude", "Latitude", required=True, placeholder="55.7093")
            + ui.field("longitude", "Longitude", required=True, placeholder="9.5357")
            + ui.field("radius_km", "Radius (km)", required=True, placeholder="40") + "</div>"
            + ui.select("active", "Status", [("0", "Inactive (recommended until reviewed)"), ("1", "Active")], "0",
                        blank=None)
            + ui.button("Add site", kind="primary", icon_name="sites"), cls=""),
            sub="the new site uses the global design, brand defaults and features until you configure it")
    body = (ui.page_head("Sites", eyebrow="PLATFORM",
                         text="Every Event site runs on the same platform and the same central event database. A site "
                              "is a domain, a coverage area and its configuration.",
                         actions='<a class="btn" href="/geography">' + ui.icon("globe") + "Geographic dashboard</a>"
                                 '<a class="btn" href="/platform/config">' + ui.icon("sliders") + "Configuration</a>")
            + ui.card("", table, flush=True) + ('<div class="section-gap">' + add + "</div>" if add else ""))
    return render(req, "Sites", body, (("Sites", ""),))


def site_detail(req: Request) -> Response:
    site = _site_or_404(req, req.params["site_id"])
    conn = _conn(req)
    store = sc.ConfigStore(conn)
    eff = store.effective_all(site.site_id)
    admin = can(req, "admin")
    identity = ui.kv([("Domain", h(site.domain)), ("Name", h(site.name)), ("City", h(site.city or "—")),
                      ("Status", ui.badge("active" if site.active else "inactive")),
                      ("Center", f'<span class="mono">{site.latitude:.5f}, {site.longitude:.5f}</span>'),
                      ("Coverage", f"{site.radius_km:g} km radius" if '"polygon"' not in site.coverage_json
                       else "polygon"),
                      ("Configuration version", f"v{site.version}"), ("Updated", ui.fmt_time(site.updated_at)),
                      ("Groups", h(", ".join(s.partition(":")[2] for s in store.scopes_for_site(site.site_id)
                                             if s.startswith("group:")) or "none"))])
    controls = ""
    if admin:
        controls = (ui.post_form(req, "/sites/identity", f'<input type="hidden" name="site_id" value="{h(site.site_id)}">'
                                 + '<div class="form-grid">' + ui.field("name", "Name", site.name, required=True)
                                 + ui.field("city", "City", site.city) + "</div>"
                                 + ui.button("Save name and city", icon_name="edit"), cls="")
                    + '<div class="section-gap">'
                    + ui.action_button(req, "/sites/" + ("disable" if site.active else "enable"),
                                       "Deactivate site" if site.active else "Activate site",
                                       kind="danger" if site.active else "good", fields={"site_id": site.site_id},
                                       confirm="Change whether this site receives events?") + "</div>")

    def config_table(kind: str) -> str:
        data, sources = eff[kind]["data"], eff[kind]["sources"]
        flat = sc._flatten(data)
        return ui.table(["Key", "Value", "Set by"], (
            [h(k), f'<span class="mono small">{h(v)}</span>',
             ui.badge(sources.get(k, "default"), "info" if sources.get(k, "default").startswith("site:") else "")]
            for k, v in flat.items()))
    scope = f"site:{site.site_id}"
    body = (ui.page_head(site.name or site.domain, eyebrow="SITE",
                         text=f"{h(site.domain)} · design {h(eff['design']['data']['version'])} · brand "
                              f"{h(eff['brand']['data']['name'])}",
                         actions=f'<a class="btn" href="/geography?site={h(site.site_id)}">{ui.icon("globe")}Edit '
                                 f'coverage on the map</a><a class="btn" href="/sites/{h(site.site_id)}/preview">'
                                 f'{ui.icon("eye")}Website preview</a><a class="btn" href="/platform/config?scope='
                                 f'{h(scope)}">{ui.icon("sliders")}Configure</a>')
            + '<div class="grid cols-2">' + ui.card("Identity and status", identity)
            + (ui.card("Edit", controls) if controls else ui.card("Geography history", _history_table(
                geography.history(conn, site.site_id, 10), req, compact=True), flush=True)) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Features", config_table("features"), flush=True)
            + ui.card("Local settings", config_table("settings"), flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Brand profile", config_table("brand"), flush=True) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Domæne (Cloudflare)", _hosting_card(req, site))
            + ui.card("Radius", _radius_form(req, site), sub=(
                "Ændringer går gennem forhåndsvisning og bekræftelse i geografi-modulet.") if admin else "")
            + ui.card("Lokale hints til agenter", _hints_form(req, site, eff["settings"]["data"]["local_hints"]),
                      sub="Gemmes som en versioneret konfiguration og aktiveres med det samme.") + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Kommende events", _upcoming_events(conn, site, cc(req)),
                                                               flush=True)
            + ui.card("Artikler", _site_articles(conn, site), flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Agentdrift", _agent_summary(req, conn), flush=True) + "</div>")
    return render(req, site.name or site.domain, body, (("Sites", "/sites"), (site.domain, "")))


def _radius_form(req: Request, site) -> str:
    if not can(req, "admin"):
        return ui.empty("Kun administratorer kan ændre radius")
    return ('<form method="get" action="/geography/preview" class="form-grid">'
            f'<input type="hidden" name="site" value="{h(site.site_id)}">'
            f'<input type="hidden" name="lat" value="{site.latitude}">'
            f'<input type="hidden" name="lon" value="{site.longitude}">'
            + ui.field("radius_km", "Radius (km)", f"{site.radius_km:g}", kind="number", required=True,
                       attrs='min="1" step="0.5"')
            + '<div class="field"><label class="sr-only">Forhåndsvis</label>'
            + ui.button("Forhåndsvis radius", icon_name="eye") + "</div></form>")


def _hints_form(req: Request, site, hints: str) -> str:
    if not can(req, "admin"):
        return f'<p class="small">{h(hints) or "Ingen hints"}</p>'
    return ui.post_form(req, f"/sites/{site.site_id}/hints",
                        ui.field("hints", "Hints", hints, kind="textarea", placeholder="Lokale forhold, kilder, tone",
                                 help_text="Max. 1000 tegn.")
                        + ui.button("Gem hints", kind="primary", icon_name="check"), cls="")


def _upcoming_events(conn, site, service) -> str:
    today = service.clock().astimezone().date().isoformat()
    rows = conn.execute(
        "SELECT e.event_id, e.canonical_title, e.start_datetime FROM event_site_links l "
        "JOIN events e ON e.event_id = l.event_id WHERE l.site_id = ? AND l.active = 1 AND e.start_datetime >= ? "
        "ORDER BY e.start_datetime LIMIT 10", (site.site_id, today)).fetchall()
    if not rows:
        return ui.empty("Ingen kommende events", f"Ingen fremtidige events er knyttet til {site.domain}.")
    body = "".join(f'<li><div><a class="title" href="/events/{h(r["event_id"])}">{h(r["canonical_title"])}</a>'
                   f'<div class="detail">{h(str(r["start_datetime"])[:16])}</div></div></li>' for r in rows)
    return (f'<ul class="feed">{body}</ul>'
            f'<div class="small section-gap"><a href="/events?site={h(site.site_id)}">Vis alle events for {h(site.domain)}</a></div>')


def _site_articles(conn, site) -> str:
    rows = conn.execute(
        "SELECT c.content_id, c.content_type, c.status, d.result, d.computed_at FROM content_distribution d "
        "JOIN content_items c ON c.content_id = d.content_id WHERE d.site_id = ? "
        "ORDER BY d.computed_at DESC LIMIT 10", (site.site_id,)).fetchall()
    if not rows:
        return ui.empty("Ingen artikler", f"Ingen artikler er fordelt til {site.domain} endnu.")
    body = "".join(f'<li><div><a class="title" href="/studio/article/{h(r["content_id"])}">{h(r["content_id"])}</a>'
                   f'<div class="detail">{h(r["content_type"])} · {h(r["status"])} · {h(r["result"])}</div></div></li>'
                   for r in rows)
    return f'<ul class="feed">{body}</ul>'


def _agent_summary(req: Request, conn) -> str:
    run = conn.execute("SELECT agent_id, status, started_at, finished_at, error FROM agent_runs "
                       "ORDER BY started_at DESC LIMIT 1").fetchone()
    note = '<p class="small muted">Agentkørsler er fælles for alle sites; status vises her for overblikket.</p>'
    if run is None:
        return note + ui.empty("Ingen agentkørsler endnu")
    return note + ui.kv([("Seneste agent", h(run["agent_id"])), ("Status", ui.badge(run["status"])),
                         ("Start", ui.fmt_time(run["started_at"])),
                         ("Slut", ui.fmt_time(run["finished_at"]) if run["finished_at"] else "—"),
                         ("Fejl", h(run["error"] or "ingen"))]) + (
        f'<div class="section-gap"><a href="/advanced">Se fuld agenthistorik i Advanced Control Center</a></div>')


def sites_post(req: Request) -> Response:
    action = req.params["action"]
    data = {k: req.field(k) for k in ("domain", "latitude", "longitude", "radius_km", "active", "site_id", "name",
                                      "city", "brand_name", "local_hints")}
    if action == "identity":
        return act(f"/sites/{data['site_id']}", lambda: _identity(req, data))
    if action == "add":
        def add() -> str:
            message = cc(req).site_action("add", data, actor=actor(req))
            site = SiteRegistry(_conn(req)).resolve(data["domain"])
            if data["name"] or data["city"]:
                SiteRegistry(_conn(req)).set_identity(site.site_id, name=data["name"] or site.domain,
                                                      city=data["city"], actor=actor(req), now=cc(req).clock())
            _apply_site_profile(req, site.site_id, data["brand_name"], data["local_hints"])
            try:
                styled = site_design.apply(_conn(req), site_id=site.site_id)
            except (sc.ConfigError, ValueError) as exc:
                return f"{message} · husstilen blev ikke sat ({exc}); Site Design-agenten prøver igen"
            return message + (" · husstil (EventCPH-design) sat" if styled else "")
        return act("/sites", add)
    return act("/sites", lambda: cc(req).site_action(action, data, actor=actor(req)))


def _identity(req: Request, data: dict) -> str:
    site = SiteRegistry(_conn(req)).set_identity(data["site_id"], name=data["name"], city=data["city"],
                                                 actor=actor(req), now=cc(req).clock())
    return f"{site.domain}: name and city saved"


def _apply_site_profile(req: Request, site_id: str, brand_name: str, hints: str) -> None:
    """Brand name and local hints are versioned site configuration: each one becomes a draft, then is activated."""
    store = sc.ConfigStore(_conn(req), cc(req).clock)
    scope = f"site:{site_id}"
    try:
        if brand_name.strip():
            store.activate(store.draft(scope, "brand", {"name": brand_name.strip()}, actor=actor(req),
                                       note="Brand profile set when the site was created"), actor=actor(req))
        if hints.strip():
            store.activate(store.draft(scope, "settings", {"local_hints": hints.strip()}, actor=actor(req),
                                       note="Local hints saved from the site page"), actor=actor(req))
    except sc.ConfigError as exc:
        raise ServiceError(f"site saved, but its configuration was not: {exc}") from None


def site_hints_post(req: Request) -> Response:
    site = _site_or_404(req, req.params["site_id"])
    hints = req.field("hints", limit=1000)

    def save() -> str:
        _apply_site_profile(req, site.site_id, "", hints)
        return f"{site.domain}: local hints saved"
    return act(f"/sites/{site.site_id}", save)


def site_publish_post(req: Request) -> Response:
    site = _site_or_404(req, req.params["site_id"])
    return act(f"/sites/{site.site_id}", lambda: cc(req).site_action("publish", {"site_id": site.site_id},
                                                                     actor=actor(req)))


def _hosting_card(req: Request, site) -> str:
    s = cc(req)
    connected = hosting.CloudflareConfig.from_env(s.env, s.settings.backup_dir) is not None
    if not connected:
        guide = '<a class="btn" href="/settings/hosting">Åbn Cloudflare-guiden</a>' if can(req, "admin") else ""
        return ui.empty("Ikke tilsluttet", "Cloudflare-adgang er ikke sat op på denne PC.") + guide
    button = ""
    if can(req, "admin"):
        button = ui.post_form(req, f"/sites/{site.site_id}/publish", f'<input type="hidden" name="site_id" '
                              f'value="{h(site.site_id)}">' + ui.button("Opret/tjek DNS og tunnel", icon_name="globe"),
                              cls="")
    return ui.kv([("Domæne", h(site.domain)), ("Cloudflare", "Tilsluttet")]) + button


_NEW_SITE_FIELDS = ("domain", "name", "city", "latitude", "longitude", "radius_km", "brand_name", "local_hints", "active")


def site_new(req: Request) -> Response:
    body = (ui.page_head("Opret nyt site", eyebrow="SITE MANAGEMENT",
                         text="Et site oprettes her og bruger den eksisterende Site Registry, validering og "
                              "versionshistorik. Det oprettes inaktivt, indtil du aktiverer det, og Shadow Mode "
                              "forbliver ON.")
            + ui.card("Oplysninger", ui.post_form(
                req, "/sites/new/preview",
                '<div class="form-grid">' + ui.field("domain", "Domæne", required=True, placeholder="event8000.dk")
                + ui.field("name", "Site-navn", required=True, placeholder="Event8000")
                + ui.field("city", "By/centrum", required=True, placeholder="Aarhus")
                + ui.field("latitude", "Breddegrad (centrum)", required=True, placeholder="56.1572")
                + ui.field("longitude", "Længdegrad (centrum)", required=True, placeholder="10.2107")
                + ui.field("radius_km", "Radius (km)", required=True, placeholder="40")
                + ui.field("brand_name", "Brandprofil (navn)", placeholder="Event8000") + "</div>"
                + ui.field("local_hints", "Lokale hints til agenter", kind="textarea",
                           help_text="Max. 1000 tegn. Lokale forhold, skrivestil og kilder agenterne bør kende.")
                + ui.select("active", "Status", [("0", "Inaktiv (anbefalet, indtil det er gennemgået)"),
                                                 ("1", "Aktiv")], "0", blank=None)
                + ui.button("Forhåndsvis", kind="primary", icon_name="eye"), cls=""),
                sub="Ingen DNS-ændring kræves for at oprette sitet i registret."))
    return render(req, "Opret nyt site", body, (("Sites", "/sites"), ("Opret nyt site", "")))


def site_new_preview(req: Request) -> Response:
    data = {k: req.field(k).strip() for k in _NEW_SITE_FIELDS}
    try:
        for name in ("latitude", "longitude", "radius_km"):
            float(data[name].replace(",", "."))
    except ValueError:
        return Response.redirect("/sites/new", error="Breddegrad, længdegrad og radius skal være tal")
    if not data["domain"] or not data["name"] or not data["city"]:
        return Response.redirect("/sites/new", error="Domæne, site-navn og by/centrum skal udfyldes")
    if len(data["local_hints"]) > 1000:
        return Response.redirect("/sites/new", error="Lokale hints må højst være 1000 tegn")
    rows = [("Domæne", h(data["domain"])), ("Site-navn", h(data["name"])), ("By/centrum", h(data["city"])),
            ("Centrum", f'<span class="mono">{h(data["latitude"])}, {h(data["longitude"])}</span>'),
            ("Radius", f'{h(data["radius_km"])} km'), ("Brandprofil", h(data["brand_name"] or "standard")),
            ("Lokale hints", h(data["local_hints"] or "ingen")),
            ("Status ved oprettelse", "Aktiv" if data["active"] == "1" else "Inaktiv")]
    confirm = ui.post_form(
        req, "/sites/add",
        "".join(f'<input type="hidden" name="{k}" value="{h(v)}">' for k, v in data.items())
        + '<div class="row">' + ui.button("Opret site", kind="primary", icon_name="check")
        + '<a class="btn ghost" href="/sites/new">Ret</a></div>', cls="")
    body = (ui.page_head("Forhåndsvis nyt site", eyebrow="SITE MANAGEMENT",
                         text="Intet er gemt endnu. Kontroller værdierne og bekræft, eller ret dem.")
            + ui.card("Det oprettes", ui.kv(rows) + confirm))
    return render(req, "Forhåndsvis nyt site", body, (("Sites", "/sites"), ("Opret nyt site", "/sites/new"),
                                                       ("Forhåndsvisning", "")))


def site_preview(req: Request) -> Response:
    """The site's preview is the Website Preview page: the public engine, not a separate renderer."""
    site = _site_or_404(req, req.params["site_id"])
    from .views_website import website_preview
    return website_preview(req, site.site_id)


def site_theme(req: Request) -> Response:
    site = _site_or_404(req, req.params["site_id"])
    ctx = site_engine.context_for_site(_conn(req), site)
    design = req.arg("design") if req.arg("design") in ds.DESIGN_VERSIONS else ctx.design_version
    return Response(ds.theme_css(ctx.brand, design, ctx.scope_selector), 200, [("Cache-Control", "no-store")],
                    "text/css; charset=utf-8")


# -- geography -------------------------------------------------------------------------------------------------------

def _mercator(lat: float, lon: float) -> tuple[float, float]:
    lat = max(min(lat, 85.0), -85.0)
    return (lon + 180) / 360, (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2


def static_map(data: dict, selected: str | None, width: int = 900, height: int = 620,
               basemap: dict | None = None) -> str:
    """Server-rendered Web Mercator map (works without JavaScript): the offline map of Denmark, coverage outlines,
    centers, venues, events and a latitude/longitude grid. The interactive map (app.js) replaces it in the browser."""
    basemap = geography.basemap() if basemap is None else basemap
    sites = data["sites"]
    points = [p for s in sites for p in s["outline"]] or [[8.0, 54.5], [15.2, 57.8]]
    xs, ys = zip(*(_mercator(lat, lon) for lon, lat in points))
    pad = 0.08 * max(max(xs) - min(xs), max(ys) - min(ys), 1e-4)
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    scale = min(width / (x1 - x0), height / (y1 - y0))
    ox, oy = (width - (x1 - x0) * scale) / 2, (height - (y1 - y0) * scale) / 2

    def xy(lat: float, lon: float) -> tuple[float, float]:
        mx, my = _mercator(lat, lon)
        return ox + (mx - x0) * scale, oy + (my - y0) * scale

    parts = [f'<svg class="geo-static" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="Map of site coverage areas">', f'<rect class="geo-sea" width="{width}" height="{height}"/>']
    for cls, rings in (("geo-neighbour", basemap["neighbours"]), ("geo-land", basemap["land"])):
        for ring in rings:
            pts = " ".join(f"{a:.1f},{b:.1f}" for a, b in (xy(lat_, lon_) for lon_, lat_ in ring))
            parts.append(f'<polygon class="{cls}" points="{pts}"/>')
    for t in basemap["towns"]:
        x, y = xy(t["lat"], t["lon"])
        parts.append(f'<circle class="geo-town" cx="{x:.1f}" cy="{y:.1f}" r="2"/>'
                     f'<text class="geo-town-label" x="{x + 4:.1f}" y="{y + 3:.1f}">{h(t["name"])}</text>')
    lon_min, lat_max = (x0 * 360 - 180), math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y0))))
    lon_max, lat_min = (x1 * 360 - 180), math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y1))))
    step = 0.5 if lon_max - lon_min < 6 else 1.0
    lon = math.floor(lon_min / step) * step
    while lon <= lon_max:
        x, _ = xy(lat_min, lon)
        parts.append(f'<line class="geo-grid" x1="{x:.1f}" x2="{x:.1f}" y1="0" y2="{height}"/>'
                     f'<text class="geo-grid-label" x="{x + 3:.1f}" y="{height - 6}">{lon:g}°E</text>')
        lon += step
    lat = math.floor(lat_min / step) * step
    while lat <= lat_max:
        _, y = xy(lat, lon_min)
        parts.append(f'<line class="geo-grid" x1="0" x2="{width}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text class="geo-grid-label" x="4" y="{y - 3:.1f}">{lat:g}°N</text>')
        lat += step
    for s in sites:
        ring = " ".join(f"{a:.1f},{b:.1f}" for a, b in (xy(p[1], p[0]) for p in s["outline"]))
        cls = "geo-area" + (" selected" if s["id"] == selected else "") + ("" if s["active"] else " inactive")
        parts.append(f'<a href="/geography?site={h(s["id"])}"><polygon class="{cls}" points="{ring}" '
                     f'fill="{h(s["color"])}" stroke="{h(s["color"])}"><title>{h(s["name"] or s["domain"])} · '
                     f'{s["radius_km"]:g} km</title></polygon></a>')
    for v in data["venues"]:
        x, y = xy(v["lat"], v["lon"])
        parts.append(f'<circle class="geo-venue{"" if v["sites"] else " uncovered"}" cx="{x:.1f}" cy="{y:.1f}" r="2.5">'
                     f'<title>{h(v["name"])}</title></circle>')
    for e in data["events"]:
        x, y = xy(e["lat"], e["lon"])
        cls = "geo-event" + (" multi" if len(e["sites"]) > 1 else " uncovered" if not e["sites"] else "")
        parts.append(f'<circle class="{cls}" cx="{x:.1f}" cy="{y:.1f}" r="3.5"><title>{h(e["title"])} · '
                     f'{len(e["sites"])} site(s)</title></circle>')
    for s in sites:
        x, y = xy(s["lat"], s["lon"])
        parts.append(f'<circle class="geo-center" cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{h(s["color"])}"/>'
                     f'<text class="geo-label" x="{x + 8:.1f}" y="{y - 8:.1f}">{h(s["name"] or s["domain"])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _history_table(rows: list[dict], req: Request, *, compact: bool = False) -> str:
    admin = can(req, "admin")
    out = []
    for r in rows:
        undo = ""
        if admin and not compact:
            undo = ui.action_button(req, "/geography/rollback", "Restore previous", icon_name="refresh",
                                    fields={"history_id": str(r["history_id"]), "site_id": r["site_id"]},
                                    confirm="Restore the center and radius from before this change? Distribution is "
                                            "recalculated and the restore is recorded as a new change.")
        out.append([ui.fmt_time(r["changed_at"]), h(r["domain"]),
                    ui.badge(r["action"], "warn" if r["action"] == "rollback" else "info"),
                    f'<span class="mono small">{r["old_latitude"]:.4f}, {r["old_longitude"]:.4f} · '
                    f'{r["old_radius_km"]:g} km → {r["new_latitude"]:.4f}, {r["new_longitude"]:.4f} · '
                    f'{r["new_radius_km"]:g} km</span>',
                    f'{r["linked_before"]} → {r["linked_after"]} <span class="small muted">(+{r["entered"]} / '
                    f'−{r["left_count"]})</span>', h(r["actor"]), h(r["result"]), undo])
    return ui.table(["When", "Site", "Action", "Change", "Events", "By", "Result", ""], out,
                    empty_text="No geographic changes yet")


def _preview_panel(p: dict) -> str:
    def events(items: list[dict]) -> str:
        return "".join(f'<li>{h(e["title"])} <span class="small muted">{h((e["start"] or "")[:10])} · '
                       f'{e["distance_km"]} km</span></li>' for e in items) or '<li class="muted">none</li>'
    overlaps = ", ".join(f'{o["domain"]} ({o["area_km2"]:g} km²)' for o in p["overlaps_after"]) or "none"
    return (f'<div class="geo-preview" data-geo-preview>'
            + ui.kv([("Change", f'{p["current"]["radius_km"]:g} km → <strong>{p["proposed"]["radius_km"]:g} km</strong>'
                      f' · center {p["proposed"]["lat"]:.5f}, {p["proposed"]["lon"]:.5f}'),
                     ("Linked events", f'{p["linked_before"]} → <strong>{p["linked_after"]}</strong>'),
                     ("Entering", f'<strong>{p["entering"]}</strong>'), ("Leaving", f'<strong>{p["leaving"]}</strong>'),
                     ("Venues entering / leaving", f'{len(p["venues_entering"])} / {len(p["venues_leaving"])}'),
                     ("Overlap after the change", h(overlaps))])
            + ("" if p["active"] else '<p class="small muted">The site is inactive: it receives no events until it '
                                      "is activated.</p>")
            + f'<div class="grid cols-2"><div><h3 class="section-title">Events entering</h3><ul class="list small">'
              f'{events(p["entering_events"])}</ul></div><div><h3 class="section-title">Events leaving</h3>'
              f'<ul class="list small">{events(p["leaving_events"])}</ul></div></div>'
            + '<p class="small muted">Events always stay in the central database; only this site\'s links change. '
              "Other sites are not changed.</p></div>")


def geography_page(req: Request) -> Response:
    conn = _conn(req)
    data = geography.map_data(conn)
    selected = req.arg("site") or None
    site = next((s for s in data["sites"] if s["id"] == selected), None)
    tiles = _tiles(req)
    payload = {"sites": data["sites"], "events": data["events"], "venues": data["venues"], "selected": selected,
               "tiles": tiles, "basemap": geography.basemap(),
               "editable": bool(site and can(req, "admin") and site["kind"] == "radius")}
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    legend = ('<div class="legend small geo-legend"><span><i class="geo-key area"></i>coverage area</span>'
              '<span><i class="geo-key event"></i>event</span><span><i class="geo-key multi"></i>event on several sites'
              '</span><span><i class="geo-key uncovered"></i>not covered by any active site</span>'
              '<span><i class="geo-key venue"></i>venue</span></div>')
    basemap = (f'<p class="small muted">Base map: {h(tiles["attribution"] or tiles["url"].split("/")[2])}</p>' if tiles
               else '<p class="small muted">Kort over Danmark: Natural Earth (public domain), indbygget og uden '
                    "eksterne kald. Byer er omtrentlige centre. Positioner, afstande og områder er præcise (Web "
                    "Mercator, geodætiske cirkler). Scroll for at zoome, træk for at flytte.</p>")
    map_html = (f'<div class="geo-map" data-geomap>{static_map(data, selected)}</div>'
                f'<script type="application/json" id="geo-data">{blob}</script>{legend}{basemap}')
    panel = ""
    if site:
        rows = geography.history(conn, site["id"], 10)
        editor = ""
        if payload["editable"]:
            p_lat = req.arg("lat") or f'{site["lat"]:.6f}'
            p_lon = req.arg("lon") or f'{site["lon"]:.6f}'
            p_rad = req.arg("radius_km") or f'{site["radius_km"]:g}'
            editor = (f'<form method="get" action="/geography/preview" class="geo-edit" data-geo-edit>'
                      f'<input type="hidden" name="site" value="{h(site["id"])}">'
                      + '<div class="form-grid">' + ui.field("lat", "Center latitude", p_lat, required=True)
                      + ui.field("lon", "Center longitude", p_lon, required=True) + "</div>"
                      + ui.field("radius_km", "Radius (km)", p_rad, kind="number", required=True,
                                 attrs='min="1" max="1000" step="0.5"')
                      + f'<input type="range" min="1" max="200" step="0.5" value="{h(p_rad)}" data-radius-slider '
                        f'aria-label="Radius slider">'
                      + '<p class="small muted">Drag the center or the white handle on the map, type values, or use '
                        "the slider. Nothing is saved until you confirm.</p>"
                      + ui.button("Preview consequences", icon_name="eye") + "</form>")
        elif site and site["kind"] != "radius":
            editor = '<p class="small muted">Polygon coverage is shown but edited through configuration revisions.</p>'
        panel = ui.card(f'{site["name"] or site["domain"]}', ui.kv([
            ("Domain", h(site["domain"])), ("City", h(site["city"] or "—")),
            ("Status", ui.badge("active" if site["active"] else "inactive")),
            ("Center", f'<span class="mono">{site["lat"]:.5f}, {site["lon"]:.5f}</span>'),
            ("Radius", f'{site["radius_km"]:g} km'), ("Linked events", ui.num(site["events"])),
            ("Version", f'v{site["version"]}')]) + editor
            + f'<p><a href="/sites/{h(site["id"])}">Site settings</a> · <a href="/geography">Close</a></p>',
            sub="selected site") + '<div class="section-gap">' + ui.card(
            "History", _history_table(rows, req), flush=True) + "</div>"
    else:
        panel = ui.card("Sites", "".join(
            f'<a class="geo-site-link" href="/geography?site={h(s["id"])}">{swatch(s["color"])}'
            f'{h(s["name"] or s["domain"])} <span class="small muted">'
            f'{s["radius_km"]:g} km · {s["events"]} events</span></a>' for s in data["sites"])
            or ui.empty("No sites"), sub="select a site on the map or here")
    over = geography.overlaps(conn)
    overlap_table = ui.table(["Sites", ("Distance", "right"), ("Overlap area", "right"), "Share of each",
                              ("Shared events", "right"), "Examples"], (
        [f'{h(o["a"])} ↔ {h(o["b"])}', f'{o["distance_km"]:g} km',
         "—" if o["area_km2"] is None else f'{o["area_km2"]:g} km²',
         "—" if o["area_km2"] is None else f'{o["share_of_a"]:g} % / {o["share_of_b"]:g} %', ui.num(o["shared_events"]),
         f'<span class="small">{h("; ".join(o["examples"]))}</span>'] for o in over),
        empty_text="No overlapping active sites")
    report = geography.coverage_report(conn)
    cover = ui.table(["Site", "Coverage", ("Area", "right"), ("Events", "right"), ("Venues", "right")], (
        [ui.link(f"/geography?site={r['site_id']}", r["name"] or r["domain"]),
         f'{r["radius_km"]:g} km' if r["kind"] == "radius" else "polygon",
         "—" if r["area_km2"] is None else f'{r["area_km2"]:,.0f} km²'.replace(",", " "), ui.num(r["events"]),
         ui.num(r["venues"])] for r in report["sites"]))
    gaps = ui.kv([("Events with coordinates", ui.num(report["events_with_coordinates"])),
                  ("Events without coordinates", ui.num(report["events_without_coordinates"])),
                  ("Events outside every active site", ui.num(len(report["events_uncovered"]))),
                  ("Events on several sites", ui.num(report["events_multi_site"])),
                  ("Venues outside every active site", ui.num(len(report["venues_uncovered"])))])
    body = (ui.page_head("Geographic dashboard", eyebrow="PLATFORM",
                         text="All sites on one map: coverage areas, overlaps, events, venues and gaps. Select a site "
                              "to change its center or radius with a preview of the consequences.")
            + '<div class="geo-layout"><div class="geo-main">' + ui.card("Map", map_html, flush=True)
            + f'</div><div class="geo-side">{panel}</div></div>'
            + '<div class="grid cols-2 section-gap">' + ui.card("Overlap analysis", overlap_table, flush=True,
                                                                  sub="circle overlap areas are exact to under 1 %")
            + ui.card("Coverage gaps", gaps) + "</div>"
            + '<div class="section-gap">' + ui.card("Coverage report", cover, flush=True) + "</div>")
    return render(req, "Geographic dashboard", body, (("Sites", "/sites"), ("Geography", "")))


def _preview_args(req: Request) -> tuple[str, float, float, float]:
    return (req.arg("site"), _number(req.arg("lat"), "latitude"), _number(req.arg("lon"), "longitude"),
            _number(req.arg("radius_km"), "radius"))


def geography_preview(req: Request) -> Response:
    try:
        site_id, lat, lon, radius = _preview_args(req)
        p = geography.preview(_conn(req), site_id, lat, lon, radius)
    except ValueError as exc:
        return Response.redirect(f"/geography?site={req.arg('site')}", error=str(exc))
    confirm = ""
    if can(req, "admin") and not p["unchanged"]:
        confirm = ui.post_form(
            req, "/geography/apply",
            "".join(f'<input type="hidden" name="{k}" value="{h(v)}">' for k, v in (
                ("site_id", p["site_id"]), ("lat", p["proposed"]["lat"]), ("lon", p["proposed"]["lon"]),
                ("radius_km", p["proposed"]["radius_km"]), ("expected_version", p["version"])))
            + ui.field("note", "Note (optional)", placeholder="Why the coverage changes")
            + '<div class="row">' + ui.button("Save change", kind="primary", icon_name="check")
            + f'<a class="btn ghost" href="/geography?site={h(p["site_id"])}">Cancel</a></div>', cls="",
            confirm=f'Save the new coverage for {p["domain"]}? {p["entering"]} event(s) enter and {p["leaving"]} '
                    "leave this site.")
    body = (ui.page_head(f'Preview · {p["domain"]}', eyebrow="GEOGRAPHIC CHANGE",
                         text="Nothing has been saved. Review the consequences, then save or cancel.")
            + ui.card("Consequences", _preview_panel(p) + (confirm or (
                '<p class="muted">No change.</p>' if p["unchanged"] else '<p class="muted">Only administrators can '
                                                                        "save.</p>"))))
    return render(req, "Geographic preview", body, (("Geography", "/geography"), ("Preview", "")))


def geography_api_preview(req: Request) -> Response:
    try:
        site_id, lat, lon, radius = _preview_args(req)
        p = geography.preview(_conn(req), site_id, lat, lon, radius)
    except ValueError as exc:
        return Response.json({"error": str(exc)}, 400)
    return Response.json({k: p[k] for k in ("linked_before", "linked_after", "entering", "leaving", "staying",
                                             "outline", "unchanged", "version")}
                         | {"venues_entering": len(p["venues_entering"]), "venues_leaving": len(p["venues_leaving"]),
                            "overlaps_after": p["overlaps_after"]})


def geography_apply(req: Request) -> Response:
    site_id = req.field("site_id")

    def run() -> str:
        try:
            version = int(req.field("expected_version"))
        except ValueError:
            raise ServiceError("missing preview version") from None
        r = geography.apply(_conn(req), site_id, _number(req.field("lat"), "latitude"),
                            _number(req.field("lon"), "longitude"), _number(req.field("radius_km"), "radius"),
                            expected_version=version, actor=actor(req), note=req.field("note", limit=500),
                            clock=cc(req).clock)
        return (f"Coverage saved (v{r['version']}): {r['entered']} event(s) entered, {r['left']} left; "
                f"{r['linked_after']} linked")
    return act(f"/geography?site={site_id}", run)


def geography_rollback(req: Request) -> Response:
    site_id = req.field("site_id")

    def run() -> str:
        try:
            history_id = int(req.field("history_id"))
        except ValueError:
            raise ServiceError("unknown history entry") from None
        r = geography.rollback(_conn(req), history_id, actor=actor(req), clock=cc(req).clock)
        return f"Previous coverage restored (v{r['version']}): {r['linked_after']} events linked"
    return act(f"/geography?site={site_id}", run)


# -- configuration ---------------------------------------------------------------------------------------------------

def _scopes(conn) -> list[tuple[str, str]]:
    out = [("global", "Global (all sites)")]
    out += [(f"group:{g['group_id']}", f"Group: {g['name']}") for g in sc.groups(conn)]
    out += [(f"site:{s.site_id}", f"Site: {s.name or s.domain}") for s in SiteRegistry(conn).list()]
    return out


def _scope_label(conn, scope: str) -> str:
    return dict(_scopes(conn)).get(scope, scope)


def _draft_form(req: Request, conn, kind: str, scope: str) -> str:
    store = sc.ConfigStore(conn)
    row = store.active(scope, kind)
    current = json.loads(row["data_json"]) if row else {}
    hidden = f'<input type="hidden" name="kind" value="{h(kind)}"><input type="hidden" name="scope" value="{h(scope)}">'
    if kind == "features":
        inner = "".join(ui.select(f"f_{key}", label + (f" (needs approval: {req_})" if req_ else ""),
                                  [("inherit", "Inherit"), ("on", "On"), ("off", "Off")] if not req_ else
                                  [("inherit", "Inherit"), ("off", "Off")],
                                  {True: "on", False: "off"}.get(current.get(key), "inherit"), blank=None)
                        for key, (label, _, req_) in sc.FEATURES.items())
    elif kind == "settings":
        inner = ""
        for key, (label, _, kind_, rule) in sc.SETTINGS.items():
            value = current.get(key, "")
            if kind_ == "enum":
                inner += ui.select(f"s_{key}", label, [(v, v) for v in rule], str(value), blank="Inherit")
            else:
                inner += ui.field(f"s_{key}", label, value, kind="number" if kind_ == "int" else "text",
                                  help_text="empty = inherit" + (f"; {rule[0]}-{rule[1]}" if kind_ == "int" else ""))
    elif kind == "brand":
        base = sc.ConfigStore(conn)
        sites = base.sites_for_scope(scope)
        start = base.effective(sites[0], "brand")["data"] if sites else sc.defaults("brand")
        brand = sc._merge(start, current)
        inner = ('<div class="form-grid">' + ui.field("b_name", "Brand name", brand["name"], required=True)
                 + ui.field("b_logo_text", "Logo text", brand["logo_text"], required=True)
                 + ui.field("b_logo_url", "Logo address (optional)", brand["logo_url"],
                            help_text="/path on the site or https://") + "</div><div class=\"form-grid\">"
                 + "".join(ui.field(f"c_{k}", f"Colour: {k}", brand["colors"][k], kind="color") for k in ds.COLOR_KEYS)
                 + "</div>" + '<div class="form-grid">'
                 + ui.select("t_body", "Body font", [(k, k) for k in ds.FONT_STACKS], brand["typography"]["body"],
                             blank=None)
                 + ui.select("t_heading", "Heading font", [(k, k) for k in ds.FONT_STACKS],
                             brand["typography"]["heading"], blank=None)
                 + ui.field("t_scale", "Type scale", brand["typography"]["scale"], kind="number",
                            attrs='min="0.85" max="1.25" step="0.05"')
                 + ui.select("b_image_style", "Image style", [(k, k) for k in ds.IMAGE_STYLES], brand["image_style"],
                             blank=None)
                 + ui.select("b_variant", "Layout variant", [(k, k) for k in ds.VARIANTS], brand["variant"],
                             blank=None)
                 + "".join(ui.select(f"l_{key}", f"{key.title()} style", [(v, v) for v in options],
                                     brand.get("layout", {}).get(key, options[0]), blank=None)
                           for key, options in ds.LAYOUT.items()) + "</div>"
                 # Only this scope's own token overrides, so saving never turns inherited values into overrides.
                 + ui.field("b_tokens", "Design tokens (editorial design 2.0, JSON)",
                            json.dumps(current.get("tokens"), indent=1, sort_keys=True)
                            if current.get("tokens") else "", kind="textarea",
                            help_text="Overrides of this scope only; empty = inherit. Allowed: "
                                      + ", ".join(dt.OVERRIDABLE),
                            placeholder='{"color.accent": "#a44c3f"}'))
    else:
        inner = ui.select("d_version", "Design version", [(v, f"{v} ({d['status']})") for v, d in
                                                           ds.DESIGN_VERSIONS.items()
                                                           if d["status"] in ds.SELECTABLE_STATUSES],
                          current.get("version", ""), blank="Inherit" if scope != "global" else None)
    return ui.post_form(req, "/platform/config/draft", hidden + inner
                        + ui.field("note", "Why this change", required=True)
                        + ui.button("Save as draft and validate", kind="primary", icon_name="check"), cls="")


def _form_data(req: Request, kind: str) -> dict:
    if kind == "features":
        out = {}
        for key in sc.FEATURES:
            value = req.field(f"f_{key}", "inherit")
            if value in ("on", "off"):
                out[key] = value == "on"
        return out
    if kind == "settings":
        out = {}
        for key, (label, _, kind_, _) in sc.SETTINGS.items():
            raw = req.field(f"s_{key}").strip()
            if raw == "":
                continue
            if kind_ == "int":
                try:
                    out[key] = int(raw)
                except ValueError:
                    raise ServiceError(f"{label} must be a whole number") from None
            else:
                out[key] = raw
        return out
    if kind == "brand":
        try:
            scale = float(req.field("t_scale", "1").replace(",", "."))
        except ValueError:
            raise ServiceError("type scale must be a number") from None
        raw_tokens = req.field("b_tokens").strip()
        try:
            tokens = json.loads(raw_tokens) if raw_tokens else None
        except ValueError:
            raise ServiceError("design tokens must be valid JSON") from None
        if tokens is not None and not isinstance(tokens, dict):
            raise ServiceError("design tokens must be a JSON object of token names and values")
        return {"name": req.field("b_name").strip(), "logo_text": req.field("b_logo_text").strip(),
                "logo_url": req.field("b_logo_url").strip(),
                "colors": {k: req.field(f"c_{k}").strip().lower() for k in ds.COLOR_KEYS},
                "typography": {"body": req.field("t_body"), "heading": req.field("t_heading"), "scale": scale},
                "image_style": req.field("b_image_style"), "variant": req.field("b_variant"),
                **({"layout": {k: req.field(f"l_{k}") for k in ds.LAYOUT if req.field(f"l_{k}")}}
                   if any(req.field(f"l_{k}") for k in ds.LAYOUT) else {}),
                **({"tokens": tokens} if tokens else {})}
    version = req.field("d_version")
    return {"version": version} if version else {}


def config_page(req: Request) -> Response:
    conn = _conn(req)
    store = sc.ConfigStore(conn)
    tab = req.arg("tab", "features")
    if tab not in (*sc.KINDS, "groups", "revisions"):
        tab = "features"
    scope = req.arg("scope", "global")
    if not store.scope_exists(scope):
        scope = "global"
    sites = SiteRegistry(conn).list()
    tabs = ui.tabs([(label, f"/platform/config?tab={key}&scope={scope}", tab == key) for key, label in (
        ("features", "Feature flags"), ("settings", "Local settings"), ("brand", "Brand profiles"),
        ("design", "Design versions"), ("groups", "Site groups"), ("revisions", "Version history"))])
    admin = can(req, "admin")
    content = ""
    if tab in sc.KINDS:
        eff = {s.site_id: store.effective(s.site_id, tab) for s in sites}
        keys = list(sc.FEATURES) if tab == "features" else list(sc.SETTINGS) if tab == "settings" else (
            ["name", "logo_text", *(f"colors.{k}" for k in ds.COLOR_KEYS), "typography.body", "typography.heading",
             "typography.scale", "variant",
             *(f"tokens.{n}" for n in dt.OVERRIDABLE if any(f"tokens.{n}" in eff[s.site_id]["sources"]
                                                             for s in sites))]
            if tab == "brand" else ["version"])
        matrix = ui.table(["Key", *[s.name or s.domain for s in sites]], (
            [h(sc.FEATURES[k][0] if tab == "features" else k)]
            + [_cell(sc._flatten(eff[s.site_id]["data"]).get(k), eff[s.site_id]["sources"].get(k, "default"))
               for s in sites] for k in keys), empty_text="No sites")
        explain = {"features": "Global defaults apply everywhere; groups and sites override explicitly. Features that "
                               "need a third-party service or personal data stay off until you approve them.",
                   "settings": "Local settings per site; empty means inherited.",
                   "brand": "Each site's brand only affects that site. Shared components read brand tokens.",
                   "design": "Shared component versions. Move one site or group to a preview version first, then the "
                             "global default (staged rollout)."}[tab]
        versions = ""
        if tab == "design":
            versions = ui.table(["Version", "Status", "Components", "Notes"], (
                [h(v), ui.badge(d["status"], "ok" if d["status"] == "stable" else "warn"),
                 f'<span class="small">{h(", ".join(f"{k} {x}" for k, x in d["components"].items()))}</span>',
                 f'<span class="small">{h(d["notes"])}</span>'] for v, d in ds.DESIGN_VERSIONS.items()))
            versions = '<div class="section-gap">' + ui.card("Design system versions", versions, flush=True) + "</div>"
        scope_picker = ('<form method="get" class="filters" action="/platform/config">'
                        f'<input type="hidden" name="tab" value="{h(tab)}">'
                        + ui.select("scope", "Change scope", _scopes(conn), scope, autosubmit=True, blank=None)
                        + "</form>")
        active = store.active(scope, tab)
        editor = ui.card(f"New {tab} revision · {_scope_label(conn, scope)}",
                         scope_picker + (_draft_form(req, conn, tab, scope) if admin else
                                         '<p class="muted">Only administrators can change configuration.</p>'),
                         sub=f"active: v{active['version']}" if active else "no override yet (inherits)")
        content = (f'<p class="small muted">{h(explain)}</p>' + ui.card("Effective configuration", matrix, flush=True,
                                                                         sub="value · where it is set")
                   + versions + '<div class="section-gap">' + editor + "</div>")
    elif tab == "groups":
        groups = sc.groups(conn)
        table = ui.table(["Group", "Priority", "Sites", "Description"], (
            [f'<code>{h(g["group_id"])}</code> {h(g["name"])}', h(g["priority"]), h(", ".join(g["sites"]) or "—"),
             h(g["description"])] for g in groups), empty_text="No groups yet")
        forms = ""
        if admin:
            forms = (ui.card("Create a group", ui.post_form(
                req, "/platform/groups/create", '<div class="form-grid">'
                + ui.field("group_id", "Id", required=True, placeholder="jylland")
                + ui.field("name", "Name", required=True, placeholder="Jylland")
                + ui.field("priority", "Priority", "100", kind="number", help_text="lower applies first") + "</div>"
                + ui.field("description", "Description") + ui.button("Create group", icon_name="plus"), cls=""))
                + ui.card("Membership", ui.post_form(
                    req, "/platform/groups/assign",
                    ui.select("group_id", "Group", [(g["group_id"], g["name"]) for g in groups], blank=None)
                    + ui.select("site_id", "Site", [(s.site_id, s.name or s.domain) for s in sites], blank=None)
                    + ui.select("member", "Action", [("1", "Add to group"), ("0", "Remove from group")], blank=None)
                    + ui.button("Apply", icon_name="check"), cls="")))
        content = ui.card("Site groups", table, flush=True) + (f'<div class="grid cols-2 section-gap">{forms}</div>'
                                                               if forms else "")
    else:
        content = ui.card("Version history", _revisions_table(conn, store.history()), flush=True)
    body = (ui.page_head("Site configuration", eyebrow="PLATFORM",
                         text="Global defaults, group and site overrides for features, settings, brands and design "
                              "versions. Every change is a validated, previewed revision that can be rolled back.")
            + tabs + content)
    return render(req, "Site configuration", body, (("Sites", "/sites"), ("Configuration", "")))


def _cell(value, source: str) -> str:
    if isinstance(value, bool):
        shown = ui.badge("on" if value else "off", "ok" if value else "")
    elif isinstance(value, str) and value.startswith("#") and len(value) == 7:
        shown = f'{swatch(value)}<span class="mono small">{h(value)}</span>'
    else:
        shown = f'<span class="small">{h(value if value not in (None, "") else "—")}</span>'
    origin = "default" if source == "default" else source.split(":")[0]
    return f'{shown}<div class="small muted">{h(origin)}</div>'


def _revisions_table(conn, rows: list[dict]) -> str:
    return ui.table(["Revision", "Scope", "Kind", "Status", "Note", "Created", "Activated"], (
        [ui.link(f"/platform/config/revisions/{r['revision_id']}", f"#{r['revision_id']} v{r['version']}"),
         h(_scope_label(conn, r["scope"])), h(r["kind"]),
         ui.badge(r["status"], {"active": "ok", "draft": "info", "superseded": "", "discarded": ""}[r["status"]]),
         f'<span class="small">{h(r["note"])}</span>', f'{ui.fmt_time(r["created_at"])} {h(r["created_by"])}',
         f'{ui.fmt_time(r["activated_at"])} {h(r["activated_by"] or "")}'] for r in rows),
        empty_text="No configuration revisions yet")


def _short(value) -> str:
    """Impact values: lists (legal sections, footer links) as a count, long text shortened; the full data is in the
    Data card and the per-site preview."""
    if value is None:
        return ""
    if isinstance(value, list):
        return f"[{len(value)} item{'s' if len(value) != 1 else ''}]"
    text = str(value)
    return text if len(text) <= 80 else text[:77] + "…"


def revision_detail(req: Request) -> Response:
    conn = _conn(req)
    store = sc.ConfigStore(conn)
    try:
        row = store.revision(int(req.params["revision_id"]))
    except (ValueError, sc.ConfigError):
        raise HTTPError(404) from None
    data = json.loads(row["data_json"])
    problems = store.validate(row["scope"], row["kind"], data) if row["status"] == "draft" else json.loads(
        row["validation_json"])
    impact = store.impact(row["scope"], row["kind"], data) if row["status"] == "draft" else []
    errors = [p for p in problems if p["level"] == "error"]
    checks = "".join(f'<li>{ui.badge(p["level"], "bad" if p["level"] == "error" else "warn")} {h(p["message"])}</li>'
                     for p in problems) or '<li>' + ui.badge("valid", "ok") + " all affected sites validate</li>"
    impact_table = ui.table(["Site", "Changes"], (
        [h(i["domain"]), "<br>".join(f'<span class="mono small">{h(k)}: {h(_short(i["before"][k]))} → '
                                     f'{h(_short(i["after"][k]))}</span>' for k in i["changed"])
         or '<span class="muted">no change</span>']
        for i in impact), empty_text="No affected sites") if row["status"] == "draft" else ""
    actions = ""
    rid = row["revision_id"]
    needs_approval = row["kind"] in sm.APPROVAL_KINDS
    approved = store.approved(row) if needs_approval else True
    if can(req, "admin"):
        if row["status"] == "draft":
            actions = (ui.action_button(req, f"/platform/config/revisions/{rid}/activate", "Activate", kind="primary",
                                        icon_name="check", small=False, allowed=not errors and approved,
                                        confirm="Activate this revision for every affected site listed?")
                       + ui.action_button(req, f"/platform/config/revisions/{rid}/discard", "Discard", kind="ghost",
                                          small=False))
        elif row["status"] == "superseded":
            actions = ui.action_button(req, f"/platform/config/revisions/{rid}/rollback", "Restore this version",
                                       icon_name="refresh", small=False,
                                       confirm="Create a copy of this earlier revision?" if needs_approval else
                                       "Activate a copy of this earlier revision?")
    extra = _approval_card(req, store, row, errors) if needs_approval else ""
    if row["status"] == "draft" and row["kind"] in ("legal", "files", "ads", "settings"):
        extra += '<div class="section-gap">' + _draft_preview(req, store, row, data) + "</div>"
    label = sm.KIND_LABELS.get(row["kind"], row["kind"])
    body = (ui.page_head(f'Revision #{rid} · {label} v{row["version"]}', eyebrow="CONFIGURATION",
                         text=f'{h(_scope_label(conn, row["scope"]))} · {ui.badge(row["status"])}', actions=actions)
            + '<div class="grid cols-2">' + ui.card("Data", f'<pre class="mono small">{h(json.dumps(data, indent=2))}'
                                                            "</pre>")
            + ui.card("Validation", f'<ul class="list small">{checks}</ul>' + ui.kv([
                ("Note", h(row["note"])), ("Created", f'{ui.fmt_time(row["created_at"])} by {h(row["created_by"])}'),
                ("Activated", f'{ui.fmt_time(row["activated_at"])} {h(row["activated_by"] or "")}')])) + "</div>"
            + ('<div class="section-gap">' + ui.card("Impact preview", impact_table, flush=True,
                                                      sub="effective values per affected site") + "</div>"
               if impact_table else "") + extra)
    return render(req, "Revision", body, (("Configuration", "/platform/config?tab=revisions"), (f"#{rid}", "")))


def _approval_card(req: Request, store: sc.ConfigStore, row, errors: list) -> str:
    """Site Management kinds: who approved this exact data, or the approval form (admin, valid drafts only)."""
    approval = store.approval(row["revision_id"])
    if approval and approval["data_sha256"] == store.data_digest(row):
        body = ui.kv([("State", ui.badge("approved", "ok")),
                      ("Approved", f'{ui.fmt_time(approval["approved_at"])} by {h(approval["approved_by"])}'),
                      ("Statement", f'<span class="small">{h(approval["statement"])}</span>'),
                      ("Bound to", f'<span class="mono small">data sha256 {h(approval["data_sha256"][:16])}…</span>')])
    elif row["status"] != "draft":
        body = f'<p class="small muted">{h(row["status"])} revision; approvals apply to drafts only.</p>'
    elif errors:
        body = ('<p class="small">' + ui.badge("blocked", "bad") + " Fix the validation errors first; a draft with "
                "errors cannot be approved.</p>")
    elif can(req, "admin"):
        body = ui.post_form(req, f"/platform/config/revisions/{row['revision_id']}/approve",
                            f'<p class="small">{h(sm.APPROVAL_STATEMENT)}</p><div class="field"><label>'
                            '<input type="checkbox" name="confirm" value="yes" required> I have reviewed the final '
                            "content and the affected sites</label></div>"
                            + ui.button("Approve this draft", kind="primary", icon_name="check")
                            + '<p class="small muted">Approval never activates anything. Activation is a separate '
                              "step.</p>", cls="")
    else:
        body = '<p class="small muted">Waiting for an administrator to approve.</p>'
    return '<div class="section-gap">' + ui.card("Approval", body, sub="required before activation") + "</div>"


def _draft_preview(req: Request, store: sc.ConfigStore, row, data: dict) -> str:
    """What every affected site would show with this draft: legal pages (with links to the full preview) and the
    generated public files."""
    from ..public.seo import base_url
    from ..site_management import advertising, legal, public_files, seo as seo_config
    replace = {(row["scope"], row["kind"]): data}
    today = cc(req).clock().astimezone().date()
    rows = []
    for site_id in store.sites_for_scope(row["scope"]):
        site = SiteRegistry(_conn(req)).get(site_id)
        eff = {k: store.effective(site_id, k, replace=replace)["data"] for k in ("legal", "settings", "ads", "files", "seo")}
        if row["kind"] in ("legal", "settings", "ads"):
            docs = [legal.document(p, eff["legal"], site=site, settings=eff["settings"], ads=eff["ads"])
                    for p in legal.PAGES]
            pages = " ".join(
                ui.link(f"/management/legal/preview?site={site_id}&page={d['page']}&revision={row['revision_id']}",
                        legal.PAGE_LABELS[d["page"]]) + " " + (ui.badge("complete", "ok") if not d["problems"]
                                                               else ui.badge("withheld", "bad"))
                for d in docs if d["enabled"]) or '<span class="muted small">no legal page enabled</span>'
            rows.append([h(site.name or site.domain), pages])
        if row["kind"] in ("files", "ads"):
            records, left_out = advertising.ads_txt_records(eff["ads"])
            files = {"robots.txt": public_files.robots_txt(base_url(seo_config.canonical_domain(eff["seo"], site)),
                                                           indexable=False, rules=(eff["files"].get("robots") or {})
                                                           .get("rules")),
                     "ads.txt": public_files.ads_txt(site.domain, records, eff["files"]),
                     "security.txt": public_files.security_txt(base_url(site.domain), eff["files"], today=today)}
            shown = "".join(f'<div class="small"><strong>{h(name)}</strong></div>'
                            + (f'<pre class="mono small">{h(text)}</pre>' if text else
                               '<div class="small muted">not served</div>') for name, text in files.items())
            shown += "".join(f'<div class="small">{ui.badge("left out", "warn")} {h(p)}</div>' for p in left_out)
            rows.append([h(site.name or site.domain), shown])
    return ui.card("Preview per affected site", ui.table(["Site", "With this draft"], rows, empty_text="No sites"),
                   flush=True, sub="robots.txt shown as served while Shadow Mode is on" if row["kind"] in
                   ("files", "ads") else "final pages per site")


def config_draft(req: Request) -> Response:
    kind, scope = req.field("kind"), req.field("scope")
    if kind not in sc.KINDS:
        return Response.redirect("/platform/config", error="unknown configuration kind")
    back = f"/platform/config?tab={kind}&scope={scope}"
    try:
        data = _form_data(req, kind)
        note = req.field("note", limit=500)
        if not note.strip():
            raise ServiceError("a note is required")
        store = sc.ConfigStore(_conn(req), cc(req).clock)
        current = store.active(scope, kind) if store.scope_exists(scope) else None
        if kind == "brand" and current and "identity" in json.loads(current["data_json"]):
            # the brand form has no identity fields: keep this scope's Brand & Identity values
            data["identity"] = json.loads(current["data_json"])["identity"]
        rid = store.draft(scope, kind, data, actor=actor(req), note=note)
    except ValueError as exc:
        return Response.redirect(back, error=str(exc))
    return Response.redirect(f"/platform/config/revisions/{rid}",
                             notice="Draft saved; review validation and impact, then activate")


def revision_action(req: Request) -> Response:
    rid_raw, action = req.params["revision_id"], req.params["action"]
    try:
        rid = int(rid_raw)
    except ValueError:
        raise HTTPError(404) from None
    store = sc.ConfigStore(_conn(req), cc(req).clock)

    def run() -> str:
        if action == "activate":
            result = store.activate(rid, actor=actor(req))
            changed = [i["domain"] for i in result["impact"] if i["changed"]]
            return f"Revision #{rid} active; changed sites: {', '.join(changed) or 'none'}"
        if action == "discard":
            store.discard(rid, actor=actor(req))
            return f"Draft #{rid} discarded"
        if action == "rollback":
            result = store.rollback(rid, actor=actor(req))
            if not result.get("activated", True):
                return (f"Revision #{rid} copied to draft #{result['revision_id']}; approve and activate it to "
                        "restore")
            return f"Revision #{rid} restored as #{result['revision_id']}"
        if action == "approve":
            if req.field("confirm") != "yes":
                raise ServiceError("confirm that you reviewed the final content and the affected sites")
            store.approve(rid, actor=actor(req))
            return f"Draft #{rid} approved; it is not active until an administrator activates it"
        raise ServiceError("unknown action")
    return act(f"/platform/config/revisions/{rid}", run)


def groups_post(req: Request) -> Response:
    action = req.params["action"]
    conn = _conn(req)

    def run() -> str:
        if action == "create":
            try:
                priority = int(req.field("priority") or 100)
            except ValueError:
                raise ServiceError("priority must be a whole number") from None
            sc.create_group(conn, req.field("group_id").strip(), req.field("name"), actor=actor(req),
                            priority=priority, description=req.field("description", limit=300), clock=cc(req).clock)
            return "Group created"
        if action == "assign":
            sc.set_membership(conn, req.field("group_id"), req.field("site_id"), req.field("member") == "1",
                              actor=actor(req), clock=cc(req).clock)
            return "Membership updated"
        raise ServiceError("unknown action")
    return act("/platform/config?tab=groups", run)
