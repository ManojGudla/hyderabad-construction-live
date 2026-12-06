"""GenAI features, all grounded in the live data fetched for one spot:
- an AI Site Brief with a source tag on every point,
- answers to follow-up questions,
- a visual comparison of the two satellite pictures,
plus a simple automatic check that every figure in the brief exists in the source data.
The live web search (Google News) joins the facts under the tag [Web]."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterator
from zoneinfo import ZoneInfo

from hcl import config
from hcl.ai.llm import LLM
from hcl.models import SourceResult

IST = ZoneInfo(config.TIMEZONE)
TAGS = ("TomTom", "OSM", "Sentinel-2", "RERA", "News", "Web", "Esri")
TAG_RE = re.compile(r"\[(?:%s)(?:\s*,\s*(?:%s))*\]" % ("|".join(map(re.escape, TAGS)), "|".join(map(re.escape, TAGS))))


def ist(iso: str | None, with_time: bool = True) -> str | None:
    """'2026-12-02T14:05:00Z' -> '2 Dec 2026, 7:35 pm IST' (or just the date)."""
    if not iso:
        return None
    try:
        if len(iso) == 10:
            dt = datetime.fromisoformat(iso).replace(tzinfo=ZoneInfo("UTC"))
            return f"{dt.day} {dt:%b %Y}"
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(IST)
    except ValueError:
        return iso
    if not with_time:
        return f"{dt.day} {dt:%b %Y}"
    hour = dt.hour % 12 or 12
    return f"{dt.day} {dt:%b %Y}, {hour}:{dt:%M} {'am' if dt.hour < 12 else 'pm'} IST"


# ---------- facts handed to the model ----------
def _source(res: SourceResult) -> dict:
    out = {
        "tag": res.meta.key,
        "source": res.meta.name,
        "freshness": res.meta.freshness,
        "status": res.status,
        "checked_at": ist(res.fetched_at),
    }
    if res.as_of:
        out["source_data_as_of"] = ist(res.as_of, with_time=len(res.as_of) > 10)
    if res.message:
        out["note"] = res.message
    return out


def build_facts(lat: float, lon: float, results: dict[str, SourceResult]) -> dict:
    place = results.get("place")
    osm = results.get("osm")
    location = {"lat": lat, "lon": lon}
    if place and place.status == "ok":
        location.update(place=place.data.locality, address=place.data.display_name)
    if osm and osm.data:
        location["admin_areas_in_osm"] = [a.name for a in osm.data.admin_areas]

    sources = []

    rw = results.get("roadworks")
    if rw:
        s = _source(rw)
        if rw.data:
            s["search_radius"] = f"{rw.data.radius_m} m ({rw.data.radius_m / 1000:g} km)"
            s["items"] = [
                {
                    "type": i.category_label,
                    "description": i.description,
                    "road": ", ".join(i.roads) or None,
                    "from": i.from_, "to": i.to,
                    "distance_m": i.distance_m,
                    "state": "active now" if i.time_validity == "present" else "planned" if i.time_validity == "future" else None,
                    "starts": ist(i.start_time), "ends": ist(i.end_time),
                    "last_report": ist(i.last_report_time),
                }
                for i in rw.data.incidents[:8]
            ]
        sources.append(s)

    if osm:
        s = _source(osm)
        if osm.data:
            s["search_radius"] = f"{osm.data.radius_m} m ({osm.data.radius_m / 1000:g} km)"
            s["items"] = [
                {
                    "type": x.label, "name": x.name, "distance_m": x.distance_m,
                    "clicked_point_is_inside": x.inside or None,
                    "details": dict(x.details) or None,
                    "last_edited_in_osm": ist(x.last_edited, with_time=False),
                }
                for x in osm.data.sites[:8]
            ]
        sources.append(s)

    sat = results.get("satellite")
    if sat:
        s = _source(sat)
        if sat.data:
            d = sat.data
            if d.latest:
                s["latest_clear_pass"] = {"date": ist(d.latest.date), "tile_cloud_pct": d.latest.cloud_cover}
            if d.earlier:
                s["pass_about_one_year_earlier"] = {"date": ist(d.earlier.date), "tile_cloud_pct": d.earlier.cloud_cover}
            s["change_reading"] = {"level": d.reading.level, "headline": d.reading.headline, "detail": d.reading.detail}
            s["area_used_for_indices_m"] = f"{d.stats_box_m} x {d.stats_box_m}"
        sources.append(s)

    rera = results.get("rera")
    if rera:
        s = _source(rera)
        if rera.data:
            s["search_radius"] = f"{rera.data.radius_m} m ({rera.data.radius_m / 1000:g} km)"
            s["projects_in_your_list"] = rera.data.total_in_list
            s["items"] = [
                {
                    "project": p.project_name, "rera_number": p.rera_number, "promoter": p.promoter,
                    "type": p.project_type, "proposed_completion": p.proposed_completion, "status": p.status,
                    "distance_m": p.distance_m, "checked_on_portal": p.checked_on,
                }
                for p in rera.data.projects[:8]
            ]
        sources.append(s)

    news = results.get("news")
    if news:
        s = _source(news)
        if news.data:
            if news.data.specific:
                s["searched_for"] = news.data.place
                s["period"] = "last 6 months"
            else:
                s["matched_place_name"] = news.data.place
                s["period"] = "last 12 weeks"
            s["items"] = [
                {"title": a.title, "outlet": a.domain, "date": ist(a.seen_at, with_time=False),
                 **({"names_the_construction": a.matches} if news.data.specific else {})}
                for a in news.data.articles[:8]
            ]
        sources.append(s)

    web = results.get("web")
    if web:
        s = _source(web)
        if web.data:
            if web.data.specific:
                s["searched_for"] = f"news about {web.data.label or web.data.place}"
                s["period"] = "any time (nothing recent named it)" if web.data.widened else "last 4 to 12 months"
            else:
                names = web.data.place + (f" and {web.data.area}" if web.data.area else "")
                s["searched_for"] = f"stories about approvals, site plans, construction and public works naming {names}"
                s["period"] = "any time (nothing recent was found)" if web.data.widened else "last 3 to 6 months"
            s["items"] = [
                {"headline": h.title, "publisher": h.source, "date": ist(h.published, with_time=False), "topic": h.topic,
                 **({"names_the_construction": h.matches} if web.data.specific else {})}
                for h in web.data.hits[:8]
            ]
        sources.append(s)

    bld = results.get("building")
    if bld:
        s = _source(bld)
        if bld.data:
            fp, cx = bld.data.building, bld.data.complex
            if fp:
                s["building"] = {
                    "name": fp.name, "osm_id": fp.osm_id,
                    "clicked_point_is_inside": fp.distance_m == 0 or None,
                    "distance_m": fp.distance_m or None,
                    "footprint_area_m2": round(fp.area_m2), "perimeter_m": round(fp.perimeter_m),
                    "tags": {k: v for k, v in fp.tags.items() if k.startswith(("building", "height", "addr:", "start_date",
                                                                                 "construction", "operator", "name"))},
                }
            if cx:
                s["part_of_named_site"] = {"name": cx.name, "osm_id": cx.osm_id, "area_m2": round(cx.area_m2),
                                           "kind": {k: v for k, v in cx.tags.items() if k in ("landuse", "amenity",
                                                                                              "office", "building")}}
            ctx = bld.data.context
            if ctx:
                from hcl.siteplan import access_points  # late import: siteplan uses ist() from this module
                from hcl.sources.osm import BUILDING_NEAR_M

                s["mapped_around_the_click"] = {
                    "within_m": BUILDING_NEAR_M,
                    "entrances_and_gates": [{"kind": k, "name": n, "metres_from_the_building": d}
                                            for k, n, _la, _lo, d, _o in access_points(bld.data)[:10]],
                    "named_roads": sorted({f.name for f in ctx if f.kind == "road" and f.name})[:8],
                    "other_buildings": sum(1 for f in ctx if f.kind == "building"
                                           and (fp is None or f.osm_id != fp.osm_id)),
                    "car_parks": sum(1 for f in ctx if f.kind == "parking"),
                }
        sources.append(s)

    pln = results.get("plans")
    if pln:
        s = _source(pln)
        if pln.data:
            s["searched_for"] = (f"the project, agency, progress and traffic changes of {pln.data.label or pln.data.name}"
                                 if pln.data.kind in ("road", "rail") else
                                 f"site plans, building plans, approvals and construction of {pln.data.name}")
            s["items"] = [{"title": h.title, "website": h.domain, "type": h.kind, "topic": h.topic,
                           "names_the_project": h.matches} for h in pln.data.hits[:10]]
        sources.append(s)

    from hcl.project import identify  # late import: hcl.project imports the models this module also uses

    found = identify(results)
    project = {"name": found.name, "kind": found.kind, "being_built": found.building, "confidence": found.confidence,
               "how_identified": found.how, "tag": found.source if found.source in ("RERA", "TomTom") else "OSM",
               "mapped_details": dict(found.details) or None, "rera_number": found.rera_number}
    return {"location": location, "project_at_spot": project, "sources": sources}


def _clean(obj):
    """Drop empty fields so the prompt stays short."""
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items() if v not in (None, "", [], {})}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    return obj


def facts_json(facts: dict) -> str:
    return json.dumps(_clean(facts), ensure_ascii=False, indent=1)


# ---------- prompts ----------
BRIEF_SYSTEM = """You are a careful GIS analyst. You write short site briefs about construction activity at one map location in Hyderabad, India, for a mapping team.

