"""The building at the clicked point, from OpenStreetMap: its outline (footprint), area, floors, height,
address and the named campus or site around it, such as an IT park.

The footprint is exactly what volunteers drew in OpenStreetMap. Floors, height and addresses appear only
where someone has added them, and the app says so instead of guessing."""

from __future__ import annotations

import math
import time

from hcl.cache import ok_result, ttl_cache
from hcl.geo import distance_to_line_m, point_in_ring
from hcl.http import SourceError, now_iso
from hcl.models import Building, Footprint, SiteFeature, SourceResult
from hcl.sources import meta
from hcl.sources.osm import run_overpass

NEAR_M = 60  # buildings looked at around the click
PICK_M = 40  # nearest building used when the click is not inside one

# Tags worth showing, in this order, with plain names
FACTS = [
    ("building", "Building type"),
    ("building:use", "Used as"),
    ("building:levels", "Floors above ground"),
    ("building:levels:underground", "Floors below ground"),
    ("height", "Height (m)"),
    ("roof:levels", "Roof floors"),
    ("start_date", "Built or started"),
    ("construction", "Being built as"),
    ("operator", "Operator"),
    ("owner", "Owner"),
    ("addr:housenumber", "House number"),
    ("addr:street", "Street"),
    ("addr:suburb", "Area"),
    ("addr:city", "City"),
    ("addr:postcode", "PIN code"),
    ("website", "Website"),
    ("contact:website", "Website"),
    ("wikidata", "Wikidata"),
]

SKIP_AREAS = {"boundary", "admin_level", "place", "highway", "natural", "waterway", "water", "route"}


def query(lat: float, lon: float) -> str:
    return (
        "[out:json][timeout:25];"
        f"(way(around:{NEAR_M},{lat},{lon})[\"building\"];"
        f"relation(around:{NEAR_M},{lat},{lon})[\"building\"][\"type\"=\"multipolygon\"];)->.b;"
        ".b out tags geom meta;"
        f"is_in({lat},{lon})->.a;"
        "(way(pivot.a)[\"name\"];relation(pivot.a)[\"name\"];)->.n;"
        ".n out tags geom meta;"
    )


def _stitch(parts: list[list[tuple[float, float]]]) -> list[tuple[float, float]]:
    """Joins the outer ways of a multipolygon into one ring (good enough for area and outline)."""
    parts = [p for p in parts if len(p) >= 2]
    if not parts:
        return []
    closed = [p for p in parts if p[0] == p[-1] and len(p) >= 4]
    if closed:
        return max(closed, key=len)
    ring = list(parts.pop(0))
    while parts:
        for i, p in enumerate(parts):
            if p[0] == ring[-1]:
                ring += p[1:]
            elif p[-1] == ring[-1]:
                ring += list(reversed(p))[1:]
            else:
                continue
            parts.pop(i)
            break
        else:
            break
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


def _ring(el: dict) -> list[tuple[float, float]]:
    if el.get("type") == "way":
        return [(float(g["lon"]), float(g["lat"])) for g in el.get("geometry") or [] if "lat" in g]
    parts = [[(float(g["lon"]), float(g["lat"])) for g in m.get("geometry") or [] if "lat" in g]
             for m in el.get("members") or [] if m.get("role") in ("outer", "") and m.get("type") == "way"]
    return _stitch(parts)


def area_perimeter(ring: list[tuple[float, float]]) -> tuple[float, float]:
    """Square metres and metres, on a flat local projection (accurate to well under 1% at building scale)."""
    if len(ring) < 4:
        return 0.0, 0.0
    lat0 = sum(p[1] for p in ring) / len(ring)
    kx, ky = 111_320 * math.cos(math.radians(lat0)), 110_540
    pts = [(lon * kx, lat * ky) for lon, lat in ring]
    area = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:]))) / 2
    perim = sum(math.hypot(x2 - x1, y2 - y1) for (x1, y1), (x2, y2) in zip(pts, pts[1:]))
    return area, perim


