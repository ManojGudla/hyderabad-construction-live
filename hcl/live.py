"""Background work for a clicked spot. The live checks and the AI brief run in threads, so the page can show each
answer the moment it arrives instead of waiting for the slowest source.

The page never waits on these jobs: each time it draws, it takes a copy of what has arrived so far."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from hcl.ai.brief import stream_brief
from hcl.ai.llm import LLM, LLMError
from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.sources import meta
from hcl.spot import fetch_all

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="live")
_lock = threading.Lock()
KEEP_S = 600  # a finished job is forgotten after this; its answers live on in each visitor's page


class Checks:
    """The live checks for one spot, filled in as each source answers."""

    def __init__(self, lat: float, lon: float, fresh: bool):
        self.lat, self.lon, self.fresh = lat, lon, fresh
        self.started = time.time()
        self.finished: float | None = None
        self._results: dict[str, SourceResult] = {}
        self._lock = threading.Lock()

    def add(self, name: str, res: SourceResult) -> None:
        with self._lock:
            self._results[name] = res

    def results(self) -> dict[str, SourceResult]:
        with self._lock:
            return dict(self._results)

    @property
    def done(self) -> bool:
        return self.finished is not None

    def seconds(self) -> float:
        return (self.finished or time.time()) - self.started


class Brief:
    """An AI brief being written; `text` grows as the model writes."""

    def __init__(self, model_label: str, missing: list[str]):
        self.model = model_label
        self.missing = missing  # sources that had not answered when the brief started
        self.text = ""
        self.error: str | None = None
        self.started = time.time()
        self.finished: float | None = None
        self.at: str | None = None

    @property
    def done(self) -> bool:
        return self.finished is not None


class Task:
    """Any other piece of background work, such as the AI reading construction details off web pages."""

    def __init__(self) -> None:
        self.result = None
        self.error: str | None = None
        self.started = time.time()
        self.finished: float | None = None

    @property
    def done(self) -> bool:
        return self.finished is not None


_checks: dict[tuple[float, float], Checks] = {}
_briefs: dict[str, Brief] = {}
_tasks: dict[str, Task] = {}


def _prune() -> None:
    cutoff = time.time() - KEEP_S
    for store in (_checks, _briefs, _tasks):
        for k in [k for k, job in store.items() if job.finished and job.finished < cutoff]:
            store.pop(k, None)


def _run_checks(job: Checks) -> None:
    try:
        final = fetch_all(job.lat, job.lon, on_done=job.add, fresh=job.fresh)
        with job._lock:
            job._results.update(final)  # the final set, including a building outline taken from the address
    except Exception as e:  # noqa: BLE001 - a job must always finish, or the page would wait for ever
        with job._lock:
            for name, m in (("place", meta.PLACE), ("osm", meta.OSM), ("building", meta.BUILDING)):
                job._results.setdefault(name, SourceResult("error", m, now_iso(),
                                                           message=f"Unexpected problem: {e.__class__.__name__}"))
    finally:
        job.finished = time.time()


def start_checks(lat: float, lon: float, fresh: bool = False) -> Checks:
    """The checks for this spot: a running job is joined (one per spot, whoever clicked it); otherwise a new one
    starts. A finished job is reused for a minute, so a visitor whose page missed the last answer still gets it."""
    key = (round(lat, 5), round(lon, 5))
    with _lock:
        _prune()
        job = _checks.get(key)
        if job is not None and (not job.done or (not fresh and time.time() - job.finished < 60)):
            return job
        job = Checks(lat, lon, fresh)
        _checks[key] = job
        _pool.submit(_run_checks, job)
        return job


def _write(job: Brief, llm: LLM, facts: dict, fresh: bool) -> None:
    try:
        for piece in stream_brief(llm, facts, fresh=fresh):
            job.text += piece  # one writer; readers take a copy of the string
        job.text = job.text.strip()
        job.model = llm.label
    except LLMError as e:
        job.error = str(e)
    except Exception as e:  # noqa: BLE001
        job.error = f"Unexpected problem ({e.__class__.__name__})."
    finally:
        job.at = now_iso()
        job.finished = time.time()


def start_brief(key: str, llm: LLM, facts: dict, missing: list[str], fresh: bool = False) -> Brief:
    """The brief for this key (spot, facts and model): joined if it is being written, else started."""
    with _lock:
        _prune()
        job = _briefs.get(key)
        if job is not None:
            return job
        job = Brief(llm.label, missing)
        _briefs[key] = job
        _pool.submit(_write, job, llm, facts, fresh)
        return job


def _run_task(task: Task, fn, args: tuple) -> None:
    try:
        task.result = fn(*args)
    except LLMError as e:
        task.error = str(e)
    except Exception as e:  # noqa: BLE001
        task.error = f"Unexpected problem ({e.__class__.__name__})."
    finally:
        task.finished = time.time()


def start_task(key: str, fn, *args) -> Task:
    """Runs fn(*args) once per key in the background; later calls with the same key get the same task."""
    with _lock:
        _prune()
        task = _tasks.get(key)
        if task is not None:
            return task
        task = Task()
        _tasks[key] = task
        _pool.submit(_run_task, task, fn, args)
        return task