Rules you must follow:
1. Use ONLY the facts in the JSON you are given. Do not add outside knowledge, assumptions, estimates or numbers that are not in the JSON.
2. End every bullet with the tag of the source it came from, in square brackets, exactly as in the JSON "tag" field: [TomTom], [OSM], [Sentinel-2], [RERA], [News] or [Web]. A bullet that uses two sources carries both tags.
3. Copy distances, dates and counts exactly as they appear in the JSON.
4. A source whose status is "empty", "error" or "not_configured" belongs under Data gaps. An empty source never proves that there is no construction.
5. Satellite readings are signals, not confirmation. News and Web headlines are matched by place name and may not be about this exact spot, and a headline about an approval is not the approved plan itself. Say so when you use them.
6. Plain English, no hype, at most 170 words.
7. If the JSON lists sources under "not_in_yet", they had not answered when you wrote: name them under Data gaps.
8. "project_at_spot" is the app's own reading of what stands or is being built here, with its confidence and how it was identified. Name it in the headline when its confidence is high or medium, tagged with its "tag"; when it is low, say nothing at the spot has a name.

Answer in exactly this Markdown layout:
**Headline:** one sentence on what is happening at or near this spot.

**What the data shows**
- 2 to 5 bullets

**Check on the ground**
- 1 to 3 bullets on what a field surveyor should verify here

