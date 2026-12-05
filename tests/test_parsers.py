"""Offline tests: every parser is fed sample answers shaped like the real APIs' documented responses."""

from datetime import datetime, timedelta, timezone

from hcl.ai.brief import build_facts, grounding_check, ist
from hcl.geo import distance_to_line_m, haversine_m, point_in_ring
from hcl.models import IndexPoint, SourceResult
from hcl.sources import meta
from hcl.sources.news import news_query, parse_articles, parse_seen_date
from hcl.sources.osm import parse_city, parse_spot, spot_query
from hcl.sources.place import parse_reverse
from hcl.sources.rera import parse_csv
from hcl.sources.roadworks import normalise
from hcl.sources.satellite import parse_stats, pick_scenes, read_series

LAT, LON = 17.4100, 78.3400


def square(lat, lon, d):
    return [{"lat": lat - d, "lon": lon - d}, {"lat": lat - d, "lon": lon + d}, {"lat": lat + d, "lon": lon + d},
            {"lat": lat + d, "lon": lon - d}, {"lat": lat - d, "lon": lon - d}]


def test_geo_basics():
    assert abs(haversine_m(17.0, 78.0, 17.01, 78.0) - 1112) < 5
    ring = [(78.0, 17.0), (78.1, 17.0), (78.1, 17.1), (78.0, 17.1), (78.0, 17.0)]
    assert point_in_ring(17.05, 78.05, ring)
    assert not point_in_ring(17.2, 78.05, ring)
    assert distance_to_line_m(17.0, 78.0, [(78.0, 17.001), (78.01, 17.001)]) < 120


def test_overpass_spot_parsing():
    body = {
        "osm3s": {"timestamp_osm_base": "2026-12-02T13:40:00Z"},
        "elements": [
            {"type": "area", "id": 3600001, "tags": {"name": "India", "admin_level": "2", "boundary": "administrative"}},
            {"type": "area", "id": 3600002, "tags": {"name": "Telangana", "admin_level": "4"}},
            {"type": "area", "id": 3600003, "tags": {"name": "Greater Hyderabad Municipal Corporation", "admin_level": "8"}},
            {"type": "way", "id": 11, "timestamp": "2026-10-01T08:00:00Z",
             "tags": {"building": "construction", "construction": "apartments", "building:levels": "24", "name": "Tower A"},
             "geometry": square(LAT, LON, 0.0005)},
            {"type": "way", "id": 12, "timestamp": "2026-08-15T08:00:00Z",
             "tags": {"highway": "construction", "construction": "primary", "bridge": "yes"},
             "geometry": [{"lat": LAT + 0.002, "lon": LON - 0.003}, {"lat": LAT + 0.002, "lon": LON + 0.003}]},
            {"type": "node", "id": 13, "lat": LAT + 0.02, "lon": LON, "tags": {"construction": "yes"}},  # ~2.2 km away
        ],
    }
    data, base = parse_spot(body, LAT, LON, 500)
    assert base == "2026-12-02T13:40:00Z"
    assert [a.name for a in data.admin_areas] == ["Telangana", "Greater Hyderabad Municipal Corporation"]
    assert data.ghmc_split_note
    assert len(data.sites) == 2  # the far node is filtered out
    tower = data.sites[0]
    assert tower.inside and tower.distance_m == 0 and tower.kind == "building" and tower.name == "Tower A"
    assert ("Floors (mapped)", "24") in tower.details
    road = data.sites[1]
    assert road.label == "Flyover / bridge under construction" and 200 <= road.distance_m <= 240
    assert "is_in(17.41,78.34)" in spot_query(LAT, LON, 500)


def test_overpass_city_layer():
    body = {"elements": [
        {"type": "way", "id": 1, "tags": {"landuse": "construction"}, "geometry": square(LAT, LON, 0.001)},
        {"type": "way", "id": 2, "tags": {"railway": "construction", "construction": "subway"},
         "geometry": [{"lat": LAT, "lon": LON}, {"lat": LAT + 0.01, "lon": LON}]},
        {"type": "node", "id": 3, "lat": LAT, "lon": LON, "tags": {"building": "construction"}},
    ]}
    gj = parse_city(body)
    kinds = [f["geometry"]["type"] for f in gj["features"]]
    assert kinds == ["Polygon", "LineString", "Point"]
    assert gj["features"][1]["properties"]["label"] == "Metro line under construction"


