"""Offline tests for the building lookup, the plan search and the building links."""

import json

from hcl import portals
from hcl.models import SourceResult
from hcl.sources import building, meta, plans

LAT, LON = 17.4186, 78.3449  # a made-up point used only in these tests


def _square(cx, cy, half, way_id, tags):
    ring = [(cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half),
            (cx - half, cy - half)]
    return {"type": "way", "id": way_id, "tags": tags, "timestamp": "2025-06-01T10:00:00Z",
            "geometry": [{"lat": y, "lon": x} for x, y in ring]}


def body():
    return {"osm3s": {"timestamp_osm_base": "2026-12-03T09:00:00Z"}, "elements": [
        _square(LON, LAT, 0.0003, 1, {"building": "office", "name": "Tower 2.3", "building:levels": "14"}),
        _square(LON + 0.002, LAT, 0.0003, 2, {"building": "office", "name": "Tower 3"}),
        _square(LON, LAT, 0.004, 3, {"landuse": "commercial", "name": "Sample Tech Park"}),
        _square(LON, LAT, 0.05, 4, {"boundary": "administrative", "name": "Some Mandal", "admin_level": "6"}),
    ]}


def test_building_inside_with_its_campus():
    b = building.parse(body(), LAT, LON)
    assert b.building.name == "Tower 2.3" and b.building.distance_m == 0
    assert b.complex.name == "Sample Tech Park" and b.search_name == "Sample Tech Park" and b.search_from == "complex"
    side = 0.0006 * 110_540
    assert abs(b.building.area_m2 - side * side * 0.954) / b.building.area_m2 < 0.06  # cos(17.4°) squeezes x
    facts = dict(building.facts(b.building))
    assert facts["Floors above ground"] == "14" and facts["Building type"] == "office"


def test_nearest_building_when_the_click_misses_and_no_campus():
    els = [e for e in body()["elements"] if e["id"] == 2]
    b = building.parse({"elements": els}, LAT, LON + 0.0015)
    assert b.building.name == "Tower 3" and 0 < b.building.distance_m <= 40 and b.complex is None
    assert b.search_name == "Tower 3" and b.search_from == "building"
    far = building.parse({"elements": els}, LAT, LON - 0.01)
    assert far.building is None and far.search_name is None


def test_footprint_downloads():
    fp = building.parse(body(), LAT, LON).building
    gj = building.geojson(fp)
    assert gj["features"][0]["geometry"]["type"] == "Polygon" and gj["features"][0]["properties"]["osm_id"] == "way/1"
    json.dumps(gj)
    kml = building.kml(fp)
    assert kml.startswith("<?xml") and "<Polygon>" in kml and "Tower 2.3" in kml


def test_plan_search_parsing_and_kinds():
    raw = {"results": [
        {"title": "Sample Tech Park brochure", "url": "https://dev.example.com/brochure.pdf", "content": "Site plan " * 50},
        {"title": "EC letter", "url": "https://parivesh.nic.in/x", "content": "Environmental clearance"},
        {"title": "Office space", "url": "https://www.99acres.com/x", "content": ""},
        {"title": "bad", "url": "ftp://nope"}],
        "images": ["https://img.example.com/plan.jpg", {"url": "https://img.example.com/b.png", "description": "plan"},
                   "http://insecure.example.com/x.jpg"]}
    hits, images = plans.parse(raw, "Site and master plans")
    assert [h.kind for h in hits] == ["PDF", "Government", "Property portal"]
    assert hits[0].snippet.endswith("…") and len(hits[0].snippet) <= 281
    assert images == [("https://img.example.com/plan.jpg", ""), ("https://img.example.com/b.png", "plan")]


def test_plan_search_runs_four_searches_keyless_and_explains_limits(monkeypatch):
    sent = []

    class Resp:
        def __init__(self, status, body):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

    def fake_request(method, url, json=None, headers=None, timeout=None):
        sent.append((json["query"], headers.get("X-Tavily-Access-Mode"),
                     json["include_images"] and json["include_image_descriptions"]))
        n = len(sent)
        return Resp(200, {"results": [{"title": json["query"], "url": f"https://e.example.com/{n}",
                                       "content": "x"}],
                          "images": [{"url": f"https://img.example.com/photo{n}.jpg", "description": "Tower at night"},
                                     {"url": f"https://img.example.com/{n}.jpg",
                                      "description": "Master plan layout of the campus"}]})

    monkeypatch.setattr(plans, "request", fake_request)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    r = plans.search.fresh("Sample Tech Park", "Tower 2.3")
    assert r.status == "ok" and len(r.data.hits) == 4 and r.data.keyless
    assert all(mode == "keyless" for _q, mode, _i in sent) and all(i for _q, _m, i in sent)
    kinds = [plans.looks_like_plan(u, d) for u, d in r.data.images]
    assert len(r.data.images) == 8 and kinds == sorted(kinds, reverse=True) and kinds[0] and not kinds[-1]
    assert any("Sample Tech Park Tower 2.3" in q for q, _m, _i in sent)

    monkeypatch.setattr(plans, "request", lambda *a, **k: Resp(432, {"detail": "limit"}))
    r = plans.search.fresh("Limited Park")
    assert r.status == "error" and "TAVILY_API_KEY" in r.message
    assert plans.search(None).status == "empty"


