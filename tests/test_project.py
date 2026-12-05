"""Offline tests for naming the project at a spot, the construction verdict, RERA numbers found on the web and the
AI-read construction details (with the check against each page)."""

from hcl import project
from hcl.ai import details
from hcl.ai.llm import LLM
from hcl.models import (Building, Footprint, OsmSite, OsmSpot, Place, PlanHit, Rera, ReraProject, RoadIncident,
                        Roadworks, SourceResult)
from hcl.sources import meta

LAT, LON = 17.4186, 78.3449


def ok(m, data):
    return SourceResult("ok", m, "2026-12-06T08:00:00Z", data=data)


def site(name=None, inside=False, distance=0, kind="site", label="Construction site", details_=()):
    return OsmSite(id="way/7", kind=kind, label=label, name=name, details=list(details_), distance_m=distance,
                   inside=inside, lat=LAT, lon=LON, last_edited="2026-10-01T10:00:00Z",
                   url="https://www.openstreetmap.org/way/7")


def osm(*sites):
    return ok(meta.OSM, OsmSpot(sites=list(sites), admin_areas=[], radius_m=500, ghmc_split_note=False))


def place(locality="Kokapet"):
    return ok(meta.PLACE, Place(display_name=f"{locality}, Hyderabad", locality=locality, area=None, city="Hyderabad",
                                district=None, postcode=None))


def campus(name="Sample Tech Park", building_tags=None, inside=True):
    ring = [(LON - 0.001, LAT - 0.001), (LON + 0.001, LAT - 0.001), (LON + 0.001, LAT + 0.001), (LON - 0.001, LAT - 0.001)]
    fp = Footprint("way/1", None, building_tags or {"building": "office"}, ring, 900.0, 120.0, 0 if inside else 12)
    cx = Footprint("way/2", name, {"landuse": "commercial", "name": name}, ring, 90_000.0, 1200.0, 0)
    return SourceResult("ok", meta.BUILDING, "t", data=Building(fp, cx, name, "complex"))


def rera(distance=200):
    p = ReraProject("P02400010402", "Sample Skyline", "Sample Builders", "Residential", "Kokapet", LAT, LON,
                    "Dec 2028", "Under construction", None, "2026-11-30", distance)
    return ok(meta.RERA, Rera([p], 1, 0, 1500, "repo-csv"))


def test_a_named_site_around_the_click_is_the_project():
    p = project.identify({"osm": osm(site("Sample Skyline", inside=True, details_=[("Developer", "Sample Builders")])),
                          "place": place(), "building": campus()})
    assert (p.name, p.confidence, p.building, p.source) == ("Sample Skyline", "high", True, "OSM")
    assert p.developer == "Sample Builders" and "inside" in p.how


def test_an_unnamed_site_takes_the_nearest_rera_project_then_the_campus_then_the_locality():
    unnamed = osm(site(None, inside=True))
    p = project.identify({"osm": unnamed, "rera": rera(250), "place": place(), "building": campus()})
    assert (p.name, p.kind, p.confidence, p.rera_number) == ("Sample Skyline", "RERA project", "medium", "P02400010402")
    p = project.identify({"osm": unnamed, "rera": rera(900), "place": place(), "building": campus()})
    assert (p.name, p.confidence) == ("Sample Tech Park", "medium")
    p = project.identify({"osm": unnamed, "place": place()})
    assert (p.name, p.confidence) == ("Kokapet", "low") and "no name" in p.how


def test_a_standing_building_is_searched_as_a_building_and_nothing_named_falls_back_to_the_locality():
    p = project.identify({"osm": osm(), "place": place(), "building": campus()})
    assert (p.name, p.building, p.confidence) == ("Sample Tech Park", False, "high")
    p = project.identify({"osm": osm(), "place": place()})
    assert (p.name, p.kind, p.confidence) == ("Kokapet", "Area", "low")
    assert project.identify({}).name is None


