"""Address of a point and place search, from OpenStreetMap Nominatim."""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import quote

from hcl import config
from hcl.cache import ok_result, ttl_cache
from hcl.http import SourceError, json_or_none, now_iso, request
from hcl.models import Place, SourceResult
from hcl.sources import meta

BASE = "https://nominatim.openstreetmap.org"


def parse_reverse(body) -> Place | None:
    if not isinstance(body, dict) or body.get("error") or not body.get("display_name"):
        return None
    a = body.get("address") or {}
    osm_type, osm_id = body.get("osm_type"), body.get("osm_id")
    names = body.get("namedetails") or {}
    return Place(
        display_name=body["display_name"],
        locality=a.get("suburb") or a.get("neighbourhood") or a.get("quarter") or a.get("village")
        or a.get("city_district") or a.get("town"),
        area=a.get("city_district") or a.get("county"),
        city=a.get("city") or a.get("town") or a.get("village"),
        district=a.get("state_district"),
        postcode=a.get("postcode"),
        osm_id=f"{osm_type}/{osm_id}" if osm_type and osm_id else None,
        category=body.get("category") or body.get("class"),
        kind=body.get("type"),
        name=body.get("name") or names.get("name:en") or names.get("name") or None,
        extratags=body.get("extratags") or {},
        geometry=body.get("geojson") if isinstance(body.get("geojson"), dict) else None,
    )


@ttl_cache(24 * 3600, keep=ok_result)
def reverse(lat: float, lon: float) -> SourceResult:
    started = time.time()
    try:
        r = request(
            "GET",
            f"{BASE}/reverse?format=jsonv2&lat={lat}&lon={lon}&zoom=18&addressdetails=1&accept-language=en"
            "&polygon_geojson=1&polygon_threshold=0.00001&extratags=1&namedetails=1",
            headers={"User-Agent": config.user_agent(), "Accept": "application/json"},
            timeout=8,
        )
        if r.status_code != 200:
            raise SourceError(f"Nominatim returned {r.status_code}.")
        place = parse_reverse(json_or_none(r))
    except SourceError as e:
        return SourceResult("error", meta.PLACE, now_iso(), message=str(e), seconds=time.time() - started)
    if place is None:
        return SourceResult("empty", meta.PLACE, now_iso(), message="No address found for this point.",
                            seconds=time.time() - started)
    return SourceResult("ok", meta.PLACE, now_iso(), data=place, seconds=time.time() - started)


@dataclass
class SearchHit:
    name: str
    detail: str
    lat: float
    lon: float


@ttl_cache(24 * 3600, keep=lambda hits: bool(hits))
def search(query: str) -> list[SearchHit]:
    """Places inside the Hyderabad box only."""
    url = (
        f"{BASE}/search?format=jsonv2&q={quote(query)}&limit=6&countrycodes=in&accept-language=en"
        f"&viewbox={config.WEST},{config.NORTH},{config.EAST},{config.SOUTH}&bounded=1"
    )
    r = request("GET", url, headers={"User-Agent": config.user_agent(), "Accept": "application/json"}, timeout=8)
    if r.status_code != 200:
        raise SourceError(f"Nominatim search returned {r.status_code}.")
    body = json_or_none(r)
    hits: list[SearchHit] = []
    for h in body if isinstance(body, list) else []:
        try:
            lat, lon = float(h["lat"]), float(h["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        parts = [p.strip() for p in str(h.get("display_name", "")).split(",")]
        hits.append(SearchHit(name=h.get("name") or parts[0] or "Unnamed place", detail=", ".join(parts[1:4]),
                              lat=lat, lon=lon))
    return hits
