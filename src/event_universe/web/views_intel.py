"""Overview and event intelligence pages."""
from __future__ import annotations

import json
import math

from . import ui
from .base import act, actor, can, cc, filters, found, render
from .http import Request, Response
from .services import REVIEWABLE_FIELDS
from .ui import h
from .views_readiness import readiness_section

VERIFICATION_OPTIONS = [("verified", "Verified"), ("partially_verified", "Partially verified"),
                        ("unverified", "Unverified"), ("conflict", "Conflict"), ("none", "Not researched")]
QUALITY_OPTIONS = [("verified", "Manually verified"), ("official", "Official (DAR), unverified"),
                   ("approximate", "Approximate"), ("disputed", "Disputed"), ("missing", "No coordinates")]


# -- dashboard ---------------------------------------------------------------------------------------------------

def dashboard(req: Request) -> Response:
    s = cc(req)
    m = s.metrics()
    charts = s.charts()
    health = s.health()
    now = s.clock()
    hour = now.astimezone().hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    review_btn = (f'<a class="btn primary" href="/review">{ui.icon("review")}Review queue · {m["pending_reviews"]}</a>'
                  if m["pending_reviews"] else "")
    head = ui.page_head(f"{greeting}, {req.user.display_name.split()[0]}",
                        eyebrow=f"OVERVIEW · {now.astimezone().strftime('%A %d %B %Y').upper()}",
                        text="The live state of the event intelligence platform. Every figure on this page is "
                             "computed from the operational database when the page loads.",
                        actions=review_btn + f'<a class="btn" href="/events?when=upcoming">{ui.icon("events")}'
                                             "Upcoming events</a>")
    ef = s.editorial_figures()
    metrics = "".join([
        ui.metric("Total events", m["total_events"], "events", href="/events",
                  hint=f'{m["upcoming_events"]} upcoming', cls="accent"),
        ui.metric("Verified events", m["verified_events"], "quality", href="/research?verification=verified",
                  hint="confirmed on an official page"),
        ui.metric("Discovered today", m["discovered_today"], "spark", href="/events?sort=-created",
                  hint=f'{m["updated_today"]} existing events updated today'),
        ui.metric("Active venues", m["active_venues"], "venue", href="/venues",
                  hint=f'{m["total_venues"]} venues · {m["unverified_venues"]} coordinates unverified'),
        ui.metric("Active scrapers", m["active_scrapers"], "source", href="/sources",
                  hint=f'{m["registered_sources"]} registered sources'),
        ui.metric("Active sites", m["active_sites"], "sites", href="/sites", hint=f'{m["sites"]} configured'),
        ui.metric("Article drafts", m["drafts"], "draft", href="/drafts",
                  hint=f'{ef["auto_approved"]} automatically approved · {ef["human_approved"]} by a person · '
                       f'{ef["held"]} held for human review · {ef["eligible"]} eligible for distribution'),
        ui.metric("Pending reviews", m["pending_reviews"], "review", href="/review",
                  cls="alert" if m["pending_reviews"] else "", hint="items that need a person"),
        ui.metric("Running agent tasks", m["running_tasks"], "agent", href="/tasks?status=running"),
        ui.metric("Failed agent tasks", m["failed_tasks"], "alert", href="/tasks?status=failed",
                  cls="alert" if m["failed_tasks"] else "", hint="retry or cancel on the task page"),
    ])
    sch = health["scheduler"]
    tiles = [
        ("Scheduler", "paused" if sch["paused"] else "healthy" if sch["healthy"] else "attention",
         "warn" if sch["paused"] else "ok" if sch["healthy"] else "bad",
         f'heartbeat {ui.ago(sch["heartbeat_at"], now)}'),
        ("Database", f'{health["database"]["size_mb"]} MB', "ok", f'schema {h(health["database"]["schema"])}'),
        ("Backups", f'{health["backups"]["count"]} on disk', "ok" if health["backups"]["count"] else "warn",
         f'latest {ui.ago(health["backups"]["latest"]["created"], now)}' if health["backups"]["latest"]
         else "none yet"),
        ("Agents", f'{health["agents"]["enabled"]} / {health["agents"]["total"]} enabled',
         "ok" if health["agents"]["schedule_enabled"] else "warn",
         f'next cycle {ui.ago(health["agents"]["next_cycle"], now)}' if health["agents"]["schedule_enabled"]
         else "agent schedule paused"),
        ("AI provider", "inactive" if not health["provider"].get("available") else "available",
         "ok" if not health["provider"].get("available") else "warn", "deterministic agents only"),
        ("External actions", str(health["external_actions"]), "ok" if not health["external_actions"] else "bad",
         "Shadow mode: nothing leaves this machine" if health["shadow_mode"] else "Shadow mode is OFF"),
    ]
    tiles_html = '<div class="health">' + "".join(
        f'<div class="tile"><span class="state-dot {tone}"></span><div><div class="k">{h(k)}</div>'
        f'<div class="v">{h(v)}</div><div class="small muted">{sub}</div></div></div>' for k, v, tone, sub in tiles) + "</div>"
    discovered_total = sum(v for _, v in charts["discovered"])
    feed = ""
    for item in s.activity(14):
        tone = {"bad": "bad", "good": "good", "warn": "warn"}.get(item.get("tone", ""), "")
        feed += (f'<li><span class="ico {tone}">{ui.icon(item["icon"])}</span><div><a class="title" href="{h(item["href"])}">'
                 f'{h(item["label"])}</a><div class="detail">{h(item["detail"])}</div></div>{ui.ago(item["at"], now)}</li>')
    body = (head + f'<div class="grid metrics">{metrics}</div>'
            + readiness_section(s.readiness(), now)
            + '<div class="grid cols-3 section-gap">'
            + ui.card("Events discovered", ui.column_chart(charts["discovered"]), cls="span-2",
                      sub=f"first seen per day, last 30 days · {discovered_total} in total")
            + ui.card("System health", tiles_html, flush=True, actions='<a class="btn sm ghost" href="/health">Details</a>')
            + "</div>"
            + '<div class="grid cols-2 section-gap">'
            + ui.card("Agent performance", ui.stacked_list(charts["agent_runs"], href="/agents/{name}"),
                      sub="runs per agent since the agent engine started")
            + ui.card("Recent activity", f'<ul class="feed">{feed}</ul>' if feed else ui.empty("No activity yet"),
                      flush=True, actions='<a class="btn sm ghost" href="/logs">All logs</a>')
            + "</div>")
    return render(req, "Dashboard", body)