def test_a_building_mapped_as_under_construction_is_the_project():
    b = campus(building_tags={"building": "construction", "name": "Block C"})
    b.data.building.name = "Block C"
    p = project.identify({"osm": osm(), "place": place(), "building": b})
    assert (p.name, p.kind, p.confidence) == ("Block C", "Building under construction", "high")


def test_the_verdict_names_the_evidence_source_by_source():
    rw = ok(meta.ROADWORKS, Roadworks([RoadIncident("1", "laneClosed", "Lane closed", "Works", None, None, ["ORR"],
                                                    None, None, None, None, None, "present", None, None, [], 420)],
                                      1500, "orbis"))
    v = project.verdict({"osm": osm(site("Sample Skyline", inside=True), site("Other", distance=300)),
                         "roadworks": rw, "building": campus()})
    assert v.level == "here" and "Sample Skyline" in v.headline
    tags = [t for t, _ in v.points]
    assert tags[:2] == ["OSM", "OSM"] and "TomTom" in tags and "420 m away" in v.points[2][1]
    near = project.verdict({"osm": osm(site("Other", distance=300))})
    assert near.level == "near" and "300 m away" in near.headline
    assert project.verdict({"osm": osm()}, still_loading=True).level == "checking"
    assert project.verdict({"osm": osm()}).level == "none"
    assert project.verdict({"osm": osm(), "rera": rera()}).level == "signs"


def test_project_names_are_matched_on_their_telling_words():
    assert project.mentions("Sample Skyline by Sample Builders, Kokapet", "Sample Skyline Tower 3")
    assert not project.mentions("Skyline Residency floor plans", "Sample Skyline")
    assert project.mentions("prestige-high-fields-floor-plan.jpg", "Prestige High Fields")
    assert not project.mentions("anything", "Tower Block")  # nothing telling in the name: no claim


def test_tg_rera_numbers_are_found_in_web_results():
    found = project.rera_numbers(("RERA No. P02400010402 and agent A02400001234", "https://x.example/a", "Skyline"),
                                 ("same project", "https://y.example/rera/p02400010402", "Skyline RERA"),
                                 ("Maharashtra P51800012345", "https://z.example", "Other state"))
    assert found == [("P02400010402", "https://x.example/a", "Skyline")]


# ---------- AI-read construction details ----------
def hit(n, text, matches=True):
    return PlanHit(f"Sample Skyline page {n}", f"https://site{n}.example/p", f"site{n}.example", text[:280], "Other",
                   "Construction and developer", text=text, matches=matches)


class FakeLLM(LLM):
    provider, model = "gemini", "test"

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def generate(self, system, prompt, images=None, max_tokens=4096):
        self.calls += 1
        self.prompt = prompt
        return self.answer


def test_details_keep_only_facts_their_page_supports():
    hits = [hit(1, "Sample Skyline by Sample Builders has 6 towers of G+40 floors with 1,450 units on 12 acres."),
            hit(2, "Possession of Sample Skyline is expected in December 2028. RERA P02400010402."),
            hit(3, "Another project entirely, 99 floors.", matches=False)]
    answer = """```json
    {"facts": [
      {"field": "Towers", "value": "6", "passage": 1},
      {"field": "Floors", "value": "G+40", "passage": 1},
      {"field": "Units", "value": "1,450", "passage": 1},
      {"field": "Land area", "value": "15 acres", "passage": 1},
      {"field": "Possession", "value": "December 2028", "passage": 2},
      {"field": "RERA number", "value": "P02400010402", "passage": 2},
      {"field": "Developer", "value": "Sample Builders", "passage": 2},
      {"field": "Height", "value": "150 m", "passage": 1},
      {"field": "Units", "value": "2000", "passage": 1}
    ]}
    ```"""
    llm = FakeLLM(answer)
    facts = details.extract(llm, "Sample Skyline", hits)
    got = {f.field: (f.value, f.domain) for f in facts}
    assert got == {"Towers": ("6", "site1.example"), "Floors": ("G+40", "site1.example"),
                   "Units": ("1,450", "site1.example"), "Possession": ("December 2028", "site2.example"),
                   "RERA number": ("P02400010402", "site2.example")}
    # 15 acres is not on page 1, the developer is not on page 2, "Height" is not a field, a second "Units" is ignored
    assert "[3]" not in llm.prompt and "99 floors" not in llm.prompt
    assert details.extract(llm, "Sample Skyline", hits) == facts and llm.calls == 1  # remembered