def test_tomtom_orbis_and_v5():
    orbis = {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": [[78.3400, 17.4110], [78.3420, 17.4110]]},
        "properties": {"id": "abc", "iconCategory": "roadWorks", "magnitudeOfDelay": "minor",
                       "events": [{"description": "Roadworks", "code": 701, "iconCategory": "roadWorks"},
                                  {"description": "Roadworks", "code": 701, "iconCategory": "roadWorks"}],
                       "startTime": "2026-11-20T04:00:00Z", "endTime": None, "from": "Kokapet", "to": "Narsingi",
                       "lengthInMeters": 238.5, "delayInSeconds": 0, "roadNumbers": ["ORR"],
                       "timeValidity": "present", "probabilityOfOccurrence": "certain", "lastReportTime": None},
    }
    i = normalise(orbis, "orbis")
    assert i.category == "roadWorks" and i.description == "Roadworks" and i.length_m == 238.5 and i.roads == ["ORR"]
    v5 = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [78.34, 17.41]},
          "properties": {"id": "x", "iconCategory": 8, "magnitudeOfDelay": 4, "events": [{"description": "Closed"}],
                         "length": 100, "delay": None, "timeValidity": "future"}}
    j = normalise(v5, "v5")
    assert j.category == "roadClosed" and j.magnitude == "undefined" and j.coordinates == [(78.34, 17.41)]
    assert j.time_validity == "future" and j.delay_s is None


def test_satellite_parsing_and_reading():
    scenes = pick_scenes([
        {"properties": {"datetime": "2026-11-28T05:21:41Z", "eo:cloud_cover": 12.0}},
        {"properties": {"datetime": "2026-11-28T05:21:55Z", "eo:cloud_cover": 3.0}},
        {"properties": {"datetime": "2026-11-23T05:21:41Z", "eo:cloud_cover": 30.0}},
    ])
    assert {(s.date, s.cloud_cover) for s in scenes} == {("2026-11-28", 3.0), ("2026-11-23", 30.0)}

    stats = {"data": [
        {"interval": {"from": "2026-10-01T00:00:00Z", "to": "2026-10-31T00:00:00Z"},
         "outputs": {"ndvi": {"bands": {"B0": {"stats": {"mean": 0.3, "sampleCount": 900, "noDataCount": 100,
                                                            "percentiles": {"50.0": 0.31}}}}},
                     "ndbi": {"bands": {"B0": {"stats": {"mean": -0.1, "sampleCount": 900, "noDataCount": 100,
                                                            "percentiles": {"50.0": -0.12}}}}}}},
        {"interval": {"from": "2026-11-01T00:00:00Z", "to": "2026-11-30T00:00:00Z"},
         "outputs": {"ndvi": {"bands": {"B0": {"stats": {"mean": "NaN", "sampleCount": 900, "noDataCount": 900}}}},
                     "ndbi": {"bands": {"B0": {"stats": {"mean": "NaN", "sampleCount": 900, "noDataCount": 900}}}}}},
    ]}
    pts = parse_stats(stats)
    assert pts[0].ndvi == 0.31 and pts[0].ndbi == -0.12 and pts[0].valid_pct == 89
    assert pts[1].ndvi is None and pts[1].valid_pct == 0

    def series(then_v, now_v, then_b, now_b):
        out, start = [], datetime(2025, 6, 1, tzinfo=timezone.utc)
        for k in range(18):
            a = start + timedelta(days=30 * k)
            b = a + timedelta(days=30)
            recent = k >= 15
            out.append(IndexPoint(a.isoformat().replace("+00:00", "Z"), b.isoformat().replace("+00:00", "Z"),
                                  now_v if recent else then_v, now_b if recent else then_b, 90))
        return out

    assert read_series(series(0.45, 0.15, -0.10, 0.05)).level == "change"
    assert read_series(series(0.30, 0.28, -0.05, -0.04)).level == "stable"
    assert read_series([]).level == "insufficient"


def test_news_parsing():
    assert parse_seen_date("20261201T053000Z") == "2026-12-01T05:30:00Z"
    body = {"articles": [
        {"url": "https://example.in/a", "title": "Flyover work begins at Kokapet", "seendate": "20261201T053000Z",
         "domain": "example.in"},
        {"url": "https://copy.in/a", "title": "Flyover work begins at Kokapet", "seendate": "20261201T060000Z"},
        {"url": "https://other.in/b", "title": "New towers approved", "seendate": "bad"},
    ]}
    arts = parse_articles(body)
    assert len(arts) == 2 and arts[1].domain == "other.in" and arts[1].seen_at is None
    assert news_query('Kokapet "x"').startswith('"Kokapet x"')
    assert parse_articles("not json") == []


