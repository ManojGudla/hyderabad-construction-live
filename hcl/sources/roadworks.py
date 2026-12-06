"""Live road works, road closures and lane closures from TomTom Traffic Incidents."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from urllib.parse import quote

from hcl import config
from hcl.cache import ok_result, ttl_cache
from hcl.geo import distance_to_line_m
from hcl.http import SourceError, json_or_none, now_iso, request
from hcl.models import Layer, RoadIncident, Roadworks, SourceResult
from hcl.sources import meta

# TomTom's recommended Orbis Maps endpoint, with the classic v5 endpoint as a fallback.
ORBIS_URL = "https://api.tomtom.com/maps/orbis/traffic/incidents/details"
V5_URL = "https://api.tomtom.com/traffic/services/5/incidentDetails"

ORBIS_ATTRIBUTES = (
    "incidents(type,geometry(type,coordinates),properties(id,iconCategory,magnitudeOfDelay,"
    "events(description,code,iconCategory),startTime,endTime,from,to,lengthInMeters,delayInSeconds,"
    "roadNumbers,timeValidity,probabilityOfOccurrence,numberOfReports,lastReportTime))"
)
V5_FIELDS = (
    "{incidents{type,geometry{type,coordinates},properties{id,iconCategory,magnitudeOfDelay,"
    "events{description,code,iconCategory},startTime,endTime,from,to,length,delay,roadNumbers,"
    "timeValidity,probabilityOfOccurrence,numberOfReports,lastReportTime}}}"
)

V5_CATEGORY = {9: "roadWorks", 8: "roadClosed", 7: "laneClosed"}
V5_MAGNITUDE = ["unknown", "minor", "moderate", "major", "undefined"]
LABELS = {"roadWorks": "Road works", "roadClosed": "Road closed", "laneClosed": "Lane closed", "other": "Incident"}


class TomTomError(SourceError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _explain(status: int) -> str:
    if status == 403:
        return "TomTom rejected the API key (403). Check TOMTOM_API_KEY in your app secrets."
    if status == 429:
        return "TomTom's free request limit was reached (429). It resets automatically."
    return f"TomTom returned an error ({status})."


def _str(v) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _coords(geometry) -> list[tuple[float, float]]:
    c = (geometry or {}).get("coordinates")
    if not isinstance(c, list) or not c:
        return []
    if (geometry or {}).get("type") == "Point" and isinstance(c[0], (int, float)):
        return [(float(c[0]), float(c[1]))]
    return [(float(p[0]), float(p[1])) for p in c if isinstance(p, list) and len(p) >= 2]


def normalise(raw: dict, api: str) -> RoadIncident | None:
    p = raw.get("properties") or {}
    coords = _coords(raw.get("geometry"))
    if not coords:
        return None
    if api == "orbis":
        cat = p.get("iconCategory") if p.get("iconCategory") in ("roadWorks", "roadClosed", "laneClosed") else "other"
        magnitude = _str(p.get("magnitudeOfDelay"))
        length, delay = _num(p.get("lengthInMeters")), _num(p.get("delayInSeconds"))
    else:
        cat = V5_CATEGORY.get(p.get("iconCategory"), "other")
        m = p.get("magnitudeOfDelay")
        magnitude = V5_MAGNITUDE[m] if isinstance(m, int) and 0 <= m < len(V5_MAGNITUDE) else None
        length, delay = _num(p.get("length")), _num(p.get("delay"))
    descriptions: list[str] = []
    for e in p.get("events") or []:
        d = _str((e or {}).get("description"))
        if d and d not in descriptions:
            descriptions.append(d)
    tv = p.get("timeValidity")
    reports = p.get("numberOfReports")
    return RoadIncident(
        id=_str(p.get("id")) or f"{coords[0][0]:.5f},{coords[0][1]:.5f}",
        category=cat,
        category_label=LABELS[cat],
        description="; ".join(descriptions) or LABELS[cat],
        from_=_str(p.get("from")),
        to=_str(p.get("to")),
        roads=[r for r in (p.get("roadNumbers") or []) if isinstance(r, str)],
        start_time=_str(p.get("startTime")),
        end_time=_str(p.get("endTime")),
        length_m=length,
        delay_s=delay,
        magnitude=magnitude,
        time_validity=tv if tv in ("present", "future") else None,
        probability=_str(p.get("probabilityOfOccurrence")),
        last_report_time=_str(p.get("lastReportTime")),
        coordinates=coords,
        reports=reports if isinstance(reports, int) and not isinstance(reports, bool) else None,
        raw={k: v for k, v in p.items() if v not in (None, "", [])},
    )


def _orbis(key: str, bbox: str) -> list[dict]:
    r = request(
        "GET",
        f"{ORBIS_URL}?apiVersion=2&bbox={bbox}&iconCategories=roadWorks,roadClosed,laneClosed"
        "&timeValidity=present,future",
        headers={"TomTom-Api-Key": key, "Attributes": ORBIS_ATTRIBUTES, "Accept": "application/json",
                 "Accept-Language": "en-GB"},
        timeout=10,
    )
    if r.status_code != 200:
        raise TomTomError(_explain(r.status_code), r.status_code)
    body = json_or_none(r)
    if not isinstance(body, dict) or not isinstance(body.get("incidents"), list):
        raise TomTomError("TomTom sent an unexpected answer.", 502)
    return [i for i in body["incidents"] if isinstance(i, dict)]


def _v5(key: str, bbox: str) -> list[dict]:
    r = request(
        "GET",
        f"{V5_URL}?key={quote(key)}&bbox={bbox}&fields={quote(V5_FIELDS)}&language=en-GB"
        "&categoryFilter=7,8,9&timeValidityFilter=present,future",
        headers={"Accept": "application/json"},
        timeout=10,
    )
    if r.status_code != 200:
        raise TomTomError(_explain(r.status_code), r.status_code)
    body = json_or_none(r)
    if not isinstance(body, dict) or not isinstance(body.get("incidents"), list):
        raise TomTomError("TomTom sent an unexpected answer.", 502)
    return [i for i in body["incidents"] if isinstance(i, dict)]


def fetch(key: str, bbox: tuple[float, float, float, float]) -> tuple[list[RoadIncident], str]:
    b = ",".join(f"{v:.6f}" for v in bbox)
    api = "orbis"
    try:
        raw = _orbis(key, b)
    except TomTomError as e:
        if e.status == 429:  # key works but is out of requests; the other endpoint would fail too
            raise
        api, raw = "v5", _v5(key, b)
    incidents = [i for i in (normalise(x, api) for x in raw) if i and i.category != "other"]
    return incidents, api


def _not_configured() -> SourceResult:
    return SourceResult("not_configured", meta.ROADWORKS, now_iso(),
                        message="Add a free TomTom API key (TOMTOM_API_KEY) to switch on live road works.")


@dataclass
class CityFeed:
    incidents: list[RoadIncident]
    api: str


# TomTom's free plan allows 2,500 incident requests a month. So the whole city is fetched in ONE request,
# at most every 5 minutes, and every click is answered from that copy (clicks use no extra requests).
@ttl_cache(300, keep=ok_result)
def city_feed() -> SourceResult:
    key = config.setting("TOMTOM_API_KEY")
    if not key:
        return _not_configured()
    started = time.time()
    try:
        incidents, api = fetch(key, config.hyd_bbox())
    except SourceError as e:
        return SourceResult("error", meta.ROADWORKS, now_iso(), message=str(e), seconds=time.time() - started)
    return SourceResult("ok" if incidents else "empty", meta.ROADWORKS, now_iso(),
                        data=CityFeed(incidents, api), seconds=time.time() - started)


def spot(lat: float, lon: float) -> SourceResult:
    feed = city_feed()
    if feed.status not in ("ok", "empty"):
        return feed
    radius = config.ROADWORKS_RADIUS_M
    near = []
    for i in feed.data.incidents:
        d = distance_to_line_m(lat, lon, i.coordinates)
        if d <= radius:
            near.append(replace(i, distance_m=round(d)))  # copy: the cached city feed stays untouched
    near.sort(key=lambda i: i.distance_m or 0)
    data = Roadworks(incidents=near, radius_m=radius, api=feed.data.api)
    if not near:
        return SourceResult("empty", meta.ROADWORKS, feed.fetched_at, data=data, seconds=feed.seconds,
                            message=f"TomTom reports no road works or closures within {radius / 1000:g} km right now.")
    return SourceResult("ok", meta.ROADWORKS, feed.fetched_at, data=data, seconds=feed.seconds)


def row(i: RoadIncident) -> dict:
    """One incident as a row of the city-wide list, every field TomTom gives in plain words."""
    mid_lon, mid_lat = i.coordinates[len(i.coordinates) // 2]
    return {
        "id": i.id, "category": i.category, "Type": i.category_label, "Description": i.description,
        "Road": ", ".join(i.roads), "From": i.from_ or "", "To": i.to or "",
        "State": "Active now" if i.time_validity != "future" else "Planned",
        "Starts": i.start_time or "", "Ends": i.end_time or "",
        "Length (m)": round(i.length_m) if i.length_m is not None else None,
        "Delay (min)": round(i.delay_s / 60, 1) if i.delay_s is not None else None,
        "Delay level": i.magnitude or "", "Reports": i.reports, "Last report": i.last_report_time or "",
        "Likelihood": i.probability or "", "lat": round(mid_lat, 6), "lon": round(mid_lon, 6),
    }


def city_layer() -> SourceResult:
    feed = city_feed()
    if feed.status not in ("ok", "empty"):
        return feed
    features = [
        {
            "type": "Feature",
            "properties": {"id": i.id, "category": i.category, "label": i.category_label,
                           "description": i.description, "from": i.from_ or "", "to": i.to or "",
                           "roads": ", ".join(i.roads), "when": i.time_validity or "present"},
            "geometry": {"type": "Point", "coordinates": list(i.coordinates[0])} if len(i.coordinates) == 1
            else {"type": "LineString", "coordinates": [list(c) for c in i.coordinates]},
        }
        for i in feed.data.incidents
    ]
    return SourceResult(feed.status, meta.ROADWORKS, feed.fetched_at,
                        data=Layer(feature_count=len(features),
                                   geojson={"type": "FeatureCollection", "features": features},
                                   rows=[row(i) for i in feed.data.incidents]),
                        seconds=feed.seconds)


def find(incident_id: str) -> RoadIncident | None:
    """One incident from the city feed by its TomTom id (no extra request)."""
    feed = city_feed()
    if feed.status != "ok" or feed.data is None:
        return None
    return next((i for i in feed.data.incidents if i.id == incident_id), None)