# -- events ------------------------------------------------------------------------------------------------------

def events(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "q", "category", "venue", "status", "source", "site", "from", "to", "when", "verification", "sort")
    page = req.int_arg("page", 1)
    rows, total = s.events(f, page)
    facets = s.event_facets()
    bar = ui.filter_bar(req, (
        ui.field("q", "Search", f.get("q", ""), kind="search", placeholder="Title or venue").replace(
            'class="field"', 'class="field grow"', 1)
        + ui.select("when", "Period", [("upcoming", "Upcoming")], f.get("when", ""), blank="All dates")
        + ui.select("category", "Category", [(c, c) for c in facets["categories"]], f.get("category", ""))
        + ui.select("venue", "Venue", [(v["venue_id"], v["name"]) for v in facets["venues"]], f.get("venue", ""))
        + ui.select("source", "Source", [(x, x) for x in facets["sources"]], f.get("source", ""))
        + ui.select("site", "Site", [(x["site_id"], x["domain"]) for x in facets["sites"]], f.get("site", ""))
        + ui.select("verification", "Verification", VERIFICATION_OPTIONS, f.get("verification", ""))
        + ui.select("status", "Status", [(x, ui.label(x)) for x in facets["statuses"]], f.get("status", ""))
        + ui.field("from", "From", f.get("from", ""), kind="date") + ui.field("to", "To", f.get("to", ""), kind="date")
        + ui.select("sort", "Sort", [("date", "Date ↑"), ("-date", "Date ↓"), ("-created", "Newest first"),
                                     ("title", "Title"), ("venue", "Venue")], f.get("sort", "date"), blank=None)))
    table = ui.table(
        ["Event", "Date", "Category", "Source", "Verification", "Status", ("Sites", "right")],
        ([ui.title_cell(f"/events/{r['event_id']}", r["title"], h(r["venue_name"] or "venue unknown")),
          f'<span class="nowrap">{ui.event_when(r["start_datetime"], r["time_precision"])}</span>',
          ui.tag(r["category"]), h(r["primary_source_id"]),
          ui.badge(r["verification"]) if r["verification"] else '<span class="muted small">not researched</span>',
          ui.badge(r["event_status"]), f'<span class="num">{r["sites"]}</span>'] for r in rows),
        empty_text="No events match these filters", empty_hint="Clear a filter or widen the date range.")
    body = (ui.page_head("Events", eyebrow="EVENT INTELLIGENCE",
                         text=f"{ui.num(total)} events match. Titles shown are the display title where an editor set "
                              "one, otherwise the canonical title.")
            + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 25)}</section>')
    return render(req, "Events", body, (("Events", ""),))


