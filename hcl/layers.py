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


_failed: dict[int, SourceResult] = {}  # one error result per failed job, so its time doesn't change on every look


def peek(name: str) -> SourceResult | None:
    """The finished result, or None while still loading. The same object every time for the same load."""
    job = _jobs.get(name)
    if not job or not job[0].done():
        return None
    try:
        return job[0].result()
    except Exception as e:  # noqa: BLE001
        with _lock:
            return _failed.setdefault(id(job[0]), SourceResult(
                "error", LAYERS[name][1], now_iso(), message=f"Unexpected problem: {e.__class__.__name__}"))
