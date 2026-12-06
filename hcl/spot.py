"""Fetches every source for one point at the same time."""

from __future__ import annotations

import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Callable

from hcl import config, project
from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.sources import building, meta, news, osm, place, plans, rera, roadworks, satellite, web

STEPS = {
    "place": (place.reverse, meta.PLACE),
    "osm": (osm.spot_and_building, meta.OSM),  # also answers "building" (one Overpass request)
    "roadworks": (roadworks.spot, meta.ROADWORKS),
    "satellite": (satellite.spot, meta.SATELLITE),
    "rera": (rera.spot, meta.RERA),
}

LATE_META = {"news": meta.NEWS, "web": meta.WEB, "plans": meta.PLANS}  # searches that start once the construction is known


def _building_fallback(results: dict[str, SourceResult], lat: float, lon: float) -> None:
    """If Overpass could not answer, use the outline Nominatim returned with the address."""
    b, pl = results.get("building"), results.get("place")
    if b is None or b.status == "ok" or pl is None or pl.status != "ok" or pl.data is None:
        return
    alt = building.from_place(pl.data, lat, lon)
    if alt is not None:
        if b.data is not None and alt.data is not None:  # keep the roads and entrances already found nearby
            alt.data.context = b.data.context
        results["building"] = alt


def plan_names(results: dict[str, SourceResult]) -> tuple[str | None, str | None]:
    """What the plan search looks for: the campus or building name, else the locality."""
    b = results.get("building")
    data = b.data if b is not None and b.data is not None else None
    bname = data.building.name if data and data.building else None
    if data and data.search_name:
        return data.search_name, bname
    pl = results.get("place")
    locality = pl.data.locality if pl is not None and pl.status == "ok" and pl.data else None
    return locality, None


def plan_target(results: dict[str, SourceResult]) -> tuple[str | None, str | None, bool]:
    """(name, building name, being built) for the plan search: the project identified at the spot."""
    found = project.identify(results)
    b = results.get("building")
    bname = b.data.building.name if b is not None and b.data is not None and b.data.building else None
    return found.name, bname if bname and bname != found.name else None, found.building


SEARCH_NEED = ("place", "building", "osm", "rera", "roadworks")  # the searches name the construction from these
SEARCH_WAIT_S = 9.0  # if one of those is slow, the searches start anyway this long after the click


def start_searches(ex, futures: dict, results: dict[str, SourceResult], fresh: bool) -> list:
    """News, the web search and the plan search, all aimed at the construction identified at the click."""
    t = project.target(results)
    found = project.identify(results)
    b = results.get("building")
    bname = b.data.building.name if b is not None and b.data is not None and b.data.building else None
    bname = bname if bname and bname != found.name else None
    jobs = [
        (ex.submit(_call, news.for_target, t, fresh=fresh), "news"),
        (ex.submit(_call, web.search_target, t, fresh=fresh), "web"),
        (ex.submit(_call, plans.search, t.name if t.kind in ("road", "rail") else found.name, bname,
                   found.building, t.kind, t.label, t, fresh=fresh), "plans"),
    ]
    for f, name in jobs:
        futures[f] = name
    return [f for f, _n in jobs]


def _call(fn, *args, fresh: bool):
    return fn.fresh(*args) if fresh and hasattr(fn, "fresh") else fn(*args)


def fetch_all(
    lat: float,
    lon: float,
    on_done: Callable[[str, SourceResult], None] | None = None,
    fresh: bool = False,
) -> dict[str, SourceResult]:
    """Runs all sources in parallel. News and the live web search start as soon as the place name is known.
    `on_done` is called in the calling thread as each source finishes (used for the progress list).
    `fresh=True` skips the short-term caches so every source is asked again."""
    if not config.in_hyderabad(lat, lon):
        out = {}
        for name, (_fn, m) in list(STEPS.items()) + [("building", (None, meta.BUILDING))]:
            out[name] = SourceResult("outside_area", m, now_iso(), message="Outside the Hyderabad area this app covers.")
        return out

    results: dict[str, SourceResult] = {}
    started = time.time()
    with ThreadPoolExecutor(max_workers=9) as ex:
        # Satellite passes come every few days, so "check again" does not re-run that slow request.
        futures = {
            ex.submit(_call, fn, lat, lon, fresh=fresh and name != "satellite"): name
            for name, (fn, _m) in STEPS.items()
        }
        pending = set(futures)
        searching = False
        while pending:
            done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for f in done:
                name = futures[f]
                try:
                    res = f.result()
                except Exception as e:  # a bug or surprise in one source must not break the others
                    m = LATE_META[name] if name in LATE_META else STEPS[name][1]
                    res = SourceResult("error", m, now_iso(), message=f"Unexpected problem: {e.__class__.__name__}")
                    if name == "osm":
                        res = (res, SourceResult("error", meta.BUILDING, now_iso(), message=res.message))
                if name == "osm":
                    res, bres = res
                    results["building"] = bres
                    if on_done:
                        on_done("building", bres)
                results[name] = res
                if on_done:
                    on_done(name, res)
                _building_fallback(results, lat, lon)
            if not searching and "place" in results and (
                    all(k in results for k in SEARCH_NEED) or time.time() - started >= SEARCH_WAIT_S):
                searching = True
                pending.update(start_searches(ex, futures, results, fresh))
    return results
