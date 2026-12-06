"""When, how sharp and by which satellite the Esri World Imagery aerial photo at a spot was taken.

Esri publishes this as metadata layers of the World Imagery service, one per resolution (15 cm, 30 cm, 60 cm,
1.2 m). Asking them at a point gives the capture date (SRC_DATE, as YYYYMMDD), the ground resolution in metres
(SRC_RES), the stated accuracy (SRC_ACC), the sensor (SRC_DESC, for example WV03 for WorldView-3) and the
provider (NICE_DESC). The site plan sheet and the AI's reading of the photo show this, because an aerial photo can
be months or years old, and a reading of it is only as current as the day it was taken."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlencode

from hcl.cache import ttl_cache
from hcl.http import SourceError, json_or_none, request

QUERY = "https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/{layer}/query"
LAYERS = (8, 9, 10, 11)  # 15 cm, 30 cm, 60 cm and 1.2 m metadata: the sharpest photo covering the spot is shown
SENSORS = {"WV01": "WorldView-1", "WV02": "WorldView-2", "WV03": "WorldView-3", "WV04": "WorldView-4",
           "GE01": "GeoEye-1", "QB02": "QuickBird", "PL": "Pléiades", "PNEO": "Pléiades Neo", "AERIAL": "aircraft"}


@dataclass(frozen=True)
class Capture:
    date: str | None  # YYYY-MM-DD
    resolution_m: float | None
    accuracy_m: float | None
    sensor: str | None  # as Esri writes it, e.g. "WV03"
    provider: str | None  # e.g. "Vantor"
    collection: str | None  # e.g. "Vivid Mosaic Metro"

    @property
    def sensor_name(self) -> str | None:
        return SENSORS.get((self.sensor or "").upper(), self.sensor)

    def line(self) -> str:
        """'taken 25 May 2026 by Vantor (WorldView-3), 31 cm per pixel'."""
        who = self.provider or ""
        if self.sensor_name:
            who = f"{who} ({self.sensor_name})" if who else self.sensor_name
        when = ""
        if self.date:
            d = datetime.fromisoformat(self.date)
            when = f"taken {d.day} {d:%b %Y}"
        first = " ".join(x for x in [when or ("taken" if who else ""), f"by {who}" if who else ""] if x)
        bits = [first] if first else []
        if self.resolution_m:
            bits.append(f"{self.resolution_m * 100:.0f} cm per pixel" if self.resolution_m < 1 else
                        f"{self.resolution_m:.1f} m per pixel")
        return ", ".join(bits) or "date not given by Esri"


def _float(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def parse(body) -> Capture | None:
    """The first feature's metadata, or None when the layer has nothing at the point."""
    feats = (body or {}).get("features") if isinstance(body, dict) else None
    if not feats:
        return None
    a = (feats[0] or {}).get("attributes") or {}
    date = None
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", str(a.get("SRC_DATE") or ""))
    if m:
        date = f"{m[1]}-{m[2]}-{m[3]}"
    elif isinstance(a.get("SRC_DATE2"), (int, float)):
        date = datetime.fromtimestamp(a["SRC_DATE2"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    text = {k: (str(a[k]).strip() if a.get(k) not in (None, "") else None) for k in ("SRC_DESC", "NICE_DESC",
                                                                                     "NICE_NAME")}
    return Capture(date=date, resolution_m=_float(a.get("SRC_RES")), accuracy_m=_float(a.get("SRC_ACC")),
                   sensor=text["SRC_DESC"], provider=text["NICE_DESC"], collection=text["NICE_NAME"])


@ttl_cache(24 * 3600, keep=lambda r: r is not None)
def capture(lat: float, lon: float) -> Capture | None:
    """The metadata of the sharpest Esri photo at the point, or None when Esri doesn't say (or can't be reached)."""
    params = urlencode({"geometry": f"{lon:.6f},{lat:.6f}", "geometryType": "esriGeometryPoint", "inSR": 4326,
                        "spatialRel": "esriSpatialRelIntersects", "returnGeometry": "false",
                        "outFields": "SRC_DATE,SRC_DATE2,SRC_RES,SRC_ACC,SRC_DESC,NICE_NAME,NICE_DESC", "f": "json"})
    for layer in LAYERS:
        try:
            r = request("GET", f"{QUERY.format(layer=layer)}?{params}", timeout=6)
        except SourceError:
            return None
        if r.status_code != 200:
            return None
        found = parse(json_or_none(r))
        if found is not None:
            return found
    return None
