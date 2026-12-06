"""Offline tests for the December changes: road works at the click are the construction there, every field of the
clicked construction is kept, the searches look for that construction (not the locality), the AI sorts results by
relevance and reads the aerial photo, the city-wide list and H3 density, and the PDF site report."""

import json
import re

import pytest

from hcl import explore, pdfreport, project
from hcl.ai import details, relevance, vision
from hcl.ai.brief import grounding_check
from hcl.ai.llm import LLM, generate_json, parse_json
from hcl.geo import distance_to_line_m, nearest_on_line
from hcl.models import (Article, Layer, News, OsmSite, OsmSpot, Place, PlanHit, RoadIncident, Roadworks,
                        SourceResult, WebHit, WebSearch)
from hcl.sources import imagery, meta, news, osm, plans, roadworks, web

LAT, LON = 17.44410, 78.48700
T = "2026-12-06T08:00:00Z"
LINE = [(78.4860, 17.4441), (78.4870, 17.4441), (78.4885, 17.4440)]


def ok(m, data):
    return SourceResult("ok", m, T, data=data)


def incident(distance=0, category="roadWorks", roads=("NH44",), frm="Paradise Circle (Secunderabad)",
             to="Rasoolpura Junction (Begumpet)", iid="tt-1", when="present"):
    label = {"roadWorks": "Road works", "laneClosed": "Lane closed", "roadClosed": "Road closed"}[category]
    return RoadIncident(iid, category, label, "Roadworks", frm, to, list(roads), "2026-11-12T04:00:00Z",
                        "2027-01-30T12:00:00Z", 820.0, 240.0, "moderate", when, "certain", "2026-12-06T06:00:00Z",
                        LINE, distance, reports=3,
                        raw={"id": iid, "events": [{"code": 701, "description": "Roadworks"}], "roadNumbers": list(roads)})


def results(*incidents, sites=(), locality="Rasoolpura"):
    out = {"place": ok(meta.PLACE, Place(f"{locality}, Secunderabad, Hyderabad", locality, "Secunderabad", "Hyderabad",
                                         None, "500003")),
           "osm": ok(meta.OSM, OsmSpot(list(sites), [], 500, False)),
           "building": SourceResult("empty", meta.BUILDING, T, message="No building outline at this point.")}
    if incidents:
        out["roadworks"] = ok(meta.ROADWORKS, Roadworks(list(incidents), 1500, "orbis"))
    return out


# ---------------------------------------------------------------- road works at the click
def test_road_works_at_the_click_are_the_construction_here_in_plain_words():
    v = project.verdict(results(incident(0), incident(850, "laneClosed", (), "Begumpet Flyover (Begumpet)", None,
                                                       "tt-2", "future")))
    assert v.level == "here" and v.headline == "Construction here: road works on NH44"
    text = " ".join(t for _tag, t in v.points)
    assert not re.search(r"\b0 m away", text) and "the nearest, road works," not in text
    assert "Road works on NH44 at your click, from Paradise Circle (Secunderabad) to Rasoolpura Junction" in text
    assert "the nearest is a lane closure at Begumpet Flyover, 850 m away" in text


def test_road_works_further_than_a_road_width_are_only_nearby():
    v = project.verdict(results(incident(120)))
    assert v.level == "signs" and "Nothing is being built at your click" in v.headline


def test_the_road_works_are_named_and_searched_as_that_road_and_stretch():
    p = project.identify(results(incident(0)))
    assert p.name == "Road works on NH44, Paradise to Rasoolpura" and p.source == "TomTom" and p.confidence == "high"
    t = project.target(results(incident(0)))
    assert (t.kind, t.specific, t.roads, t.terms) == ("road", True, ("NH44",), ("Paradise", "Rasoolpura"))
    assert t.label == "road works on NH44 between Paradise and Rasoolpura"


def test_a_named_site_still_wins_over_road_works_and_an_unnamed_site_takes_them():
    named = OsmSite("way/9", "site", "Construction site", "Sample Skyline", [], 0, True, LAT, LON, T,
                    "https://www.openstreetmap.org/way/9")
    assert project.identify(results(incident(0), sites=[named])).name == "Sample Skyline"
    unnamed = OsmSite("way/8", "site", "Construction site", None, [], 0, True, LAT, LON, T,
                      "https://www.openstreetmap.org/way/8")
    assert project.identify(results(incident(0), sites=[unnamed])).source == "TomTom"
    # nothing named at all: the locality, said plainly, and nothing specific to search for
    area = project.target(results(sites=[unnamed]))
    assert (area.kind, area.specific, area.label) == ("area", False, "the area around Rasoolpura")