def _footprint(el: dict, lat: float, lon: float) -> Footprint | None:
    ring = _ring(el)
    if len(ring) < 4 or ring[0] != ring[-1]:
        return None
    area, perim = area_perimeter(ring)
    inside = point_in_ring(lat, lon, ring)
    tags = el.get("tags") or {}
    return Footprint(
        osm_id=f"{el['type']}/{el['id']}", name=tags.get("name") or tags.get("name:en"), tags=tags, ring=ring,
        area_m2=round(area, 1), perimeter_m=round(perim, 1),
        distance_m=0 if inside else round(distance_to_line_m(lat, lon, ring)),
        last_edited=el.get("timestamp"),
    )


def parse(body: dict, lat: float, lon: float) -> Building:
    buildings: list[Footprint] = []
    areas: list[Footprint] = []
    for el in body.get("elements") or []:
        fp = _footprint(el, lat, lon)
        if fp is None:
            continue
        tags = fp.tags
        if "building" in tags:
            buildings.append(fp)
        if fp.name and not (SKIP_AREAS & set(tags)) and fp.distance_m == 0:
            areas.append(fp)
    inside = [b for b in buildings if b.distance_m == 0]
    if inside:
        building = min(inside, key=lambda b: b.area_m2)  # a tower inside a podium: the tower
    else:
        near = [b for b in buildings if b.distance_m <= PICK_M]
        building = min(near, key=lambda b: (b.distance_m, b.area_m2)) if near else None
    complexes = [a for a in areas if building is None or a.osm_id != building.osm_id]
    if building is not None:  # the campus must be bigger than the building itself
        complexes = [a for a in complexes if a.area_m2 > building.area_m2 * 1.2]
    complex_ = min(complexes, key=lambda a: a.area_m2) if complexes else None
    if complex_ and complex_.area_m2 > 4_000_000:  # bigger than 4 km²: a district, not a campus
        complex_ = None
    if complex_ is not None and complex_.name:
        name, origin = complex_.name, "complex"
    elif building is not None and building.name:
        name, origin = building.name, "building"
    else:
        name, origin = None, "none"
    return Building(building=building, complex=complex_, search_name=name, search_from=origin,
                    context=parse_context(body))


GATES = {"gate", "lift_gate", "swing_gate", "sliding_gate", "turnstile"}


def parse_context(body: dict) -> list[SiteFeature]:
    """Buildings, roads, parking, entrances and gates around the click, for the site plan sheet."""
    out: list[SiteFeature] = []
    seen: set[str] = set()
    for el in body.get("elements") or []:
        tags = el.get("tags") or {}
        oid = f"{el.get('type')}/{el.get('id')}"
        if oid in seen or el.get("type") == "area":
            continue
        name = tags.get("name") or tags.get("name:en") or tags.get("ref")
        if el.get("type") == "node" and el.get("lat") is not None:
            if "entrance" in tags:
                kind = "entrance"
            elif tags.get("barrier") in GATES:
                kind = "gate"
            else:
                continue
            seen.add(oid)
            out.append(SiteFeature(kind, name, [(float(el["lon"]), float(el["lat"]))], tags, oid))
            continue
        if "building" in tags or tags.get("amenity") == "parking":
            ring = _ring(el)
            if len(ring) >= 4:
                seen.add(oid)
                out.append(SiteFeature("building" if "building" in tags else "parking", name, ring, tags, oid))
        elif "highway" in tags and el.get("type") == "way":
            line = [(float(g["lon"]), float(g["lat"])) for g in el.get("geometry") or [] if "lat" in g]
            if len(line) >= 2:
                seen.add(oid)
                out.append(SiteFeature("road", tags.get("name") or tags.get("ref"), line, tags, oid))
    return out[:600]


@ttl_cache(6 * 3600, keep=ok_result)
def at_point(lat: float, lon: float) -> SourceResult:
    started = time.time()
    try:
        body = run_overpass(query(lat, lon), timeout=25)
    except SourceError as e:
        return SourceResult("error", meta.BUILDING, now_iso(), message=str(e), seconds=time.time() - started)
    return result_from(body, lat, lon, started)