def test_building_links_are_specific():
    views = dict((label, url) for label, url, _n in portals.view_links(LAT, LON, "Sample Tech Park"))
    assert "Sample%20Tech%20Park" in views["Google Maps"] and f"@{LAT:.6f},{LON:.6f}" in views["Google Earth 3D"]
    assert "t=k" in views["Apple Maps"] and "mapCenter=" in views["Esri Wayback"]
    finds = dict((label, url) for label, url, _n in portals.search_links("Sample Tech Park"))
    assert "filetype%3Apdf" in finds["Site plan and layout PDFs"] and "tbm=isch" in finds["Pictures of the plans"]
    assert "parivesh.nic.in" in finds["Environmental clearance"].replace("%3A", ":")


def test_spot_plan_names_prefer_the_campus_then_the_locality():
    from hcl.models import Place
    from hcl.spot import plan_names

    b = SourceResult("ok", meta.BUILDING, "t", data=building.parse(body(), LAT, LON))
    assert plan_names({"building": b}) == ("Sample Tech Park", "Tower 2.3")
    empty = SourceResult("empty", meta.BUILDING, "t", data=building.parse({"elements": []}, LAT, LON))
    place = SourceResult("ok", meta.PLACE, "t", data=Place("x", "Nanakramguda", None, None, None, None))
    assert plan_names({"building": empty, "place": place}) == ("Nanakramguda", None)


def test_one_overpass_answer_feeds_construction_and_building(monkeypatch):
    from hcl.sources import osm

    combined = body()
    combined["elements"].append(_square(LON + 0.001, LAT, 0.0002, 9, {"landuse": "construction", "name": "New block"}))
    monkeypatch.setattr(osm, "run_overpass", lambda q, timeout: combined)
    cons, bld = osm.spot_and_building.fresh(LAT, LON)
    assert [s.name for s in cons.data.sites] == ["New block"]  # buildings and campuses are not "construction"
    assert bld.status == "ok" and bld.data.building.name == "Tower 2.3"

    def busy(q, timeout):
        from hcl.http import SourceError
        raise SourceError("Overpass returned 429 (busy or rate-limited).")

    monkeypatch.setattr(osm, "run_overpass", busy)
    cons, bld = osm.spot_and_building.fresh(LAT + 0.001, LON)
    assert cons.status == bld.status == "error"


def test_building_falls_back_to_the_outline_from_the_address_lookup():
    from hcl.models import Place
    from hcl.sources.place import parse_reverse
    from hcl.spot import _building_fallback

    ring = [[LON - 0.0003, LAT - 0.0003], [LON + 0.0003, LAT - 0.0003], [LON + 0.0003, LAT + 0.0003],
            [LON - 0.0003, LAT + 0.0003], [LON - 0.0003, LAT - 0.0003]]
    raw = {"display_name": "Tower 2.3, Sample Road, Hyderabad", "osm_type": "way", "osm_id": 77, "category": "building",
           "type": "office", "name": "Tower 2.3", "extratags": {"building:levels": "14"},
           "address": {"suburb": "Nanakramguda"}, "geojson": {"type": "Polygon", "coordinates": [ring]}}
    pl = parse_reverse(raw)
    assert isinstance(pl, Place) and pl.osm_id == "way/77" and pl.geometry["type"] == "Polygon"
    results = {"building": SourceResult("error", meta.BUILDING, "t", message="busy"),
               "place": SourceResult("ok", meta.PLACE, "t", data=pl)}
    _building_fallback(results, LAT, LON)
    b = results["building"]
    assert b.status == "ok" and b.meta is meta.BUILDING_NOMINATIM
    assert b.data.building.name == "Tower 2.3" and b.data.building.distance_m == 0
    assert dict(building.facts(b.data.building))["Floors above ground"] == "14"

    # no outline within reach in OpenStreetMap, but roads and a gate nearby: they stay for the site plan sheet
    road = {"type": "way", "id": 5, "tags": {"highway": "service"},
            "geometry": [{"lat": LAT - 0.001, "lon": LON}, {"lat": LAT + 0.001, "lon": LON}]}
    gate = {"type": "node", "id": 6, "lat": LAT, "lon": LON, "tags": {"barrier": "gate"}}
    empty = building.result_from({"elements": [road, gate]}, LAT, LON, 0)
    assert empty.status == "empty" and len(empty.data.context) == 2
    results = {"building": empty, "place": SourceResult("ok", meta.PLACE, "t", data=pl)}
    _building_fallback(results, LAT, LON)
    assert results["building"].meta is meta.BUILDING_NOMINATIM and len(results["building"].data.context) == 2


def test_short_names_are_searched_in_both_spellings(monkeypatch):
    from hcl import locate as L

    asked = []

    def fake_nominatim(q, postcode=False):
        asked.append(q)
        if q == "WaveRock":
            return [L.Located(17.419, 78.343, "Waverock, Nanakramguda", "area", "Area level", "OpenStreetMap Nominatim")]
        return [L.Located(17.425, 78.360, "Wave Rock Road, Khajaguda", "street", "Street level", "OpenStreetMap Nominatim")]

    monkeypatch.setattr(L, "nominatim", fake_nominatim)
    monkeypatch.setattr(L, "photon", lambda q: [])
    r = L.find("Wave Rock")
    assert "WaveRock" in asked and r.hits[0].label.startswith("Waverock")  # the exact name beats the road
    assert L.spelling_variants("Road No 12") == [] and L.spelling_variants("Kokapet") == []
