"""Construction mapped in OpenStreetMap, via the Overpass API."""

from __future__ import annotations

import math
import re
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

from hcl import config
from hcl.cache import ok_result, ttl_cache
from hcl.geo import distance_to_line_m, haversine_m, is_closed, point_in_ring
from hcl.http import SourceError, json_or_none, now_iso, request
from hcl.models import AdminArea, Layer, OsmSite, OsmSpot, SourceResult
from hcl.sources import meta

# Public Overpass servers, tried in order when one is busy or down.
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
BUILDING_NEAR_M = 200  # buildings, roads, entrances and parking drawn on the site plan sheet

FILTERS = [
    "[landuse=construction]",
    "[building=construction]",
    "[highway=construction]",
    "[railway=construction]",
    "[construction]",
]

DETAIL_KEYS = [
    ("construction", "Type being built"),
    ("building:levels", "Floors (mapped)"),
    ("height", "Height (mapped)"),
    ("start_date", "Start date (mapped)"),
    ("opening_date", "Opening date (mapped)"),
    ("operator", "Operator"),
    ("developer", "Developer"),
    ("ref", "Reference"),
    ("description", "Description"),
]


HEDGE_AFTER_S = 4.0  # a server that hasn't answered by then gets company: the next server is asked too
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="overpass")


def _ask(endpoint: str, query: str, timeout: float) -> dict:
    r = request(
        "POST",
        endpoint,
        data={"data": query},
        headers={"User-Agent": config.user_agent(), "Accept": "application/json"},
        timeout=timeout,
    )
    if r.status_code != 200:
        raise SourceError(f"Overpass returned {r.status_code} (busy or rate-limited).")
    body = json_or_none(r)
    if not isinstance(body, dict) or not isinstance(body.get("elements"), list):
        raise SourceError("Overpass sent an unexpected answer.")
    # Overpass reports timeouts / memory limits in "remark" alongside a partial answer
    if re.search(r"runtime error|timed out|out of memory", str(body.get("remark", "")), re.I):
        raise SourceError("Overpass was too busy to finish the query.")
    return body


def run_overpass(query: str, timeout: float, hedge_after: float = HEDGE_AFTER_S) -> dict:
    """Asks the public Overpass servers one after another, without waiting out a slow one: when a server fails,
    or hasn't answered within `hedge_after` seconds, the next one is asked as well. The first good answer wins,
    so one busy server costs seconds instead of its whole timeout."""
    queue = list(ENDPOINTS)
    running: dict[Future, str] = {}
    last = "Overpass did not answer."
    give_up = time.time() + timeout + 2

    def ask_next() -> None:
        endpoint = queue.pop(0)
        running[_POOL.submit(_ask, endpoint, query, timeout)] = endpoint

    ask_next()
    while running:
        left = give_up - time.time()
        if left <= 0:
            break
        done, _ = wait(list(running), timeout=min(hedge_after, left) if queue else left,
                       return_when=FIRST_COMPLETED)
        if not done:
            if queue:
                ask_next()
            continue
        for f in done:
            running.pop(f)
            try:
                return f.result()
            except SourceError as e:
                last = str(e)
            except Exception as e:  # noqa: BLE001 - one broken answer must not hide the others
                last = f"Overpass could not be reached ({e.__class__.__name__})."
        if queue:
            ask_next()  # a server failed: try the next one straight away
    raise SourceError(last)


def spot_query(lat: float, lon: float, radius_m: int) -> str:
    around = f"(around:{radius_m},{lat},{lon})"
    parts = "\n".join(f"  nwr{around}{f};" for f in FILTERS)
    return (
        "[out:json][timeout:25];\n"
        f"is_in({lat},{lon})->.inAreas;\n"
        "area.inAreas[boundary=administrative][name]->.admin;\n"
        ".admin out tags;\n"
        f"(\n{parts}\n);\n"
        "out meta geom;\n"
        # the building at the click and the named site around it, in the same request
        f"(way(around:{BUILDING_NEAR_M},{lat},{lon})[\"building\"];"
        f"relation(around:{BUILDING_NEAR_M},{lat},{lon})[\"building\"][\"type\"=\"multipolygon\"];)->.b;\n"
        ".b out tags geom meta;\n"
        "(way(pivot.inAreas)[\"name\"];relation(pivot.inAreas)[\"name\"];)->.n;\n"
        ".n out tags geom meta;\n"
        f"way(around:{BUILDING_NEAR_M},{lat},{lon})[\"highway\"]->.h;\n"
        ".h out tags geom;\n"
        f"(node(around:{BUILDING_NEAR_M},{lat},{lon})[\"entrance\"];"
        f"node(around:{BUILDING_NEAR_M},{lat},{lon})[\"barrier\"~\"^(gate|lift_gate|swing_gate|sliding_gate|turnstile)$\"];)->.e;\n"
        ".e out body;\n"
        f"nwr(around:{BUILDING_NEAR_M},{lat},{lon})[\"amenity\"=\"parking\"]->.pk;\n"
        ".pk out tags geom;"
    )


