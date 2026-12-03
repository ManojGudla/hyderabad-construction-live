"""Sentinel-2 pictures and a vegetation / built-up index trend from the Copernicus Data Space Ecosystem."""

from __future__ import annotations

import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from hcl import config
from hcl.cache import ok_result, ttl_cache
from hcl.geo import bbox_around, bbox_ring
from hcl.http import SourceError, json_or_none, now_iso, request
from hcl.models import IndexPoint, Reading, Satellite, Scene, SourceResult
from hcl.sources import meta

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
SH = "https://sh.dataspace.copernicus.eu"
CATALOG_URLS = [f"{SH}/catalog/v1/search", f"{SH}/api/v1/catalog/1.0.0/search"]
PROCESS_URL = f"{SH}/api/v1/process"
STATS_URL = f"{SH}/api/v1/statistics"
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"

TRUE_COLOUR = """//VERSION=3
function setup() {
  return { input: ["B02", "B03", "B04"], output: { bands: 3, sampleType: "AUTO" } };
}
function evaluatePixel(s) {
  var g = 2.8;
  return [g * s.B04, g * s.B03, g * s.B02];
}"""

INDICES = """//VERSION=3
function setup() {
  return {
    input: [{ bands: ["B04", "B08", "B11", "SCL", "dataMask"] }],
    output: [
      { id: "ndvi", bands: 1, sampleType: "FLOAT32" },
      { id: "ndbi", bands: 1, sampleType: "FLOAT32" },
      { id: "dataMask", bands: 1 }
    ]
  };
}
// Scene classes left out: no data, saturated, cloud shadow, clouds, cirrus, snow
var SKIP = [0, 1, 3, 8, 9, 10, 11];
function evaluatePixel(s) {
  var ok = s.dataMask === 1 && SKIP.indexOf(s.SCL) === -1;
  var a = s.B08 + s.B04;
  var b = s.B11 + s.B08;
  var ndvi = a === 0 ? 0 : (s.B08 - s.B04) / a;
  var ndbi = b === 0 ? 0 : (s.B11 - s.B08) / b;
  return { ndvi: [ndvi], ndbi: [ndbi], dataMask: [ok ? 1 : 0] };
}"""

_token: dict = {"value": None, "until": 0.0}


def configured() -> bool:
    return bool(config.setting("CDSE_CLIENT_ID") and config.setting("CDSE_CLIENT_SECRET"))


def _get_token() -> str:
    if _token["value"] and _token["until"] > time.time():
        return _token["value"]
    r = request(
        "POST",
        TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": config.setting("CDSE_CLIENT_ID"),
            "client_secret": config.setting("CDSE_CLIENT_SECRET"),
        },
        timeout=10,
    )
    if r.status_code in (400, 401):
        raise SourceError("Copernicus rejected the client ID / secret. Check CDSE_CLIENT_ID and CDSE_CLIENT_SECRET.")
    if r.status_code != 200:
        raise SourceError(f"Copernicus login failed ({r.status_code}).")
    body = json_or_none(r) or {}
    if not body.get("access_token"):
        raise SourceError("Copernicus login returned no token.")
    lifetime = body.get("expires_in") if isinstance(body.get("expires_in"), (int, float)) else 300
    _token.update(value=body["access_token"], until=time.time() + max(30, lifetime - 60))
    return body["access_token"]


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- catalog: which days have a pass ----------
def pick_scenes(features: list) -> list[Scene]:
    """Several tiles can cover the same day; keep the clearest per day."""
    by_day: dict[str, float | None] = {}
    for f in features or []:
        props = (f or {}).get("properties") or {}
        dt = props.get("datetime")
        if not dt:
            continue
        day = dt[:10]
        cc = props.get("eo:cloud_cover")
        cc = float(cc) if isinstance(cc, (int, float)) else None
        if day not in by_day or (cc is not None and (by_day[day] is None or cc < by_day[day])):
            by_day[day] = cc
    return [Scene(date=d, cloud_cover=c) for d, c in by_day.items()]