def result_from(body: dict, lat: float, lon: float, started: float) -> SourceResult:
    data = parse(body, lat, lon)
    took = time.time() - started
    as_of = (body.get("osm3s") or {}).get("timestamp_osm_base")
    if data.building is None and data.complex is None:
        return SourceResult("empty", meta.BUILDING, now_iso(), as_of=as_of, data=data, seconds=took,
                            message=f"No building is mapped in OpenStreetMap at this spot or within {PICK_M} m.")
    return SourceResult("ok", meta.BUILDING, now_iso(), as_of=as_of, data=data, seconds=took)


def facts(fp: Footprint) -> list[tuple[str, str]]:
    out, seen = [], set()
    for key, label in FACTS:
        v = fp.tags.get(key)
        if v and label not in seen:
            seen.add(label)
            out.append((label, v.replace("_", " ") if key in ("building", "building:use", "construction") else v))
    return out


def geojson(fp: Footprint) -> dict:
    props = {"osm_id": fp.osm_id, "name": fp.name, "area_m2": fp.area_m2, "perimeter_m": fp.perimeter_m,
             "source": "© OpenStreetMap contributors, ODbL 1.0"}
    props.update({k: v for k, v in fp.tags.items() if k != "name"})
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": props,
        "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in fp.ring]]}}]}


def kml(fp: Footprint) -> str:
    from html import escape

    coords = " ".join(f"{lon:.7f},{lat:.7f},0" for lon, lat in fp.ring)
    name = escape(fp.name or fp.osm_id)
    desc = escape(f"{fp.area_m2:,.0f} m² footprint, from OpenStreetMap ({fp.osm_id}). © OpenStreetMap contributors, ODbL.")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f"<name>{name}</name><Style id=\"fp\"><LineStyle><color>ff455e1e</color><width>3</width></LineStyle>"
        "<PolyStyle><color>55455e1e</color></PolyStyle></Style>"
        f"<Placemark><name>{name}</name><description>{desc}</description><styleUrl>#fp</styleUrl>"
        f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{coords}</coordinates></LinearRing></outerBoundaryIs>"
        "</Polygon></Placemark></Document></kml>\n"
    )


def from_place(place, lat: float, lon: float) -> SourceResult | None:
    """When Overpass is busy: the outline Nominatim returned with the address, if it is a building or a named site."""
    geo = getattr(place, "geometry", None) or {}
    if geo.get("type") == "Polygon":
        ring = [(float(x), float(y)) for x, y in (geo.get("coordinates") or [[]])[0]]
    elif geo.get("type") == "MultiPolygon":
        polys = geo.get("coordinates") or []
        ring = [(float(x), float(y)) for x, y in max(polys, key=lambda pg: len(pg[0]))[0]] if polys else []
    else:
        return None
    if len(ring) < 4:
        return None
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    tags = dict(getattr(place, "extratags", None) or {})
    if place.category == "building" and "building" not in tags:
        tags["building"] = place.kind or "yes"
    if place.name:
        tags.setdefault("name", place.name)
    area, perim = area_perimeter(ring)
    if area > 4_000_000:
        return None
    inside = point_in_ring(lat, lon, ring)
    fp = Footprint(osm_id=place.osm_id or "", name=place.name, tags=tags, ring=ring, area_m2=round(area, 1),
                   perimeter_m=round(perim, 1), distance_m=0 if inside else round(distance_to_line_m(lat, lon, ring)))
    if "building" in tags:
        data = Building(building=fp, complex=None, search_name=fp.name, search_from="building" if fp.name else "none")
    else:
        data = Building(building=None, complex=fp, search_name=fp.name, search_from="complex" if fp.name else "none")
    return SourceResult("ok", meta.BUILDING_NOMINATIM, now_iso(), data=data,
                        message="Overpass was busy, so this outline comes from the address lookup.")
