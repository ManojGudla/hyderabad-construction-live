"""Recent news about the construction at the clicked spot (or, when nothing there has a name, the area), from the
GDELT DOC 2.0 API, with Google News as a backup when GDELT does not answer (it often slows down or refuses cloud
servers). Each headline is marked when it names the construction itself."""

from __future__ import annotations

import re
import time
from urllib.parse import quote, urlparse

from hcl.cache import ok_result, ttl_cache
from hcl.http import SourceError, now_iso, request
from hcl.models import Article, News, SourceResult
from hcl.project import Target, about
from hcl.sources import meta

DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
TOPIC_WORDS = ["construction", "flyover", "demolition", '"road widening"', "builder", "apartment", "HYDRAA",
               '"building permission"']


def news_query(place: str) -> str:
    clean = re.sub(r'["()]', " ", place)
    clean = re.sub(r"\s+", " ", clean).strip()
    return f'"{clean}" ({" OR ".join(TOPIC_WORDS)}) sourcecountry:india sourcelang:english'


ROAD_WORDS = ["flyover", '"elevated corridor"', '"road widening"', '"road works"', "underpass", "construction",
              '"traffic diversion"']
RAIL_WORDS = ["metro", "viaduct", "construction", '"metro station"']


def target_query(t: Target) -> tuple[str, str]:
    """(GDELT query, Google News query) for the construction identified at the click."""
    if t.kind in ("road", "rail"):
        names = ['"' + re.sub(r'[()"]', " ", x).strip() + '"' for x in t.terms]
        codes = list(t.roads)
        words = (ROAD_WORDS if t.kind == "road" else RAIL_WORDS) + codes
        who = f"({' OR '.join(names)})" if len(names) > 1 else (names[0] if names else f"({' OR '.join(codes)})")
        what = f"({' OR '.join(words)})"
        return f"{who} {what} sourcecountry:india sourcelang:english", f"{who} Hyderabad {what}"
    clean = re.sub(r'["()]', " ", t.name)
    clean = re.sub(r"\s+", " ", clean).strip()
    return (f'"{clean}" Hyderabad sourcecountry:india sourcelang:english', f'"{clean}" Hyderabad')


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


def _backup(place: str, problem: str, started: float, query: str | None = None, t: Target | None = None) -> SourceResult:
    """Google News search for the same words, used only when GDELT failed. Says so in the source name."""
    from hcl.sources import web  # late import: web imports nothing from here, but keeps start-up light

    words = " OR ".join(TOPIC_WORDS)
    query = query or f"{web.quoted(place)} Hyderabad ({words})"
    try:
        hits = web.merge([web._get(query, 84, "News")])
    except SourceError as e:
        return SourceResult("error", meta.NEWS, now_iso(), message=f"{problem} The backup, Google News, also failed: {e}",
                            seconds=time.time() - started)
    articles = [Article(title=h.title, url=h.url, domain=h.source, seen_at=h.published,
                        matches=about(h.title, t) if t is not None else False) for h in hits]
    articles.sort(key=lambda a: not a.matches)
    data = News(place=place, query=query, articles=articles, specific=bool(t and t.specific))
    took = time.time() - started
    if not articles:
        return SourceResult("empty", meta.NEWS_BACKUP, now_iso(), data=data, seconds=took,
                            message=f"No news in the last 12 weeks mentions {place} together with construction words.")
    return SourceResult("ok", meta.NEWS_BACKUP, now_iso(), data=data, seconds=took)


@ttl_cache(1800, keep=ok_result)
def for_place(place: str | None) -> SourceResult:
    if not place:
        return SourceResult("empty", meta.NEWS, now_iso(),
                            message="No place name was found for this point, so news could not be matched.")
    started = time.time()
    query = news_query(place)
    try:
        r = request("GET", f"{DOC_API}?query={quote(query)}&mode=artlist&maxrecords=12&format=json"
                           "&sort=datedesc&timespan=12w", timeout=8)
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
        return _backup(place, str(e), started)
    articles = parse_articles(body)
    data = News(place=place, query=query, articles=articles)
    took = time.time() - started
    if not articles:
        return SourceResult("empty", meta.NEWS, now_iso(), data=data, seconds=took,
                            message=f"No English news in the last 12 weeks mentions {place} together with construction words.")
    return SourceResult("ok", meta.NEWS, now_iso(), data=data, seconds=took)


@ttl_cache(1800, keep=ok_result)
def for_target(t: Target) -> SourceResult:
    """News about the construction identified at the click; the area's news when nothing there has a name."""
    if not t.specific:
        res = for_place(t.name or None)
        if res.data is not None:
            res.data.place = t.name
        return res
    started = time.time()
    query, backup_query = target_query(t)
    try:
        r = request("GET", f"{DOC_API}?query={quote(query)}&mode=artlist&maxrecords=15&format=json"
                           "&sort=datedesc&timespan=26w", timeout=8)
        if r.status_code != 200:
            raise SourceError(f"GDELT returned {r.status_code}.")
        try:
            body = r.json()
        except ValueError:
            if re.search(r"limit requests", r.text, re.I):
                raise SourceError("GDELT asked to slow down. Try again in a few seconds.")
            raise SourceError((r.text or "GDELT sent an unexpected answer.")[:160])
    except SourceError as e:
        return _backup(t.label, str(e), started, query=backup_query, t=t)
    articles = parse_articles(body)
    for a in articles:
        a.matches = about(a.title, t)
    articles.sort(key=lambda a: not a.matches)
    data = News(place=t.label, query=query, articles=articles, specific=True)
    took = time.time() - started
    if not articles:
        return SourceResult("empty", meta.NEWS, now_iso(), data=data, seconds=took,
                            message=f"No English news in the last 6 months names {t.label}.")
    return SourceResult("ok", meta.NEWS, now_iso(), data=data, seconds=took)