def test_details_need_pages_that_name_the_project_and_survive_a_bad_answer():
    llm = FakeLLM("not json at all")
    assert details.extract(llm, "Sample Skyline", [hit(1, "x", matches=False)]) == [] and llm.calls == 0
    assert details.extract(llm, "Sample Skyline Two", [hit(1, "Sample Skyline Two, 3 towers")]) == []


# ---------- the plan search for a project being built ----------
def test_a_project_being_built_is_searched_for_its_plans_rera_and_progress(monkeypatch):
    from hcl.sources import plans

    topics = dict(plans.queries("Sample Skyline", None, building=True))
    assert "TG-RERA" in topics["Approvals"] and "progress possession" in topics["Construction and developer"]
    assert "built-up area" in dict(plans.queries("Sample Tech Park", None))["Construction and developer"]

    def fake_one(query, topic):
        hits = [PlanHit("Kokapet property rates", "https://news.example/rates", "news.example", "rates", "News", topic,
                        text="Rates in Kokapet rose."),
                PlanHit("Sample Skyline master plan", f"https://portal.example/sample-skyline-{len(topic)}",
                        "portal.example", "Sample Skyline by Sample Builders", "Property portal", topic,
                        text="Sample Skyline by Sample Builders, 6 towers.")]
        images = [("https://img.example/photo.jpg", "Night view of a city"),
                  ("https://img.example/sample-skyline-master-plan.jpg", "Sample Skyline master plan"),
                  ("https://img.example/floor-plan.jpg", "Floor plan of a 3BHK")]
        return hits, images

    monkeypatch.setattr(plans, "_one", fake_one)
    r = plans.search.fresh("Sample Skyline", None, True)
    d = r.data
    assert r.status == "ok" and d.building and d.hits[0].matches and not d.hits[-1].matches
    assert d.images[0][0].endswith("sample-skyline-master-plan.jpg") and d.images[1][0].endswith("floor-plan.jpg")
    assert d.matched_images == 1 and d.hits[0].text.startswith("Sample Skyline by")


# ---------- 3D model and the satellite slider ----------
def test_the_3d_model_raises_buildings_to_their_mapped_height_or_floors():
    from hcl import model3d
    from hcl.sources import building
    from tests.test_siteplan import LAT as SLAT, LON as SLON, body

    assert model3d.height({"height": "45 m"}) == (45.0, "45 m, as mapped")
    assert model3d.height({"building:levels": "14"})[0] == 14 * model3d.FLOOR_M
    assert model3d.height({"height": "tall", "building:levels": "x"})[1].startswith("no height")
    data = building.parse(body(), SLAT, SLON)
    rows, roads = model3d.rows(data)
    by_name = {r["name"]: r for r in rows}
    assert by_name["Tower 2.3"]["color"] == model3d.GREEN and by_name["Tower 2.3"]["state"] == "Selected"
    assert by_name["Tower 3"]["height"] == 20 * model3d.FLOOR_M and len(roads) == 2
    deck = model3d.deck(data, SLAT, SLON)
    assert len(deck.layers) == 3 and deck.initial_view_state.pitch == 52


def test_the_satellite_slider_embeds_both_pictures():
    import base64

    from hcl.present import compare_html

    page = compare_html(b"before-bytes", b"after-bytes", "3 Dec 2025", "1 Dec 2026")
    assert base64.b64encode(b"before-bytes").decode() in page and base64.b64encode(b"after-bytes").decode() in page
    assert 'type="range"' in page and "3 Dec 2025" in page and "<script>" in page
