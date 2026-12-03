from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from . import coverage
from .db import iso, transaction, utc_now
from .jobs import JobQueue

# Events in these states keep their existing links (so changes still reach sites) but gain no new ones.
NON_DISTRIBUTABLE = ("cancelled", "completed", "archived")
_EPSILON_KM = 1e-9


@dataclass
class DistributionResult:
    linked: list[tuple[str, str]] = field(default_factory=list)
    unlinked: list[tuple[str, str]] = field(default_factory=list)
    unchanged: int = 0
    skipped_no_coordinates: int = 0

    def merge(self, other: "DistributionResult") -> None:
        self.linked.extend(other.linked)
        self.unlinked.extend(other.unlinked)
        self.unchanged += other.unchanged
        self.skipped_no_coordinates = max(self.skipped_no_coordinates, other.skipped_no_coordinates)

    def as_dict(self) -> dict[str, int]:
        return {"linked": len(self.linked), "unlinked": len(self.unlinked),
                "unchanged": self.unchanged, "skipped_no_coordinates": self.skipped_no_coordinates}


class Distributor:
    """Maintains event↔site links from geography only. Never fetches or researches events."""

    def __init__(self, conn: sqlite3.Connection, queue: JobQueue | None = None):
        self.conn = conn
        self.queue = queue or JobQueue(conn)

    def for_event(self, event_id: str, now: datetime | None = None) -> DistributionResult:
        now_s = iso(now or utc_now())
        result = DistributionResult()
        with transaction(self.conn):
            event = self.conn.execute(
                "SELECT event_id, latitude, longitude, event_status FROM events WHERE event_id = ?",
                (event_id,)).fetchone()
            if event is None:
                raise LookupError(f"Unknown event {event_id}")
            if event["event_status"] in NON_DISTRIBUTABLE:
                return result
            if event["latitude"] is None:
                result.skipped_no_coordinates = 1
                return result
            for site in self.conn.execute("SELECT * FROM sites").fetchall():
                self._apply(event, site, now_s, result)
        return result

    def for_site(self, site_id: str, now: datetime | None = None) -> DistributionResult:
        now_s = iso(now or utc_now())
        result = DistributionResult()
        placeholders = ", ".join("?" for _ in NON_DISTRIBUTABLE)
        with transaction(self.conn):
            site = self.conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone()
            if site is None:
                raise LookupError(f"Unknown site {site_id}")
            linked_sql = (
                "SELECT e.event_id, e.latitude, e.longitude, e.event_status FROM events e "
                "JOIN event_site_links l ON l.event_id = e.event_id "
                "WHERE l.site_id = ? AND l.active = 1")
            if not site["active"]:
                for event in self.conn.execute(linked_sql, (site_id,)).fetchall():
                    self._apply(event, site, now_s, result)
                return result
            band_low, band_high = coverage.from_site(site).latitude_band()
            candidates = self.conn.execute(
                "SELECT event_id, latitude, longitude, event_status FROM events "
                f"WHERE latitude BETWEEN ? AND ? AND event_status NOT IN ({placeholders}) "
                f"UNION {linked_sql} AND e.event_status NOT IN ({placeholders})",
                (band_low, band_high, *NON_DISTRIBUTABLE,
                 site_id, *NON_DISTRIBUTABLE)).fetchall()
            for event in candidates:
                self._apply(event, site, now_s, result)
            result.skipped_no_coordinates = self.conn.execute(
                f"SELECT COUNT(*) FROM events WHERE latitude IS NULL "
                f"AND event_status NOT IN ({placeholders})", NON_DISTRIBUTABLE).fetchone()[0]
        return result

    def for_all(self, now: datetime | None = None) -> DistributionResult:
        result = DistributionResult()
        with transaction(self.conn):
            for row in self.conn.execute("SELECT site_id FROM sites ORDER BY created_at").fetchall():
                result.merge(self.for_site(row["site_id"], now))
        return result

    def set_link(self, event_id: str, site_id: str, active: bool, distance_km: float, now: datetime | None = None
                 ) -> bool:
        """Link or unlink one event and site explicitly (town-level placement of events without coordinates).
        Returns True when something changed; notifications are the same as for coordinate-based links."""
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            link = self.conn.execute("SELECT * FROM event_site_links WHERE event_id = ? AND site_id = ?",
                                     (event_id, site_id)).fetchone()
            if active and link is None:
                version = 1
                self.conn.execute(
                    "INSERT INTO event_site_links(event_id, site_id, distance_km, active, link_version, linked_at, "
                    "updated_at) VALUES (?, ?, ?, 1, 1, ?, ?)", (event_id, site_id, distance_km, now_s, now_s))
            elif active and not link["active"]:
                version = link["link_version"] + 1
                self.conn.execute(
                    "UPDATE event_site_links SET active = 1, distance_km = ?, link_version = ?, linked_at = ?, "
                    "unlinked_at = NULL, updated_at = ? WHERE event_id = ? AND site_id = ?",
                    (distance_km, version, now_s, now_s, event_id, site_id))
            elif not active and link is not None and link["active"]:
                version = link["link_version"] + 1
                self.conn.execute(
                    "UPDATE event_site_links SET active = 0, link_version = ?, unlinked_at = ?, updated_at = ? "
                    "WHERE event_id = ? AND site_id = ?", (version, now_s, now_s, event_id, site_id))
            else:
                return False
            self._notify("event_site_linked" if active else "event_site_unlinked", event_id, site_id, version, now_s)
        return True

    def _apply(self, event: sqlite3.Row, site: sqlite3.Row, now_s: str,
               result: DistributionResult) -> None:
        if event["latitude"] is None:
            return
        event_id, site_id = event["event_id"], site["site_id"]
        area = coverage.from_site(site)
        distance = round(area.distance_km(event["latitude"], event["longitude"]), 3)
        inside = bool(site["active"]) and (area.contains(event["latitude"], event["longitude"]) if area.polygon
                                            else distance <= site["radius_km"] + _EPSILON_KM)
        link = self.conn.execute(
            "SELECT * FROM event_site_links WHERE event_id = ? AND site_id = ?",
            (event_id, site_id)).fetchone()
        if inside:
            if link is None:
                version = 1
                self.conn.execute(
                    "INSERT INTO event_site_links(event_id, site_id, distance_km, active, link_version, "
                    "linked_at, updated_at) VALUES (?, ?, ?, 1, 1, ?, ?)",
                    (event_id, site_id, distance, now_s, now_s))
            elif not link["active"]:
                version = link["link_version"] + 1
                self.conn.execute(
                    "UPDATE event_site_links SET active = 1, distance_km = ?, link_version = ?, "
                    "linked_at = ?, unlinked_at = NULL, updated_at = ? WHERE event_id = ? AND site_id = ?",
                    (distance, version, now_s, now_s, event_id, site_id))
            else:
                if link["distance_km"] != distance:
                    self.conn.execute(
                        "UPDATE event_site_links SET distance_km = ?, updated_at = ? "
                        "WHERE event_id = ? AND site_id = ?", (distance, now_s, event_id, site_id))
                result.unchanged += 1
                return
            result.linked.append((event_id, site_id))
            self._notify("event_site_linked", event_id, site_id, version, now_s)
        elif link is not None and link["active"]:
            version = link["link_version"] + 1
            self.conn.execute(
                "UPDATE event_site_links SET active = 0, distance_km = ?, link_version = ?, "
                "unlinked_at = ?, updated_at = ? WHERE event_id = ? AND site_id = ?",
                (distance, version, now_s, now_s, event_id, site_id))
            result.unlinked.append((event_id, site_id))
            self._notify("event_site_unlinked", event_id, site_id, version, now_s)

    def _notify(self, job_type: str, event_id: str, site_id: str, link_version: int, now_s: str | None = None) -> None:
        self.queue.enqueue(job_type, {"event_id": event_id, "site_id": site_id,
                                      "link_version": link_version},
                           f"{job_type}:{event_id}:{site_id}:{link_version}",
                           now=datetime.fromisoformat(now_s) if now_s else None)