def city_query() -> str:
    w, s, e, n = config.hyd_bbox()
    bbox = f"({s},{w},{n},{e})"
    parts = "\n".join(f"  nwr{f}{bbox};" for f in FILTERS[:4])
    return f"[out:json][timeout:90];\n(\n{parts}\n);\nout geom qt;"


def is_construction(tags: dict) -> bool:
    return ("construction" in tags or tags.get("landuse") == "construction" or tags.get("building") == "construction"
            or tags.get("highway") == "construction" or tags.get("railway") == "construction")


def classify(tags: dict) -> tuple[str, str]:
    c = tags.get("construction")
    if tags.get("building") == "construction":
        return "building", "Building under construction"
    if tags.get("highway") == "construction":
        bridge = tags.get("bridge") not in (None, "no")
        return "road", "Flyover / bridge under construction" if bridge else "Road under construction"
    if tags.get("railway") == "construction":
        metro = c in ("subway", "light_rail", "monorail")
        return "rail", "Metro line under construction" if metro else "Rail line under construction"
    if tags.get("landuse") == "construction":
        return "site", "Construction site"
    return "other", f"Under construction ({c.replace('_', ' ')})" if c else "Under construction"


def _coords(geometry) -> list[tuple[float, float]]:
    return [(g["lon"], g["lat"]) for g in (geometry or []) if g]


def _name(tags: dict) -> str | None:
    return tags.get("name") or tags.get("name:en")