def _search(tok: str, bbox, start: datetime, end: datetime, max_cloud: int) -> list[Scene]:
    body = {
        "bbox": list(bbox),
        "datetime": f"{_iso(start)}/{_iso(end)}",
        "collections": ["sentinel-2-l2a"],
        "limit": 100,
        "filter": f"eo:cloud_cover < {max_cloud}",
        "filter-lang": "cql2-text",
        "fields": {"include": ["properties.datetime", "properties.eo:cloud_cover"],
                   "exclude": ["assets", "links", "geometry"]},
    }
    for url in CATALOG_URLS:
        r = request("POST", url, json=body, headers={"Authorization": f"Bearer {tok}"}, timeout=12)
        if r.status_code == 404:
            continue
        if r.status_code != 200:
            raise SourceError(f"Copernicus catalog returned {r.status_code}.")
        return pick_scenes((json_or_none(r) or {}).get("features", []))
    raise SourceError("Copernicus catalog address not found.")


# ---------- process: true-colour picture of one day ----------
def _picture(tok: str, bbox, day: str) -> bytes | None:
    body = {
        "input": {
            "bounds": {"bbox": list(bbox), "properties": {"crs": CRS84}},
            "data": [{"type": "sentinel-2-l2a",
                      "dataFilter": {"timeRange": {"from": f"{day}T00:00:00Z", "to": f"{day}T23:59:59Z"},
                                     "mosaickingOrder": "leastCC"}}],
        },
        "output": {"width": 384, "height": 384,
                   "responses": [{"identifier": "default", "format": {"type": "image/jpeg"}}]},
        "evalscript": TRUE_COLOUR,
    }
    r = request("POST", PROCESS_URL, json=body,
                headers={"Authorization": f"Bearer {tok}", "Accept": "image/jpeg"}, timeout=20)
    if r.status_code != 200 or len(r.content) < 200:
        return None
    return r.content


# ---------- statistics: index trend ----------
def _num(v) -> float | None:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float("inf") else None  # drop NaN / inf


def _band(entry: dict, output: str) -> tuple[float | None, float | None]:
    bands = (((entry.get("outputs") or {}).get(output) or {}).get("bands")) or {}
    first = next(iter(bands.values()), None) if bands else None
    stats = (first or {}).get("stats")
    if not stats:
        return None, None
    total = _num(stats.get("sampleCount"))
    nodata = _num(stats.get("noDataCount")) or 0
    valid_pct = (total - nodata) / total * 100 if total else None
    pct = stats.get("percentiles") or {}
    median = _num(pct.get("50.0", pct.get("50")))
    return (median if median is not None else _num(stats.get("mean"))), valid_pct


def parse_stats(body) -> list[IndexPoint]:
    """Intervals with less than 30% clear pixels are left blank rather than guessed."""
    out: list[IndexPoint] = []
    for entry in (body or {}).get("data", []):
        interval = entry.get("interval") or {}
        start, end = interval.get("from"), interval.get("to")
        if not start or not end:
            continue
        if entry.get("error"):
            out.append(IndexPoint(start, end, None, None, None))
            continue
        ndvi, valid = _band(entry, "ndvi")
        ndbi, _ = _band(entry, "ndbi")
        enough = valid is not None and valid >= 30
        out.append(IndexPoint(start, end, ndvi if enough else None, ndbi if enough else None,
                              round(valid) if valid is not None else None))
    return sorted(out, key=lambda p: p.start)


