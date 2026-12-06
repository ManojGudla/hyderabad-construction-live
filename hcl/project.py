"""What is being built at a clicked spot, how sure the app is, and what to search the web for.

The live sources each see part of the picture. OpenStreetMap maps construction sites and buildings under
construction (and their names, floors and start dates when mappers added them); TomTom reports road works and
closures live, with the road, the stretch and the dates; the RERA list holds registered projects; the building at
the click may be named; ground change comes from Sentinel-2. This module weighs them in a fixed order and says, in
plain words, how it reached its answer, so the page can show its working instead of asking to be trusted.

It also decides what the web and news searches look for. A search is only as relevant as its words: a click on
road works on NH44 at Paradise searches for that road and that stretch, a click inside a named site searches for
the site, and only when nothing at the click has a name does it fall back to the locality, and then it says so."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from hcl.ai.brief import ist
from hcl.models import Footprint, OsmSite, ReraProject, RoadIncident, SourceResult

RERA_NUMBER = re.compile(r"\bP024\d{8}\b", re.I)  # TG-RERA project registrations, e.g. P02400010402
NEAR_SITE_M = 150  # a named construction site this close is taken as the project at the click
NEAR_RERA_M = 300  # a RERA project this close is taken as the project at the click
ROAD_HERE_M = 30  # live road works this close to the click are the construction at the click (roads are wide)
POINT_HERE_M = 25  # a construction mapped as a single point this close is at the click
GENERIC = {
    "hyderabad", "telangana", "india", "tower", "towers", "block", "phase", "project", "projects", "the", "and",
    "residency", "residences", "apartments", "apartment", "homes", "park", "city", "road", "street", "colony",
    "nagar", "layout", "site", "construction", "building", "complex", "campus", "new", "west", "east", "north",
    "south", "sector", "plot", "plots", "villas", "villa", "enclave", "heights", "estate", "estates",
}
# Words in TomTom's stretch names that say what kind of place it is, not which one: "Paradise Circle" -> "Paradise"
PLACE_NOISE = {
    "junction", "jn", "jct", "circle", "cross", "crossroads", "x", "roads", "road", "rd", "flyover", "bridge",
    "signal", "signals", "main", "chowrasta", "chowk", "stop", "bus", "station", "towards", "near", "opp",
    "opposite", "service", "lane", "street", "st", "highway", "ring", "outer", "inner", "the", "and", "to", "from",
    "underpass", "rob", "rub", "gate", "metro", "nh", "sh", "hyderabad", "secunderabad",
}
ROAD_CODE = re.compile(r"\b(nh|sh|ah|mdr)[\s\-]*(\d{1,3}[a-z]?)\b", re.I)
LIKELIHOOD = {"certain": "Certain", "probable": "Probable", "risk_of": "Possible", "improbable": "Unlikely"}
DELAY_LEVEL = {"minor": "Minor", "moderate": "Moderate", "major": "Major", "unknown": "Not known",
               "undefined": "Not given (usually a closure)"}


@dataclass
class Project:
    name: str | None  # shown on the page; None when nothing at the spot has a name
    kind: str  # e.g. "Building under construction", "Construction site", "Road works", "RERA project", "Area"
    building: bool  # True when the thing named is being built, False when it stands already or is unknown
    confidence: str  # "high", "medium" or "low"
    how: str  # one plain sentence: how the app reached this answer
    source: str  # source tag: "OSM", "TomTom", "RERA" or "OSM (address)"
    osm_id: str | None = None
    url: str | None = None
    distance_m: int | None = None
    lat: float | None = None
    lon: float | None = None
    details: list[tuple[str, str]] = field(default_factory=list)  # mapped facts: type being built, floors, dates
    rera_number: str | None = None
    developer: str | None = None
    locality: str | None = None
    terms: tuple[str, ...] = ()  # what the web search asks for
    match: str | None = None  # the words a web page must name to count as about it


@dataclass
class Verdict:
    level: str  # "here", "near", "signs", "none" or "checking"
    headline: str
    points: list[tuple[str, str]]  # (source tag, plain sentence)


@dataclass
class Thing:
    """One construction at or near the clicked spot, with every field its source gives, in plain words."""
    key: str  # "tomtom:<id>", "osm:way/1", "rera:P02400010402"
    source: str  # source tag: "TomTom", "OSM" or "RERA"
    kind: str  # "road", "closure", "site", "building", "rail", "other" or "rera"
    title: str  # "Road works on NH44"
    summary: str  # one plain line: where and when
    distance_m: int | None
    here: bool  # at the click
    lat: float
    lon: float
    fields: list[tuple[str, str]] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)  # (label, url)
    coords: list[tuple[float, float]] = field(default_factory=list)  # (lon, lat), for the map
    raw: dict = field(default_factory=dict)  # as the source sent it


@dataclass(frozen=True)
class Target:
    """What the web and news searches look for at a spot."""
    label: str  # in plain words, as the page says it: "road works on NH44 between Paradise and Rasoolpura"
    name: str  # the words a page must name to count as about it
    terms: tuple[str, ...]  # the names searched for; road codes such as NH44 kept apart in `roads`
    kind: str  # "project" (being built), "building" (standing), "road", "rail" or "area"
    specific: bool  # False when only the locality is known: results are about the area, not one construction
    roads: tuple[str, ...] = ()
    area: str | None = None  # the wider area, for the area search


def _ok(res: SourceResult | None) -> bool:
    return res is not None and res.status == "ok" and res.data is not None


def a(label: str) -> str:
    """'Construction site' -> 'a construction site'; 'Under construction (office)' -> 'under construction (office)'."""
    low = label[:1].lower() + label[1:]
    if low.startswith("under "):
        return low
    return ("an " if low[:1] in "aeiou" else "a ") + low


def lc(s: str) -> str:
    """Lower-cases the first letter only, so road codes keep their capitals: 'Road works on NH44'."""
    return s[:1].lower() + s[1:]


def _distance(m: int | None) -> str:
    if m is None:
        return ""
    return f"{m} m" if m < 1000 else f"{m / 1000:.1f} km"


def _codes(text: str) -> str:
    """'NH-44' and 'NH 44' -> 'nh44', so a page that writes the road either way still names it."""
    return ROAD_CODE.sub(lambda m: f"{m.group(1)}{m.group(2)}", (text or "").lower())


def name_tokens(name: str | None) -> list[str]:
    """The words of a name that tell it apart: 'Prestige High Fields Tower 3' -> ['prestige', 'high', 'fields']."""
    words = re.findall(r"[a-z0-9]+", _codes(name or ""))
    return [w for w in words if w not in GENERIC and (len(w) >= 3 or w.isdigit())]


def mentions(text: str, name: str | None) -> bool:
    """True when a text names the project: every distinctive word of a short name, or most words of a long one."""
    tokens = name_tokens(name)
    if not tokens:
        return False
    hay = " ".join(re.findall(r"[a-z0-9]+", _codes(text or "")))
    found = sum(1 for t in tokens if re.search(rf"\b{re.escape(t)}\b", hay))
    return found == len(tokens) if len(tokens) <= 2 else found >= max(2, round(len(tokens) * 0.66))


# ---------------------------------------------------------------- road works, in plain words
def road_codes(i: RoadIncident) -> list[str]:
    """TomTom's road numbers, written one way: 'NH-44' -> 'NH44'."""
    out: list[str] = []
    for r in i.roads:
        code = re.sub(r"[\s\-]+", "", r).upper()
        if code and code not in out:
            out.append(code)
    return out