**Data gaps**
- 1 to 3 bullets"""

QA_SYSTEM = """You answer questions about construction activity at one map location in Hyderabad, India, using ONLY the facts JSON you are given.
- If the facts do not contain the answer, reply: "The live data for this spot doesn't cover that." Then, if useful, name the source that could answer it.
- After each claim, cite the source tag in square brackets: [TomTom], [OSM], [Sentinel-2], [RERA], [News] or [Web].
- Copy numbers and dates exactly. Never estimate or use outside knowledge.
- Keep answers under 120 words, in plain English."""

IMAGES_SYSTEM = """You compare two true-colour Sentinel-2 satellite pictures of the same area. Pixels are 10 m, so single houses are not visible; large sites, cleared land, new roads and big buildings can be.
Rules:
- Describe only changes you can actually see, mainly near the white crosshair at the centre. If you cannot see a clear change, say so.
- Say where in the frame (north, south-east, centre...). North is up.
- Do not name buildings, companies or projects, and do not guess what is being built.
- Clouds, haze or different light can look like change: mention them if present.
- At most 110 words. Start with a one-line verdict: "Visible change", "No clear change" or "Can't tell"."""


ANALYSIS_SYSTEM = """You are a senior GIS and construction analyst. From the facts JSON for one map location in Hyderabad, India, write a thorough site intelligence note for a mapping team lead.

Rules you must follow:
1. Use ONLY the facts in the JSON. No outside knowledge, assumptions, estimates or numbers that are not in the JSON.
2. End every bullet with the tag of its source in square brackets, exactly as the JSON "tag" field: [TomTom], [OSM], [Sentinel-2], [RERA], [News] or [Web]. Facts read off web pages carry [Web]. The aerial photo reading carries [Esri].
3. Copy distances, dates and counts exactly as they appear in the JSON.
4. Keep what the data shows apart from what it suggests. Mark an inference with "suggests" or "may", and give its reason.
5. An empty or failed source is a gap, never proof that nothing is there. Headlines are not approved plans.
6. Plain English, no hype, at most 320 words.

Answer in exactly this Markdown layout:
**What is being built**
- 1 to 3 bullets

**Stage and timeline**
- 1 to 3 bullets (dates only as the JSON gives them)

**Approvals and paperwork**
- 1 to 3 bullets (say plainly when none is in the data)

**Effect on the area**
- 1 to 3 bullets (traffic, closures, ground change)

**Confidence and conflicts**
- 1 to 3 bullets: where sources agree, disagree, or are missing

