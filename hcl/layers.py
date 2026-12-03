"""City-wide map layers load in the background so the page opens instantly."""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.sources import meta, osm, roadworks

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="layers")
_jobs: dict[str, tuple[Future, float]] = {}
_lock = threading.Lock()

LAYERS = {
    "construction": (osm.city_layer, meta.OSM),
    "roadworks": (roadworks.city_layer, meta.ROADWORKS),
}


def start(name: str, refresh_after_s: int = 60) -> None:
    """Starts (or restarts) a background load. The source functions have their own cache, so a restart
    within their cache time returns instantly."""
    fn, _ = LAYERS[name]
    with _lock:
        job = _jobs.get(name)
        if job is None or (job[0].done() and time.time() - job[1] > refresh_after_s):
            _jobs[name] = (_executor.submit(fn), time.time())


def peek(name: str) -> SourceResult | None:
    """The finished result, or None while still loading."""
    job = _jobs.get(name)
    if not job or not job[0].done():
        return None
    try:
        return job[0].result()
    except Exception as e:
        return SourceResult("error", LAYERS[name][1], now_iso(), message=f"Unexpected problem: {e.__class__.__name__}")
