"""Geographic administration of all sites: map data, overlap analysis, coverage report, and previewed, versioned
changes of a site's center and radius with rollback. Distribution itself stays in ``Distributor``; this module
predicts its result, applies the change through ``SiteRegistry`` (which redistributes) and records the history."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from . import audit, coverage
from .coverage import Coverage, CoverageError
from .db import iso, transaction, utc_now
from .distribution import NON_DISTRIBUTABLE
from .sites import SiteError, SiteRegistry

PALETTE = ("#2563eb", "#db2777", "#059669", "#d97706", "#7c3aed", "#0891b2", "#dc2626", "#65a30d", "#c026d3",
           "#0d9488")
_DIST = ", ".join(f"'{s}'" for s in NON_DISTRIBUTABLE)
DATA = Path(__file__).resolve().parents[2] / "data"
# Postal-district suffixes ("København K", "Aarhus C") that may be dropped when looking up a town.
_DISTRICT = re.compile(r"\s+(c|k|v|s|n|ø|sv|nv|nø|sø)$")


class GeographyError(ValueError):
    pass


# -- offline base map and towns ----------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def town_list() -> tuple[dict, ...]:
    """Danish town centres (data/dk_towns.json; approximate, about ±1 km)."""
    try:
        return tuple(json.loads((DATA / "dk_towns.json").read_text(encoding="utf-8"))["towns"])
    except (OSError, ValueError, KeyError):
        return ()


def _town_key(name: str) -> str:
    text = re.sub(r"^\d{3,4}\s+", "", (name or "").strip().lower())
    return re.sub(r"\s+", " ", text.replace(".", ". ")).replace(" .", ".").strip()


@lru_cache(maxsize=1)
def _town_index() -> dict[str, dict]:
    index: dict[str, dict] = {}
    for town in town_list():
        for name in (town["name"], *town.get("aliases", ())):
            index.setdefault(_town_key(name), town)
    return index


def find_town(name: str | None) -> dict | None:
    """The town a free-text city field names ("8000 Aarhus C", "Kbh", "København K"), or None."""
    key = _town_key(name or "")
    if not key:
        return None
    index = _town_index()
    return index.get(key) or index.get(_DISTRICT.sub("", key))


@lru_cache(maxsize=1)
def basemap() -> dict:
    """Offline base map: land rings ([[lon, lat], ...]) of Denmark and the neighbouring coasts from Natural Earth
    (public domain, simplified), and the labelled towns. No third-party request is ever made for it."""
    try:
        raw = json.loads((DATA / "denmark_map.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"land": [], "neighbours": [], "towns": [], "source": ""}
    towns = [{"name": t["name"], "lat": t["lat"], "lon": t["lon"]} for t in town_list() if t.get("label")]
    return {"land": raw.get("denmark", []), "neighbours": raw.get("neighbours", []), "towns": towns,
            "source": raw.get("source", "")}


def _sites(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM sites ORDER BY created_at, domain"))


def _site(conn: sqlite3.Connection, site_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone()
    if row is None:
        raise GeographyError(f"unknown site {site_id}")
    return row


def _events(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.latitude, e.longitude, "
        f"e.start_datetime, e.event_status, e.event_status NOT IN ({_DIST}) AS distributable FROM events e "
        "WHERE e.latitude IS NOT NULL"))


def _links(conn: sqlite3.Connection) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for event_id, site_id in conn.execute("SELECT event_id, site_id FROM event_site_links WHERE active = 1"):
        out.setdefault(site_id, set()).add(event_id)
    return out


# -- map data --------------------------------------------------------------------------------------------------------

def map_data(conn: sqlite3.Connection, *, max_events: int = 3000) -> dict:
    sites = _sites(conn)
    links = _links(conn)
    areas = {s["site_id"]: coverage.from_site(s) for s in sites}
    active = [s for s in sites if s["active"]]
    out_sites = []
    for index, s in enumerate(sites):
        area = areas[s["site_id"]]
        out_sites.append({"id": s["site_id"], "domain": s["domain"], "name": s["name"], "city": s["city"],
                          "active": bool(s["active"]), "lat": s["latitude"], "lon": s["longitude"],
                          "radius_km": s["radius_km"], "kind": area.kind, "outline": area.outline(),
                          "color": PALETTE[index % len(PALETTE)], "version": s["version"],
                          "events": len(links.get(s["site_id"], ()))})
    events = []
    for e in _events(conn)[:max_events]:
        if not e["distributable"]:
            continue
        covering = [s["site_id"] for s in active if areas[s["site_id"]].contains(e["latitude"], e["longitude"])]
        events.append({"id": e["event_id"], "title": e["title"], "lat": e["latitude"], "lon": e["longitude"],
                       "sites": covering})
    venues = []
    for v in conn.execute("SELECT venue_id, name, latitude, longitude FROM venues WHERE latitude IS NOT NULL"):
        covering = [s["site_id"] for s in active if areas[s["site_id"]].contains(v["latitude"], v["longitude"])]
        venues.append({"id": v["venue_id"], "name": v["name"], "lat": v["latitude"], "lon": v["longitude"],
                       "sites": covering})
    return {"sites": out_sites, "events": events, "venues": venues}


# -- overlap and coverage --------------------------------------------------------------------------------------------

def overlaps(conn: sqlite3.Connection) -> list[dict]:
    """Every pair of active sites whose coverage overlaps, with area (circles only) and shared events."""
    sites = [s for s in _sites(conn) if s["active"]]
    links = _links(conn)
    out = []
    for i, a in enumerate(sites):
        for b in sites[i + 1:]:
            ca, cb = coverage.from_site(a), coverage.from_site(b)
            shared = links.get(a["site_id"], set()) & links.get(b["site_id"], set())
            area = None
            if not ca.polygon and not cb.polygon:
                area = coverage.circle_overlap_km2(ca, cb)
                if area <= 0 and not shared:
                    continue
            elif not shared:
                continue
            out.append({
                "a": a["domain"], "b": b["domain"], "a_id": a["site_id"], "b_id": b["site_id"],
                "distance_km": round(ca.distance_km(cb.latitude, cb.longitude), 1),
                "area_km2": None if area is None else round(area, 1),
                "share_of_a": None if area is None else round(100 * area / (math.pi * ca.radius_km ** 2), 1),
                "share_of_b": None if area is None else round(100 * area / (math.pi * cb.radius_km ** 2), 1),
                "shared_events": len(shared),
                "examples": [r[0] for r in conn.execute(
                    "SELECT COALESCE(display_title, canonical_title) FROM events WHERE event_id IN "
                    f"({', '.join('?' for _ in list(shared)[:5])}) ORDER BY start_datetime", list(shared)[:5])]
                if shared else []})
    return out


def coverage_report(conn: sqlite3.Connection) -> dict:
    sites = _sites(conn)
    active = [s for s in sites if s["active"]]
    areas = {s["site_id"]: coverage.from_site(s) for s in sites}
    links = _links(conn)
    per_site = []
    for s in sites:
        area = areas[s["site_id"]]
        venues = sum(1 for v in conn.execute("SELECT latitude, longitude FROM venues WHERE latitude IS NOT NULL")
                     if area.contains(v["latitude"], v["longitude"]))
        per_site.append({"site_id": s["site_id"], "domain": s["domain"], "name": s["name"], "active": bool(s["active"]),
                         "kind": area.kind, "radius_km": s["radius_km"],
                         "area_km2": None if area.polygon else round(math.pi * s["radius_km"] ** 2, 0),
                         "events": len(links.get(s["site_id"], ())), "venues": venues})
    events = [e for e in _events(conn) if e["distributable"]]
    counts = {e["event_id"]: sum(1 for s in active if areas[s["site_id"]].contains(e["latitude"], e["longitude"]))
              for e in events}
    uncovered_venues = [dict(v) for v in conn.execute(
        "SELECT venue_id, name, city, latitude, longitude FROM venues WHERE latitude IS NOT NULL ORDER BY name")
        if not any(areas[s["site_id"]].contains(v["latitude"], v["longitude"]) for s in active)]
    return {"sites": per_site,
            "events_with_coordinates": len(events),
            "events_without_coordinates": conn.execute(
                f"SELECT COUNT(*) FROM events WHERE latitude IS NULL AND event_status NOT IN ({_DIST})").fetchone()[0],
            "events_uncovered": [{"event_id": e["event_id"], "title": e["title"]} for e in events
                                 if counts[e["event_id"]] == 0],
            "events_multi_site": sum(1 for n in counts.values() if n > 1),
            "venues_uncovered": uncovered_venues}


# -- previewed changes -----------------------------------------------------------------------------------------------

def _proposal(site: sqlite3.Row, latitude: Any, longitude: Any, radius_km: Any) -> Coverage:
    try:
        proposed = coverage.build(latitude, longitude, radius_km)
    except CoverageError as exc:
        raise GeographyError(str(exc)) from None
    current = coverage.from_site(site)
    if current.polygon:
        raise GeographyError("this site uses a polygon; change it through a polygon revision, not the radius editor")
    return proposed


def preview(conn: sqlite3.Connection, site_id: str, latitude: Any, longitude: Any, radius_km: Any) -> dict:
    """What saving would do, computed exactly like ``Distributor.for_site`` but without writing anything."""
    site = _site(conn, site_id)
    proposed = _proposal(site, latitude, longitude, radius_km)
    current_links = _links(conn).get(site_id, set())
    events = {e["event_id"]: e for e in _events(conn)}
    active = bool(site["active"])
    inside = {eid for eid, e in events.items()
              if e["distributable"] and active and proposed.contains(e["latitude"], e["longitude"])}
    linked_distributable = {eid for eid in current_links if eid in events and events[eid]["distributable"]}
    entering = sorted(inside - current_links)
    leaving = sorted(linked_distributable - inside)
    others = [s for s in _sites(conn) if s["active"] and s["site_id"] != site_id]
    old = coverage.from_site(site)

    def overlap_with(area: Coverage) -> list[dict]:
        return [{"domain": o["domain"], "area_km2": round(coverage.circle_overlap_km2(area, coverage.from_site(o)), 1)}
                for o in others if not coverage.from_site(o).polygon
                and coverage.circle_overlap_km2(area, coverage.from_site(o)) > 0]

    def describe(ids: list[str]) -> list[dict]:
        return [{"event_id": i, "title": events[i]["title"], "start": events[i]["start_datetime"],
                 "distance_km": round(proposed.distance_km(events[i]["latitude"], events[i]["longitude"]), 1)}
                for i in ids[:50]]

    venues = list(conn.execute("SELECT venue_id, name, latitude, longitude FROM venues WHERE latitude IS NOT NULL"))
    venues_in = [v["name"] for v in venues if proposed.contains(v["latitude"], v["longitude"])
                 and not old.contains(v["latitude"], v["longitude"])]
    venues_out = [v["name"] for v in venues if old.contains(v["latitude"], v["longitude"])
                  and not proposed.contains(v["latitude"], v["longitude"])]
    return {"site_id": site_id, "domain": site["domain"], "version": site["version"], "active": active,
            "current": {"lat": site["latitude"], "lon": site["longitude"], "radius_km": site["radius_km"]},
            "proposed": {"lat": proposed.latitude, "lon": proposed.longitude, "radius_km": proposed.radius_km},
            "outline": proposed.outline(),
            "linked_before": len(current_links), "linked_after": len(current_links) + len(entering) - len(leaving),
            "entering": len(entering), "leaving": len(leaving), "staying": len(linked_distributable & inside),
            "entering_events": describe(entering), "leaving_events": describe(leaving),
            "venues_entering": venues_in[:50], "venues_leaving": venues_out[:50],
            "overlaps_before": overlap_with(old), "overlaps_after": overlap_with(proposed),
            "unchanged": (proposed.latitude, proposed.longitude, proposed.radius_km)
                         == (site["latitude"], site["longitude"], site["radius_km"])}


def apply(conn: sqlite3.Connection, site_id: str, latitude: Any, longitude: Any, radius_km: Any, *,
          expected_version: int, actor: str, note: str = "", clock: Callable[[], datetime] = utc_now,
          _action: str = "change", _rollback_of: int | None = None) -> dict:
    """Save a previewed change. Refused if the site changed since the preview (``expected_version``)."""
    now = clock()
    with transaction(conn):
        site = _site(conn, site_id)
        if site["version"] != expected_version:
            raise GeographyError(f"{site['domain']} changed since the preview (now version {site['version']}); "
                                 "preview again")
        plan = preview(conn, site_id, latitude, longitude, radius_km)
        if plan["unchanged"]:
            raise GeographyError("nothing to change")
        try:
            updated = SiteRegistry(conn).update(site_id, latitude=plan["proposed"]["lat"],
                                                longitude=plan["proposed"]["lon"],
                                                radius_km=plan["proposed"]["radius_km"], actor=actor, now=now)
        except SiteError as exc:
            raise GeographyError(str(exc)) from None
        linked_after = conn.execute("SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND active = 1",
                                    (site_id,)).fetchone()[0]
        result = "applied" if linked_after == plan["linked_after"] else "applied; distribution differed from preview"
        cursor = conn.execute(
            "INSERT INTO site_geography_history(site_id, action, rollback_of, site_version_before, site_version_after, "
            "old_latitude, old_longitude, old_radius_km, old_coverage_json, new_latitude, new_longitude, "
            "new_radius_km, new_coverage_json, linked_before, linked_after, entered, left_count, result, note, actor, "
            "changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (site_id, _action, _rollback_of, site["version"], updated.version, site["latitude"], site["longitude"],
             site["radius_km"], site["coverage_json"], updated.latitude, updated.longitude, updated.radius_km,
             updated.coverage_json, plan["linked_before"], linked_after, plan["entering"], plan["leaving"], result,
             note.strip()[:500], actor, iso(now)))
        audit.record(conn, actor, f"site.geography.{_action}", "site", site_id,
                     {"history_id": cursor.lastrowid, "radius_km": [site["radius_km"], updated.radius_km],
                      "center": [[site["latitude"], site["longitude"]], [updated.latitude, updated.longitude]],
                      "entered": plan["entering"], "left": plan["leaving"]}, now)
    return {"history_id": cursor.lastrowid, "result": result, "entered": plan["entering"], "left": plan["leaving"],
            "linked_before": plan["linked_before"], "linked_after": linked_after, "version": updated.version}


def rollback(conn: sqlite3.Connection, history_id: int, *, actor: str, note: str = "",
             clock: Callable[[], datetime] = utc_now) -> dict:
    """Restore the geography a site had before a recorded change. Recorded as a new change (history is kept)."""
    row = conn.execute("SELECT * FROM site_geography_history WHERE history_id = ?", (history_id,)).fetchone()
    if row is None:
        raise GeographyError(f"unknown history entry {history_id}")
    if json.loads(row["old_coverage_json"]).get("type") != "radius":
        raise GeographyError("polygon coverage is restored through a polygon revision")
    site = _site(conn, row["site_id"])
    return apply(conn, row["site_id"], row["old_latitude"], row["old_longitude"], row["old_radius_km"],
                 expected_version=site["version"], actor=actor, clock=clock, _action="rollback",
                 _rollback_of=history_id, note=note or f"rollback of change #{history_id}")


def history(conn: sqlite3.Connection, site_id: str | None = None, limit: int = 50) -> list[dict]:
    sql = ("SELECT h.*, s.domain FROM site_geography_history h JOIN sites s ON s.site_id = h.site_id"
           + (" WHERE h.site_id = ?" if site_id else "") + " ORDER BY h.history_id DESC LIMIT ?")
    return [dict(r) for r in conn.execute(sql, (site_id, limit) if site_id else (limit,))]
