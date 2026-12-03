"""The whole city at a glance: live counts from the city-wide road works layer, and the stretches of
road with the most works and closures right now. Built from the same TomTom copy the map shows, so the
numbers always match the map, and no extra request is made."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from hcl import config
from hcl.geo import distance_to_line_m

CLOSURES = ("roadClosed", "laneClosed")
_AREA_RE = re.compile(r"\(([^()]{3,40})\)")


@dataclass
class Hotspot:
    lat: float
    lon: float
    label: str | None  # from TomTom's own road descriptions; None when TomTom gave no names
    total: int  # works and closures within the radius, counted the way the spot view counts them
    closures: int
    planned: int
    roads: list[str] = field(default_factory=list)


@dataclass
class Pulse:
    works_now: int
    closures_now: int
    planned: int
    total: int
    hotspots: list[Hotspot]
    radius_m: int


def _coords(feature: dict) -> list[tuple[float, float]]:
    g = feature.get("geometry") or {}
    c = g.get("coordinates") or []
    if g.get("type") == "Point" and len(c) >= 2:
        return [(float(c[0]), float(c[1]))]
    if g.get("type") == "LineString":
        return [(float(p[0]), float(p[1])) for p in c if len(p) >= 2]
    return []


def _label(features: list[dict]) -> tuple[str | None, list[str]]:
    """The commonest area name TomTom puts in brackets ('Hitec City Road (Madhapur)'), else the commonest
    street it names, plus the commonest road numbers."""
    areas: Counter = Counter()
    streets: Counter = Counter()
    numbers: Counter = Counter()
    for f in features:
        p = f.get("properties") or {}
        for text in (p.get("from"), p.get("to")):
            if not text:
                continue
            for a in _AREA_RE.findall(text):
                areas[a.strip()] += 1
            street = _AREA_RE.sub("", text).strip(" ,-/")
            if street:
                streets[street] += 1
        for r in (p.get("roads") or "").split(","):
            if r.strip():
                numbers[r.strip()] += 1
    roads = [r for r, _n in numbers.most_common(2)]
    if areas:
        return areas.most_common(1)[0][0], roads
    if streets:
        return streets.most_common(1)[0][0], roads
    return (roads[0] if roads else None), roads[1:]


def pulse(geojson: dict | None, radius_m: int = config.ROADWORKS_RADIUS_M, top: int = 5) -> Pulse:
    feats = [f for f in (geojson or {}).get("features", []) if _coords(f)]

    def props(f):
        return f.get("properties") or {}

    works_now = sum(1 for f in feats if props(f).get("category") == "roadWorks" and props(f).get("when") != "future")
    closures_now = sum(1 for f in feats if props(f).get("category") in CLOSURES and props(f).get("when") != "future")
    planned = sum(1 for f in feats if props(f).get("when") == "future")

    # Greedy grouping: take the item with the most other items within the radius, then set those aside.
    mids = [_coords(f)[len(_coords(f)) // 2] for f in feats]  # (lon, lat)
    ref = math.radians(config.CENTER[0])
    kx, ky = 111_320 * math.cos(ref), 110_540  # metres per degree, flat enough at city scale
    r2 = radius_m * radius_m
    near: list[set[int]] = []
    for lon_i, lat_i in mids:
        near.append({j for j, (lon_j, lat_j) in enumerate(mids)
                     if ((lon_j - lon_i) * kx) ** 2 + ((lat_j - lat_i) * ky) ** 2 <= r2})
    pool = set(range(len(feats)))
    hotspots: list[Hotspot] = []
    while pool and len(hotspots) < top:
        best = max(pool, key=lambda i: (len(near[i] & pool), -i))
        group = near[best] & pool
        if len(group) < 2:  # a single item is not a hotspot
            break
        lon_c, lat_c = mids[best]
        inside = [f for f in feats if distance_to_line_m(lat_c, lon_c, _coords(f)) <= radius_m]
        label, roads = _label(inside)
        hotspots.append(Hotspot(
            lat=round(lat_c, 5), lon=round(lon_c, 5), label=label, roads=roads, total=len(inside),
            closures=sum(1 for f in inside if props(f).get("category") in CLOSURES),
            planned=sum(1 for f in inside if props(f).get("when") == "future"),
        ))
        pool -= group
    hotspots.sort(key=lambda h: -h.total)
    return Pulse(works_now, closures_now, planned, len(feats), hotspots, radius_m)