def test_stretch_names_lose_the_words_that_say_what_kind_of_place():
    assert project.place_name("Paradise Circle (Secunderabad)") == "Paradise"
    assert project.place_name("Rasoolpura Junction") == "Rasoolpura"
    assert project.place_name("Outer Ring Road") is None
    assert project.road_codes(incident(roads=("NH-44", "nh 44"))) == ["NH44"]
    assert project.mentions("Widening of NH-44 near Paradise", "NH44 Paradise") is True


def test_a_headline_is_about_the_road_works_only_with_a_place_and_a_works_word():
    t = project.target(results(incident(0)))
    yes = ["Paradise flyover works to begin next week", "NH44 widening at Rasoolpura gets nod",
           "Traffic diversions at Paradise junction for elevated corridor"]
    no = ["Paradise biryani opens new outlet", "Rasoolpura residents protest", "Flyover works begin in Kokapet"]
    assert all(project.about(x, t) for x in yes) and not any(project.about(x, t) for x in no)


def test_every_field_of_the_clicked_road_works_is_kept_and_described():
    here, near = project.at_spot(results(incident(0), incident(900, iid="tt-9")))
    assert [x.key for x in here] == ["tomtom:tt-1"] and [x.key for x in near] == ["tomtom:tt-9"]
    f = dict(here[0].fields)
    assert f["Road"] == "NH44" and f["Reports"] == "3" and f["Event codes"] == "701: Roadworks"
    assert f["Delay to traffic"] == "about 4 min" and f["Likelihood"] == "Certain" and f["From your spot"] == "At your spot"
    assert here[0].raw["roadNumbers"] == ["NH44"] and here[0].coords == LINE


def test_an_osm_line_or_point_at_the_click_is_here_and_every_tag_is_shown():
    line = OsmSite("way/5", "road", "Flyover / bridge under construction", "Sample Flyover", [], 12, False, LAT, LON, T,
                   "https://www.openstreetmap.org/way/5", tags={"highway": "construction", "construction": "primary",
                                                                "bridge": "yes", "name:te": "ఫ్లైఓవర్"},
                   coords=LINE, version=7)
    here, _near = project.at_spot(results(sites=[line]))
    assert here and here[0].title == "Sample Flyover"
    fields = dict(here[0].fields)
    assert fields["Being built (construction)"] == "primary" and fields["Name in Telugu (name:te)"] == "ఫ్లైఓవర్"
    assert fields["Edited"] == "7 times"
    assert project.identify(results(sites=[line])).name == "Sample Flyover"


# ---------------------------------------------------------------- searches aimed at the construction
def test_the_web_search_asks_for_the_stretch_and_the_road():
    t = project.target(results(incident(0)))
    feeds = web.target_feeds(t)
    assert [x[0] for x in feeds] == ["This construction", "Approvals and funding", "Traffic and closures"]
    assert feeds[0][1].startswith('("Paradise" OR "Rasoolpura") Hyderabad (flyover') and 'NH44 OR "NH 44"' in feeds[0][1]
    named = project.Target(label="“Sample Skyline”", name="Sample Skyline", terms=("Sample Skyline",), kind="project",
                           specific=True)
    assert web.target_feeds(named)[2] == ("Any news", '"Sample Skyline" Hyderabad', 365)
    area = project.Target(label="the area around Kokapet", name="Kokapet", terms=("Kokapet",), kind="area",
                          specific=False, area="Gandipet")
    assert web.target_feeds(area) == web.feeds("Kokapet", "Gandipet")


def test_web_results_that_name_the_works_come_first(monkeypatch):
    t = project.target(results(incident(0)))

    def fake_get(query, days, topic):
        return [WebHit("Paradise biryani opens new outlet", "A", "https://a.example/1", "2026-12-01T00:00:00Z", topic),
                WebHit("Paradise flyover works to begin", "B", "https://b.example/2", "2026-11-01T00:00:00Z", topic)]

    monkeypatch.setattr(web, "_get", fake_get)
    res = web.search_target.fresh(t)
    assert res.status == "ok" and res.data.specific and res.data.label == t.label
    assert [h.matches for h in res.data.hits] == [True, False]
    assert res.data.hits[0].title == "Paradise flyover works to begin"


