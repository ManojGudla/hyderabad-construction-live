"""Your curated list of TG-RERA registered projects (CSV in the repo, or a published Google Sheet)."""

from __future__ import annotations

import csv
import io
import time
from pathlib import Path

from hcl import config
from hcl.cache import ttl_cache
from hcl.geo import haversine_m
from hcl.http import SourceError, now_iso, request
from hcl.models import Rera, ReraProject, SourceResult
from hcl.sources import meta

CSV_PATH = Path(__file__).resolve().parents[2] / "data" / "rera_projects.csv"
COLUMNS = ["rera_number", "project_name", "promoter", "project_type", "locality", "latitude", "longitude",
           "proposed_completion", "status", "rera_url", "checked_on"]


def _blank(v) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def parse_csv(text: str) -> tuple[list[ReraProject], int]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    projects: list[ReraProject] = []
    skipped = 0
    for row in reader:
        row = {(k or "").strip().lower(): v for k, v in row.items()}
        try:
            lat, lon = float(row.get("latitude") or ""), float(row.get("longitude") or "")
        except ValueError:
            skipped += 1
            continue
        number, name = _blank(row.get("rera_number")), _blank(row.get("project_name"))
        if not number or not name or not config.in_hyderabad(lat, lon):
            skipped += 1
            continue
        projects.append(ReraProject(
            rera_number=number, project_name=name, promoter=_blank(row.get("promoter")),
            project_type=_blank(row.get("project_type")), locality=_blank(row.get("locality")), lat=lat, lon=lon,
            proposed_completion=_blank(row.get("proposed_completion")), status=_blank(row.get("status")),
            rera_url=_blank(row.get("rera_url")), checked_on=_blank(row.get("checked_on")),
        ))
    return projects, skipped


@ttl_cache(300, keep=lambda r: r is not None)
def load() -> tuple[list[ReraProject], int, str]:
    remote = config.setting("RERA_CSV_URL")
    if remote:
        r = request("GET", remote, timeout=10)
        if r.status_code != 200:
            raise SourceError(f"Could not read RERA_CSV_URL ({r.status_code}).")
        projects, skipped = parse_csv(r.content.decode("utf-8", errors="replace"))
        return projects, skipped, "remote-csv"
    text = CSV_PATH.read_text(encoding="utf-8") if CSV_PATH.exists() else ""
    projects, skipped = parse_csv(text)
    return projects, skipped, "repo-csv"


def spot(lat: float, lon: float) -> SourceResult:
    started = time.time()
    radius = config.RERA_RADIUS_M
    try:
        projects, skipped, source = load()
    except SourceError as e:
        return SourceResult("error", meta.RERA, now_iso(), message=str(e), seconds=time.time() - started)
    near = []
    for p in projects:
        d = haversine_m(lat, lon, p.lat, p.lon)
        if d <= radius:
            near.append(ReraProject(**{**p.__dict__, "distance_m": round(d)}))
    near.sort(key=lambda p: p.distance_m or 0)
    data = Rera(projects=near, total_in_list=len(projects), skipped_rows=skipped, radius_m=radius, list_source=source)
    took = time.time() - started
    if not near:
        msg = ("Your RERA list is empty. Add projects to data/rera_projects.csv (see README)."
               if not projects else
               f"None of the {len(projects)} projects in your RERA list is within {radius / 1000:g} km.")
        return SourceResult("empty", meta.RERA, now_iso(), data=data, message=msg, seconds=took)
    return SourceResult("ok", meta.RERA, now_iso(), data=data, seconds=took)