def event_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.event_detail, req.params["event_id"])
    e, venue = d["event"], d["venue"]
    title = e["display_title"] if e.get("display_title") else e["canonical_title"]
    eid = e["event_id"]
    editor = can(req, "editor")
    actions = ""
    if editor:
        actions = ui.action_button(req, f"/events/{eid}/verify", "Request verification", kind="primary",
                                   icon_name="refresh", small=False,
                                   confirm="Start a new research run for this event on the next agent cycle?")
    q_key, q_label = d["quality"]
    details = ui.kv([
        ("Status", ui.badge(e["event_status"])),
        ("When", ui.event_when(e["start_datetime"], e.get("time_precision"))
         + (f' <span class="muted">until {h(e["end_datetime"][:16].replace("T", " "))}</span>' if e["end_datetime"] else "")),
        ("Venue", (ui.link(f"/venues/{venue['venue_id']}", venue["name"]) if venue else h(e["venue_name"] or "—"))),
        ("Address", h(", ".join(x for x in (e["address"], e["city"]) if x) or "—")),
        ("Coordinates", (f'{e["latitude"]:.5f}, {e["longitude"]:.5f} ' if e["latitude"] is not None else "")
         + ui.badge(q_key, text=q_label)),
        ("Category", ui.tag(e["category"]) + (f' {ui.tag(e["subcategory"])}' if e["subcategory"] else "")),
        ("Organizer", h(e["organizer_name"] or "—")),
        ("Official page", ui.ext_link(e["official_event_url"])),
        ("Tickets", ui.ext_link(e["ticket_url"])),
        ("Price", h(e["price_text"] or "—")),
        ("Canonical title", h(e["canonical_title"])),
        ("Original title", h(e["original_title"])),
        ("Primary source", ui.link(f"/sources/{e['primary_source_id']}", e["primary_source_id"])),
        ("Version", f'{e["version"]} · confidence {e["confidence"]:.2f}'),
        ("First seen", ui.fmt_time(e["created_at"])), ("Last updated", ui.fmt_time(e["updated_at"])),
        ("Event id", f'<code>{h(eid)}</code>'),
    ])
    description = (f'<p>{h(e["description"])}</p>' if e["description"] else "")
    records = ui.table(
        ["Source", "External id", "Match", "Seen"],
        ([f'<strong>{h(r["source_name"])}</strong><div class="small muted">{h(r["kind"])} · trust {r["trust_rank"]}</div>',
          (ui.ext_link(r["source_url"], r["external_id"][:40]) if r["source_url"] else h(r["external_id"])),
          f'level {r["match_level"]}', f'{ui.fmt_time(r["first_seen_at"])}<div class="small muted">last '
                                      f'{ui.fmt_time(r["last_seen_at"])}</div>'] for r in d["records"]),
        empty_text="No source records")
    payloads = "".join(f'<details class="disclosure"><summary>Fields reported by {h(r["source_id"])}</summary>'
                       f'<pre>{h(json.dumps(r["fields"], indent=2, ensure_ascii=False))}</pre></details>'
                       for r in d["records"])
    research_html = ""
    for r in d["research"][:3]:
        verification = (r["findings"] or [{}])[0].get("verification")
        research_html += (f'<li><div><a href="/research/{h(r["research_id"])}"><strong>{ui.badge(verification)}</strong></a> '
                          f'<span class="muted small">{h(r["status"])} · {ui.fmt_time(r["created_at"])} · '
                          f'{len(r["verified_facts"])} facts · {len(r["sources"])} sources</span></div></li>')
    related = ""
    for o in d["opportunities"]:
        related += f'<li>{ui.badge(o["status"])} {h(ui.label(o["recommendation"]))} · score {o["score"]:.2f}</li>'
    for c in d["drafts"]:
        related += (f'<li>{ui.badge(c["status"])} <a href="/drafts/{h(c["content_id"])}">{h(c["headline"])}</a></li>')
    for w in d["workflows"][:5]:
        related += (f'<li>{ui.badge(w["status"])} <a href="/workflows/{h(w["workflow_id"])}">{h(w["workflow_type"])}</a>'
                    f' <span class="muted small">{h(w["trigger"])} · {ui.fmt_time(w["created_at"])}</span></li>')
    for i in d["images"]:
        related += (f'<li>{ui.badge(i["rights"])} <a href="/media/{h(i["image_id"])}">image candidate</a> '
                    f'<span class="muted small">{h(i["suitability"])}</span></li>')
    sites = ui.table(["Site", ("Distance", "right"), "Linked"],
                     ([h(l["domain"]), f'{l["distance_km"]:.1f} km', ui.badge("active" if l["active"] else "inactive")]
                      for l in d["links"]), empty_text="Not linked to any site")
    changes = ui.table(["When", "Change", "By"], (
        [ui.fmt_time(c["changed_at"]), f'{ui.badge(c["change_type"], "plain")} <span class="small">'
         f'{h(", ".join(c["changes"].keys()) if isinstance(c["changes"], dict) else "")}</span>', h(c["actor"])]
        for c in d["changes"]), empty_text="No changes")
    reviews = "".join(f'<li>{ui.badge(r["status"])} <strong>{h(r["field"])}</strong> → {h(r["proposed_value"])}'
                      f'<div class="small muted">{h(r["reason"])}</div></li>' for r in d["reviews"])
    duplicates = "".join(f'<li>{ui.badge(x["status"])} <a href="/events/{h(x["possible_duplicate_of"] if x["event_id"] == eid else x["event_id"])}">'
                         f'{h(x["other_title"])}</a> <span class="small muted">{h(x["reason"])}</span></li>'
                         for x in d["duplicates"])
    tools = ""
    if editor:
        tools = ui.card("Editor actions", (
            '<details class="disclosure" open><summary>Propose a correction</summary>'
            + ui.post_form(req, f"/events/{eid}/propose",
                           ui.select("field", "Field", [(f, ui.label(f)) for f in REVIEWABLE_FIELDS], blank=None)
                           + ui.field("value", "New value", required=True)
                           + ui.field("reason", "Why / evidence", kind="textarea", required=True,
                                      help_text="Corrections go to the review queue; nothing changes until accepted.")
                           + ui.button("Send to review", kind="primary", icon_name="review"), cls="")
            + "</details>"
            '<details class="disclosure"><summary>Flag as duplicate</summary>'
            + ui.post_form(req, f"/events/{eid}/duplicate",
                           ui.field("other_id", "Other event id", required=True, placeholder="event id (UUID)")
                           + ui.field("reason", "Reason", required=True)
                           + ui.button("Flag duplicate", icon_name="alert"), cls="")
            + "</details>"
            '<details class="disclosure"><summary>Mark for review</summary>'
            + ui.post_form(req, f"/events/{eid}/mark-review",
                           ui.field("reason", "Reason", required=True)
                           + ui.button("Mark pending verification", kind="danger", icon_name="alert"), cls="")
            + "</details>"))
    body = (ui.page_head(title, eyebrow="EVENT", text=f'{ui.event_when(e["start_datetime"], e.get("time_precision"))} · '
                                                         f'{h(e["venue_name"] or "venue unknown")}', actions=actions)
            + '<div class="split"><div class="stack">'
            + ui.card("Event", description + details)
            + ui.card("Provenance", records + payloads, flush=False,
                      sub="every source that reported this event; the highest-trust source wins per field")
            + ui.card("Change history", changes, flush=True)
            + '</div><div class="stack">'
            + tools
            + ui.card("Research", f'<ul class="list">{research_html}</ul>' if research_html else
                      ui.empty("Not researched yet", icon_name="research"))
            + ui.card("Related content", f'<ul class="list">{related}</ul>' if related else
                      ui.empty("No opportunities, drafts or images", icon_name="editorial"))
            + ui.card("Sites", sites, flush=True)
            + (ui.card("Review items", f'<ul class="list">{reviews}</ul>') if reviews else "")
            + (ui.card("Duplicate candidates", f'<ul class="list">{duplicates}</ul>') if duplicates else "")
            + "</div></div>")
    return render(req, title, body, (("Events", "/events"), (title[:60], "")))


