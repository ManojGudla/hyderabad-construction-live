"""Offline tests for the live web search, the city pulse and the site report."""

from hcl import city
from hcl.ai import brief as ai
from hcl.http import SourceError
from hcl.models import Place, SourceResult, WebHit, WebSearch
from hcl.report import site_report
from hcl.sources import meta, web

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>search</title>
<item><title>HMDA clears layout plan for Kokapet towers - The Hindu</title>
  <link>https://news.google.com/rss/articles/aaa</link><pubDate>Mon, 30 Nov 2026 04:10:00 GMT</pubDate>
  <source url="https://www.thehindu.com">The Hindu</source></item>
<item><title>Kokapet flyover work begins - Telangana Today</title>
  <link>https://news.google.com/rss/articles/bbb</link><pubDate>Tue, 01 Dec 2026 09:00:00 GMT</pubDate>
  <source url="https://telanganatoday.com">Telangana Today</source></item>
<item><title>No link here</title></item>
</channel></rss>"""


def test_web_queries_quote_the_place_and_add_the_area():
    plan = web.feeds('Kokapet "East"', "Gandipet")
    topics = [t for t, _q, _d in plan]
    assert topics == ["Nearby", "Approvals and plans", "Construction", "Public works"]
    assert plan[1][1].startswith('"Kokapet East" Hyderabad (')
    assert '"site plan"' in plan[1][1] and "RERA" in plan[1][1]
    assert [t for t, _q, _d in web.feeds("Kokapet", "kokapet")][0] == "Approvals and plans"  # same name: no Nearby
    assert "when%3A90d" in web.feed_url("x", 90) and "ceid=IN%3Aen" in web.feed_url("x", None)


def test_web_feed_parsing_cleans_titles_and_dates():
    hits = web.parse_feed(RSS, "Approvals and plans")
    assert [h.title for h in hits] == ["HMDA clears layout plan for Kokapet towers", "Kokapet flyover work begins"]
    assert hits[0].source == "The Hindu" and hits[0].published == "2026-11-30T04:10:00Z"
    assert web.parse_feed(b"not xml", "x") == []


def test_web_merge_drops_copies_and_sorts_newest_first():
    a = web.parse_feed(RSS, "Approvals and plans")
    copy = [WebHit("Kokapet flyover work begins", "Other", "https://example.com/copy", "2026-12-01T10:00:00Z", "Public works")]
    merged = web.merge([a, copy])
    assert [h.title for h in merged] == ["Kokapet flyover work begins", "HMDA clears layout plan for Kokapet towers"]


def test_web_search_states(monkeypatch):
    calls = []

    def fake_get(query, days, topic):
        calls.append(days)
        if "Errorpet" in query:
            raise SourceError("Could not reach news.google.com (ConnectionError).")
        if "Quietpet" in query:
            return []
        if days:  # nothing recent, older stories exist
            return []
        return web.parse_feed(RSS, topic)

    monkeypatch.setattr(web, "_get", fake_get)
    err = web.search("Errorpet", None)
    assert err.status == "error" and "Could not reach" in err.message
    quiet = web.search("Quietpet", None)
    assert quiet.status == "empty" and "does not mean nothing is being built" in quiet.message
    old = web.search("Kokapet", "Gandipet")
    assert old.status == "ok" and old.data.widened and len(old.data.hits) == 2
    assert web.search(None).status == "empty"


def _line(lon, lat, category="roadWorks", when="present", frm="", roads=""):
    return {"type": "Feature",
            "properties": {"category": category, "when": when, "from": frm, "to": "", "roads": roads},
            "geometry": {"type": "LineString", "coordinates": [[lon, lat], [lon + 0.001, lat]]}}


def test_city_pulse_counts_and_names_the_busiest_stretches():
    madhapur = [_line(78.391 + i * 0.001, 17.448, frm="Hitec City Road (Madhapur)", roads="ORR") for i in range(4)]
    madhapur.append(_line(78.392, 17.449, category="roadClosed", frm="Road No 36 (Madhapur)"))
    uppal = [_line(78.559, 17.401 + i * 0.001, category="laneClosed", when="future", frm="Warangal Highway")
             for i in range(2)]
    lone = [_line(78.300, 17.250)]
    p = city.pulse({"type": "FeatureCollection", "features": madhapur + uppal + lone})
    assert (p.works_now, p.closures_now, p.planned, p.total) == (5, 1, 2, 8)
    assert [h.label for h in p.hotspots] == ["Madhapur", "Warangal Highway"]
    first = p.hotspots[0]
    assert (first.total, first.closures, first.planned) == (5, 1, 0) and first.roads == ["ORR"]
    assert p.hotspots[1].planned == 2
    assert city.pulse(None).hotspots == [] and city.pulse({"features": []}).total == 0


def test_brief_facts_include_the_web_search_with_its_own_tag():
    data = WebSearch("Kokapet", "Gandipet", web.parse_feed(RSS, "Approvals and plans"), [("Approvals and plans", "q")])
    res = {"web": SourceResult("ok", meta.WEB, "2026-12-03T08:00:00Z", data=data)}
    facts = ai.build_facts(17.39, 78.33, res)
    src = facts["sources"][0]
    assert src["tag"] == "Web" and src["items"][0]["publisher"] == "The Hindu"
    g = ai.grounding_check("**What the data shows**\n- HMDA cleared a layout plan, per a news report [Web]\n", facts)
    assert g.untagged_points == 0 and "Web" in g.tags_used


def test_site_report_lists_every_section_and_the_portals():
    data = WebSearch("Kokapet", None, web.parse_feed(RSS, "Construction"), [("Construction", "q")])
    results = {
        "place": SourceResult("ok", meta.PLACE, "2026-12-03T08:00:00Z",
                              data=Place("Kokapet, Gandipet, Rangareddy, Telangana", "Kokapet", "Gandipet", None,
                                         "Rangareddy", "500075")),
        "roadworks": SourceResult("empty", meta.ROADWORKS, "2026-12-03T08:00:00Z",
                                  message="TomTom reports no road works or closures within 1.5 km right now."),
        "web": SourceResult("ok", meta.WEB, "2026-12-03T08:00:00Z", data=data),
    }
    text = site_report(17.39512, 78.33021, results, {"error": "Gemini is busy right now (503)."}, None)
    assert text.startswith("# Site report: Kokapet, Hyderabad")
    assert "Not written: Gemini is busy right now (503)." in text
    assert "TomTom reports no road works" in text
    assert "HMDA clears layout plan for Kokapet towers. The Hindu, 30 Nov 2026." in text
    assert "https://rerait.telangana.gov.in/SearchList/Search" in text
    assert "lat=17.39512&lon=78.33021" in text and "Not checked." in text  # sources that were never asked


def test_news_falls_back_to_google_news_when_gdelt_fails(monkeypatch):
    from hcl.sources import news

    def gdelt_down(*a, **k):
        raise SourceError("GDELT asked to slow down. Try again in a few seconds.")

    monkeypatch.setattr(news, "request", gdelt_down)
    monkeypatch.setattr(web, "_get", lambda q, d, topic: web.parse_feed(RSS, topic))
    r = news.for_place.fresh("Backuppet")
    assert r.status == "ok" and r.meta is meta.NEWS_BACKUP and r.data.articles[0].domain == "Telangana Today"

    def google_down(*a, **k):
        raise SourceError("Google News returned 503.")

    monkeypatch.setattr(web, "_get", google_down)
    r = news.for_place.fresh("Backuppet")
    assert r.status == "error" and "also failed" in r.message