def _series(tok: str, lat: float, lon: float, start: datetime, end: datetime) -> list[IndexPoint]:
    ring = bbox_ring(bbox_around(lat, lon, config.SAT_STATS_BOX_M / 2))
    body = {
        "input": {
            "bounds": {"geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {"crs": CRS84}},
            "data": [{"type": "sentinel-2-l2a", "dataFilter": {"mosaickingOrder": "leastCC", "maxCloudCoverage": 60}}],
        },
        "aggregation": {
            "timeRange": {"from": _iso(start), "to": _iso(end)},
            "aggregationInterval": {"of": "P30D", "lastIntervalBehavior": "SHORTEN"},
            "evalscript": INDICES,
            "resx": 0.0001,
            "resy": 0.0001,
        },
        "calculations": {"default": {"statistics": {"default": {"percentiles": {"k": [50]}}}}},
    }
    r = request("POST", STATS_URL, json=body, headers={"Authorization": f"Bearer {tok}"}, timeout=25)
    if r.status_code != 200:
        raise SourceError(f"Copernicus statistics returned {r.status_code}.")
    return parse_stats(json_or_none(r))


# ---------- plain-language reading: a signal, never a confirmation ----------
def _mid(p: IndexPoint) -> datetime:
    a = datetime.fromisoformat(p.start.replace("Z", "+00:00"))
    b = datetime.fromisoformat(p.end.replace("Z", "+00:00"))
    return a + (b - a) / 2


def _month(dt: datetime) -> str:
    return dt.strftime("%b %Y")


def read_series(series: list[IndexPoint]) -> Reading:
    valid = [p for p in series if p.ndvi is not None and p.ndbi is not None]
    recent = valid[-3:]
    if len(recent) < 2:
        return Reading("insufficient", "Not enough clear satellite passes yet",
                       "Clouds covered this spot too often in recent months to compare it with last year.")
    start, end = _mid(recent[0]), _mid(recent[-1])
    # Same months one year earlier, so seasonal greening or drying does not look like construction.
    base = [p for p in valid if start - timedelta(days=395) <= _mid(p) <= end - timedelta(days=335)]
    if len(base) < 2:
        return Reading("insufficient", "Not enough clear passes from last year",
                       "Clouds hid this spot during the same months last year, so there is nothing fair to compare with.")
    now_v = statistics.median(p.ndvi for p in recent)
    now_b = statistics.median(p.ndbi for p in recent)
    then_v = statistics.median(p.ndvi for p in base)
    then_b = statistics.median(p.ndbi for p in base)
    numbers = (
        f"Vegetation index {then_v:.2f} → {now_v:.2f}, built-up index {then_b:.2f} → {now_b:.2f} "
        f"({_month(_mid(base[0]))}–{_month(_mid(base[-1]))} vs {_month(start)}–{_month(end)})."
    )
    if now_v - then_v <= -0.12 or now_b - then_b >= 0.08:
        return Reading("change", "Ground has changed here in the last year",
                       f"{numbers} Vegetation loss or a rising built-up signal fits land clearing or new "
                       "construction. It is a satellite signal, not a confirmation.")
    return Reading("stable", "No strong ground change in the last year",
                   f"{numbers} Small changes like this are normal and do not point to new construction.")


def _fetch(lat: float, lon: float) -> Satellite:
    tok = _get_token()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    point_box = bbox_around(lat, lon, 30)
    image_box = bbox_around(lat, lon, config.SAT_IMAGE_BOX_M / 2)
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_recent = ex.submit(_search, tok, point_box, now - timedelta(days=75), now, 40)
        f_earlier = ex.submit(_search, tok, point_box, now - timedelta(days=395), now - timedelta(days=335), 40)
        f_series = ex.submit(_series, tok, lat, lon, now - timedelta(days=548), now)
        recent, earlier = f_recent.result(), f_earlier.result()
        try:
            series = f_series.result()
        except SourceError:
            series = []
    # Newest pass under 20% tile cloud, otherwise the clearest pass available
    latest = next((s for s in sorted(recent, key=lambda s: s.date, reverse=True)
                   if s.cloud_cover is not None and s.cloud_cover < 20), None)
    if latest is None and recent:
        latest = min(recent, key=lambda s: s.cloud_cover if s.cloud_cover is not None else 100)
    before = min(earlier, key=lambda s: s.cloud_cover if s.cloud_cover is not None else 100) if earlier else None
    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(_picture, tok, image_box, latest.date) if latest else None
        f2 = ex.submit(_picture, tok, image_box, before.date) if before else None
        if latest and f1:
            latest.image = f1.result()
        if before and f2:
            before.image = f2.result()
    return Satellite(latest=latest, earlier=before, series=series, reading=read_series(series),
                     image_box_m=config.SAT_IMAGE_BOX_M, stats_box_m=config.SAT_STATS_BOX_M)


@ttl_cache(6 * 3600, keep=ok_result)
def spot(lat: float, lon: float) -> SourceResult:
    if not configured():
        return SourceResult("not_configured", meta.SATELLITE, now_iso(),
                            message="Add a free Copernicus account (CDSE_CLIENT_ID and CDSE_CLIENT_SECRET) "
                                    "to switch on satellite pictures and change detection.")
    started = time.time()
    try:
        data = _fetch(lat, lon)
    except SourceError as e:
        return SourceResult("error", meta.SATELLITE, now_iso(), message=str(e), seconds=time.time() - started)
    took = time.time() - started
    has_any = data.latest or data.earlier or any(p.ndvi is not None for p in data.series)
    if not has_any:
        return SourceResult("empty", meta.SATELLITE, now_iso(), data=data, seconds=took,
                            message="No clear Sentinel-2 pass was found for this spot in the search windows.")
    return SourceResult("ok", meta.SATELLITE, now_iso(), as_of=data.latest.date if data.latest else None,
                        data=data, seconds=took)