def event_post(req: Request) -> Response:
    s, eid, action = cc(req), req.params["event_id"], req.params["action"]
    back = f"/events/{eid}"
    if action == "verify":
        return act(back, lambda: s.request_verification(eid, actor=actor(req)))
    if action == "propose":
        return act(back, lambda: s.propose_correction(eid, req.field("field"), req.field("value"), req.field("reason"),
                                                      actor=actor(req)))
    if action == "duplicate":
        return act(back, lambda: s.flag_duplicate(eid, req.field("other_id"), req.field("reason"), actor=actor(req)))
    if action == "mark-review":
        return act(back, lambda: s.mark_for_review(eid, req.field("reason"), actor=actor(req)))
    return Response.redirect(back, error="unknown action")


# -- venues ------------------------------------------------------------------------------------------------------

def venues(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "q", "quality")
    page = req.int_arg("page", 1)
    rows, total = s.venues(f, page)
    counts = s._quality_counts()
    summary = '<div class="kpi-inline">' + "".join(
        f'<div><b>{counts.get(k, 0)}</b><span class="small muted">{h(lbl)}</span></div>' for k, lbl in QUALITY_OPTIONS) + "</div>"
    bar = ui.filter_bar(req, ui.field("q", "Search", f.get("q", ""), kind="search", placeholder="Name, address, city")
                        .replace('class="field"', 'class="field grow"', 1)
                        + ui.select("quality", "Coordinate quality", QUALITY_OPTIONS, f.get("quality", "")))
    table = ui.table(["Venue", "Address", "Coordinates", "Quality", ("Events", "right"), ("Upcoming", "right")], (
        [ui.title_cell(f"/venues/{v['venue_id']}", v["name"], h(v["city"] or "")),
         h(", ".join(x for x in (v["address"], v["postal_code"]) if x) or "—"),
         f'<span class="mono">{v["latitude"]:.5f}, {v["longitude"]:.5f}</span>' if v["latitude"] is not None else
         '<span class="muted">—</span>',
         ui.badge(v["quality"][0], text=v["quality"][1]), f'<span class="num">{v["events"]}</span>',
         f'<span class="num">{v["upcoming"]}</span>'] for v in rows), empty_text="No venues match")
    body = (ui.page_head("Venues", eyebrow="EVENT INTELLIGENCE",
                         text="Coordinates are only authoritative after a person verifies them. Official DAR address "
                              "points are good but still unverified; approximate positions are never presented as exact.")
            + ui.card("Coordinate quality", summary)
            + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 50)}</section>')
    return render(req, "Venues", body, (("Venues", ""),))