def test_rera_csv():
    text = (
        "rera_number,project_name,promoter,project_type,locality,latitude,longitude,proposed_completion,status,rera_url,checked_on\n"
        'P02400000001,"Sky Towers, Phase 2",ABC Builders,Residential,Kokapet,17.395,78.33,2028-06-30,Ongoing,,2026-12-01\n'
        "P02400000002,No Coordinates,X,Residential,Y,,,2027-01-01,,,\n"
        "P02400000003,Far Away,X,Residential,Y,12.97,77.59,2027-01-01,,,\n"
    )
    projects, skipped = parse_csv(text)
    assert len(projects) == 1 and skipped == 2
    assert projects[0].project_name == "Sky Towers, Phase 2"


def test_nominatim_parse():
    p = parse_reverse({"display_name": "Kokapet, Gandipet, Rangareddy, Telangana, 500075, India",
                       "address": {"suburb": "Kokapet", "county": "Gandipet", "state_district": "Rangareddy",
                                   "postcode": "500075"}})
    assert p.locality == "Kokapet" and p.district == "Rangareddy"
    assert parse_reverse({"error": "Unable to geocode"}) is None


def test_ist_formatting():
    assert ist("2026-12-02T14:05:00Z") == "2 Dec 2026, 7:35 pm IST"
    assert ist("2026-11-28") == "28 Nov 2026"


def test_facts_and_grounding():
    at = "2026-12-02T08:00:00Z"  # a fixed time: the facts carry it, and its minutes must not match by chance
    results = {
        "osm": SourceResult("empty", meta.OSM, at, message="Nothing mapped."),
        "rera": SourceResult("not_configured", meta.RERA, at, message="List empty"),
    }
    facts = build_facts(LAT, LON, results)
    tags = [s["tag"] for s in facts["sources"]]
    assert tags == ["OSM", "RERA"]

    facts["sources"][0]["items"] = [{"type": "Construction site", "distance_m": 320}]
    good = ("**Headline:** A site 320 m away.\n\n**What the data shows**\n- Construction site 320 m away [OSM]\n"
            "- Something else [RERA]\n\n**Check on the ground**\n- Look\n\n**Data gaps**\n- None")
    g = grounding_check(good, facts)
    assert g.numbers_checked == 2 and not g.unmatched and g.untagged_points == 0 and g.tags_used == ["OSM", "RERA"]

    bad = "**What the data shows**\n- A tower of 45 floors is rising 320 m away\n\n**Data gaps**\n- x"
    g2 = grounding_check(bad, facts)
    assert g2.unmatched == ["45"] and g2.untagged_points == 1


def test_roadworks_clicks_reuse_one_city_request(monkeypatch):
    from hcl.sources import roadworks

    calls = []
    city = [
        normalise({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[78.3400, 17.4110], [78.3420, 17.4110]]},
                   "properties": {"id": "near", "iconCategory": "roadWorks", "timeValidity": "present"}}, "orbis"),
        normalise({"type": "Feature", "geometry": {"type": "Point", "coordinates": [78.50, 17.40]},
                   "properties": {"id": "far", "iconCategory": "roadClosed"}}, "orbis"),
    ]

    def fake_fetch(key, bbox):
        calls.append(bbox)
        return city, "orbis"

    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(roadworks, "fetch", fake_fetch)
    roadworks.city_feed.cache_clear()
    a = roadworks.spot(LAT, LON)
    b = roadworks.spot(LAT + 0.001, LON)
    layer = roadworks.city_layer()
    assert len(calls) == 1  # one TomTom request served both clicks and the map layer
    assert [i.id for i in a.data.incidents] == ["near"] and a.data.incidents[0].distance_m <= 120
    assert city[0].distance_m is None  # the cached city copy is never changed by a click
    assert b.status == "ok" and layer.data.feature_count == 2
    roadworks.city_feed.cache_clear()


def test_grounding_matches_whole_numbers_only():
    facts = {"location": {"lat": 17.44591, "lon": 78.3449}, "sources": [{"tag": "OSM", "items": [{"floors": 24}]}]}
    g = grounding_check("**What the data shows**\n- 24 floors mapped [OSM]\n- 45 floors rising [OSM]", facts)
    assert g.numbers_checked == 2 and g.unmatched == ["45"]
