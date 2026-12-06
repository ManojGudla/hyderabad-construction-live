"""A live web search for one building's site plan, floor and building plans, brochures, approvals and
construction, across any website: government portals, developers, property portals and news.

It uses Tavily's search API, which works without a key (rate-limited). A free TAVILY_API_KEY (1,000
searches a month, no card) lifts that limit. Results are matched by the building's name, so the app shows
each page's address and lets people open and judge it themselves."""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from hcl import config
from hcl.cache import ok_result, ttl_cache
from hcl.http import SourceError, json_or_none, now_iso, request
from hcl.models import PlanHit, PlanSearch, SourceResult
from hcl.project import Target, about, mentions
from hcl.sources import meta

TAVILY = "https://api.tavily.com/search"
PLAN_WORDS = re.compile(r"plan|layout|floor|master|site|blueprint|elevation|drawing|map|section|cad|dwg", re.I)


def looks_like_plan(url: str, description: str = "") -> bool:
    """A picture whose description or file name speaks of a plan, layout, drawing or map."""
    return bool(PLAN_WORDS.search(f"{description} {url.rsplit('/', 1)[-1]}"))

PORTALS = ("99acres.com", "magicbricks.com", "housing.com", "nobroker.in", "squareyards.com", "proptiger.com",
           "makaan.com", "commonfloor.com", "propertywala.com", "propstack.com", "cre-matrix.com", "anarock.com",
           "jll.co.in", "jll.com", "cushmanwakefield.com", "colliers.com", "knightfrank.co.in", "cbre.co.in",
           "officebanao.com", "myhq.in", "propertypistol.com", "nestaway.com", "propeequity.com", "homes247.in",
           "realestateindia.com", "indiaproperty.com", "hdfcred.com", "smartowner.com")
NEWS = ("thehindu.com", "timesofindia.indiatimes.com", "deccanchronicle.com", "telanganatoday.com",
        "newindianexpress.com", "economictimes.indiatimes.com", "business-standard.com", "livemint.com",
        "hindustantimes.com", "moneycontrol.com", "siasat.com", "thehansindia.com", "deccanherald.com",
        "ndtv.com", "indiatoday.in", "financialexpress.com", "realty.economictimes.indiatimes.com")


KIND_ORDER = {"Government": 0, "PDF": 1, "Property portal": 2, "News": 3, "Other website": 4}


ROAD_TOPICS = ["Project and alignment", "Approvals and agency", "Progress and completion", "Traffic changes"]


def queries(name: str, building_name: str | None, building: bool = False, kind: str | None = None
            ) -> list[tuple[str, str]]:
    """(topic, query). Every search also asks for pictures with their descriptions, so plan drawings show first.
    A project being built is searched for its site plan, floor plans, RERA disclosures and construction progress;
    a standing building for its plans, approvals and developer; road works and metro lines for the project they
    belong to, the agency, the plan of the alignment, progress and traffic changes."""
    b = building_name if building_name and building_name.lower() not in name.lower() else None
    full = f"{name} {b}" if b else name
    if kind in ("road", "rail"):
        what = "flyover elevated corridor road widening" if kind == "road" else "metro rail line viaduct stations"
        return [
            ("Project and alignment", f"{name} Hyderabad {what} project alignment plan"),
            ("Approvals and agency", f"{name} Hyderabad {what} sanctioned cost agency tender GHMC HMDA NHAI"),
            ("Progress and completion", f"{name} Hyderabad {what} construction progress completion deadline"),
            ("Traffic changes", f"{name} Hyderabad traffic diversion road closure works"),
        ]
    if building:
        return [
            ("Site and master plans", f"{name} Hyderabad site plan master plan layout"),
            ("Floor and building plans", f"{full} Hyderabad floor plan brochure towers"),
            ("Approvals", f"{name} Hyderabad TG-RERA registration HMDA building permission approval"),
            ("Construction and developer", f"{name} Hyderabad construction status progress possession developer"),
        ]
    return [
        ("Site and master plans", f"{name} Hyderabad site plan master plan layout"),
        ("Floor and building plans", f"{full} Hyderabad floor plan building plan brochure"),
        ("Approvals", f"{name} Hyderabad RERA environmental clearance HMDA building permission approval"),
        ("Construction and developer", f"{name} Hyderabad developer construction towers built-up area"),
    ]


def kind_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    path = urlparse(url).path.lower()
    if path.endswith(".pdf"):
        return "PDF"
    if host.endswith((".gov.in", ".nic.in", ".gov")) or host in ("gov.in", "nic.in"):
        return "Government"
    if any(host == d or host.endswith("." + d) for d in PORTALS):
        return "Property portal"
    if any(host == d or host.endswith("." + d) for d in NEWS):
        return "News"
    return "Other website"


