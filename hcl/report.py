"""A site report anyone can download for a clicked spot: the AI brief, the automatic check, and every finding
with its source and the time it was checked. Plain Markdown, so it opens in any editor and pastes into email."""

from __future__ import annotations

from hcl.ai.brief import Grounding, ist
from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.portals import SITE_PLAN_PORTALS, apple_maps, geointel_link, search_links, view_links
from hcl.sources.building import facts as building_facts
from hcl.present import distance, source_line


def _status(res: SourceResult | None) -> str | None:
    if res is None:
        return "Not checked."
    if res.status != "ok":
        return res.message or "No data."
    return None


def site_report(lat: float, lon: float, results: dict[str, SourceResult], brief: dict | None,
                check: Grounding | None) -> str:
    place = results.get("place")
    name = (place.data.locality or place.data.city) if place is not None and place.status == "ok" else None
    addr = place.data.display_name if place is not None and place.status == "ok" else None
    out: list[str] = [
        f"# Site report: {name or 'selected spot'}, Hyderabad",
        "",
        f"- Coordinates: {lat:.5f}° N, {lon:.5f}° E",
    ]
    if addr:
        out.append(f"- Address (OpenStreetMap): {addr}")
    out += [
        f"- Report made: {ist(now_iso())}",
        f"- OpenStreetMap: https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}",
        f"- maNOWj GeoIntel: {geointel_link(lat, lon)}",
        f"- Apple Maps: {apple_maps(lat, lon, name or 'Selected spot')}",
        "",
    ]
    bld = results.get("building")
    data = bld.data if bld is not None and bld.data is not None else None
    out += ["## Building at this spot (OpenStreetMap)", ""]
    msg = _status(bld)
    if msg:
        out.append(msg)
    for label, fp in (("Building", data.building if data else None), ("Part of", data.complex if data else None)):
        if fp is None:
            continue
        where = "clicked inside it" if fp.distance_m == 0 else f"{fp.distance_m} m from the click"
        out.append(f"- {label}: {fp.name or 'unnamed'} ({fp.osm_id}, {where}), footprint {fp.area_m2:,.0f} m² "
                   f"({fp.area_m2 * 10.7639:,.0f} sq ft), outline {fp.perimeter_m:,.0f} m. "
                   f"https://www.openstreetmap.org/{fp.osm_id}")
        if label == "Building":
            for k, v in building_facts(fp):
                out.append(f"  - {k}: {v}")
    if data is not None:
        from hcl.siteplan import access_points

        aps = access_points(data)
        if aps:
            out += ["", "Access points mapped around it (entrances and gates, OpenStreetMap):"]
            for kind, nm, la, lo, dist, oid in aps[:25]:
                away = "" if dist is None else (", on the building" if dist == 0 else f", {dist} m from the building")
                out.append(f"- {nm + ', ' if nm else ''}{kind.lower()}: {la:.6f}, {lo:.6f}{away}. "
                           f"https://www.openstreetmap.org/{oid}")
        if data.building is not None or data.context:
            out += ["", "The app's site plan sheet (download it from the app) is drawn from these OpenStreetMap "
                        "outlines: what is mapped, not an approved plan."]
    out += ["", "## AI site brief", ""]
    if brief and brief.get("text"):
        out += [brief["text"].strip(), ""]
        if check is not None:
            figures = (f"{check.numbers_checked - len(check.unmatched)} of {check.numbers_checked} figures match the "
                       "source data" if check.numbers_checked else "no figures to check")
            tags = "every data point carries a source tag" if check.untagged_points == 0 else \
                f"{check.untagged_points} point(s) have no source tag"
            out.append(f"Automatic check: {figures}; {tags}. Written {ist(brief.get('at'))} by "
                       f"{str(brief.get('model', '')).replace(' · ', ', ')}.")
    elif brief and brief.get("error"):
        out.append(f"Not written: {brief['error']}")
    else:
        out.append("Not written yet.")
    out.append("")

    rw = results.get("roadworks")
    out += ["## Road works and closures within 1.5 km (TomTom, live)", ""]
    msg = _status(rw)
    if msg:
        out.append(msg)
    else:
        for i in rw.data.incidents:
            state = "active now" if i.time_validity == "present" else "planned" if i.time_validity == "future" else ""
            road = ", ".join(i.roads)
            out.append(f"- {i.category_label}, {distance(i.distance_m)}: {i.description}"
                       + (f" ({road})" if road else "") + (f", {state}" if state else "")
                       + (f", ends {ist(i.end_time)}" if i.end_time else ""))
    out.append("")

    osm = results.get("osm")
    out += ["## Construction mapped within 500 m (OpenStreetMap)", ""]
    msg = _status(osm)
    if msg:
        out.append(msg)
    else:
        for s in osm.data.sites:
            out.append(f"- {s.label}{': ' + s.name if s.name else ''}, {distance(s.distance_m, s.inside)} ({s.url})")
    out.append("")

    web = results.get("web")
    out += ["## Approvals, site plans and works in the news (live web search)", ""]
    msg = _status(web)
    if msg:
        out.append(msg)
    else:
        if web.data.widened:
            out.append("Nothing recent was found, so older stories are included.")
        for h in web.data.hits:
            out.append(f"- {h.title}. {h.source}, {ist(h.published, with_time=False) or 'date not given'}. {h.url}")
    out.append("")

    plans = results.get("plans")
    out += ["## Plans and documents found on the web", ""]
    msg = _status(plans)
    if msg:
        out.append(msg)
    else:
        out.append(f"Searched the web for “{plans.data.name}”.")
        for h in plans.data.hits:
            out.append(f"- [{h.topic}] {h.title}. {h.domain} ({h.kind.lower()}). {h.url}")
        for u, _d in plans.data.images:
            out.append(f"- Picture: {u}")
    search_name = (data.search_name if data and data.search_name else None) or (plans.data.name if plans is not None
                                                                                 and plans.data else None)
    if search_name:
        out += ["", "Google searches for this building:"]
        out += [f"- {label}: {url}" for label, url, _n in search_links(search_name)]
    out += ["", "See it in other maps:"]
    out += [f"- {label}: {url}" for label, url, _n in view_links(lat, lon, search_name)]
    out.append("")

    sat = results.get("satellite")
    out += ["## Satellite change (Copernicus Sentinel-2)", ""]
    msg = _status(sat)
    if msg:
        out.append(msg)
    else:
        d = sat.data
        out.append(f"{d.reading.headline} {d.reading.detail}")
        if d.latest:
            out.append(f"Latest clear pass {ist(d.latest.date)}" + (f", compared with {ist(d.earlier.date)}." if d.earlier else "."))
    out.append("")

    rera = results.get("rera")
    out += ["## RERA projects within 1.5 km (your list)", ""]
    msg = _status(rera)
    if msg:
        out.append(msg)
    else:
        for r in rera.data.projects:
            out.append(f"- {r.project_name}, RERA no. {r.rera_number}, {distance(r.distance_m)}"
                       + (f", proposed completion {r.proposed_completion}" if r.proposed_completion else ""))
    out.append("")

    news = results.get("news")
    out += ["## Local news (GDELT)", ""]
    msg = _status(news)
    if msg:
        out.append(msg)
    else:
        for a in news.data.articles:
            out.append(f"- {a.title}. {a.domain}, {ist(a.seen_at, with_time=False) or 'date not given'}. {a.url}")
    out.append("")

    out += ["## Where approved site plans are kept", "",
            "Approved plans are not open data. Search these official portals with the place name or survey number:", ""]
    out += [f"- {label}: {url}" for label, url, _note in SITE_PLAN_PORTALS]
    out += ["", "## Sources", ""]
    for key in ("building", "plans", "roadworks", "osm", "web", "satellite", "rera", "news", "place"):
        res = results.get(key)
        if res is not None:
            out.append(f"- {source_line(res)}")
    out += ["", "Every finding above comes from the named source at the time shown. Nothing is estimated. Satellite "
                "readings are signals, and news is matched by place name, so check them on the ground.", ""]
    return "\n".join(out)