def parse_spot(body: dict, lat: float, lon: float, radius_m: int) -> tuple[OsmSpot, str | None]:
    sites: list[OsmSite] = []
    areas: list[AdminArea] = []
    seen_areas: set[str] = set()
    seen_sites: set[str] = set()  # the same way can come back in two parts of the answer

    for el in body.get("elements", []):
        tags = el.get("tags") or {}
        if el.get("type") == "area":
            name = tags.get("name:en") or tags.get("name")
            try:
                level = int(tags["admin_level"]) if "admin_level" in tags else None
            except ValueError:
                level = None
            if not name or level == 2 or name in seen_areas:
                continue
            seen_areas.add(name)
            areas.append(AdminArea(name=name, level=level))
            continue

        if not is_construction(tags):
            continue  # the building and named-site parts of the same answer
        oid = f"{el.get('type')}/{el.get('id')}"
        if oid in seen_sites:
            continue
        seen_sites.add(oid)
        kind, label = classify(tags)
        distance, inside = math.inf, False
        ref = (el.get("lat"), el.get("lon")) if el.get("type") == "node" else (None, None)

        shape: list[tuple[float, float]] = []
        if el.get("type") == "node" and el.get("lat") is not None:
            distance = haversine_m(lat, lon, el["lat"], el["lon"])
            shape = [(el["lon"], el["lat"])]
        else:
            lines = [_coords(el.get("geometry"))] if el.get("type") == "way" else [
                _coords(m.get("geometry")) for m in el.get("members", [])
            ]
            shape = max(lines, key=len, default=[])
            for line in lines:
                if not line:
                    continue
                if is_closed(line) and kind not in ("road", "rail") and point_in_ring(lat, lon, line):
                    inside, distance = True, 0.0
                else:
                    distance = min(distance, distance_to_line_m(lat, lon, line))
                if ref[0] is None:
                    mid = line[len(line) // 2]
                    ref = (mid[1], mid[0])

        if not math.isfinite(distance) or ref[0] is None or distance > radius_m + 5:
            continue
        details = [
            (label_text, str(tags[k]).replace("_", " "))
            for k, label_text in DETAIL_KEYS
            if tags.get(k) and not (k == "construction" and tags[k] == "yes")
        ]
        sites.append(
            OsmSite(
                id=f"{el['type']}/{el['id']}",
                kind=kind,  # type: ignore[arg-type]
                label=label,
                name=_name(tags),
                details=details,
                distance_m=round(distance),
                inside=inside,
                lat=ref[0],
                lon=ref[1],
                last_edited=el.get("timestamp"),
                url=f"https://www.openstreetmap.org/{el['type']}/{el['id']}",
                tags=dict(tags),
                coords=[(round(x, 6), round(y, 6)) for x, y in shape],
                version=el.get("version") if isinstance(el.get("version"), int) else None,
            )
        )

    sites.sort(key=lambda s: s.distance_m)
    areas.sort(key=lambda a: a.level if a.level is not None else 99)
    split_note = any("greater hyderabad municipal corporation" in a.name.lower() for a in areas)
    osm_base = (body.get("osm3s") or {}).get("timestamp_osm_base")
    return OsmSpot(sites=sites, admin_areas=areas, radius_m=radius_m, ghmc_split_note=split_note), osm_base


ROW_KEYS = [  # (tag, column) for the city-wide list; every other tag goes into the "All tags" column
    ("construction", "Being built"), ("start_date", "Start date"), ("opening_date", "Opening date"),
    ("developer", "Developer"), ("operator", "Operator"), ("building:levels", "Floors"), ("height", "Height (m)"),
    ("ref", "Reference"), ("description", "Description"),
]


def city_row(el: dict, kind: str, label: str) -> dict | None:
    """One mapped construction as a row of the city-wide list: its type, name, every tag, and a point to show it."""
    tags = el.get("tags") or {}
    if el.get("type") == "node" and el.get("lat") is not None:
        lat, lon = el["lat"], el["lon"]
    else:
        lines = [_coords(el.get("geometry"))] if el.get("type") == "way" else [
            _coords(m.get("geometry")) for m in el.get("members", []) if m.get("role") != "inner"]
        line = max(lines, key=len, default=[])
        if not line:
            return None
        if kind not in ("road", "rail") and is_closed(line) and len(line) > 3:
            pts = line[:-1]
            lon, lat = sum(x for x, _y in pts) / len(pts), sum(y for _x, y in pts) / len(pts)
        else:
            lon, lat = line[len(line) // 2]
    oid = f"{el.get('type')}/{el.get('id')}"
    row = {"id": oid, "kind": kind, "Type": label, "Name": _name(tags) or ""}
    for k, col in ROW_KEYS:
        v = tags.get(k)
        row[col] = "" if not v or (k == "construction" and v == "yes") else str(v).replace("_", " ")
    row["All tags"] = "; ".join(f"{k}={v}" for k, v in sorted(tags.items()))
    row["lat"], row["lon"] = round(lat, 6), round(lon, 6)
    return row


def parse_city(body: dict) -> dict:
    """GeoJSON of every construction feature in the Hyderabad box."""
    return parse_city_rows(body)[0]


def parse_city_rows(body: dict) -> tuple[dict, list[dict]]:
    """GeoJSON of every construction feature in the Hyderabad box, and one list row per mapped item."""
    features = []
    rows: list[dict] = []
    seen: set[str] = set()
    for el in body.get("elements", []):
        tags = el.get("tags") or {}
        kind, label = classify(tags)
        props = {"id": f"{el.get('type')}/{el.get('id')}", "kind": kind, "label": label, "name": _name(tags) or ""}
        if props["id"] not in seen:
            seen.add(props["id"])
            r = city_row(el, kind, label)
            if r is not None:
                rows.append(r)
        if el.get("type") == "node" and el.get("lat") is not None:
            features.append({"type": "Feature", "properties": props,
                             "geometry": {"type": "Point", "coordinates": [round(el["lon"], 6), round(el["lat"], 6)]}})
            continue
        lines = [_coords(el.get("geometry"))] if el.get("type") == "way" else [
            _coords(m.get("geometry")) for m in el.get("members", []) if m.get("role") != "inner"
        ]
        for line in lines:
            if len(line) < 2:
                continue
            coords = [[round(x, 6), round(y, 6)] for x, y in line]
            if kind not in ("road", "rail") and is_closed(line):
                geometry = {"type": "Polygon", "coordinates": [coords]}
            else:
                geometry = {"type": "LineString", "coordinates": coords}
            features.append({"type": "Feature", "properties": props, "geometry": geometry})
    return {"type": "FeatureCollection", "features": features}, rows


def _both_ok(pair) -> bool:
    return pair[0].status in ("ok", "empty")


@ttl_cache(600, keep=_both_ok)
def spot_and_building(lat: float, lon: float) -> tuple[SourceResult, SourceResult]:
    """One Overpass request answers both: construction within 500 m, and the building at the click."""
    from hcl.sources import building  # late import: building uses run_overpass from this module

    started = time.time()
    try:
        body = run_overpass(spot_query(lat, lon, config.OSM_RADIUS_M), timeout=25)
    except SourceError as e:
        took = time.time() - started
        return (SourceResult("error", meta.OSM, now_iso(), message=str(e), seconds=took),
                SourceResult("error", meta.BUILDING, now_iso(), message=str(e), seconds=took))
    return _spot_result(body, lat, lon, started), building.result_from(body, lat, lon, started)


def spot(lat: float, lon: float) -> SourceResult:
    return spot_and_building(lat, lon)[0]


def _spot_result(body: dict, lat: float, lon: float, started: float) -> SourceResult:
    radius = config.OSM_RADIUS_M
    data, osm_base = parse_spot(body, lat, lon, radius)
    took = time.time() - started
    if not data.sites:
        return SourceResult(
            "empty", meta.OSM, now_iso(), as_of=osm_base, data=data, seconds=took,
            message=f"Nothing within {radius} m is tagged as under construction in OpenStreetMap. "
                    "That does not prove there is no construction here.",
        )
    return SourceResult("ok", meta.OSM, now_iso(), as_of=osm_base, data=data, seconds=took)


@ttl_cache(3600, keep=ok_result)
def city_layer() -> SourceResult:
    started = time.time()
    try:
        body = run_overpass(city_query(), timeout=95, hedge_after=40)
    except SourceError as e:
        return SourceResult("error", meta.OSM, now_iso(), message=str(e), seconds=time.time() - started)
    geojson, rows = parse_city_rows(body)
    return SourceResult(
        "ok" if geojson["features"] else "empty", meta.OSM, now_iso(),
        as_of=(body.get("osm3s") or {}).get("timestamp_osm_base"),
        data=Layer(feature_count=len(geojson["features"]), geojson=geojson, rows=rows), seconds=time.time() - started,
    )
