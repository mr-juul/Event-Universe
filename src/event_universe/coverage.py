"""Geographic coverage of a site: a circle (center + radius, the default) or a polygon (stored for future use;
distribution already honours it). Circles are evaluated with great-circle distance, exactly as before Phase 8.0."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Mapping

from .geo import EARTH_RADIUS_KM, haversine_km, validate_coordinates, validate_radius

EPSILON_KM = 1e-9
KM_PER_DEGREE_LATITUDE = 110.574
MAX_POLYGON_POINTS = 500


class CoverageError(ValueError):
    pass


@dataclass(frozen=True)
class Coverage:
    latitude: float
    longitude: float
    radius_km: float
    polygon: tuple[tuple[float, float], ...] | None = None  # (lon, lat) pairs, GeoJSON order, closed

    @property
    def kind(self) -> str:
        return "polygon" if self.polygon else "radius"

    def distance_km(self, lat: float, lon: float) -> float:
        return haversine_km(lat, lon, self.latitude, self.longitude)

    def contains(self, lat: float, lon: float) -> bool:
        if self.polygon:
            return point_in_polygon(lon, lat, self.polygon)
        return self.distance_km(lat, lon) <= self.radius_km + EPSILON_KM

    def latitude_band(self) -> tuple[float, float]:
        if self.polygon:
            lats = [p[1] for p in self.polygon]
            return min(lats) - 0.01, max(lats) + 0.01
        band = self.radius_km / KM_PER_DEGREE_LATITUDE + 0.01
        return self.latitude - band, self.latitude + band

    def outline(self, points: int = 72) -> list[list[float]]:
        """[lon, lat] ring for drawing: the polygon itself, or the geodesic circle."""
        if self.polygon:
            return [list(p) for p in self.polygon]
        return circle_ring(self.latitude, self.longitude, self.radius_km, points)

    def to_json(self) -> str:
        if self.polygon:
            return json.dumps({"type": "polygon", "coordinates": [list(p) for p in self.polygon]})
        return json.dumps({"type": "radius"})


def parse_polygon(raw: Any) -> tuple[tuple[float, float], ...]:
    if not isinstance(raw, list) or len(raw) < 3:
        raise CoverageError("a polygon needs at least three [longitude, latitude] points")
    if len(raw) > MAX_POLYGON_POINTS:
        raise CoverageError(f"a polygon may have at most {MAX_POLYGON_POINTS} points")
    points = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise CoverageError("polygon points must be [longitude, latitude] pairs")
        try:
            lat, lon = validate_coordinates(item[1], item[0])
        except ValueError as exc:
            raise CoverageError(str(exc)) from None
        points.append((lon, lat))
    if points[0] != points[-1]:
        points.append(points[0])
    if len(set(points)) < 3 or abs(_planar_area(points)) < 1e-12:
        raise CoverageError("the polygon has no area")
    return tuple(points)


def from_site(row: Mapping[str, Any]) -> Coverage:
    raw = row["coverage_json"] if "coverage_json" in row.keys() else '{"type": "radius"}'
    data = json.loads(raw or '{"type": "radius"}')
    polygon = parse_polygon(data["coordinates"]) if data.get("type") == "polygon" else None
    return Coverage(row["latitude"], row["longitude"], row["radius_km"], polygon)


def build(latitude: Any, longitude: Any, radius_km: Any, polygon: Any = None) -> Coverage:
    try:
        lat, lon = validate_coordinates(latitude, longitude)
        radius = validate_radius(radius_km)
    except ValueError as exc:
        raise CoverageError(str(exc)) from None
    return Coverage(lat, lon, radius, parse_polygon(polygon) if polygon is not None else None)


def point_in_polygon(x: float, y: float, ring: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _planar_area(ring: list[tuple[float, float]]) -> float:
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:])) / 2


def destination(lat: float, lon: float, bearing_deg: float, distance_km: float) -> tuple[float, float]:
    phi1, lam1, theta = math.radians(lat), math.radians(lon), math.radians(bearing_deg)
    delta = distance_km / EARTH_RADIUS_KM
    phi2 = math.asin(math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta))
    lam2 = lam1 + math.atan2(math.sin(theta) * math.sin(delta) * math.cos(phi1),
                             math.cos(delta) - math.sin(phi1) * math.sin(phi2))
    return math.degrees(phi2), (math.degrees(lam2) + 540) % 360 - 180


def circle_ring(lat: float, lon: float, radius_km: float, points: int = 72) -> list[list[float]]:
    ring = []
    for i in range(points):
        p_lat, p_lon = destination(lat, lon, 360 * i / points, radius_km)
        ring.append([round(p_lon, 6), round(p_lat, 6)])
    ring.append(ring[0])
    return ring


def circle_area_km2(radius_km: float) -> float:
    """Spherical cap area; differs from pi*r^2 by < 0.01 % at city radii."""
    return 2 * math.pi * EARTH_RADIUS_KM ** 2 * (1 - math.cos(radius_km / EARTH_RADIUS_KM))


def circle_overlap_km2(a: Coverage, b: Coverage) -> float:
    """Lens area of two circles from their great-circle center distance (planar formula: accurate to well under 1 %
    for radii below a few hundred km). Polygons are not supported here."""
    d = haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)
    r1, r2 = a.radius_km, b.radius_km
    if d >= r1 + r2:
        return 0.0
    if d <= abs(r1 - r2):
        return math.pi * min(r1, r2) ** 2
    part1 = r1 ** 2 * math.acos((d * d + r1 * r1 - r2 * r2) / (2 * d * r1))
    part2 = r2 ** 2 * math.acos((d * d + r2 * r2 - r1 * r1) / (2 * d * r2))
    part3 = 0.5 * math.sqrt((-d + r1 + r2) * (d + r1 - r2) * (d - r1 + r2) * (d + r1 + r2))
    return part1 + part2 - part3
