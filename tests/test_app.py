"""The whole page, run by Streamlit's own test runner with every live source replaced by sample answers: the landing
page and a clicked spot must draw without a single error, before and after the answers arrive."""

import hashlib
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def sample_app(monkeypatch):
    import hcl
    from hcl import layers, live
    from hcl.http import now_iso
    from hcl.models import (Article, Layer, News, OsmSite, OsmSpot, Place, PlanHit, PlanSearch, RoadIncident,
                            Roadworks, SourceResult)
    from hcl.sources import building, meta
    from tests.test_siteplan import LAT, LON, body

    # keep these patches: the app reloads hcl only when its code changes
    digest = hashlib.sha1()
    for f in sorted((ROOT / "hcl").rglob("*.py")):
        digest.update(f.read_bytes())
    hcl.CODE_VERSION = digest.hexdigest()

    t = now_iso()
    results = {
        "place": SourceResult("ok", meta.PLACE, t, data=Place("Kokapet, Hyderabad", "Kokapet", None, "Hyderabad", None,
                                                              "500075")),
        "osm": SourceResult("ok", meta.OSM, t, data=OsmSpot([OsmSite(
            "way/9", "site", "Construction site", "Sample Skyline", [("Developer", "Sample Builders")], 0, True,
            LAT, LON, t, "https://www.openstreetmap.org/way/9")], [], 500, False)),
        "building": SourceResult("ok", meta.BUILDING, t, data=building.parse(body(), LAT, LON)),
        "roadworks": SourceResult("ok", meta.ROADWORKS, t, data=Roadworks([RoadIncident(
            "r1", "roadWorks", "Road works", "Works on the service road", None, None, ["ORR"], t, None, 120.0, None,
            None, "present", None, t, [(LON, LAT), (LON + 0.001, LAT)], 220)], 1500, "orbis")),
        "satellite": SourceResult("not_configured", meta.SATELLITE, t, message="Add Copernicus keys."),
        "rera": SourceResult("empty", meta.RERA, t, message="Your list is empty."),
        "news": SourceResult("ok", meta.NEWS, t, data=News("Kokapet", "q", [Article("Story", "https://e.example/s",
                                                                                     "e.example", t)])),
        "web": SourceResult("empty", meta.WEB, t, message="Nothing found."),
        "plans": SourceResult("ok", meta.PLANS, t, data=PlanSearch("Sample Skyline", [PlanHit(
            "Sample Skyline master plan", "https://portal.example/sample-skyline", "portal.example",
            "Sample Skyline, RERA P02400010402", "Property portal", "Site and master plans",
            text="Sample Skyline by Sample Builders, 6 towers, RERA P02400010402.", matches=True)],
            [("https://img.example/sample-skyline-plan.jpg", "Sample Skyline master plan")], ["q"], True,
            building=True, matched_images=1)),
    }
    monkeypatch.setattr(live, "fetch_all", lambda lat, lon, on_done=None, fresh=False: dict(results))
    city = SourceResult("ok", meta.OSM, t, data=Layer(0, {"type": "FeatureCollection", "features": []}))
    monkeypatch.setattr(layers, "start", lambda name, refresh_after_s=60: None)
    monkeypatch.setattr(layers, "peek", lambda name: city)
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return LAT, LON


def _run(at):
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    errors = [m.value for m in at.markdown if "couldn't be shown just now" in str(m.value)]
    assert not errors, errors


def test_the_landing_page_draws(sample_app):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    _run(at)
    assert any("Hyderabad Construction Live" in str(m.value) for m in at.markdown)


def test_the_map_has_the_copy_coordinates_menu_and_the_hint_says_so(sample_app, monkeypatch):
    import streamlit_folium
    from streamlit.testing.v1 import AppTest

    maps = []

    def fake_st_folium(fig, **kwargs):
        maps.append(fig.get_root().render())
        return {}

    monkeypatch.setattr(streamlit_folium, "st_folium", fake_st_folium)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    _run(at)
    assert maps and "map.on('contextmenu'" in maps[-1] and "Copy coordinates" in maps[-1]
    assert any("Right-click" in str(m.value) and "copy its coordinates" in str(m.value) for m in at.markdown)