OSM_TILES = {
    "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    "attribution": "© OpenStreetMap contributors"
}


def _mini_map(sites: list[dict], points: list[tuple[str, float, float, str, str]], *, size: int = 560) -> str:
    """Equirectangular projection around the first site center; good enough at city scale."""
    if not sites:
        return ui.empty("No site configured", icon_name="globe")
    site = sites[0]
    lat0, lon0, radius = site["latitude"], site["longitude"], site["radius_km"]
    scale = (size / 2 - 24) / radius
    kx = 111.32 * math.cos(math.radians(lat0))

    def xy(lat: float, lon: float) -> tuple[float, float]:
        return size / 2 + (lon - lon0) * kx * scale, size / 2 - (lat - lat0) * 110.57 * scale

    tiles_data = json.dumps(OSM_TILES)
    from .. import geography
    coast = "".join(
        '<polygon class="coastline" points="' + " ".join(f"{a:.1f},{b:.1f}" for a, b in (xy(la, lo) for lo, la in ring))
        + '"/>' for ring in geography.basemap()["land"])
    parts = [f'<div class="geo-container" data-coverage-map>',
             f'<svg class="map" viewBox="0 0 {size} {size}" role="img" aria-label="map of {h(site["domain"])}">',
             coast,
             f'<circle class="radius" cx="{size / 2}" cy="{size / 2}" r="{radius * scale:.1f}"/>',
             f'<circle class="center" cx="{size / 2}" cy="{size / 2}" r="3"/>',
             f'<text x="{size / 2 + 6}" y="{size / 2 - 6}">{h(site["domain"])} · {radius:g} km</text>']
    for name, lat, lon, quality, href in points:
        x, y = xy(lat, lon)
        if not (-10 <= x <= size + 10 and -10 <= y <= size + 10):
            continue
        parts.append(f'<a href="{h(href)}"><circle class="pt {h(quality)}" cx="{x:.1f}" cy="{y:.1f}" r="5">'
                     f'<title>{h(name)} ({h(quality)})</title></circle></a>')
    parts.append(f'<script type="application/json" data-coverage-tiles>{tiles_data}</script>')
    parts.append("</svg></div>")
    return "".join(parts)


MAP_LEGEND = ('<div class="legend small"><span>● manually verified</span><span>○ official (DAR), not manually verified'
              '</span><span>◌ approximate</span><span>✕ disputed</span></div>')


# -- sources -----------------------------------------------------------------------------------------------------

