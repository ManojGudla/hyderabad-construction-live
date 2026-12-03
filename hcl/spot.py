"""Fetches every source for one point at the same time."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Callable

from hcl import config
from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.sources import meta, news, osm, place, rera, roadworks, satellite

STEPS = {
    "place": (place.reverse, meta.PLACE),
    "osm": (osm.spot, meta.OSM),
    "roadworks": (roadworks.spot, meta.ROADWORKS),
    "satellite": (satellite.spot, meta.SATELLITE),
    "rera": (rera.spot, meta.RERA),
}


def _call(fn, *args, fresh: bool):
    return fn.fresh(*args) if fresh and hasattr(fn, "fresh") else fn(*args)


def fetch_all(
    lat: float,
    lon: float,
    on_done: Callable[[str, SourceResult], None] | None = None,
    fresh: bool = False,
) -> dict[str, SourceResult]:
    """Runs all sources in parallel. News starts as soon as the place name is known.
    `on_done` is called in the calling thread as each source finishes (used for the progress list).
    `fresh=True` skips the short-term caches so every source is asked again."""
    if not config.in_hyderabad(lat, lon):
        out = {}
        for name, (_fn, m) in STEPS.items():
            out[name] = SourceResult("outside_area", m, now_iso(), message="Outside the Hyderabad area this app covers.")
        return out

    results: dict[str, SourceResult] = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        # Satellite passes come every few days, so "check again" does not re-run that slow request.
        futures = {
            ex.submit(_call, fn, lat, lon, fresh=fresh and name != "satellite"): name
            for name, (fn, _m) in STEPS.items()
        }
        pending = set(futures)
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for f in done:
                name = futures[f]
                try:
                    res = f.result()
                except Exception as e:  # a bug or surprise in one source must not break the others
                    m = meta.NEWS if name == "news" else STEPS[name][1]
                    res = SourceResult("error", m, now_iso(), message=f"Unexpected problem: {e.__class__.__name__}")
                results[name] = res
                if on_done:
                    on_done(name, res)
                if name == "place":
                    locality = res.data.locality if res.status == "ok" and res.data else None
                    nf = ex.submit(_call, news.for_place, locality, fresh=fresh)
                    futures[nf] = "news"
                    pending.add(nf)
    return results