def parse(body: dict, topic: str) -> tuple[list[PlanHit], list[tuple[str, str]]]:
    hits: list[PlanHit] = []
    for r in (body or {}).get("results") or []:
        url = r.get("url") or ""
        if not url.startswith(("https://", "http://")):
            continue
        snippet = " ".join(str(r.get("content") or "").split())
        hits.append(PlanHit(title=str(r.get("title") or url).strip()[:200], url=url,
                            domain=(urlparse(url).hostname or "").removeprefix("www."),
                            snippet=snippet[:280] + ("…" if len(snippet) > 280 else ""), kind=kind_of(url),
                            topic=topic, text=snippet[:1500]))
    images: list[tuple[str, str]] = []
    for im in (body or {}).get("images") or []:
        if isinstance(im, str):
            images.append((im, ""))
        elif isinstance(im, dict) and im.get("url"):
            images.append((im["url"], str(im.get("description") or "")))
    images = [(u, d) for u, d in images if u.startswith("https://")]
    return hits, images


def _explain(status: int, body) -> str:
    detail = ""
    if isinstance(body, dict):
        detail = str(body.get("detail") or body.get("error") or "")[:160]
    if status in (429, 432, 433):
        return ("The free web search limit was reached for now. Add a free TAVILY_API_KEY to the app secrets "
                "(1,000 searches a month, no card) to keep searching." + (f" ({detail})" if detail else ""))
    if status in (401, 403):
        return "Tavily rejected the key. Check TAVILY_API_KEY in your app secrets, or remove it to search without one."
    return f"The web search returned an error ({status})." + (f" {detail}" if detail else "")


def _one(query: str, topic: str) -> tuple[list[PlanHit], list[tuple[str, str]]]:
    key = config.setting("TAVILY_API_KEY")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"
    payload = {"query": query, "max_results": 6, "search_depth": "basic", "include_images": True,
               "include_image_descriptions": True, "topic": "general", "country": "india"}
    r = request("POST", TAVILY, json=payload, headers=headers, timeout=12)
    if r.status_code != 200:
        raise SourceError(_explain(r.status_code, json_or_none(r)))
    return parse(json_or_none(r) or {}, topic)


@ttl_cache(24 * 3600, keep=ok_result)
def search(name: str | None, building_name: str | None = None, building: bool = False, kind: str | None = None,
           label: str | None = None, target: Target | None = None) -> SourceResult:
    """`target`, when given, decides which pages name the construction (for road works: a place on the stretch
    together with the road number or a works word)."""
    kind = kind or ("project" if building else "building")
    if kind == "area":
        return SourceResult("empty", meta.PLANS, now_iso(), data=PlanSearch(name=name or "", hits=[], images=[],
                                                                           queries=[], keyless=True, kind="area",
                                                                           label=label),
                            message="Nothing at your click has a name, so there is no project to search the web "
                                    "for. Click inside an orange construction area or on a road works line, or "
                                    "search for the project by name.")
    if not name:
        return SourceResult("empty", meta.PLANS, now_iso(),
                            message="No building or place name was found here, so there was nothing to search for.")
    started = time.time()
    plan = queries(name, building_name, building, kind)
    hits: list[PlanHit] = []
    images: list[tuple[str, str]] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=len(plan)) as ex:
        futures = [ex.submit(_one, q, topic) for topic, q in plan]
        for f in futures:
            try:
                h, im = f.result()
                hits += h
                images += im
            except SourceError as e:
                errors.append(str(e))
    seen: set[str] = set()
    unique: list[PlanHit] = []
    for h in hits:
        key = h.url.split("#")[0].rstrip("/")
        if key not in seen:
            seen.add(key)
            text = f"{h.title} {h.text} {h.url.replace('-', ' ').replace('/', ' ')}"
            h.matches = about(text, target) if target is not None and target.specific else mentions(text, name)
            unique.append(h)
    # pages that name the project first, official and documents before portals and news; otherwise as found
    unique.sort(key=lambda h: (not h.matches, KIND_ORDER.get(h.kind, 5)))
    pics: list[tuple[str, str]] = []
    for u, d in images:
        if u not in {p[0] for p in pics}:
            pics.append((u, d))

    def named(im: tuple[str, str]) -> bool:
        text = f"{im[1]} {im[0].rsplit('/', 1)[-1].replace('-', ' ').replace('_', ' ')}"
        return about(text, target) if target is not None and target.specific else mentions(text, name)

    # plan drawings that name the project first, then other plan drawings, then pictures that name it
    pics.sort(key=lambda im: (not (looks_like_plan(*im) and named(im)), not looks_like_plan(*im), not named(im)))
    took = time.time() - started
    if errors and not unique:
        return SourceResult("error", meta.PLANS, now_iso(), message=errors[0], seconds=took)
    data = PlanSearch(name=name, hits=unique, images=pics[:12], queries=[q for _t, q in plan],
                      keyless=not config.setting("TAVILY_API_KEY"), building=building,
                      matched_images=sum(1 for im in pics[:12] if named(im)), kind=kind, label=label)
    if not unique:
        return SourceResult("empty", meta.PLANS, now_iso(), data=data, seconds=took,
                            message=f"The web search found no page about plans or construction for {name}.")
    return SourceResult("ok", meta.PLANS, now_iso(), data=data, seconds=took)
