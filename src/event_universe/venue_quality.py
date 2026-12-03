"""Venue coordinate quality: five explicit statuses, human correction proposals, address evidence and a
geographic quality report. Nothing here verifies or moves a venue on its own; every change is a human action
that goes through VenueRegistry and the audit log."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from typing import Any

from . import audit
from .db import iso, transaction, utc_now
from .geo import haversine_km, validate_coordinates
from .venues import VenueError, VenueRegistry

STATUSES = ("unknown", "approximate", "official", "verified", "disputed")
LABELS = {
    "unknown": "Unknown (no coordinates)",
    "approximate": "Approximate",
    "official": "Official address point (DAR), not manually verified",
    "verified": "Manually verified",
    "disputed": "Disputed",
}
CLOSE_PAIR_M = 50
CLUSTER_RADIUS_M = 150
CLUSTER_MIN = 3


def venue_status(venue: Any) -> str:
    """Status from stored provenance only. Official DAR coordinates never count as verified."""
    if venue is None or venue["latitude"] is None:
        return "unknown"
    if venue["verification_status"] == "verified":
        return "verified"
    if venue["verification_status"] == "disputed":
        return "disputed"
    if (venue["coordinate_source"] or "").startswith("geocoder:dar"):
        return "official"
    return "approximate"


def status_detail(venue: Any) -> str:
    source = venue["coordinate_source"] or ""
    if venue["latitude"] is None:
        return "no coordinates"
    if source == "seed_approximate":
        return "approximate seed position (curated list, not an address point)"
    if source.startswith("geocoder:"):
        return f"address point from {source.split(':', 1)[1].upper()}"
    if source.startswith("manual"):
        return "position entered by a person"
    if source == "source":
        return "position reported by an event source"
    return source or "unknown source"


class VenueQuality:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # -- per venue ---------------------------------------------------------------------------------------
    def affected_events(self, venue_id: str, today: date) -> dict[str, int]:
        row = self.conn.execute(
            "SELECT COUNT(*) AS total, SUM(start_date >= ? AND event_status != 'cancelled') AS upcoming, "
            "SUM(coordinate_source = 'venue') AS inheriting, SUM(coordinate_source = 'venue' AND start_date >= ? AND "
            "event_status != 'cancelled') AS upcoming_inheriting, (SELECT COUNT(DISTINCT l.event_id) FROM "
            "event_site_links l JOIN events e ON e.event_id = l.event_id WHERE e.venue_id = ? AND l.active = 1) AS linked "
            "FROM events WHERE venue_id = ?", (today.isoformat(), today.isoformat(), venue_id, venue_id)).fetchone()
        return {k: row[k] or 0 for k in ("total", "upcoming", "inheriting", "upcoming_inheriting", "linked")}

    def evidence(self, venue: Any) -> list[dict]:
        """Stored geocoder answers for the venue's address: the address evidence behind an official position."""
        if not venue["address"]:
            return []
        rows = self.conn.execute(
            "SELECT provider, query_text, status, latitude, longitude, confidence, candidates_json, attribution, "
            "created_at FROM geocode_cache WHERE query_text LIKE ? ORDER BY created_at DESC LIMIT 5",
            (f"%{venue['address']}%",)).fetchall()
        result = []
        for r in rows:
            data = dict(r)
            data["candidates"] = json.loads(data.pop("candidates_json"))[:3]
            if r["latitude"] is not None and venue["latitude"] is not None:
                data["distance_m"] = round(haversine_km(venue["latitude"], venue["longitude"], r["latitude"],
                                                        r["longitude"]) * 1000)
            result.append(data)
        return result

    def nearby(self, venue: Any, within_m: float = 300) -> list[dict]:
        if venue["latitude"] is None:
            return []
        out = []
        for other in self.conn.execute("SELECT venue_id, name, latitude, longitude, verification_status, "
                                       "coordinate_source FROM venues WHERE venue_id != ? AND latitude IS NOT NULL",
                                       (venue["venue_id"],)):
            meters = haversine_km(venue["latitude"], venue["longitude"], other["latitude"], other["longitude"]) * 1000
            if meters <= within_m:
                out.append({"venue_id": other["venue_id"], "name": other["name"], "distance_m": round(meters),
                            "status": venue_status(other)})
        return sorted(out, key=lambda x: x["distance_m"])

    def proposals(self, venue_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM venue_coordinate_proposals WHERE venue_id = ? ORDER BY proposal_id DESC", (venue_id,))]

    # -- proposals ---------------------------------------------------------------------------------------
    def propose(self, venue_id: str, latitude: Any, longitude: Any, evidence: str, *, actor: str,
                now: datetime | None = None) -> int:
        try:
            lat, lon = validate_coordinates(float(str(latitude).replace(",", ".")),
                                            float(str(longitude).replace(",", ".")))
        except (TypeError, ValueError):
            raise VenueError("latitude and longitude must be valid decimal degrees") from None
        evidence = (evidence or "").strip()[:1000]
        if not evidence:
            raise VenueError("describe the evidence for the proposed position")
        venue = VenueRegistry(self.conn).get(venue_id)
        distance = None
        if venue["latitude"] is not None:
            distance = round(haversine_km(venue["latitude"], venue["longitude"], lat, lon) * 1000, 1)
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            if self.conn.execute("SELECT 1 FROM venue_coordinate_proposals WHERE venue_id = ? AND status = 'pending'",
                                 (venue_id,)).fetchone():
                raise VenueError("a proposal for this venue is already pending; accept or reject it first")
            cursor = self.conn.execute(
                "INSERT INTO venue_coordinate_proposals(venue_id, latitude, longitude, current_latitude, "
                "current_longitude, distance_m, evidence, proposed_by, proposed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (venue_id, lat, lon, venue["latitude"], venue["longitude"], distance, evidence, actor, now_s))
            audit.record(self.conn, actor, "venue.coordinates_proposed", "venue", venue_id,
                         {"proposal_id": cursor.lastrowid, "latitude": lat, "longitude": lon, "distance_m": distance,
                          "evidence": evidence}, now)
        return cursor.lastrowid

    def decide(self, proposal_id: int, *, accept: bool, actor: str, note: str = "",
               now: datetime | None = None) -> dict:
        note = (note or "").strip()[:1000]
        if not note:
            raise VenueError("a note is required")
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            proposal = self.conn.execute("SELECT * FROM venue_coordinate_proposals WHERE proposal_id = ?",
                                         (proposal_id,)).fetchone()
            if proposal is None or proposal["status"] != "pending":
                raise VenueError("this proposal is not pending")
            if accept:
                # The pin moves, but the new position is unverified until someone confirms it separately.
                VenueRegistry(self.conn).set_coordinates(
                    proposal["venue_id"], proposal["latitude"], proposal["longitude"], source="manual:proposal",
                    status="unverified", confidence=None, actor=actor,
                    reason=f"proposal {proposal_id} accepted: {note}", now=now)
                self.conn.execute("UPDATE venues SET verification_status = 'unverified' WHERE venue_id = ?",
                                  (proposal["venue_id"],))
            self.conn.execute("UPDATE venue_coordinate_proposals SET status = ?, decided_by = ?, decided_at = ?, "
                              "decision_note = ? WHERE proposal_id = ?",
                              ("accepted" if accept else "rejected", actor, now_s, note, proposal_id))
            audit.record(self.conn, actor, "venue.proposal_accepted" if accept else "venue.proposal_rejected", "venue",
                         proposal["venue_id"], {"proposal_id": proposal_id, "note": note}, now)
        return dict(proposal)

    # -- report ------------------------------------------------------------------------------------------
    def close_pairs(self, within_m: float = CLOSE_PAIR_M) -> list[dict]:
        venues = self.conn.execute("SELECT venue_id, name, latitude, longitude FROM venues WHERE latitude IS NOT NULL "
                                   "ORDER BY name").fetchall()
        pairs = []
        for i, a in enumerate(venues):
            for b in venues[i + 1:]:
                meters = haversine_km(a["latitude"], a["longitude"], b["latitude"], b["longitude"]) * 1000
                if meters <= within_m:
                    pairs.append({"a": dict(a), "b": dict(b), "distance_m": round(meters, 1),
                                  "identical": a["latitude"] == b["latitude"] and a["longitude"] == b["longitude"]})
        return sorted(pairs, key=lambda p: p["distance_m"])

    def clusters(self, radius_m: float = CLUSTER_RADIUS_M, minimum: int = CLUSTER_MIN) -> list[dict]:
        """Groups of at least `minimum` venues within `radius_m` of one venue: worth a look, not necessarily wrong."""
        venues = self.conn.execute("SELECT venue_id, name, latitude, longitude FROM venues WHERE latitude IS NOT NULL "
                                   "ORDER BY name").fetchall()
        groups: dict[frozenset, tuple[str, list]] = {}
        for center in venues:
            members = [v for v in venues if haversine_km(center["latitude"], center["longitude"], v["latitude"],
                                                         v["longitude"]) * 1000 <= radius_m]
            if len(members) >= minimum:
                groups.setdefault(frozenset(v["venue_id"] for v in members), (center["name"], members))
        return [{"center": name, "venues": [{"venue_id": v["venue_id"], "name": v["name"]} for v in members]}
                for key, (name, members) in groups.items() if not any(key < other for other in groups)]

    def report(self, today: date) -> dict:
        venues = [dict(v) for v in self.conn.execute("SELECT * FROM venues ORDER BY name")]
        counts = {s: 0 for s in STATUSES}
        unverified_with_events = []
        for v in venues:
            v["status"] = venue_status(v)
            counts[v["status"]] += 1
            if v["status"] != "verified":
                affected = self.affected_events(v["venue_id"], today)
                if affected["upcoming"]:
                    unverified_with_events.append({**v, "affected": affected})
        today_s = today.isoformat()
        active_sites = [dict(s) for s in self.conn.execute("SELECT * FROM sites WHERE active = 1")]
        outside = []
        for v in venues:
            if v["latitude"] is None or not active_sites:
                continue
            if all(haversine_km(v["latitude"], v["longitude"], s["latitude"], s["longitude"]) > s["radius_km"]
                   for s in active_sites):
                outside.append(v)
        return {
            "counts": counts,
            "total": len(venues),
            "unverified_with_events": sorted(unverified_with_events, key=lambda v: -v["affected"]["upcoming"]),
            "upcoming_events_unverified_venue": self.conn.execute(
                "SELECT COUNT(*) FROM events e JOIN venues v ON v.venue_id = e.venue_id WHERE e.start_date >= ? AND "
                "e.event_status != 'cancelled' AND v.verification_status != 'verified'", (today_s,)).fetchone()[0],
            "upcoming_events": self.conn.execute(
                "SELECT COUNT(*) FROM events WHERE start_date >= ? AND event_status != 'cancelled'",
                (today_s,)).fetchone()[0],
            "events_without_coordinates": [dict(r) for r in self.conn.execute(
                "SELECT event_id, COALESCE(display_title, canonical_title) AS title, start_date, venue_name FROM events "
                "WHERE latitude IS NULL AND start_date >= ? AND event_status != 'cancelled' ORDER BY start_date",
                (today_s,))],
            "events_without_venue": [dict(r) for r in self.conn.execute(
                "SELECT event_id, COALESCE(display_title, canonical_title) AS title, start_date, venue_name FROM events "
                "WHERE venue_id IS NULL AND start_date >= ? AND event_status != 'cancelled' ORDER BY start_date",
                (today_s,))],
            "venues_outside_sites": outside,
            "close_pairs": self.close_pairs(),
            "clusters": self.clusters(),
            "pending_proposals": [dict(r) for r in self.conn.execute(
                "SELECT p.*, v.name FROM venue_coordinate_proposals p JOIN venues v ON v.venue_id = p.venue_id WHERE "
                "p.status = 'pending' ORDER BY p.proposed_at")],
        }
