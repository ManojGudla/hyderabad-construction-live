"""Recent news that mentions the clicked place, from the GDELT DOC 2.0 API."""

from __future__ import annotations

import re
import time
from urllib.parse import quote, urlparse

from hcl.cache import ok_result, ttl_cache
from hcl.http import SourceError, now_iso, request
from hcl.models import Article, News, SourceResult
from hcl.sources import meta

DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
TOPIC_WORDS = ["construction", "flyover", "demolition", '"road widening"', "builder", "apartment", "HYDRAA",
               '"building permission"']


def news_query(place: str) -> str:
    clean = re.sub(r'["()]', " ", place)
    clean = re.sub(r"\s+", " ", clean).strip()
    return f'"{clean}" ({" OR ".join(TOPIC_WORDS)}) sourcecountry:india sourcelang:english'


def parse_seen_date(s) -> str | None:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$", s or "") if isinstance(s, str) else None
    return f"{m[1]}-{m[2]}-{m[3]}T{m[4]}:{m[5]}:{m[6]}Z" if m else None


def parse_articles(body) -> list[Article]:
    items = body.get("articles") if isinstance(body, dict) else None
    out: list[Article] = []
    seen: set[str] = set()
    for a in items if isinstance(items, list) else []:
        url, title = a.get("url"), (a.get("title") or "").strip()
        if not isinstance(url, str) or not title or title.lower() in seen:
            continue  # syndicated copies share a title
        seen.add(title.lower())
        domain = a.get("domain") or urlparse(url).hostname or ""
        if not domain:
            continue
        out.append(Article(title=title, url=url, domain=domain, seen_at=parse_seen_date(a.get("seendate"))))
    return out


@ttl_cache(1800, keep=ok_result)
def for_place(place: str | None) -> SourceResult:
    if not place:
        return SourceResult("empty", meta.NEWS, now_iso(),
                            message="No place name was found for this point, so news could not be matched.")
    started = time.time()
    query = news_query(place)
    try:
        r = request("GET", f"{DOC_API}?query={quote(query)}&mode=artlist&maxrecords=12&format=json"
                           "&sort=datedesc&timespan=12w", timeout=12)
        if r.status_code != 200:
            raise SourceError(f"GDELT returned {r.status_code}.")
        try:
            body = r.json()
        except ValueError:
            # GDELT answers in plain text when it wants callers to slow down
            if re.search(r"limit requests", r.text, re.I):
                raise SourceError("GDELT asked to slow down. Try again in a few seconds.")
            raise SourceError((r.text or "GDELT sent an unexpected answer.")[:160])
    except SourceError as e:
        return SourceResult("error", meta.NEWS, now_iso(), message=str(e), seconds=time.time() - started)
    articles = parse_articles(body)
    data = News(place=place, query=query, articles=articles)
    took = time.time() - started
    if not articles:
        return SourceResult("empty", meta.NEWS, now_iso(), data=data, seconds=took,
                            message=f"No English news in the last 12 weeks mentions {place} together with construction words.")
    return SourceResult("ok", meta.NEWS, now_iso(), data=data, seconds=took)
