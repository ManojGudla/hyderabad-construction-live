"""Live web search for the clicked place: building approvals, site plans, construction and public works,
from Google News search feeds (free, no key).

Approved site plans themselves are not indexed by any search engine and are not open data. They sit on
TG-RERA, BuildNow and HMDA, mostly as PDF sheets behind search forms. What the open web does carry, as it
happens, is local reporting on them: a building permission, a RERA registration, a layout approval, a
flyover starting. So this searches the news for those words at the clicked place, newest first, and the
Site plans tab links to the official portals where the sanctioned plans themselves are kept."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

from hcl import config
from hcl.cache import ok_result, ttl_cache
from hcl.http import SourceError, now_iso, request
from hcl.models import SourceResult, WebHit, WebSearch
from hcl.sources import meta

FEED_URL = "https://news.google.com/rss/search"
EDITION = {"hl": "en-IN", "gl": "IN", "ceid": "IN:en"}  # the India edition: local outlets write about local works

# Phrases, not single words: a bare "approved" matches every kind of story.
APPROVALS = ('("building permission" OR "site plan" OR "layout approval" OR "layout plan" OR RERA OR "master plan" '
             'OR HMDA OR "land pooling" OR "occupancy certificate")')
BUILDING = ('(construction OR "under construction" OR "new project" OR "foundation stone" OR "real estate" '
            'OR township OR "high-rise" OR "gated community")')
WORKS = '(metro OR flyover OR "road widening" OR underpass OR "elevated corridor" OR "link road" OR SRDP)'

PER_FEED = 6
MAX_HITS = 14
MAX_FEED_BYTES = 3_000_000


def quoted(name: str) -> str:
    """Quotes a place name for the search, dropping characters that would break the quoting."""
    clean = re.sub(r'["()]', " ", name)
    return '"' + re.sub(r"\s+", " ", clean).strip() + '"'


def feeds(place: str, area: str | None) -> list[tuple[str, str, int]]:
    """(topic, query, days) for each search. The place is quoted so 'Abids' does not match 'abides'."""
    p = quoted(place)
    out: list[tuple[str, str, int]] = []
    if area and area.strip().lower() != place.strip().lower():
        out.append(("Nearby", f"{quoted(area)} {p} {BUILDING}", 180))
    out += [
        ("Approvals and plans", f"{p} Hyderabad {APPROVALS}", 180),
        ("Construction", f"{p} Hyderabad {BUILDING}", 90),
        ("Public works", f"{p} Hyderabad {WORKS}", 90),
    ]
    return out


def feed_url(query: str, days: int | None) -> str:
    return f"{FEED_URL}?{urlencode({'q': f'{query} when:{days}d' if days else query, **EDITION})}"


def clean_title(title: str, source: str) -> str:
    """'Metro work begins - The Hindu' with source 'The Hindu' -> 'Metro work begins'."""
    title = title.strip()
    suffix = f" - {source}" if source else ""
    return title[: -len(suffix)].strip() if suffix and title.endswith(suffix) else title


def _iso(pub: str | None) -> str | None:
    if not pub:
        return None
    try:
        dt = parsedate_to_datetime(pub)
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_feed(xml_bytes: bytes, topic: str) -> list[WebHit]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return []
    out: list[WebHit] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        src = item.find("source")
        source = (src.text or "").strip() if src is not None and src.text else ""
        if not title or not link.startswith(("https://", "http://")):
            continue
        out.append(WebHit(clean_title(title, source), source or "Google News", link, _iso(item.findtext("pubDate")),
                          topic))
    return out


def merge(groups: list[list[WebHit]]) -> list[WebHit]:
    """At most PER_FEED from each search, syndicated copies dropped, newest first."""
    seen_url: set[str] = set()
    seen_title: set[str] = set()
    out: list[WebHit] = []
    for hits in groups:
        for h in hits[:PER_FEED]:
            key = re.sub(r"[^a-z0-9]+", " ", h.title.lower()).strip()
            if h.url in seen_url or key in seen_title:
                continue
            seen_url.add(h.url)
            seen_title.add(key)
            out.append(h)
    out.sort(key=lambda h: h.published or "", reverse=True)
    return out[:MAX_HITS]


def _get(query: str, days: int | None, topic: str) -> list[WebHit]:
    r = request("GET", feed_url(query, days), timeout=10, headers={"User-Agent": config.user_agent()})
    if r.status_code != 200:
        raise SourceError(f"Google News returned {r.status_code}.")
    return parse_feed(r.content[:MAX_FEED_BYTES], topic)


def _run(plan: list[tuple[str, str, int]], with_days: bool) -> tuple[list[list[WebHit]], list[str]]:
    groups: list[list[WebHit]] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=len(plan)) as ex:
        futures = [ex.submit(_get, q, d if with_days else None, topic) for topic, q, d in plan]
        for f in futures:
            try:
                groups.append(f.result())
            except SourceError as e:
                groups.append([])
                errors.append(str(e))
    return groups, errors


@ttl_cache(600, keep=ok_result)
def search(place: str | None, area: str | None = None) -> SourceResult:
    if not place:
        return SourceResult("empty", meta.WEB, now_iso(),
                            message="No place name was found for this point, so the web could not be searched.")
    started = time.time()
    plan = feeds(place, area)
    groups, errors = _run(plan, with_days=True)
    widened = False
    if not any(groups) and len(errors) < len(plan):
        # Nothing recent: ask again with no time limit, and say so next to the results.
        groups, errors = _run(plan, with_days=False)
        widened = True
    took = time.time() - started
    if len(errors) == len(plan):
        return SourceResult("error", meta.WEB, now_iso(), message=errors[0], seconds=took)
    data = WebSearch(place=place, area=area, hits=merge(groups), searches=[(t, q) for t, q, _d in plan],
                     widened=widened)
    if not data.hits:
        return SourceResult("empty", meta.WEB, now_iso(), data=data, seconds=took,
                            message=f"The live web search found no story about approvals, site plans, construction or "
                                    f"public works at {place}. That does not mean nothing is being built.")
    return SourceResult("ok", meta.WEB, now_iso(), data=data, seconds=took)