def sources(req: Request) -> Response:
    s = cc(req)
    rows = s.sources()
    table = ui.table(["Source", "Kind", "Health", "Last run", ("Success", "right"), ("Avg. duration", "right"),
                      ("Events", "right"), "Next run"], (
        [ui.title_cell(f"/sources/{r['source_id']}", r["name"], h(r["domain"] or r["source_id"])),
         f'{ui.tag(r["kind"])}' + ("" if r["scraper"] else ' <span class="small muted">no scraper</span>'),
         ui.badge(r["health"]),
         ui.ago(r["last_run"], s.clock()) + (f' {ui.badge(r["last_status"])}' if r["last_status"] else ""),
         f'{r["success_rate"]}%' if r["success_rate"] is not None else "—",
         f'{r["avg_seconds"]} s' if r["avg_seconds"] else "—", ui.num(r["events"]),
         (ui.ago(r["schedule"]["next_run_at"], s.clock()) if r["schedule"] and r["schedule"]["enabled"] else
          '<span class="muted">not scheduled</span>')] for r in rows))
    body = (ui.page_head("Sources", eyebrow="EVENT INTELLIGENCE",
                         text="Each scraper respects robots.txt, an HTTPS allowlist and a minimum delay per host. "
                              "Manual runs use the same queue, lock and rate limits as scheduled runs.")
            + ui.card("", table, flush=True))
    return render(req, "Sources", body, (("Sources", ""),))


def source_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.source_detail, req.params["source_id"])
    src = d["source"]
    sid = src["source_id"]
    admin = can(req, "admin")
    actions = ""
    if admin:
        if src["active"]:
            actions += ui.action_button(req, f"/sources/{sid}/run", "Run now", kind="primary", icon_name="play",
                                        small=False, allowed=src["scraper"] and not d["queued"])
            actions += ui.action_button(req, f"/sources/{sid}/disable", "Disable", kind="danger", icon_name="pause",
                                        small=False, confirm="Disable this source and its schedule?")
        else:
            actions += ui.action_button(req, f"/sources/{sid}/enable", "Enable", kind="good", icon_name="play",
                                        small=False)
    info = ui.kv([("Status", ui.badge(src["health"])), ("Kind", ui.tag(src["kind"])),
                  ("Base URL", ui.ext_link(src["base_url"])), ("Trust rank", h(src["trust_rank"])),
                  ("Runs", f'{src["runs"]} · {src["success_rate"] if src["success_rate"] is not None else "—"}% succeeded'),
                  ("Events created", ui.num(src["created"])), ("Events linked", ui.num(src["events"])),
                  ("Schedule", (f'every {src["schedule"]["interval_seconds"] // 60} min · next '
                                f'{ui.ago(src["schedule"]["next_run_at"], s.clock())}' if src["schedule"] and
                                src["schedule"]["enabled"] else '<span class="muted">not scheduled</span>')),
                  ("Queued run", "yes" if d["queued"] else "no")])
    config = ui.kv([(k.replace("_", " ").capitalize(), f'<code>{h(v)}</code>') for k, v in d["config"].items()]) \
        if d["config"] else ui.empty("Import-only source", "This source is filled by a manual import, not a scraper.")
    runs = ui.table(["Started", "Status", ("New", "right"), ("Updated", "right"), ("Errors", "right"), "Duration"], (
        [ui.fmt_time(r["started_at"]), ui.badge(r["status"]), ui.num(r["created"]), ui.num(r["updated"]),
         ui.num(len(json.loads(r["errors_json"]))),
         _duration(r["started_at"], r["finished_at"])] for r in d["runs"]), empty_text="No runs yet")
    errors = ui.table(["When", "Error"], ([ui.fmt_time(e["at"]), f'<span class="mono small">{h(e["error"])}</span>']
                                          for e in d["errors"]), empty_text="No errors recorded")
    recent = ui.table(["Event", "Date", "Last seen"], (
        [ui.link(f"/events/{e['event_id']}", e["title"]), ui.fmt_date(e["start_date"]), ui.fmt_time(e["last_seen_at"])]
        for e in d["events"]), empty_text="No events")
    imports = ""
    if d["imports"]:
        imports = ui.card("Import batches", ui.table(["Batch", "Status", ("Rows", "right"), "Started"], (
            [f'<code>{h(b["batch_id"][:8])}</code>', ui.badge(b["status"]), ui.num(b["row_count"]),
             ui.fmt_time(b["started_at"])] for b in d["imports"])), flush=True)
    body = (ui.page_head(src["name"], eyebrow="SOURCE", text=h(src["domain"] or sid), actions=actions)
            + '<div class="grid cols-2">' + ui.card("Overview", info) + ui.card("Scraper configuration", config) + "</div>"
            + '<div class="section-gap">' + ui.card("Run history", runs, flush=True) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Recent errors", errors, flush=True)
            + ui.card("Recently seen events", recent, flush=True) + "</div>" + imports)
    return render(req, src["name"], body, (("Sources", "/sources"), (src["name"], "")))


def _duration(start: str | None, end: str | None) -> str:
    a, b = ui.to_local(start), ui.to_local(end)
    if not a or not b:
        return '<span class="muted">—</span>'
    return h(f"{(b - a).total_seconds():.0f} s")


