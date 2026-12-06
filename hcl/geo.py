"""Distance helpers. Coordinates in lists are (lon, lat) like GeoJSON."""

from __future__ import annotations

import math

EARTH_R = 6371008.8  # mean Earth radius in metres


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = p2 - p1
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


def _project(lat: float, lon: float, ref_lat: float) -> tuple[float, float]:
    # local flat projection, accurate to well under 1% at city scale
    return (math.radians(lon) * EARTH_R * math.cos(math.radians(ref_lat)), math.radians(lat) * EARTH_R)


def _point_segment(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2
    t = max(0.0, min(1.0, t))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def distance_to_line_m(lat: float, lon: float, coords: list[tuple[float, float]]) -> float:
    """Shortest distance in metres from a point to a polyline of (lon, lat)."""
    if not coords:
        return math.inf
    if len(coords) == 1:
        return haversine_m(lat, lon, coords[0][1], coords[0][0])
    p = _project(lat, lon, lat)
    best = math.inf
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        best = min(best, _point_segment(p, _project(y1, x1, lat), _project(y2, x2, lat)))
    return best


def point_in_ring(lat: float, lon: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat):
            x_cross = (xj - xi) * (lat - yi) / ((yj - yi) or 1e-15) + xi
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def is_closed(coords: list[tuple[float, float]]) -> bool:
    return len(coords) >= 4 and coords[0] == coords[-1]


def bbox_around(lat: float, lon: float, half_size_m: float) -> tuple[float, float, float, float]:
    """(min_lon, min_lat, max_lon, max_lat) extending half_size_m each way."""
    dlat = math.degrees(half_size_m / EARTH_R)
    dlon = dlat / math.cos(math.radians(lat))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def bbox_ring(b: tuple[float, float, float, float]) -> list[list[float]]:
    w, s, e, n = b
    return [[w, s], [e, s], [e, n], [w, n], [w, s]]


def nearest_on_line(lat: float, lon: float, coords: list[tuple[float, float]]) -> tuple[float, float]:
    """The point of a polyline of (lon, lat) nearest to (lat, lon), as (lat, lon). A click on a road works line drawn
    5 pixels wide can land 100 m from the road at city zoom; this puts the spot back on the road."""
    if not coords:
        return lat, lon
    if len(coords) == 1:
        return coords[0][1], coords[0][0]
    kx = math.radians(1) * EARTH_R * math.cos(math.radians(lat))  # metres per degree of longitude here
    ky = math.radians(1) * EARTH_R  # metres per degree of latitude
    best, best_pt = math.inf, (lat, lon)
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        ax, ay, bx, by = (x1 - lon) * kx, (y1 - lat) * ky, (x2 - lon) * kx, (y2 - lat) * ky
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))
        px, py = ax + t * dx, ay + t * dy
        d = math.hypot(px, py)
        if d < best:
            best, best_pt = d, (lat + py / ky, lon + px / kx)
    return best_pt