def place_name(text: str | None) -> str | None:
    """The telling part of a TomTom stretch end: 'Paradise Circle (Secunderabad)' -> 'Paradise'."""
    if not text:
        return None
    core = re.sub(r"\([^()]*\)", " ", text)
    core = ROAD_CODE.sub(" ", core)
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z.'&]*", core) if w.lower().strip(".") not in PLACE_NOISE]
    name = " ".join(words).strip(" .")
    return name if len(name) >= 3 else None


def bracket_area(text: str | None) -> str | None:
    """'Paradise Circle (Secunderabad)' -> 'Secunderabad'."""
    m = re.search(r"\(([^()]{3,40})\)", text or "")
    return m.group(1).strip() if m else None


def road_title(i: RoadIncident) -> str:
    """'Road works on NH44', 'Road closed on Hitec City Road', or just 'Road works'."""
    codes = road_codes(i)
    if codes:
        return f"{i.category_label} on {', '.join(codes)}"
    street = re.sub(r"\([^()]*\)", "", i.from_ or "").strip(" ,-/")
    if street and street.lower() == re.sub(r"\([^()]*\)", "", i.to or "").strip(" ,-/").lower():
        return f"{i.category_label} on {street}"
    return i.category_label


NOUNS = {"roadWorks": "road works", "roadClosed": "a road closure", "laneClosed": "a lane closure"}