def source_post(req: Request) -> Response:
    s, sid, action = cc(req), req.params["source_id"], req.params["action"]
    back = f"/sources/{sid}"
    if action in ("enable", "disable"):
        return act(back, lambda: s.source_set_active(sid, action == "enable", actor=actor(req)))
    if action == "run":
        return act(back, lambda: s.source_run(sid, actor=actor(req)))
    return Response.redirect(back, error="unknown action")


# -- coverage and quality ----------------------------------------------------------------------------------------

def coverage(req: Request) -> Response:
    s = cc(req)
    d = s.coverage()
    qc = d["quality_counts"]
    cards = ""
    for site in d["sites"]:
        points = [(v["name"], v["latitude"], v["longitude"], v["quality"], f"/venues/{v['venue_id']}")
                  for v in site["venues"]]
        bands = ui.bar_list([(b["band"], b["n"]) for b in site["bands"]])
        # Build site info first (readable without map)
        site_info = ui.kv([
            ("Status", "active" if site["active"] else "inactive"),
            ("Center", f'{site["latitude"]:.4f}, {site["longitude"]:.4f}'),
            ("Radius", f'{site["radius_km"]:g} km'),
            ("Upcoming events", ui.num(site["upcoming"])),
            ("Linked events", ui.num(site["events"])),
            ("Venues on map", ui.num(len(points)))
        ])
        # Then add map if there are points
        map_part = (_mini_map([site], points) + MAP_LEGEND + "<p class='small muted section-gap'>Green markers "
                   "are verified coordinates; hollow/dashed are unverified.</p>") if points else ui.empty("No venues", "Add venues to this site")
        cards += ('<div class="grid cols-3 section-gap">'
                  + ui.card(site["domain"], site_info + '<div class="section-gap">' + map_part, cls="span-2")
                  + '<div class="stack">'
                  + ui.card("Distance from center", bands, sub="active links")
                  + "</div></div>")
    quality = '<div class="kpi-inline">' + "".join(
        f'<div><b>{qc.get(k, 0)}</b><a class="small" href="/venues?quality={k}">{h(lbl)}</a></div>'
        for k, lbl in QUALITY_OPTIONS) + "</div>"
    from .views_venues import geographic_report
    body = (ui.page_head("Geographic quality", eyebrow="EVENT INTELLIGENCE",
                         text="Venue verification, coverage gaps and suspicious coordinates. This report is text-based "
                              "and readable without a map. Verify venues from the Venues page to fix coordinates.")
            + ui.card("Coordinate quality across all venues", quality) + cards
            + geographic_report(s.venue_report()))
    return render(req, "Geographic quality", body, (("Geographic quality", ""),))


def _quality_tabs(active: str) -> str:
    return ui.tabs([("Findings", "/quality", active == "findings"), ("Completeness checks", "/quality?view=checks",
                                                                     active == "checks")])