def test_news_is_searched_for_the_construction_and_marked(monkeypatch):
    t = project.target(results(incident(0)))
    q, backup = news.target_query(t)
    assert q.startswith('("Paradise" OR "Rasoolpura") (flyover') and "NH44" in q and "sourcecountry:india" in q

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"articles": [{"url": "https://x.example/1", "title": "Paradise corridor works speed up on NH44",
                                  "domain": "x.example", "seendate": "20261201T050000Z"},
                                 {"url": "https://y.example/2", "title": "Rasoolpura market reopens",
                                  "domain": "y.example", "seendate": "20261202T050000Z"}]}

    monkeypatch.setattr(news, "request", lambda *a, **k: R())
    res = news.for_target.fresh(t)
    assert res.data.specific and [a.matches for a in res.data.articles] == [True, False]


def test_the_plan_search_looks_for_the_road_project_and_skips_an_unnamed_area(monkeypatch):
    topics = dict(plans.queries("NH44 Paradise Rasoolpura", None, kind="road"))
    assert list(topics) == plans.ROAD_TOPICS and "alignment" in topics["Project and alignment"]
    res = plans.search.fresh("Rasoolpura", None, False, "area", "the area around Rasoolpura")
    assert res.status == "empty" and "no project to search" in res.message and res.data.kind == "area"
    t = project.target(results(incident(0)))
    monkeypatch.setattr(plans, "_one", lambda q, topic: (
        [PlanHit("Paradise elevated corridor on NH44", "https://g.gov.in/c", "g.gov.in", "s", "Government", topic,
                 text="The elevated corridor from Paradise on NH44 is built by HMDA.")], []))
    res = plans.search.fresh(t.name, None, True, "road", t.label, t)
    assert res.status == "ok" and res.data.hits[0].matches and res.data.kind == "road"


def test_details_of_road_works_use_road_fields():
    assert "Agency" in details.fields_for("road") and "Towers" not in details.fields_for("road")
    hits = [PlanHit("Corridor", "https://g.gov.in/c", "g.gov.in", "s", "Government", "x",
                    text="The corridor, about 5.3 km long with six lanes, is built by HMDA.", matches=True)]
    answer = json.dumps({"facts": [{"field": "Agency", "value": "HMDA", "passage": 1},
                                   {"field": "Length", "value": "about 5.3 km", "passage": 1},
                                   {"field": "Towers", "value": "6", "passage": 1}]})
    got = [(f.field, f.value) for f in details.read_facts(answer, hits, "road")]
    assert got == [("Agency", "HMDA"), ("Length", "about 5.3 km")]
    assert "road works" in details.system_for("road")


# ---------------------------------------------------------------- the AI's work
class FakeLLM(LLM):
    provider, model = "gemini", "test"

    def __init__(self, answer):
        self.answer, self.calls, self.kwargs = answer, 0, {}

    def generate(self, system, prompt, images=None, max_tokens=4096, json_mode=False):
        self.calls += 1
        self.kwargs = {"json_mode": json_mode, "images": images, "max_tokens": max_tokens}
        self.prompt = prompt
        return self.answer


class OldLLM(LLM):
    provider, model = "gemini", "old"

    def generate(self, system, prompt, images=None, max_tokens=4096):
        return '{"ok": 1}'


def test_json_is_asked_for_where_a_model_can_give_it():
    fake = FakeLLM('```json\n{"a": 1}\n```')
    assert parse_json(generate_json(fake, "s", "p")) == {"a": 1} and fake.kwargs["json_mode"] is True
    assert parse_json(generate_json(OldLLM(), "s", "p")) == {"ok": 1}  # a model class with no JSON switch still works
    assert parse_json("no json here") == {}


def with_results():
    r = results(incident(0))
    r["web"] = ok(meta.WEB, WebSearch("NH44 Paradise Rasoolpura", None, [
        WebHit("Paradise flyover works to begin", "B", "https://b.example/2", T, "This construction", matches=True),
        WebHit("Paradise biryani opens new outlet", "A", "https://a.example/1", T, "This construction")],
        [], specific=True, label="road works on NH44"))
    r["news"] = ok(meta.NEWS, News("road works on NH44", "q", [Article("NH44 widening at Rasoolpura", "https://c.example/3",
                                                                      "c.example", T, matches=True)], specific=True))
    r["plans"] = SourceResult("empty", meta.PLANS, T, message="none")
    return r


