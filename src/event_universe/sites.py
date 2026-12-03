from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import audit
from .db import iso, transaction, utc_now
from .distribution import Distributor
from .geo import validate_coordinates, validate_radius
from .normalize import normalize_domain


class SiteError(ValueError):
    pass


def _label(value: str, what: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > 80:
        raise SiteError(f"the {what} is longer than 80 characters")
    return text


@dataclass(frozen=True)
class Site:
    site_id: str
    domain: str
    latitude: float
    longitude: float
    radius_km: float
    active: bool
    version: int
    created_at: str
    updated_at: str
    name: str = ""
    city: str = ""
    coverage_json: str = '{"type": "radius"}'

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Site":
        return cls(row["site_id"], row["domain"], row["latitude"], row["longitude"],
                   row["radius_km"], bool(row["active"]), row["version"], row["created_at"],
                   row["updated_at"], row["name"], row["city"], row["coverage_json"])


class SiteRegistry:
    """A site is a domain with a name, a city and a geographic coverage (center + radius, or a polygon). Its brand,
    features and settings are versioned configuration (site_config.py); events stay in the central database."""

    def __init__(self, conn: sqlite3.Connection, distributor: Distributor | None = None):
        self.conn = conn
        self.distributor = distributor or Distributor(conn)

    def add(self, domain: str, latitude: float, longitude: float, radius_km: float, *,
            active: bool = True, actor: str = "admin", now: datetime | None = None, name: str = "",
            city: str = "") -> Site:
        try:
            domain = normalize_domain(domain)
            lat, lon = validate_coordinates(latitude, longitude)
            radius = validate_radius(radius_km)
        except ValueError as exc:
            raise SiteError(str(exc)) from None
        name, city = _label(name or domain, "name"), _label(city, "city")
        now_s = iso(now or utc_now())
        site_id = str(uuid.uuid4())
        with transaction(self.conn):
            if self.conn.execute("SELECT 1 FROM sites WHERE domain = ?", (domain,)).fetchone():
                raise SiteError(f"{domain} is already registered")
            self.conn.execute(
                "INSERT INTO sites(site_id, domain, latitude, longitude, radius_km, active, version, "
                "created_at, updated_at, name, city) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (site_id, domain, lat, lon, radius, int(active), now_s, now_s, name, city))
            created = {"domain": domain, "latitude": lat, "longitude": lon, "radius_km": radius,
                       "active": active, "name": name, "city": city}
            self._history(site_id, 1, actor, {"created": created}, now_s)
            audit.record(self.conn, actor, "site.created", "site", site_id, created, now)
            if active:
                self.distributor.for_site(site_id, now)
        return self.get(site_id)

    def update(self, site_ref: str, *, latitude: float | None = None, longitude: float | None = None,
               radius_km: float | None = None, actor: str = "admin", now: datetime | None = None,
               coverage_json: str | None = None) -> Site:
        if latitude is None and longitude is None and radius_km is None and coverage_json is None:
            raise SiteError("Nothing to update")
        with transaction(self.conn):
            site = self.resolve(site_ref)
            try:
                lat, lon = validate_coordinates(
                    site.latitude if latitude is None else latitude,
                    site.longitude if longitude is None else longitude)
                radius = site.radius_km if radius_km is None else validate_radius(radius_km)
            except ValueError as exc:
                raise SiteError(str(exc)) from None
            area = site.coverage_json if coverage_json is None else coverage_json
            changes = {name: [old, new] for name, old, new in (
                ("latitude", site.latitude, lat), ("longitude", site.longitude, lon),
                ("radius_km", site.radius_km, radius), ("coverage", site.coverage_json, area)) if old != new}
            if not changes:
                return site
            self._write(site, actor, now, changes, latitude=lat, longitude=lon, radius_km=radius,
                        coverage_json=area)
        return self.get(site.site_id)

    def set_identity(self, site_ref: str, *, name: str, city: str, actor: str = "admin",
                     now: datetime | None = None) -> Site:
        name, city = _label(name, "name"), _label(city, "city")
        with transaction(self.conn):
            site = self.resolve(site_ref)
            changes = {k: [old, new] for k, old, new in (("name", site.name, name), ("city", site.city, city))
                       if old != new}
            if not changes:
                return site
            self._write(site, actor, now, changes, name=name, city=city)
        return self.get(site.site_id)

    def set_active(self, site_ref: str, active: bool, *, actor: str = "admin",
                   now: datetime | None = None) -> Site:
        with transaction(self.conn):
            site = self.resolve(site_ref)
            if site.active == active:
                return site
            self._write(site, actor, now, {"active": [site.active, active]}, active=int(active))
        return self.get(site.site_id)

    def get(self, site_id: str) -> Site:
        row = self.conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone()
        if row is None:
            raise SiteError(f"Unknown site {site_id}")
        return Site.from_row(row)

    def resolve(self, site_ref: str) -> Site:
        """Find a site by id or by domain."""
        row = self.conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_ref,)).fetchone()
        if row is None:
            try:
                domain = normalize_domain(site_ref)
            except ValueError:
                raise SiteError(f"Unknown site {site_ref!r}") from None
            row = self.conn.execute("SELECT * FROM sites WHERE domain = ?", (domain,)).fetchone()
        if row is None:
            raise SiteError(f"Unknown site {site_ref!r}")
        return Site.from_row(row)

    def list(self, *, active_only: bool = False) -> list[Site]:
        sql = "SELECT * FROM sites" + (" WHERE active = 1" if active_only else "") + " ORDER BY domain"
        return [Site.from_row(row) for row in self.conn.execute(sql)]

    def _write(self, site: Site, actor: str, now: datetime | None, changes: dict[str, Any],
               **columns: Any) -> None:
        now_s = iso(now or utc_now())
        version = site.version + 1
        assignments = ", ".join(f"{name} = ?" for name in columns)
        self.conn.execute(
            f"UPDATE sites SET {assignments}, version = ?, updated_at = ? WHERE site_id = ?",
            (*columns.values(), version, now_s, site.site_id))
        self._history(site.site_id, version, actor, changes, now_s)
        audit.record(self.conn, actor, "site.updated", "site", site.site_id, changes, now)
        self.distributor.for_site(site.site_id, now)

    def _history(self, site_id: str, version: int, actor: str, change: dict[str, Any],
                 now_s: str) -> None:
        self.conn.execute(
            "INSERT INTO site_changes(site_id, version, actor, change_json, changed_at) "
            "VALUES (?, ?, ?, ?, ?)", (site_id, version, actor, json.dumps(change, sort_keys=True), now_s))