def road_noun(i: RoadIncident) -> str:
    """'road works on NH44', 'a lane closure at Begumpet Flyover', for use inside a sentence."""
    noun = NOUNS.get(i.category, "an incident")
    codes = road_codes(i)
    if codes:
        return f"{noun} on {', '.join(codes)}"
    where = re.sub(r"\([^()]*\)", "", i.from_ or i.to or "").strip(" ,-/")
    return f"{noun} at {where}" if where else noun


def stretch(i: RoadIncident) -> str:
    """'from Paradise Circle (Secunderabad) to Rasoolpura (Begumpet)', or '' when TomTom names neither end."""
    if i.from_ and i.to and i.from_ != i.to:
        return f"from {i.from_} to {i.to}"
    if i.from_ or i.to:
        return f"at {i.from_ or i.to}"
    return ""


def road_when(i: RoadIncident) -> str:
    """'Active now since 12 Nov 2026, ends 30 Jan 2027' in plain words."""
    started = ist(i.start_time, with_time=False)
    ends = ist(i.end_time, with_time=False)
    if i.time_validity == "future":
        out = f"Planned, starts {started}" if started else "Planned"
    else:
        out = f"Active now, since {started}" if started else "Active now"
    return out + (f", ends {ends}" if ends else ", end date not given")


