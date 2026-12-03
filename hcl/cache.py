"""Thread-safe time-limited cache shared by every visitor of the running app."""

from __future__ import annotations

import functools
import threading
import time
from typing import Any, Callable


def ttl_cache(seconds: int, keep: Callable[[Any], bool] = lambda _r: True):
    """Caches a function's result for `seconds`. Results for which `keep` is False are not cached,
    so a failed call is retried next time instead of being remembered."""

    def decorator(fn):
        store: dict[Any, tuple[float, Any]] = {}
        lock = threading.Lock()

        def compute(key, args, kwargs):
            value = fn(*args, **kwargs)
            if keep(value):
                with lock:
                    store[key] = (time.time() + seconds, value)
                    if len(store) > 600:  # drop the oldest entries
                        for k in sorted(store, key=lambda k: store[k][0])[:150]:
                            store.pop(k, None)
            return value

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            with lock:
                hit = store.get(key)
                if hit and hit[0] > time.time():
                    return hit[1]
            return compute(key, args, kwargs)

        def fresh(*args, **kwargs):
            """Skips the cache: asks the source again and stores the new answer."""
            return compute((args, tuple(sorted(kwargs.items()))), args, kwargs)

        wrapper.cache_clear = store.clear  # type: ignore[attr-defined]
        wrapper.fresh = fresh  # type: ignore[attr-defined]
        return wrapper

    return decorator


def ok_result(result: Any) -> bool:
    """Only keep answers that worked (status ok or empty)."""
    return getattr(result, "status", None) in ("ok", "empty")
