"""Geographic placement of events on sites (Geographic Distribution agent).

Coordinate-based distribution already happens on every ingest (``Distributor.for_event``). This module handles what
it cannot: a periodic full recalculation after bulk imports, town-level placement of events that have no
coordinates yet (their city field names a known Danish town: the town centre decides which sites' coverage it is
in), and a report of the events that land on no site, grouped by the nearest town, so coverage gaps are visible.

Town-level placement never writes event data: it only maintains event-site links. As soon as an event gets real
coordinates, the normal distribution recalculates its links and town placement no longer applies to it."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Any

from . import audit, coverage, geography
from .db import utc_now
from .distribution import NON_DISTRIBUTABLE, Distributor
from .geo import haversine_km

_DIST = ", ".join(f"'{s}'" for s in NON_DISTRIBUTABLE)
ACTOR = "agent:geo-distribution"


def _upcoming_unlinked(conn: sqlite3.Connection, today: date, *, coordinates: bool, limit: int) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.city, e.venue_name, "
        "e.latitude, e.longitude, e.start_date FROM events e WHERE e.start_date >= ? "
        f"AND e.event_status NOT IN ({_DIST}) AND e.latitude IS {'NOT ' if coordinates else ''}NULL "
        "AND NOT EXISTS (SELECT 1 FROM event_site_links l JOIN sites s ON s.site_id = l.site_id "
        "WHERE l.event_id = e.event_id AND l.active = 1 AND s.active = 1) ORDER BY e.start_date LIMIT ?",
        (today.isoformat(), limit)))


def nearest_town(lat: float, lon: float) -> tuple[str, float] | None:
    best = min(((t["name"], haversine_km(lat, lon, t["lat"], t["lon"])) for t in geography.town_list()
                if " " not in t["name"] or not t["name"].split()[-1].isupper()), key=lambda x: x[1], default=None)
    return (best[0], round(best[1], 1)) if best else None


def _sites_for_point(sites: list[sqlite3.Row], lat: float, lon: float) -> list[tuple[str, float]]:
    out = []
    for site in sites:
        area = coverage.from_site(site)
        distance = round(area.distance_km(lat, lon), 3)
        if area.contains(lat, lon) if area.polygon else distance <= site["radius_km"]:
            out.append((site["site_id"], distance))
    return out


def in_area(conn: sqlite3.Connection, site_id: str, event_id: str) -> bool:
    """Whether an event lies in a site's area, by its coordinates or else its town, whether or not the site is
    active yet (links are only made for active sites; this answers "will it be on the site once it is live")."""
    site = conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone()
    event = conn.execute("SELECT latitude, longitude, city FROM events WHERE event_id = ?", (event_id,)).fetchone()
    if site is None or event is None:
        return False
    if event["latitude"] is not None:
        point = (event["latitude"], event["longitude"])
    else:
        town = geography.find_town(event["city"])
        if town is None:
            return False
        point = (town["lat"], town["lon"])
    return bool(_sites_for_point([site], *point))


def unplaced(conn: sqlite3.Connection, *, today: date | None = None, limit: int = 2000) -> dict[str, Any]:
    """Upcoming events on no active site: without coordinates (by city text, with the town it matches) and with
    coordinates outside every site (by nearest town: the coverage gaps)."""
    today = today or utc_now().date()
    no_coords: dict[str, dict] = {}
    for e in _upcoming_unlinked(conn, today, coordinates=False, limit=limit):
        key = (e["city"] or "").strip() or "(ingen by)"
        group = no_coords.setdefault(key, {"city": key, "events": 0, "town": None, "examples": []})
        town = geography.find_town(e["city"])
        group["town"] = town["name"] if town else None
        group["events"] += 1
        if len(group["examples"]) < 3:
            group["examples"].append(e["title"])
    gaps: dict[str, dict] = {}
    for e in _upcoming_unlinked(conn, today, coordinates=True, limit=limit):
        near = nearest_town(e["latitude"], e["longitude"])
        key = near[0] if near else "ukendt"
        group = gaps.setdefault(key, {"town": key, "events": 0, "examples": []})
        group["events"] += 1
        if len(group["examples"]) < 3:
            group["examples"].append(e["title"])
    return {"without_coordinates": sorted(no_coords.values(), key=lambda g: -g["events"]),
            "outside_sites": sorted(gaps.values(), key=lambda g: -g["events"])}


def place_by_town(conn: sqlite3.Connection, *, today: date | None = None, now: datetime | None = None,
                  limit: int = 2000) -> dict[str, Any]:
    """Link upcoming events without coordinates to the active sites whose coverage contains their town centre, and
    remove such town links that no longer fit (a site moved or shrank). Events with coordinates are not touched."""
    now = now or utc_now()
    today = today or now.date()
    sites = list(conn.execute("SELECT * FROM sites WHERE active = 1"))
    distributor = Distributor(conn)
    linked = unlinked = unknown = 0
    towns_used: dict[str, int] = {}
    rows = conn.execute(
        "SELECT e.event_id, e.city FROM events e WHERE e.latitude IS NULL AND (e.start_date >= ? OR "
        "substr(COALESCE(e.end_datetime, ''), 1, 10) >= ?) "
        f"AND e.event_status NOT IN ({_DIST}) ORDER BY e.start_date LIMIT ?",
        (today.isoformat(), today.isoformat(), limit)).fetchall()
    for e in rows:
        town = geography.find_town(e["city"])
        if town is None:
            unknown += 1
            continue
        wanted = dict(_sites_for_point(sites, town["lat"], town["lon"]))
        current = {r[0] for r in conn.execute("SELECT site_id FROM event_site_links WHERE event_id = ? AND active = 1",
                                              (e["event_id"],))}
        for site_id, distance in wanted.items():
            if site_id not in current and distributor.set_link(e["event_id"], site_id, True, distance, now):
                linked += 1
                towns_used[town["name"]] = towns_used.get(town["name"], 0) + 1
        for site_id in current - set(wanted):
            if distributor.set_link(e["event_id"], site_id, False, 0.0, now):
                unlinked += 1
    if linked or unlinked:
        audit.record(conn, ACTOR, "distribution.town_placement", "events", "town",
                     {"linked": linked, "unlinked": unlinked, "towns": towns_used}, now)
    return {"checked": len(rows), "linked": linked, "unlinked": unlinked, "unknown_town": unknown,
            "towns": towns_used}


def refresh(conn: sqlite3.Connection, *, now: datetime | None = None) -> dict[str, int]:
    """Full coordinate-based recalculation of every site (catches anything a bulk import or an interrupted run
    left behind; unchanged links stay unchanged)."""
    return Distributor(conn).for_all(now).as_dict()


def site_counts(conn: sqlite3.Connection, *, today: date | None = None) -> list[dict]:
    today = today or utc_now().date()
    return [dict(r) for r in conn.execute(
        "SELECT s.site_id, s.domain, s.name, s.active, s.radius_km, (SELECT COUNT(*) FROM event_site_links l JOIN "
        "events e ON e.event_id = l.event_id WHERE l.site_id = s.site_id AND l.active = 1 AND e.start_date >= ? "
        f"AND e.event_status NOT IN ({_DIST})) AS upcoming FROM sites s ORDER BY s.domain", (today.isoformat(),))]