def road_thing(i: RoadIncident, here: bool) -> Thing:
    mid_lon, mid_lat = i.coordinates[len(i.coordinates) // 2]
    first, last = i.coordinates[0], i.coordinates[-1]
    events = i.raw.get("events") if isinstance(i.raw.get("events"), list) else []
    codes = "; ".join(f"{e.get('code')}: {e.get('description')}" for e in events
                      if isinstance(e, dict) and e.get("code") is not None)
    where = stretch(i)
    fields = [
        ("Type", i.category_label),
        ("What TomTom says", i.description),
        ("Road", ", ".join(road_codes(i)) or "Not given"),
        ("From", i.from_ or "Not given"),
        ("To", i.to or "Not given"),
        ("State", "Planned" if i.time_validity == "future" else "Active now" if i.time_validity else "Not given"),
        ("Starts" if i.time_validity == "future" else "Started", ist(i.start_time) or "Not given"),
        ("Ends", ist(i.end_time) or "Not given by TomTom"),
        ("Length of road affected", f"{i.length_m:,.0f} m" if i.length_m is not None else "Not given"),
        ("Delay to traffic", f"about {round(i.delay_s / 60)} min" if i.delay_s else "None reported"),
        ("Delay level", DELAY_LEVEL.get(i.magnitude or "", i.magnitude or "Not given")),
        ("Likelihood", LIKELIHOOD.get(i.probability or "", i.probability or "Not given")),
        ("Reports", str(i.reports) if i.reports is not None else "Not given"),
        ("Last reported", ist(i.last_report_time) or "Not given"),
        ("Event codes", codes or "Not given"),
        ("Where it starts", f"{first[1]:.5f}, {first[0]:.5f}"),
        ("Where it ends", f"{last[1]:.5f}, {last[0]:.5f}"),
        ("From your spot", "At your spot" if here else _distance(i.distance_m) or "Not measured"),
        ("TomTom id", i.id),
    ]
    links = [("This stretch in Google Maps", f"https://www.google.com/maps/search/?api=1&query={mid_lat:.6f},{mid_lon:.6f}"),
             ("Traffic in OpenStreetMap", f"https://www.openstreetmap.org/?mlat={mid_lat:.6f}&mlon={mid_lon:.6f}"
                                         f"#map=17/{mid_lat:.6f}/{mid_lon:.6f}")]
    summary = ". ".join(x for x in [where[:1].upper() + where[1:] if where else "", road_when(i)] if x) + "."
    return Thing(key=f"tomtom:{i.id}", source="TomTom", kind="road" if i.category == "roadWorks" else "closure",
                 title=road_title(i), summary=summary, distance_m=0 if here else i.distance_m, here=here,
                 lat=mid_lat, lon=mid_lon, fields=fields, links=links, coords=list(i.coordinates), raw=dict(i.raw))


# ---------------------------------------------------------------- OpenStreetMap and RERA, in plain words
TAG_LABELS = {
    "name": "Name", "name:en": "Name in English", "name:te": "Name in Telugu", "landuse": "Land use",
    "building": "Building", "construction": "Being built", "construction:building": "Building being built",
    "highway": "Road", "railway": "Railway", "bridge": "Bridge", "layer": "Layer", "lanes": "Lanes",
    "start_date": "Start date", "opening_date": "Opening date", "end_date": "End date", "operator": "Operator",
    "developer": "Developer", "owner": "Owner", "building:levels": "Floors", "building:levels:underground":
    "Floors underground", "height": "Height", "ref": "Reference", "description": "Description", "note": "Note",
    "website": "Website", "contact:website": "Website", "source": "Mapping source", "addr:street": "Street",
    "addr:housenumber": "House number", "addr:postcode": "Postcode", "addr:city": "City", "addr:suburb": "Suburb",
    "amenity": "Amenity", "office": "Office", "shop": "Shop", "surface": "Surface", "oneway": "One way",
    "maxspeed": "Speed limit", "wikidata": "Wikidata", "wikipedia": "Wikipedia", "fixme": "Mapper's note",
}


def tag_label(key: str) -> str:
    nice = TAG_LABELS.get(key)
    return f"{nice} ({key})" if nice else key


def osm_here(s: OsmSite) -> bool:
    """At the click: inside its outline, on the line (roads and rails), or on the point."""
    if s.inside:
        return True
    if s.kind in ("road", "rail"):
        return s.distance_m <= ROAD_HERE_M
    return len(s.coords) == 1 and s.distance_m <= POINT_HERE_M


def osm_thing(s: OsmSite, here: bool) -> Thing:
    fields = [("Type", s.label), ("Name", s.name or "Not mapped")]
    fields += [(tag_label(k), str(v)) for k, v in sorted(s.tags.items()) if k not in ("name",)]
    fields += [
        ("OpenStreetMap id", s.id),
        ("Edited", f"{s.version} times" if s.version else "Not given"),
        ("Last edited", ist(s.last_edited) or "Not given"),
        ("From your spot", "You clicked inside it" if s.inside else "At your spot" if here
         else _distance(s.distance_m)),
    ]
    facts = [f"{k.replace(' (mapped)', '').replace('Type being built', 'Being built')}: {v}" for k, v in s.details[:3]]
    summary = (f"{s.label}, mapped in OpenStreetMap." if s.name else f"{s.label}, with no name in OpenStreetMap.")
    summary += (" " + "; ".join(facts) + "." if facts else "")
    kind = {"building": "building", "site": "site", "road": "road", "rail": "rail"}.get(s.kind, "other")
    return Thing(key=f"osm:{s.id}", source="OSM", kind=kind, title=s.name or s.label, summary=summary,
                 distance_m=0 if here else s.distance_m, here=here, lat=s.lat, lon=s.lon, fields=fields,
                 links=[("Open in OpenStreetMap", s.url), ("Its edit history", f"{s.url}/history")],
                 coords=list(s.coords), raw=dict(s.tags))


def building_thing(fp: Footprint) -> Thing:
    ring = fp.ring[:-1] if len(fp.ring) > 1 and fp.ring[0] == fp.ring[-1] else fp.ring
    lat = sum(la for _lo, la in ring) / len(ring) if ring else 0.0
    lon = sum(lo for lo, _la in ring) / len(ring) if ring else 0.0
    url = f"https://www.openstreetmap.org/{fp.osm_id}"
    fields = [("Type", "Building under construction"), ("Name", fp.name or "Not mapped")]
    fields += [(tag_label(k), str(v)) for k, v in sorted(fp.tags.items()) if k != "name"]
    fields += [("Footprint area", f"{fp.area_m2:,.0f} sq m ({fp.area_m2 * 10.7639:,.0f} sq ft)"),
               ("Outline length", f"{fp.perimeter_m:,.0f} m"), ("OpenStreetMap id", fp.osm_id),
               ("Last edited", ist(fp.last_edited) or "Not given"), ("From your spot", "You clicked inside it")]
    return Thing(key=f"osm:{fp.osm_id}", source="OSM", kind="building", title=fp.name or "Building under construction",
                 summary="Mapped in OpenStreetMap as a building under construction.", distance_m=0, here=True,
                 lat=lat, lon=lon, fields=fields, links=[("Open in OpenStreetMap", url), ("Its edit history",
                                                                                         f"{url}/history")],
                 coords=list(fp.ring), raw=dict(fp.tags))


def rera_thing(p: ReraProject) -> Thing:
    fields = [("RERA number", p.rera_number), ("Project", p.project_name), ("Promoter", p.promoter or "Not given"),
              ("Type", p.project_type or "Not given"), ("Locality", p.locality or "Not given"),
              ("Proposed completion", p.proposed_completion or "Not given"), ("Status", p.status or "Not given"),
              ("Checked on the TG-RERA portal", p.checked_on or "Not recorded"),
              ("Coordinates in your list", f"{p.lat:.5f}, {p.lon:.5f}"),
              ("From your spot", _distance(p.distance_m) or "Not measured")]
    bits = [x for x in [p.promoter, p.project_type] if x]
    summary = f"RERA {p.rera_number}" + (f", {', '.join(bits)}" if bits else "") + (
        f", proposed completion {p.proposed_completion}" if p.proposed_completion else "") + "."
    return Thing(key=f"rera:{p.rera_number}", source="RERA", kind="rera", title=p.project_name, summary=summary,
                 distance_m=p.distance_m, here=False, lat=p.lat, lon=p.lon, fields=fields,
                 links=[("Open on TG-RERA", p.rera_url)] if p.rera_url else [])


def at_spot(results: dict[str, SourceResult], near_limit: int = 3) -> tuple[list[Thing], list[Thing]]:
    """(at the click, the nearest others): every construction the live sources place at the click, then the
    nearest few around it, each with every field its source gives."""
    osm, bld, rw, rera = (results.get(k) for k in ("osm", "building", "roadworks", "rera"))
    here: list[Thing] = []
    near: list[Thing] = []
    seen: set[str] = set()
    for s in osm.data.sites if _ok(osm) else []:
        t = osm_thing(s, osm_here(s))
        seen.add(t.key)
        (here if t.here else near).append(t)
    fp = bld.data.building if bld is not None and bld.data is not None else None
    if fp is not None and fp.distance_m == 0 and fp.tags.get("building") == "construction" and \
            f"osm:{fp.osm_id}" not in seen:
        here.append(building_thing(fp))
    for i in rw.data.incidents if _ok(rw) else []:
        t = road_thing(i, (i.distance_m or 0) <= ROAD_HERE_M)
        (here if t.here else near).append(t)
    for p in rera.data.projects if _ok(rera) else []:
        if p.distance_m is not None and p.distance_m <= NEAR_RERA_M:
            near.append(rera_thing(p))
    near.sort(key=lambda t: t.distance_m if t.distance_m is not None else 10**9)
    return here, near[:near_limit]


# ---------------------------------------------------------------- the project at the click
def identify(results: dict[str, SourceResult]) -> Project:
    """The project at the spot, strongest evidence first."""
    osm, bld, rera, place, rw = (results.get(k) for k in ("osm", "building", "rera", "place", "roadworks"))
    sites = osm.data.sites if _ok(osm) else []
    locality = place.data.locality if _ok(place) else None
    data = bld.data if bld is not None and bld.data is not None else None
    fp = data.building if data is not None else None
    cx = data.complex if data is not None else None
    projects = rera.data.projects if _ok(rera) else []
    near_rera = next((p for p in projects if p.distance_m is not None and p.distance_m <= NEAR_RERA_M), None)
    roads_here = [i for i in (rw.data.incidents if _ok(rw) else []) if (i.distance_m or 0) <= ROAD_HERE_M]
    road_here = next((i for i in roads_here if i.category == "roadWorks"), roads_here[0] if roads_here else None)

    def from_site(s, confidence: str, how: str) -> Project:
        developer = next((v for k, v in s.details if k in ("Developer", "Operator")), None)
        return Project(name=s.name, kind=s.label, building=True, confidence=confidence, how=how, source="OSM",
                       osm_id=s.id, url=s.url, distance_m=s.distance_m, lat=s.lat, lon=s.lon, details=list(s.details),
                       developer=developer, locality=locality, terms=(s.name,) if s.name else (), match=s.name)

    def from_rera(p, confidence: str, how: str) -> Project:
        return Project(name=p.project_name, kind="RERA project", building=True, confidence=confidence, how=how,
                       source="RERA", url=p.rera_url, distance_m=p.distance_m, lat=p.lat, lon=p.lon,
                       details=[(k, v) for k, v in (("Type", p.project_type), ("Promoter", p.promoter),
                                                    ("Proposed completion", p.proposed_completion),
                                                    ("Status", p.status)) if v],
                       rera_number=p.rera_number, developer=p.promoter, locality=locality,
                       terms=(p.project_name,), match=p.project_name)

    def from_road(i: RoadIncident) -> Project:
        codes = road_codes(i)
        places = [x for x in (place_name(i.from_), place_name(i.to)) if x]
        places = list(dict.fromkeys(places))  # the same end named twice
        title = road_title(i)
        name = title + (f", {places[0]} to {places[1]}" if len(places) == 2 else f", at {places[0]}" if places else "")
        mid_lon, mid_lat = i.coordinates[len(i.coordinates) // 2]
        details = [(k, v) for k, v in (("Stretch", stretch(i)[:1].upper() + stretch(i)[1:]),
                                       ("When", road_when(i)), ("What TomTom says", i.description)) if v]
        searchable = bool(codes or places)
        return Project(name=name, kind=i.category_label, building=True, confidence="high",
                       how=f"Your click is on {lc(title)} that TomTom reports live ({lc(road_when(i))}).",
                       source="TomTom", distance_m=0, lat=mid_lat, lon=mid_lon, details=details, locality=locality,
                       terms=tuple(codes + places) if searchable else (), match=" ".join(codes + places) or None)

    inside = [s for s in sites if s.inside and s.kind in ("building", "site", "other")]
    on_line = [s for s in sites if s.kind in ("road", "rail") and s.distance_m <= ROAD_HERE_M]
    named_inside = [s for s in inside + on_line if s.name]
    if named_inside:
        s = named_inside[0]
        verb = "inside" if s.inside else "on"
        return from_site(s, "high", f"Your click is {verb} “{s.name}”, mapped in OpenStreetMap as {a(s.label)}.")
    if fp is not None and fp.distance_m == 0 and fp.tags.get("building") == "construction" and fp.name:
        return Project(name=fp.name, kind="Building under construction", building=True, confidence="high",
                       how=f"Your click is inside “{fp.name}”, mapped in OpenStreetMap as a building under "
                           "construction.", source="OSM", osm_id=fp.osm_id,
                       url=f"https://www.openstreetmap.org/{fp.osm_id}", distance_m=0, locality=locality,
                       terms=(fp.name,), match=fp.name)
    if road_here is not None and (not inside or not (near_rera or (data is not None and data.search_name))):
        return from_road(road_here)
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
            p.terms, p.match = (data.search_name,), data.search_name
            return p
        p = from_site(s, "low", f"Your click is inside {a(s.label)} that has no name in OpenStreetMap, so no "
                      "single project can be searched for" + (f"; the news is about {locality} as a whole."
                                                              if locality else "."))
        p.name = locality
        p.terms, p.match = ((locality,) if locality else ()), locality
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
                       distance_m=target.distance_m if target else None, locality=locality,
                       terms=(data.search_name,), match=data.search_name)
    if locality:
        return Project(name=locality, kind="Area", building=False, confidence="low", source="OSM (address)",
                       how=f"Nothing at your click has a name in OpenStreetMap, so no single construction can be "
                           f"searched for; the news is about {locality} as a whole.", locality=locality,
                       terms=(locality,), match=locality)
    return Project(name=None, kind="Area", building=False, confidence="low", source="OSM (address)",
                   how="Nothing at your click has a name, and the address lookup gave no locality.")


WORKS_WORDS = re.compile(r"flyover|corridor|widen|road ?works|underpass|bridge|construct|diversion|closed|closure|"
                         r"metro|skyway|elevated|repair|lane|carriageway|junction|tender|sanction|project", re.I)


def about(text: str, t: Target) -> bool:
    """True when a headline or page names the construction searched for. For a road: one of the stretch's
    places together with the road number or a works word ('Paradise flyover', 'NH44 widening at Rasoolpura');
    for a named project or building: its telling words."""
    if not t.specific or not text:
        return False
    if t.kind in ("road", "rail"):
        hay = " ".join(re.findall(r"[a-z0-9]+", _codes(text)))
        place_hit = any(name_tokens(p) and all(re.search(rf"\b{re.escape(w)}\b", hay) for w in name_tokens(p))
                        for p in t.terms)
        code_hit = any(re.search(rf"\b{re.escape(_codes(r))}\b", hay) for r in t.roads)
        works = bool(WORKS_WORDS.search(text))
        if t.terms:
            return place_hit and (code_hit or works)
        return code_hit and works
    return mentions(text, t.name)


def target(results: dict[str, SourceResult]) -> Target:
    """What the web and news searches look for: the construction identified at the click, else the area."""
    found = identify(results)
    place = results.get("place")
    locality = place.data.locality if _ok(place) else None
    area = place.data.area if _ok(place) else None
    specific = found.kind != "Area" and found.confidence in ("high", "medium") and bool(found.terms)
    if specific and found.source == "TomTom":
        roads = tuple(t for t in found.terms if ROAD_CODE.fullmatch(t.lower()) or re.fullmatch(r"[A-Z]{2,4}\d+[A-Z]?", t))
        places = tuple(t for t in found.terms if t not in roads)
        label = f"{lc(found.name or 'road works')}"
        if len(places) == 2:
            label = lc(found.name.split(",")[0]) + f" between {places[0]} and {places[1]}"
        return Target(label=label, name=found.match or "", terms=places, kind="road", specific=True, roads=roads,
                      area=locality)
    if specific:
        rail = "metro" in found.kind.lower() or "rail" in found.kind.lower()
        kind = "rail" if rail else "project" if found.building else "building"
        return Target(label=f"“{found.name}”", name=found.match or found.name or "", terms=found.terms, kind=kind,
                      specific=True, area=locality)
    if locality:
        return Target(label=f"the area around {locality}", name=locality, terms=(locality,), kind="area",
                      specific=False, area=area if area and area.lower() != locality.lower() else None)
    return Target(label="this spot", name="", terms=(), kind="area", specific=False)


# ---------------------------------------------------------------- the verdict
def verdict(results: dict[str, SourceResult], still_loading: bool = False) -> Verdict:
    """Is something being built here? One headline and the evidence for it, source by source."""
    osm, bld, rw, sat, rera, news = (results.get(k) for k in ("osm", "building", "roadworks", "satellite", "rera",
                                                              "news"))
    points: list[tuple[str, str]] = []
    sites = osm.data.sites if _ok(osm) else []
    inside = [s for s in sites if osm_here(s)]
    fp = bld.data.building if bld is not None and bld.data is not None else None
    building_here = fp is not None and fp.distance_m == 0 and fp.tags.get("building") == "construction"
    for s in inside[:2]:
        verb = "inside" if s.inside else "on"
        points.append(("OSM", f"Your click is {verb} “{s.name}”, {a(s.label)}." if s.name else
                              f"Your click is {verb} {a(s.label)} with no name in OpenStreetMap."))
    if building_here and not any(s.id == fp.osm_id for s in inside):
        points.append(("OSM", f"The building at your click{' “' + fp.name + '”' if fp.name else ''} is mapped as "
                              "under construction."))
    others = [s for s in sites if s not in inside]
    if others:
        nearest = others[0]
        what = (f"“{nearest.name}”, {a(nearest.label)}" if nearest.name else a(nearest.label))
        more = "more " if inside or building_here else ""
        points.append(("OSM", f"1 {more}construction site is mapped within {osm.data.radius_m} m: {what}, "
                              f"{_distance(nearest.distance_m)} away." if len(others) == 1 else
                              f"{len(others)} {more}construction sites are mapped within {osm.data.radius_m} m; the "
                              f"nearest is {what}, {_distance(nearest.distance_m)} away."))
    road_here: RoadIncident | None = None
    if _ok(rw) and rw.data.incidents:
        incidents = rw.data.incidents
        at = [i for i in incidents if (i.distance_m or 0) <= ROAD_HERE_M]
        if at:
            road_here = next((i for i in at if i.category == "roadWorks"), at[0])
            where = stretch(road_here)
            points.append(("TomTom", f"{road_title(road_here)} at your click" + (f", {where}" if where else "")
                                     + f": {lc(road_when(road_here))}."))
        rest = [i for i in incidents if i not in at]
        if rest:
            active = sum(1 for i in rest if i.time_validity != "future")
            more = "more " if at else ""
            radius = f"{rw.data.radius_m / 1000:g} km"
            count = (f"1 {more}road work or closure is reported within {radius}"
                     + (", active now" if active else ", planned") if len(rest) == 1 else
                     f"{len(rest)} {more}road works and closures are reported within {radius}, {active} active now")
            points.append(("TomTom", f"{count}; the nearest is {road_noun(rest[0])}, "
                                     f"{_distance(rest[0].distance_m)} away."))
    if _ok(sat) and sat.data.reading.level == "change":
        points.append(("Sentinel-2", sat.data.reading.headline))
    if _ok(rera) and rera.data.projects:
        p = rera.data.projects[0]
        points.append(("RERA", f"“{p.project_name}” ({p.rera_number}) in your RERA list is "
                               f"{_distance(p.distance_m)} away."))
    if _ok(news) and news.data.articles:
        about = [x for x in news.data.articles if x.matches] if news.data.specific else []
        if about:
            points.append(("News", f"{len(about)} recent {'story names' if len(about) == 1 else 'stories name'} "
                                   f"{news.data.place}."))
        elif not news.data.specific:
            points.append(("News", f"{len(news.data.articles)} recent "
                                   f"{'story names' if len(news.data.articles) == 1 else 'stories name'} "
                                   f"{news.data.place.removeprefix('the area around ')}."))

    if inside or building_here:
        s0 = inside[0] if inside else None
        what = a(s0.label) if s0 else "a building under construction"
        name = (s0.name if s0 and s0.name else fp.name if building_here and fp and fp.name else None)
        return Verdict("here", f"Construction here: “{name}”, {what}" if name else f"Construction here: {what}", points)
    if road_here is not None:
        title = road_title(road_here)
        head = f"Construction here: {lc(title)}" if road_here.category == "roadWorks" else f"{title} here"
        return Verdict("here", head, points)
    if others:
        return Verdict("near", f"Construction nearby: {len(others)} mapped within {osm.data.radius_m} m, the nearest "
                               f"{_distance(others[0].distance_m)} away", points)
    signs = [t for t, _ in points if t in ("TomTom", "Sentinel-2", "RERA")]
    if signs:
        return Verdict("signs", "Nothing is being built at your click, but other sources show work around it", points)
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