def test_the_ai_sorts_every_result_and_unknown_answers_are_dropped():
    r = with_results()
    rows = relevance.items(r)
    assert [x["url"] for x in rows] == ["https://b.example/2", "https://a.example/1", "https://c.example/3"]
    fake = FakeLLM(json.dumps({"results": [{"n": 1, "verdict": "this", "reason": "Names the flyover works"},
                                           {"n": 2, "verdict": "other", "reason": "A restaurant"},
                                           {"n": 3, "verdict": "maybe", "reason": "?"},
                                           {"n": 9, "verdict": "this", "reason": "no such result"}]}))
    got = relevance.judge(fake, r)
    assert {u: j.verdict for u, j in got.items()} == {"https://b.example/2": "this", "https://a.example/1": "other"}
    assert "road works on NH44 between Paradise and Rasoolpura" in fake.prompt and fake.kwargs["json_mode"]
    assert relevance.judge(fake, r) == got and fake.calls == 1  # remembered


def test_the_photo_reading_is_checked_against_fixed_lists():
    good = {"construction_visible": "yes", "stage": "structure rising", "evidence": ["two tower cranes", 5, " "],
            "confidence": "very", "summary": "Cranes over a rising frame."}
    r = vision.read(json.dumps(good))
    assert (r.visible, r.stage, r.evidence, r.confidence) == ("yes", "structure rising", ["two tower cranes"], "low")
    assert vision.read(json.dumps({**good, "stage": "a 40-storey tower"})) is None
    fake = FakeLLM(json.dumps(good))
    out = vision.read_photo(fake, b"jpegbytes", 300, 220, "25 May 2026")
    assert out.stage == "structure rising" and fake.kwargs["images"] == [b"jpegbytes"] and "25 May 2026" in fake.prompt
    assert vision.read_photo(fake, b"jpegbytes", 300, 220, "25 May 2026") is out and fake.calls == 1


def test_the_aerial_photo_date_comes_from_esris_metadata():
    body = {"features": [{"attributes": {"SRC_DATE": 20260525, "SRC_DATE2": 1779667200000, "SRC_RES": 0.31,
                                         "SRC_ACC": 8.47, "SRC_DESC": "WV03", "NICE_NAME": "Vivid Mosaic Metro",
                                         "NICE_DESC": "Vantor"}}]}
    c = imagery.parse(body)
    assert c.date == "2026-05-25" and c.sensor_name == "WorldView-3"
    assert c.line() == "taken 25 May 2026 by Vantor (WorldView-3), 31 cm per pixel"
    no_int = imagery.parse({"features": [{"attributes": {"SRC_DATE2": 1779667200000}}]})
    assert no_int.date == "2026-05-25" and imagery.parse({"features": []}) is None


def test_the_thorough_note_checks_every_section_but_the_site_checks():
    text = ("**What is being built**\n- Road works on NH44 over 820 m [TomTom]\n- A guess with no tag\n\n"
            "**What to check on site**\n- Count the lanes")
    g = grounding_check(text, {"length_m": 820}, every_section=True)
    assert g.untagged_points == 1 and g.numbers_checked == 1 and g.unmatched == []
    assert grounding_check(text, {"length_m": 900}, every_section=True).unmatched == ["820"]


# ---------------------------------------------------------------- the city-wide list and density
def test_every_mapped_construction_becomes_a_list_row_with_all_its_tags():
    body = {"elements": [
        {"type": "way", "id": 1, "tags": {"landuse": "construction", "name": "Sample Skyline", "construction": "residential",
                                          "start_date": "2025"},
         "geometry": [{"lat": 17.40, "lon": 78.30}, {"lat": 17.40, "lon": 78.31}, {"lat": 17.41, "lon": 78.31},
                      {"lat": 17.41, "lon": 78.30}, {"lat": 17.40, "lon": 78.30}]},
        {"type": "node", "id": 2, "lat": 17.45, "lon": 78.40, "tags": {"construction": "yes"}}]}
    geo, rows = osm.parse_city_rows(body)
    assert len(geo["features"]) == 2 and len(rows) == 2
    assert rows[0]["Name"] == "Sample Skyline" and rows[0]["Being built"] == "residential"
    assert rows[0]["All tags"].startswith("construction=residential; landuse=construction") and rows[0]["lat"] == 17.405
    assert rows[1]["Being built"] == "" and (rows[1]["lat"], rows[1]["lon"]) == (17.45, 78.40)


def test_road_works_rows_keep_every_tomtom_field():
    raw = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in LINE]},
           "properties": {"id": "tt-1", "iconCategory": "roadWorks", "magnitudeOfDelay": "moderate",
                          "events": [{"description": "Roadworks", "code": 701}], "from": "Paradise Circle",
                          "to": "Rasoolpura", "roadNumbers": ["NH44"], "numberOfReports": 4, "lengthInMeters": 820,
                          "timeValidity": "present"}}
    i = roadworks.normalise(raw, "orbis")
    assert i.reports == 4 and i.raw["events"][0]["code"] == 701
    row = roadworks.row(i)
    assert row["Road"] == "NH44" and row["Reports"] == 4 and row["Length (m)"] == 820 and row["State"] == "Active now"


