"""What is being built at a clicked spot, how sure the app is, and what to search the web for.

The live sources each see part of the picture. OpenStreetMap maps construction sites and buildings under
construction (and their names, floors and start dates when mappers added them); the RERA list holds registered
projects; the building at the click may be named; road works come from TomTom and ground change from Sentinel-2.
This module weighs them in a fixed order and says, in plain words, how it reached its answer, so the page can show
its working instead of asking to be trusted."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from hcl.models import SourceResult

RERA_NUMBER = re.compile(r"\bP024\d{8}\b", re.I)  # TG-RERA project registrations, e.g. P02400010402
NEAR_SITE_M = 150  # a named construction site this close is taken as the project at the click
NEAR_RERA_M = 300  # a RERA project this close is taken as the project at the click
GENERIC = {
    "hyderabad", "telangana", "india", "tower", "towers", "block", "phase", "project", "projects", "the", "and",
    "residency", "residences", "apartments", "apartment", "homes", "park", "city", "road", "street", "colony",
    "nagar", "layout", "site", "construction", "building", "complex", "campus", "new", "west", "east", "north",
    "south", "sector", "plot", "plots", "villas", "villa", "enclave", "heights", "estate", "estates",
}


@dataclass
class Project:
    name: str | None  # what the web search looks for; None when nothing at the spot has a name
    kind: str  # e.g. "Building under construction", "Construction site", "RERA project", "Building", "Area"
    building: bool  # True when the thing named is being built, False when it stands already or is unknown
    confidence: str  # "high", "medium" or "low"
    how: str  # one plain sentence: how the app reached this answer
    source: str  # source tag: "OSM", "RERA" or "OSM (address)"
    osm_id: str | None = None
    url: str | None = None
    distance_m: int | None = None
    lat: float | None = None
    lon: float | None = None
    details: list[tuple[str, str]] = field(default_factory=list)  # mapped facts: type being built, floors, dates
    rera_number: str | None = None
    developer: str | None = None
    locality: str | None = None


@dataclass
class Verdict:
    level: str  # "here", "near", "signs", "none" or "checking"
    headline: str
    points: list[tuple[str, str]]  # (source tag, plain sentence)


def _ok(res: SourceResult | None) -> bool:
    return res is not None and res.status == "ok" and res.data is not None


def a(label: str) -> str:
    """'Construction site' -> 'a construction site'; 'Under construction (office)' -> 'under construction (office)'."""
    low = label[:1].lower() + label[1:]
    if low.startswith("under "):
        return low
    return ("an " if low[:1] in "aeiou" else "a ") + low


def _distance(m: int | None) -> str:
    if m is None:
        return ""
    return f"{m} m" if m < 1000 else f"{m / 1000:.1f} km"


def name_tokens(name: str | None) -> list[str]:
    """The words of a name that tell it apart: 'Prestige High Fields Tower 3' -> ['prestige', 'high', 'fields']."""
    words = re.findall(r"[a-z0-9]+", (name or "").lower())
    return [w for w in words if w not in GENERIC and (len(w) >= 3 or w.isdigit())]


def mentions(text: str, name: str | None) -> bool:
    """True when a text names the project: every distinctive word of a short name, or most words of a long one."""
    tokens = name_tokens(name)
    if not tokens:
        return False
    hay = " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))
    found = sum(1 for t in tokens if re.search(rf"\b{re.escape(t)}\b", hay))
    return found == len(tokens) if len(tokens) <= 2 else found >= max(2, round(len(tokens) * 0.66))


def identify(results: dict[str, SourceResult]) -> Project:
    """The project at the spot, strongest evidence first."""
    osm, bld, rera, place = (results.get(k) for k in ("osm", "building", "rera", "place"))
    sites = osm.data.sites if _ok(osm) else []
    locality = place.data.locality if _ok(place) else None
    data = bld.data if bld is not None and bld.data is not None else None
    fp = data.building if data is not None else None
    cx = data.complex if data is not None else None
    projects = rera.data.projects if _ok(rera) else []
    near_rera = next((p for p in projects if p.distance_m is not None and p.distance_m <= NEAR_RERA_M), None)

    def from_site(s, confidence: str, how: str) -> Project:
        developer = next((v for k, v in s.details if k in ("Developer", "Operator")), None)
        return Project(name=s.name, kind=s.label, building=True, confidence=confidence, how=how, source="OSM",
                       osm_id=s.id, url=s.url, distance_m=s.distance_m, lat=s.lat, lon=s.lon, details=list(s.details),
                       developer=developer, locality=locality)

    def from_rera(p, confidence: str, how: str) -> Project:
        return Project(name=p.project_name, kind="RERA project", building=True, confidence=confidence, how=how,
                       source="RERA", url=p.rera_url, distance_m=p.distance_m, lat=p.lat, lon=p.lon,
                       details=[(k, v) for k, v in (("Type", p.project_type), ("Promoter", p.promoter),
                                                    ("Proposed completion", p.proposed_completion),
                                                    ("Status", p.status)) if v],
                       rera_number=p.rera_number, developer=p.promoter, locality=locality)

    inside = [s for s in sites if s.inside and s.kind in ("building", "site", "other")]
    named_inside = [s for s in inside if s.name]
    if named_inside:
        s = named_inside[0]
        return from_site(s, "high", f"Your click is inside “{s.name}”, mapped in OpenStreetMap as {a(s.label)}.")
    if fp is not None and fp.distance_m == 0 and fp.tags.get("building") == "construction" and fp.name:
        return Project(name=fp.name, kind="Building under construction", building=True, confidence="high",
                       how=f"Your click is inside “{fp.name}”, mapped in OpenStreetMap as a building under "
                           "construction.", source="OSM", osm_id=fp.osm_id,
                       url=f"https://www.openstreetmap.org/{fp.osm_id}", distance_m=0, locality=locality)
    if inside:
        s = inside[0]
        if near_rera is not None:
            return from_rera(near_rera, "medium", f"Your click is inside {a(s.label)} with no name in "
                             f"OpenStreetMap; the nearest project in your RERA list, {_distance(near_rera.distance_m)} "
                             f"away, is “{near_rera.project_name}”.")
        if data is not None and data.search_name:
            p = from_site(s, "medium", f"Your click is inside {a(s.label)} with no name in OpenStreetMap, "
                          f"within “{data.search_name}”.")
            p.name = data.search_name
            return p
        p = from_site(s, "low", f"Your click is inside {a(s.label)} that has no name in OpenStreetMap, so "
                      + (f"the web search looks for construction in {locality}." if locality else
                         "there is no name to search the web for."))
        p.name = locality
        return p
    named_near = [s for s in sites if s.name and s.kind in ("building", "site", "other") and s.distance_m <= NEAR_SITE_M]
    if named_near:
        s = named_near[0]
        return from_site(s, "medium", f"No construction is mapped exactly at your click; “{s.name}”, "
                         f"{a(s.label)}, is mapped {_distance(s.distance_m)} away.")
    if near_rera is not None:
        return from_rera(near_rera, "medium", f"“{near_rera.project_name}” in your RERA list is "
                         f"{_distance(near_rera.distance_m)} from your click.")
    if data is not None and data.search_name:
        target = fp if data.search_from == "building" and fp is not None else cx
        what = "Building" if data.search_from == "building" else "Campus or site"
        here = target is not None and target.distance_m == 0
        return Project(name=data.search_name, kind=what, building=False, confidence="high" if here else "medium",
                       how=(f"Your click is {'inside' if here else 'next to'} “{data.search_name}”, mapped in "
                            "OpenStreetMap. Nothing there is mapped as under construction."),
                       source="OSM", osm_id=target.osm_id if target else None,
                       url=f"https://www.openstreetmap.org/{target.osm_id}" if target else None,
                       distance_m=target.distance_m if target else None, locality=locality)
    if locality:
        return Project(name=locality, kind="Area", building=False, confidence="low", source="OSM (address)",
                       how=f"Nothing at your click has a name in OpenStreetMap, so the web search looks for "
                           f"construction in {locality}.", locality=locality)
    return Project(name=None, kind="Area", building=False, confidence="low", source="OSM (address)",
                   how="Nothing at your click has a name, and the address lookup gave no locality.")


def verdict(results: dict[str, SourceResult], still_loading: bool = False) -> Verdict:
    """Is something being built here? One headline and the evidence for it, source by source."""
    osm, bld, rw, sat, rera, news = (results.get(k) for k in ("osm", "building", "roadworks", "satellite", "rera",
                                                              "news"))
    points: list[tuple[str, str]] = []
    sites = osm.data.sites if _ok(osm) else []
    inside = [s for s in sites if s.inside]
    fp = bld.data.building if bld is not None and bld.data is not None else None
    building_here = fp is not None and fp.distance_m == 0 and fp.tags.get("building") == "construction"
    for s in inside[:2]:
        points.append(("OSM", f"Your click is inside “{s.name}”, {a(s.label)}." if s.name else
                              f"Your click is inside {a(s.label)} with no name in OpenStreetMap."))
    if building_here and not inside:
        points.append(("OSM", f"The building at your click{' “' + fp.name + '”' if fp.name else ''} is mapped as "
                              "under construction."))
    others = [s for s in sites if not s.inside]
    if others:
        nearest = others[0]
        what = (f"“{nearest.name}”, {a(nearest.label)}" if nearest.name else a(nearest.label))
        more = "more " if inside or building_here else ""
        points.append(("OSM", f"1 {more}construction site is mapped within {osm.data.radius_m} m: {what}, "
                              f"{_distance(nearest.distance_m)} away." if len(others) == 1 else
                              f"{len(others)} {more}construction sites are mapped within {osm.data.radius_m} m; the "
                              f"nearest is {what}, {_distance(nearest.distance_m)} away."))
    if _ok(rw) and rw.data.incidents:
        now = [i for i in rw.data.incidents if i.time_validity == "present"]
        first = now[0] if now else rw.data.incidents[0]
        points.append(("TomTom", f"{len(now)} road {'work is' if len(now) == 1 else 'works are'} active now within "
                                 f"{rw.data.radius_m / 1000:g} km; the nearest, {first.category_label.lower()}, is "
                                 f"{_distance(first.distance_m)} away." if now else
                                 f"{len(rw.data.incidents)} road works are planned within {rw.data.radius_m / 1000:g} km."))
    if _ok(sat) and sat.data.reading.level == "change":
        points.append(("Sentinel-2", sat.data.reading.headline))
    if _ok(rera) and rera.data.projects:
        p = rera.data.projects[0]
        points.append(("RERA", f"“{p.project_name}” ({p.rera_number}) in your RERA list is "
                               f"{_distance(p.distance_m)} away."))
    if _ok(news) and news.data.articles:
        points.append(("News", f"{len(news.data.articles)} recent "
                               f"{'story names' if len(news.data.articles) == 1 else 'stories name'} {news.data.place}."))

    if inside or building_here:
        what = a(inside[0].label) if inside else "a building under construction"
        name = (inside[0].name if inside and inside[0].name else fp.name if building_here and fp and fp.name else None)
        return Verdict("here", f"Construction here: “{name}”, {what}" if name else f"Construction here: {what}", points)
    if others:
        return Verdict("near", f"Construction nearby: {len(others)} mapped within {osm.data.radius_m} m, the nearest "
                               f"{_distance(others[0].distance_m)} away", points)
    signs = [t for t, _ in points if t in ("TomTom", "Sentinel-2", "RERA")]
    if signs:
        return Verdict("signs", "No construction mapped here, but other sources show work around it", points)
    if still_loading:
        return Verdict("checking", "Checking the live sources for construction here…", points)
    return Verdict("none", "No sign of construction here in any source", points)


def rera_numbers(*texts_with_links: tuple[str, str, str]) -> list[tuple[str, str, str]]:
    """TG-RERA registration numbers named in web results: (number, page url, page title), first seen first."""
    seen: dict[str, tuple[str, str, str]] = {}
    for text, url, title in texts_with_links:
        for m in RERA_NUMBER.finditer(f"{title} {text} {url}"):
            number = m.group(0).upper()
            seen.setdefault(number, (number, url, title))
    return list(seen.values())