def quality(req: Request) -> Response:
    if req.arg("view") == "checks":
        return _quality_checks(req)
    s = cc(req)
    f = filters(req, "type", "severity", "entity", "status", "id")
    page = req.int_arg("page", 1)
    rows, total, summary = s.quality_findings(f, page)
    from ..quality_engine import FINDING_TYPES
    last = summary["last_run"]
    actions = (ui.action_button(req, "/quality/scan", "Run quality scan", kind="primary", icon_name="refresh",
                                small=False) if can(req, "editor") else "")
    sev = summary["by_severity"]
    metrics = "".join(ui.metric(label, sev[key], icon_name, href=f"/quality?severity={key}",
                                cls="alert" if key == "critical" and sev[key] else "")
                       for key, label, icon_name in (("critical", "Critical findings", "alert"),
                                                     ("warning", "Warnings", "quality"), ("info", "Information", "spark")))
    by_type = ui.table(["Finding", ("Critical", "right"), ("Warning", "right"), ("Info", "right")], (
        [ui.link(f"/quality?type={t}", label), *(ui.num(summary["by_type"].get((t, s_), 0)) for s_ in
                                                ("critical", "warning", "info"))]
        for t, label in FINDING_TYPES.items() if any(summary["by_type"].get((t, s_)) for s_ in
                                                     ("critical", "warning", "info"))),
        empty_text="No open findings" if last else "No scan has run yet")
    bar = ui.filter_bar(req, ui.select("type", "Finding", list(FINDING_TYPES.items()), f.get("type", ""))
                        + ui.select("severity", "Severity", [(x, x) for x in ("critical", "warning", "info")],
                                    f.get("severity", ""))
                        + ui.select("entity", "Record", [(x, x) for x in ("event", "venue", "content", "image",
                                                                          "duplicate")], f.get("entity", ""))
                        + ui.select("status", "Status", [("open", "Open"), ("resolved", "Resolved")],
                                    f.get("status", "open"), blank=None))
    table = ui.table(["Record", "Finding", "Severity", "Explanation and evidence", "Recommended action", "Detected"], (
        [f'<div class="title-cell"><a href="{h(r["href"])}">{h(str(r["label"])[:80])}</a><div class="sub">'
         f'{h(r["entity_type"])}</div></div>',
         h(FINDING_TYPES.get(r["finding_type"], r["finding_type"])),
         ui.badge(r["severity"], {"critical": "bad", "warning": "warn", "info": "info"}[r["severity"]]),
         f'<div class="small">{h(r["explanation"])}</div><details class="disclosure"><summary class="small">evidence'
         f'</summary><pre>{h(json.dumps(r["evidence"], indent=1, ensure_ascii=False))}</pre></details>',
         f'<span class="small">{h(r["recommended_action"])}</span>',
         f'<div class="small">first {ui.fmt_time(r["first_detected_at"])}</div><div class="small muted">last '
         f'{ui.fmt_time(r["last_detected_at"])}</div>' + (f'<div class="small">{ui.badge("resolved", "ok")} '
                                                           f'{ui.fmt_time(r["resolved_at"])}</div>' if r["resolved_at"] else "")]
        for r in rows), empty_text="No findings match")
    run_text = (f'Last scan {ui.fmt_time(last["finished_at"])} by {h(last["actor"])}.' if last else
                "No scan has run yet.")
    body = (ui.page_head("Data quality", eyebrow="EVENT INTELLIGENCE",
                         text="Deterministic findings with evidence and a recommended action. The engine never repairs "
                              f"data and never decides; repeated scans update findings instead of duplicating them. "
                              f"{run_text}", actions=actions)
            + _quality_tabs("findings")
            + f'<div class="grid cols-3">{metrics}</div>'
            + '<div class="section-gap">' + ui.card("Open findings by type", by_type, flush=True) + "</div>"
            + f'<section class="card section-gap">{bar}{table}{ui.pager(req, total, page, 40)}</section>')
    return render(req, "Data quality", body, (("Data quality", ""),))


def quality_scan(req: Request) -> Response:
    return act("/quality", lambda: cc(req).quality_scan(actor=actor(req)))


def _quality_checks(req: Request) -> Response:
    report = cc(req).quality()
    metrics = (ui.metric("Active events", report.totals["events"], "events", cls="accent")
               + ui.metric("Venues", report.totals["venues"], "venue"))
    rows = []
    for check in report.checks:
        share = (f'<span class="muted small">of {check.denominator} '
                 f'({100 * check.count / check.denominator:.0f}%)</span>' if check.denominator else "")
        rows.append([f'<a href="#{h(check.key)}">{h(check.title)}</a>',
                     ui.badge(check.severity if check.count else "ok",
                              {"warning": "warn", "info": "info", "ok": "ok"}[check.severity if check.count else "ok"]),
                     f'<span class="num"><strong>{check.count}</strong></span> {share}'])
    sections = ""
    for check in report.checks:
        if not check.items:
            continue
        item_rows = []
        for item in check.items:
            ref = (f"/events/{item['event_id']}" if item.get("event_id") else
                   f"/venues/{item['venue_id']}" if item.get("venue_id") else "")
            text = item.get("title") or item.get("name") or item.get("event") or item.get("field") or "item"
            detail = ", ".join(f"{ui.label(k)}: {v}" for k, v in item.items() if v not in (None, "") and k not in (
                "event_id", "venue_id", "title", "name"))
            item_rows.append([ui.link(ref, text) if ref else h(text), f'<span class="small">{h(detail[:240])}</span>'])
        more = f" · showing {len(check.items)}" if len(check.items) < check.count else ""
        sections += (f'<div id="{h(check.key)}"></div>'
                     + ui.card(check.title, ui.table(["Item", "Detail"], item_rows), flush=True,
                               sub=f"{check.count} item(s){more}"))
    body = (ui.page_head("Data quality", eyebrow="EVENT INTELLIGENCE",
                         text="Completeness and consistency checks over the event database (the same report as "
                              "<code>python -m event_universe quality</code>).")
            + _quality_tabs("checks")
            + f'<div class="grid metrics">{metrics}</div>'
            + '<div class="section-gap">' + ui.card("Checks", ui.table(["Check", "State", "Count"], rows), flush=True)
            + f'</div><div class="stack section-gap">{sections}</div>')
    return render(req, "Data quality", body, (("Data quality", ""),))
