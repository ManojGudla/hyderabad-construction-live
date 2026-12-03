"""Small wrapper around requests with timeouts and plain-language errors."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse

import requests


class SourceError(Exception):
    """A data source could not be reached or answered with something unusable."""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def request(method: str, url: str, *, timeout: float = 12, **kwargs) -> requests.Response:
    host = urlparse(url).hostname or url
    try:
        return requests.request(method, url, timeout=timeout, **kwargs)
    except requests.Timeout as e:
        raise SourceError(f"{host} took too long to answer. Try again in a moment.") from e
    except requests.RequestException as e:
        raise SourceError(f"Could not reach {host} ({e.__class__.__name__}).") from e


def json_or_none(resp: requests.Response):
    try:
        return resp.json()
    except ValueError:
        return None