def test_the_list_filters_and_the_density_counts_cells():
    sites = ok(meta.OSM, Layer(2, {}, [
        {"id": "way/1", "Type": "Construction site", "Name": "Sample Skyline", "lat": 17.40, "lon": 78.30},
        {"id": "way/2", "Type": "Building under construction", "Name": "", "lat": 17.4001, "lon": 78.3001}]))
    roads = ok(meta.ROADWORKS, Layer(1, {}, [{"id": "tt-1", "Type": "Road works", "Road": "NH44", "From": "Paradise",
                                              "State": "Active now", "lat": 17.4441, "lon": 78.487}]))
    st = explore.site_table(sites)
    assert list(st["Name"]) == ["Sample Skyline", ""]  # named first
    assert len(explore.search(st, "skyline")) == 1 and len(explore.search(st, "sample building")) == 0
    rt = explore.road_table(roads)
    assert list(rt.columns) == explore.ROAD_COLUMNS and rt.loc[0, "Road"] == "NH44"
    hx = explore.hexes(sites, roads)
    assert int(hx["total"].sum()) == 3 and hx.iloc[0]["total"] == 2 and hx.iloc[0]["names"] == "Sample Skyline"
    idx, _edges = explore.classes(hx["total"])
    assert idx[0] == 4 and min(idx) == 0
    assert explore.road_table(None).empty and explore.hexes(None, None).empty


def test_a_click_on_a_road_works_line_is_put_back_on_the_road():
    lat, lon = nearest_on_line(17.4452, 78.4874, LINE)  # about 120 m off the line, as a click at city zoom can be
    assert distance_to_line_m(lat, lon, LINE) < 0.5 and abs(lon - 78.4874) < 0.0002


# ---------------------------------------------------------------- the PDF report
def test_the_site_report_is_a_pdf_with_every_detail():
    r = with_results()
    pdf = pdfreport.build(LAT, LON, r, link="https://hyderabad.manowj.com/?lat=17.44410&lon=78.48700",
                          brief={"text": "**Headline:** Road works on NH44 [TomTom]\n\n**What the data shows**\n- A [TomTom]",
                                 "model": "Google Gemini · test", "at": T})
    assert pdf[:5] == b"%PDF-" and len(pdf) > 20_000
    assert pdfreport.safe("Sample ఫ్లైఓవర్ Flyover ₹1,580 crore") == "Sample Flyover ₹1,580 crore"


@pytest.mark.parametrize("label", ["Road works on NH44", "Road works"])
def test_road_titles(label):
    i = incident(roads=("NH44",) if "NH44" in label else (), frm="Somewhere (Area)", to="Elsewhere (Area)")
    assert project.road_title(i) == label


def test_the_search_box_finds_constructions_by_name_road_or_rera_number():
    from hcl.models import ReraProject

    cons = ok(meta.OSM, Layer(2, {}, [
        {"id": "way/1", "Name": "Sample Skyline", "Type": "Construction site", "lat": 17.40, "lon": 78.30},
        {"id": "way/2", "Name": "", "Type": "Construction site", "lat": 17.41, "lon": 78.31}]))
    roads = ok(meta.ROADWORKS, Layer(1, {}, [{"id": "tt-1", "Type": "Road works", "Road": "NH44",
                                              "From": "Paradise Circle (Secunderabad)", "To": "Rasoolpura Junction",
                                              "State": "Active now", "lat": 17.4441, "lon": 78.487}]))
    rera = [ReraProject("P02400010402", "Sample Residency", None, None, None, 17.42, 78.32, None, None, None, None)]
    hit = explore.find_constructions("NH-44 paradise", cons, roads, rera)[0]
    assert hit.label.startswith("Road works on NH44") and hit.pick == {"layer": "roadworks", "id": "tt-1",
                                                                         "props": {}, "geometry": {}}
    assert [h.label for h in explore.find_constructions("sample", cons, roads, rera)] == ["Sample Skyline",
                                                                                         "Sample Residency"]
    assert explore.find_constructions("P02400010402", cons, roads, rera)[0].label == "Sample Residency"
    assert explore.find_constructions("kokapet", cons, roads, rera) == []
    assert explore.find_constructions("x", None, None) == []