def test_a_clicked_spot_draws_while_loading_and_when_everything_is_in(sample_app):
    from streamlit.testing.v1 import AppTest

    lat, lon = sample_app
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["lat"] = f"{lat:.5f}"
    at.query_params["lon"] = f"{lon:.5f}"
    _run(at)
    time.sleep(0.5)  # the sample answers arrive in the background
    _run(at)
    text = " ".join(str(m.value) for m in at.markdown)
    assert "Sample Skyline" in text and "Construction here" in text and "P02400010402" in text
    assert "All 9 live sources checked" in text


def test_the_ai_brief_and_the_details_read_off_the_web_reach_the_page(sample_app, monkeypatch):
    from streamlit.testing.v1 import AppTest

    import hcl.ai.llm as llm_mod

    class FakeLLM(llm_mod.LLM):
        provider, model = "gemini", "test-model"

        def generate(self, system, prompt, images=None, max_tokens=4096):
            if system.startswith("You read web search passages"):
                return '{"facts": [{"field": "Towers", "value": "6", "passage": 1}]}'
            return "**Headline:** Work here [OSM]\n\n**What the data shows**\n- A site [OSM]"

    fake = FakeLLM()
    monkeypatch.setattr(llm_mod, "get_llm", lambda tier="fast": fake)
    lat, lon = sample_app
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["lat"] = f"{lat:.5f}"
    at.query_params["lon"] = f"{lon:.5f}"
    for _ in range(6):  # the checks, then the brief and the details, finish in the background between runs
        _run(at)
        text = " ".join(str(m.value) for m in at.markdown)
        if "Work here" in text and "portal.example" in text and "Towers" in text:
            break
        time.sleep(0.4)
    assert "Work here" in text and "Towers" in text and "portal.example" in text


def test_a_click_on_road_works_says_so_first_with_every_detail(monkeypatch):
    """The Paradise case: road works on NH44 at the click must be named as the construction there, at the top."""
    import hcl
    from hcl import layers, live
    from tests.test_construction_at_click import incident, results

    digest = hashlib.sha1()
    for f in sorted((ROOT / "hcl").rglob("*.py")):
        digest.update(f.read_bytes())
    hcl.CODE_VERSION = digest.hexdigest()
    from hcl.http import now_iso
    from hcl.models import Layer, SourceResult
    from hcl.sources import meta

    t = now_iso()
    res = results(incident(0))
    res.update({k: SourceResult("empty", m, t, message="Nothing found.") for k, m in
                (("satellite", meta.SATELLITE), ("rera", meta.RERA), ("news", meta.NEWS), ("web", meta.WEB),
                 ("plans", meta.PLANS))})
    monkeypatch.setattr(live, "fetch_all", lambda lat, lon, on_done=None, fresh=False: dict(res))
    city = SourceResult("ok", meta.OSM, t, data=Layer(0, {"type": "FeatureCollection", "features": []}))
    monkeypatch.setattr(layers, "start", lambda name, refresh_after_s=60: None)
    monkeypatch.setattr(layers, "peek", lambda name: city)
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["lat"] = "17.44410"
    at.query_params["lon"] = "78.48700"
    _run(at)
    time.sleep(0.5)
    _run(at)
    text = " ".join(str(m.value) for m in at.markdown)
    assert "Construction here: road works on NH44" in text
    assert "From Paradise Circle (Secunderabad) to Rasoolpura Junction (Begumpet)" in text
    assert "0 m away" not in text.replace("850 m away", "")
    assert any(b.label == "Every detail" for b in at.button)
    assert [t.label for t in at.tabs][:5] == ["Details", "Nearby (1)", "Building", "Satellite", "News"]
    assert "Every construction in Hyderabad" in text