**What to check on site**
- 2 to 4 bullets for a field surveyor"""


def write_analysis(llm: LLM, facts: dict) -> str:
    """The thorough note, written by the thorough model tier from the same facts as the brief (plus any web details
    and the aerial photo reading). Remembered for an hour per facts and model."""
    fj = facts_json(facts)
    key = _hash("analysis", llm.provider, llm.tier, fj)
    hit = _remembered(key)
    if hit:
        return hit
    # The thorough models think at length, and their thinking counts against the output limit: so a high one.
    text = llm.generate(ANALYSIS_SYSTEM, f"Facts (JSON):\n```json\n{fj}\n```\nWrite the site intelligence note.",
                        max_tokens=24000).strip()
    if text:
        _remember(key, text)
    return text


def _hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


_written: dict[str, tuple[float, str]] = {}  # briefs already written, by facts and model, for an hour
_written_lock = threading.Lock()
WRITTEN_KEEP_S = 3600


def _remembered(key: str) -> str | None:
    with _written_lock:
        hit = _written.get(key)
    return hit[1] if hit and hit[0] > time.time() else None


def _remember(key: str, text: str) -> None:
    with _written_lock:
        _written[key] = (time.time() + WRITTEN_KEEP_S, text)
        if len(_written) > 300:
            for k in sorted(_written, key=lambda k: _written[k][0])[:100]:
                _written.pop(k, None)


def stream_brief(llm: LLM, facts: dict, fresh: bool = False) -> Iterator[str]:
    """The brief in pieces as the model writes it. A brief already written for the same facts comes back at once
    (unless fresh), so a second click on the same spot, or a second viewer, costs no new AI request."""
    fj = facts_json(facts)
    key = _hash("brief", llm.provider, llm.model, fj)
    if not fresh:
        hit = _remembered(key)
        if hit:
            yield hit
            return
    prompt = f"Facts (JSON):\n```json\n{fj}\n```\nWrite the site brief."
    parts: list[str] = []
    for piece in llm.stream(BRIEF_SYSTEM, prompt, max_tokens=4096):
        parts.append(piece)
        yield piece
    text = "".join(parts).strip()
    if text:
        _remember(key, text)


def write_brief(llm: LLM, facts: dict, fresh: bool = False) -> str:
    return "".join(stream_brief(llm, facts, fresh)).strip()


def answer_question(llm: LLM, facts: dict, question: str, history: list[tuple[str, str]]) -> str:
    fj = facts_json(facts)
    past = "\n".join(f"Q: {q}\nA: {a}" for q, a in history[-4:])
    prompt = (
        f"Facts (JSON):\n```json\n{fj}\n```\n"
        + (f"Earlier in this conversation:\n{past}\n\n" if past else "")
        + f"Question: {question.strip()[:500]}"
    )
    return llm.generate(QA_SYSTEM, prompt, max_tokens=2048)


def compare_images(llm: LLM, earlier: bytes, latest: bytes, earlier_date: str, latest_date: str, box_m: int) -> str:
    prompt = (
        f"Picture 1 (earlier) was taken on {earlier_date}. Picture 2 (latest) was taken on {latest_date}. "
        f"Each covers {box_m / 1000:g} km x {box_m / 1000:g} km centred on the clicked point, marked with a white crosshair. "
        "Compare them."
    )
    return llm.generate(IMAGES_SYSTEM, prompt, images=[earlier, latest], max_tokens=2048)


# ---------- grounding check ----------
NUM_RE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


@dataclass
class Grounding:
    numbers_checked: int = 0
    unmatched: list[str] = field(default_factory=list)
    tags_used: list[str] = field(default_factory=list)
    untagged_points: int = 0


def grounding_check(text: str, facts: dict, every_section: bool = False) -> Grounding:
    """Every multi-digit number in the AI text must appear in the facts; every data bullet must carry a source tag
    (in the brief, the bullets under "What the data shows"; with every_section, every bullet but the site checks)."""
    haystack = facts_json(facts).replace(",", "")
    g = Grounding()
    for m in NUM_RE.finditer(text):
        plain = m.group(0).rstrip(".,").replace(",", "")
        if len(plain.replace(".", "")) < 2:
            continue  # single digits ("1 to 3", list numbering) are not worth checking
        g.numbers_checked += 1
        # a whole number in the facts, so "45" is not found inside "17.4459" or "2045"
        if not re.search(rf"(?<![\d.]){re.escape(plain)}(?![\d])", haystack):
            g.unmatched.append(m.group(0).rstrip(".,"))
    g.tags_used = sorted({t for t in TAGS if f"[{t}" in text or f", {t}]" in text})
    if every_section:
        body = re.split(r"\*\*What to check on site\*\*", text)[0]
        bullets = [ln for ln in body.splitlines() if ln.strip().startswith(("-", "*", "•")) and not ln.strip().startswith("**")]
        g.untagged_points = sum(1 for b in bullets if not TAG_RE.search(b))
        return g
    section = re.search(r"\*\*What the data shows\*\*(.*?)(?:\n\*\*|$)", text, re.S)
    if section:
        bullets = [ln for ln in section.group(1).splitlines() if ln.strip().startswith(("-", "*", "•"))]
        g.untagged_points = sum(1 for b in bullets if not TAG_RE.search(b))
    return g
