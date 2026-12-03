"""Venue verification workspace and the geographic quality report (Phase 5.1)."""
from __future__ import annotations

import json
import math

from . import ui
from .base import act, actor, can, cc, found, render
from .http import Request, Response
from .ui import h
from ..venue_quality import LABELS, STATUSES, venue_status

MAP_LEGEND = ('<div class="legend small"><span>● manually verified</span><span>○ official (DAR), not manually verified'
              '</span><span>◌ approximate</span><span>✕ disputed</span><span>◆ proposed correction</span></div>')


def zoom_map(center: tuple[float, float], points: list[tuple[str, float, float, str, str]], *,
             span_m: float = 600, size: int = 420) -> str:
    """Local-scale map (about `span_m` across) for judging one position; no external map tiles are loaded."""
    lat0, lon0 = center
    scale = size / span_m
    kx = 111_320 * math.cos(math.radians(lat0))

    def xy(lat: float, lon: float) -> tuple[float, float]:
        return size / 2 + (lon - lon0) * kx * scale, size / 2 - (lat - lat0) * 110_570 * scale

    parts = [f'<svg class="map" viewBox="0 0 {size} {size}" role="img" aria-label="local position map">',
             f'<line class="grid-line" x1="{size / 2}" y1="0" x2="{size / 2}" y2="{size}"/>',
             f'<line class="grid-line" x1="0" y1="{size / 2}" x2="{size}" y2="{size / 2}"/>',
             f'<line class="scale" x1="16" y1="{size - 18}" x2="{16 + 100 * scale:.1f}" y2="{size - 18}"/>',
             f'<text x="16" y="{size - 24}">100 m</text>']
    for name, lat, lon, quality, href in points:
        x, y = xy(lat, lon)
        if not (0 <= x <= size and 0 <= y <= size):
            continue
        radius = 7 if quality == "proposal" or name.endswith("(current)") else 5
        parts.append(f'<a href="{h(href)}"><circle class="pt {h(quality)}" cx="{x:.1f}" cy="{y:.1f}" r="{radius}">'
                     f'<title>{h(name)}</title></circle></a><text x="{x + 10:.1f}" y="{y + 4:.1f}">{h(name[:30])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def venue_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.venue_detail, req.params["venue_id"])
    v = d["venue"]
    vid = v["venue_id"]
    q_key, q_label = d["quality"]
    editor = can(req, "editor")
    has_pos = v["latitude"] is not None
    coords = f'{v["latitude"]:.6f}, {v["longitude"]:.6f}' if has_pos else "—"
    osm = (f'https://www.openstreetmap.org/?mlat={v["latitude"]:.6f}&mlon={v["longitude"]:.6f}#map=18/'
           f'{v["latitude"]:.6f}/{v["longitude"]:.6f}' if has_pos else None)
    aff = d["affected"]
    info = ui.kv([
        ("Alternative names", " ".join(ui.tag(a) for a in d["aliases"]) or "—"),
        ("Address", h(", ".join(x for x in (v.get("address"), v.get("postal_code"), v.get("city")) if x) or "—")),
        ("Coordinates", f'<span class="mono">{h(coords)}</span>'),
        ("Coordinate status", ui.badge(q_key, text=q_label)),
        ("Coordinate source", f'<code>{h(v.get("coordinate_source") or "—")}</code> <span class="small muted">'
                              f'{h(d["detail"])}</span>'),
        ("Confidence", h(f'{v["coordinate_confidence"]:.2f}' if v.get("coordinate_confidence") is not None else "—")),
        ("Address reference", f'<code>{h(v.get("address_ref") or "—")}</code>'),
        ("Last verified", ui.fmt_time(v["last_verified_at"]) if v.get("last_verified_at") else
         '<span class="muted">never</span>'),
        ("Independent check", ui.ext_link(osm, "Open in OpenStreetMap") if osm else "—"),
        ("Venue id", f'<code>{h(vid)}</code>'),
    ])
    impact = ui.kv([("Events at this venue", ui.num(aff["total"])), ("Upcoming", ui.num(aff["upcoming"])),
                    ("Events using the venue position", ui.num(aff["inheriting"])),
                    ("Upcoming events using it", ui.num(aff["upcoming_inheriting"])),
                    ("Events linked to a site", ui.num(aff["linked"]))])
    pending = [p for p in d["proposals"] if p["status"] == "pending"]
    map_html = ui.empty("No coordinates", "Propose a position with evidence.", "venue")
    if has_pos or pending:
        center = (v["latitude"], v["longitude"]) if has_pos else (pending[0]["latitude"], pending[0]["longitude"])
        rows = s.q("SELECT venue_id, name, latitude, longitude, verification_status, coordinate_source FROM venues "
                   "WHERE venue_id IN (SELECT value FROM json_each(?))", json.dumps([n["venue_id"] for n in d["nearby"]]))
        points = [(n["name"], n["latitude"], n["longitude"], venue_status(n), f'/venues/{n["venue_id"]}') for n in rows]
        if has_pos:
            points.append((f'{v["name"]} (current)', v["latitude"], v["longitude"], q_key, f"/venues/{vid}"))
        points += [(f'proposal #{p["proposal_id"]}', p["latitude"], p["longitude"], "proposal", f"/venues/{vid}")
                   for p in pending]
        map_html = zoom_map(center, points) + MAP_LEGEND
    evidence = "".join(
        f'<li><div><strong>{h(e["provider"].upper())}</strong> {ui.badge(e["status"])} '
        f'<span class="small muted">confidence {h(e["confidence"])} · {ui.fmt_time(e["created_at"])}</span>'
        f'<div class="small">query: {h(e["query_text"])}</div>'
        + (f'<div class="small">answer is {e["distance_m"]} m from the current pin</div>' if "distance_m" in e else "")
        + "".join(f'<div class="small muted">candidate: {h(c.get("label") or c.get("ref") or "")} '
                  f'(confidence {h(c.get("confidence"))})</div>' for c in e["candidates"])
        + f'<div class="small muted">{h(e["attribution"])}</div></div></li>' for e in d["evidence"])
    nearby = ui.table(["Venue", ("Distance", "right"), "Status"], (
        [ui.link(f'/venues/{n["venue_id"]}', n["name"]), f'{n["distance_m"]} m', ui.badge(n["status"])]
        for n in d["nearby"]), empty_text="No other venue within 300 m")
    proposals = ui.table(["Proposed", "Position", ("Distance", "right"), "Evidence", "Status", ""], (
        [f'{h(p["proposed_by"])}<div class="small muted">{ui.fmt_time(p["proposed_at"])}</div>',
         f'<span class="mono small">{p["latitude"]:.6f}, {p["longitude"]:.6f}</span>',
         f'{p["distance_m"]:.0f} m' if p["distance_m"] is not None else "—",
         f'<span class="small">{h(p["evidence"])}</span>',
         ui.badge(p["status"]) + (f'<div class="small muted">{h(p["decided_by"])}: {h(p["decision_note"])}</div>'
                                  if p["decided_by"] else ""),
         (ui.post_form(req, f'/venues/proposals/{p["proposal_id"]}/decide',
                       '<input type="text" name="note" placeholder="Note (required)" aria-label="Note" required>'
                       '<div class="decision"><div class="row">'
                       + ui.button("Accept", kind="good", icon_name="check", name="decision", value="accept", small=True)
                       + ui.button("Reject", kind="danger", icon_name="x", name="decision", value="reject", small=True)
                       + "</div></div>", cls="decision") if editor and p["status"] == "pending" else "")]
        for p in d["proposals"]), empty_text="No correction proposals")
    history = ui.table(["When", "Coordinates", "Source", "Status", "By"], (
        [ui.fmt_time(x["changed_at"]), f'<span class="mono">{h(x["latitude"])}, {h(x["longitude"])}</span>',
         h(x["coordinate_source"]), ui.badge(x["coordinate_status"]),
         f'{h(x["actor"])}<div class="small muted">{h(x["reason"])}</div>'] for x in d["history"]),
        empty_text="No coordinate history")
    events_t = ui.table(["Event", "Date", "Status"], (
        [ui.link(f"/events/{e['event_id']}", e["title"]), ui.fmt_date(e["start_date"]), ui.badge(e["event_status"])]
        for e in d["events"]), empty_text="No events at this venue")
    deferral = d["deferral"]
    deferred_note = (f'<div class="notice warn">{ui.icon("clock")}<span>Verification deferred by {h(deferral["decided_by"])}'
                     f' until {ui.fmt_time(deferral["deferred_until"])}: {h(deferral["note"])}</span></div>'
                     if deferral and deferral["decision"] == "deferred" else "")
    actions_card = ""
    if editor:
        actions_card = ui.card("Verification", (
            '<p class="small muted">Compare the pin with the address evidence and an independent map. Official DAR '
            "positions are never verified automatically. Every action is audited.</p>"
            + ui.post_form(req, f"/venues/{vid}/verify",
                           ui.field("reason", "Verification note: how did you check it?", kind="textarea", required=True,
                                    placeholder="e.g. matches the entrance on OpenStreetMap and the venue's own map")
                           + ui.button("Confirm coordinates", kind="good", icon_name="check"), cls="")
            + '<details class="disclosure"><summary>Dispute the coordinates</summary>'
            + ui.post_form(req, f"/venues/{vid}/dispute",
                           ui.field("reason", "What is wrong?", kind="textarea", required=True)
                           + ui.button("Mark disputed", kind="danger", icon_name="x"), cls="")
            + "</details>"
            '<details class="disclosure"><summary>Propose a correction</summary>'
            + ui.post_form(req, f"/venues/{vid}/propose",
                           '<div class="form-grid">' + ui.field("latitude", "Latitude", required=True)
                           + ui.field("longitude", "Longitude", required=True) + "</div>"
                           + ui.field("evidence", "Evidence", kind="textarea", required=True,
                                      help_text="Where the position comes from. The proposal changes nothing until "
                                                "it is accepted, and an accepted position is still unverified.")
                           + ui.button("Propose", icon_name="venue"), cls="")
            + "</details>"
            '<details class="disclosure"><summary>Defer verification</summary>'
            + ui.post_form(req, "/review/decide",
                           f'<input type="hidden" name="key" value="{h(d["queue_key"])}">'
                           '<input type="hidden" name="action" value="defer">'
                           f'<input type="hidden" name="back" value="/venues/{h(vid)}">'
                           + ui.field("note", "Why defer?", required=True)
                           + ui.button("Defer 7 days", icon_name="clock"), cls="")
            + "</details>"
            '<details class="disclosure"><summary>Correct the address</summary>'
            + ui.post_form(req, f"/venues/{vid}/address",
                           ui.field("address", "Street address", v.get("address") or "", required=True)
                           + '<div class="form-grid">' + ui.field("postal_code", "Postal code", v.get("postal_code") or "")
                           + ui.field("city", "City", v.get("city") or "") + "</div>"
                           + ui.field("reason", "Reason", required=True)
                           + ui.button("Save address", icon_name="edit"), cls="")
            + '<p class="small muted">Changing the address does not move the pin.</p></details>'))
    audit_items = "".join(f'<li><div>{h(a["action"])} <span class="muted small">by {h(a["actor"])} · '
                          f'{ui.fmt_time(a["occurred_at"])}</span><div class="small muted">{h(a["detail_json"][:240])}'
                          "</div></div></li>" for a in d["audit"])
    body = (ui.page_head(v["name"], eyebrow="VENUE VERIFICATION", text=ui.badge(q_key, text=q_label),
                         actions='<a class="btn" href="/coverage">Geographic quality report</a>')
            + deferred_note
            + '<div class="split"><div class="stack">'
            + ui.card("Position", map_html, sub="about 600 m across: current pin, pending proposals and nearby venues")
            + ui.card("Venue", info)
            + ui.card("Address evidence", f'<ul class="list">{evidence}</ul>' if evidence else
                      ui.empty("No stored geocoder answer for this address", icon_name="research"))
            + ui.card("Correction proposals", proposals, flush=True)
            + ui.card("Coordinate history", history, flush=True)
            + ui.card("Events", events_t, flush=True)
            + '</div><div class="stack">' + actions_card
            + ui.card("Events affected", impact)
            + ui.card("Nearby venues", nearby, flush=True, sub="within 300 m; identical or very close pins need a look")
            + ui.card("Decisions and audit", f'<ul class="list">{audit_items}</ul>' if audit_items else
                      ui.empty("No decisions yet"))
            + "</div></div>")
    return render(req, v["name"], body, (("Venues", "/venues"), (v["name"], "")))


def venue_post(req: Request) -> Response:
    s, vid, action = cc(req), req.params["venue_id"], req.params["action"]
    data = {k: req.field(k) for k in ("reason", "address", "postal_code", "city", "latitude", "longitude", "evidence")}
    return act(f"/venues/{vid}", lambda: s.venue_action(vid, action, data, actor=actor(req)))


def proposal_post(req: Request) -> Response:
    s = cc(req)
    accept = req.field("decision") == "accept"
    proposal = s.one("SELECT venue_id FROM venue_coordinate_proposals WHERE proposal_id = ?",
                     req.params["proposal_id"])
    back = f"/venues/{proposal['venue_id']}" if proposal else "/venues"
    return act(back, lambda: s.proposal_decide(req.params["proposal_id"], accept, req.field("note"),
                                               actor=actor(req))[0])


def geographic_report(r: dict) -> str:
    """Sections for the coverage page."""
    counts = r["counts"]
    progress = "".join(
        f'<div class="hbar"><span class="name"><a href="/venues?quality={k}">{h(LABELS[k])}</a></span>'
        f'{ui.progress(counts[k], r["total"])}<span class="num right">{counts[k]}</span></div>' for k in STATUSES)
    share = (f'{r["upcoming_events_unverified_venue"]} of {r["upcoming_events"]} upcoming events take place at a venue '
             "whose position no person has verified.")
    affected = ui.table(["Venue", "Status", ("Upcoming events", "right"), ("Using venue position", "right")], (
        [ui.link(f'/venues/{v["venue_id"]}', v["name"]), ui.badge(v["status"], text=LABELS[v["status"]]),
         ui.num(v["affected"]["upcoming"]), ui.num(v["affected"]["upcoming_inheriting"])]
        for v in r["unverified_with_events"]), empty_text="Every venue with upcoming events is verified")
    pairs = ui.table(["Venue", "Venue", ("Distance", "right"), ""], (
        [ui.link(f'/venues/{p["a"]["venue_id"]}', p["a"]["name"]), ui.link(f'/venues/{p["b"]["venue_id"]}', p["b"]["name"]),
         f'{p["distance_m"]:.0f} m', ui.badge("identical", "bad") if p["identical"] else ""] for p in r["close_pairs"]),
        empty_text="No two venues are within 50 m of each other")
    clusters = "".join(f'<li><strong>{len(c["venues"])} venues within 150 m</strong> around {h(c["center"])}: '
                       + ", ".join(ui.link(f'/venues/{v["venue_id"]}', v["name"]) for v in c["venues"]) + "</li>"
                       for c in r["clusters"])
    gaps = ui.table(["Gap", ("Count", "right"), "Examples"], [
        ["Upcoming events without coordinates (not distributed)", ui.num(len(r["events_without_coordinates"])),
         ", ".join(ui.link(f'/events/{e["event_id"]}', e["title"]) for e in r["events_without_coordinates"][:5])],
        ["Upcoming events without a venue record", ui.num(len(r["events_without_venue"])),
         ", ".join(ui.link(f'/events/{e["event_id"]}', e["title"]) for e in r["events_without_venue"][:5])],
        ["Venues outside every active site radius", ui.num(len(r["venues_outside_sites"])),
         ", ".join(ui.link(f'/venues/{v["venue_id"]}', v["name"]) for v in r["venues_outside_sites"][:5])],
        ["Pending correction proposals", ui.num(len(r["pending_proposals"])),
         ", ".join(ui.link(f'/venues/{p["venue_id"]}', p["name"]) for p in r["pending_proposals"][:5])],
    ])
    return ('<div class="grid cols-2 section-gap">'
            + ui.card("Venue verification", f'<div class="hbars">{progress}</div><p class="small muted section-gap">'
                                             f"{h(share)}</p>", sub=f'{r["total"]} venues')
            + ui.card("Coverage gaps", gaps, flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Upcoming events at unverified venues", affected, flush=True,
                                                     sub="verify these venues first") + "</div>"
            + '<div class="grid cols-2 section-gap">'
            + ui.card("Identical or very close coordinates", pairs, flush=True,
                      sub="two venues on the same spot often means one pin is wrong; nothing is corrected automatically")
            + ui.card("Coordinate clusters", f'<ul class="list">{clusters}</ul>' if clusters else
                      ui.empty("No clusters of three or more venues within 150 m"),
                      sub="dense areas are normal in a city centre; listed for a visual check")
            + "</div>")
