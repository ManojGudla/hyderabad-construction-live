"""Offline tests for the any-location search box."""

import pytest

from hcl import locate as L
from hcl.http import SourceError


@pytest.mark.parametrize("text, swapped", [
    ("17.4486, 78.3908", False), ("17.4486,78.3908", False), ("17.4486 78.3908", False),
    ("78.3908, 17.4486", True), ("lat 17.4486 lng 78.3908", False), ("Latitude: 17.4486, Longitude: 78.3908", False),
    ("17.4486° N, 78.3908° E", False), ("N 17.4486, E 78.3908", False), ("78.3908E 17.4486N", True),
])
def test_decimal_coordinates_in_many_formats(text, swapped):
    lat, lon, sw = L.parse_coordinates(text)
    assert (round(lat, 4), round(lon, 4), sw) == (17.4486, 78.3908, swapped)


@pytest.mark.parametrize("text", ["17°26'55.0\"N 78°23'27.0\"E", "17°26′55″N 78°23′27″E", "17 26.917 N 78 23.450 E"])
def test_degrees_minutes_seconds(text):
    lat, lon, _ = L.parse_coordinates(text)
    assert abs(lat - 17.4486) < 0.0002 and abs(lon - 78.3908) < 0.0002


@pytest.mark.parametrize("text", ["500034 12", "36 12", "Road No 12, Banjara Hills", "Plot 45", ""])
def test_things_that_are_not_coordinates(text):
    assert L.parse_coordinates(text) is None


def test_plus_codes_decode_and_recover():
    lat, lon, h, w = L.olc_decode("849VCWC8+R9")  # Google's example code
    assert abs(lat - 37.42206) < 1e-4 and abs(lon + 122.08406) < 1e-4 and h == w == 0.000125
    full = L.olc_encode(17.4486, 78.3908)
    assert full.startswith("7J9W") and full[8] == "+"
    lat2, lon2, _, _ = L.olc_recover(full[4:], *L.config.CENTER)  # the short form in a Google address
    assert abs(lat2 - 17.4486) < 2e-4 and abs(lon2 - 78.3908) < 2e-4
    assert L.find_plus_code("C9XR+C8 Hyderabad, Telangana 500081") == "C9XR+C8"
    assert L.find_plus_code("Flat 12+, Road 4") is None


def test_find_reads_coordinates_plus_codes_and_links_without_a_lookup(monkeypatch):
    monkeypatch.setattr(L, "geocode_text", lambda q: pytest.fail("should not geocode"))
    r = L.find("17.4486, 78.3908")
    assert r.hits[0].exact and r.hits[0].kind == "coordinates"
    full = L.olc_encode(17.4486, 78.3908)
    r = L.find(f"{full[4:]} Kondapur, Hyderabad, Telangana 500084")
    assert r.hits[0].kind == "plus code" and abs(r.hits[0].lat - 17.4486) < 2e-4 and "14 m x 13 m" in r.hits[0].precision
    url = ("https://www.google.com/maps/place/Cyber+Towers/@17.4504,78.3810,17z/data=!3m1!4b1!4m6!3m5"
           "!1s0x0:0x0!8m2!3d17.4508!4d78.3814")
    r = L.find(url)
    assert (r.hits[0].lat, r.hits[0].lon, r.hits[0].kind) == (17.4508, 78.3814, "Google Maps link")
    assert "outside the Hyderabad area" in L.find("12.9716, 77.5946").error  # Bengaluru
    assert "Only Google Maps links" in L.find("https://example.com/map?ll=17.4,78.4").error


def test_short_links_are_followed_only_to_google(monkeypatch):
    class Resp:
        def __init__(self, status, location=None):
            self.status_code, self.headers = status, ({"Location": location} if location else {})

    hops = {"https://maps.app.goo.gl/abc": Resp(302, "https://www.google.com/maps/place/x/@17.44,78.39,17z"),
            "https://maps.app.goo.gl/evil": Resp(302, "https://evil.example/maps")}
    monkeypatch.setattr(L, "request", lambda method, url, **kw: hops[url])
    assert L.find("https://maps.app.goo.gl/abc").hits[0].lat == 17.44
    assert "no position" in L.find("https://maps.app.goo.gl/evil").error


def test_addresses_fall_back_step_by_step_and_say_so(monkeypatch):
    calls = []

    def fake_nominatim(query, postcode=False):
        calls.append(query)
        if query.startswith("Road No 12, Banjara Hills"):
            return [L.Located(17.4152, 78.4381, "Road Number 12, Banjara Hills", "street",
                              "Street level, a point on the road rather than a building", "OpenStreetMap Nominatim")]
        return []

    monkeypatch.setattr(L, "nominatim", fake_nominatim)
    monkeypatch.setattr(L, "photon", lambda q: [])
    r = L.find("Flat 302, Plot No 45, Road No 12, Banjara Hills, Hyderabad, Telangana 500034")
    assert r.hits[0].kind == "street" and "house, flat or plot number" in r.note
    assert calls[0].startswith("Flat 302") and calls[1] == "Road No 12, Banjara Hills, Hyderabad"


def test_pin_code_is_the_last_step(monkeypatch):
    monkeypatch.setattr(L, "nominatim", lambda q, postcode=False: [
        L.Located(17.43, 78.41, "500033", "PIN code", "PIN code level, the centre of the postcode area rather than a "
                  "building", "OpenStreetMap Nominatim")] if postcode else [])
    monkeypatch.setattr(L, "photon", lambda q: [])
    r = L.find("8-2-293/82/A/1, Road No. 36, Jubilee Hills, Hyderabad, Telangana 500033")
    assert r.hits[0].kind == "PIN code" and "PIN code 500033" in r.note


def test_unavailable_and_not_found(monkeypatch):
    def down(*a, **k):
        raise SourceError("Could not reach nominatim.openstreetmap.org (ConnectionError).")

    monkeypatch.setattr(L, "nominatim", down)
    monkeypatch.setattr(L, "photon", down)
    assert "unavailable right now" in L.find("Inorbit Mall").error
    monkeypatch.setattr(L, "nominatim", lambda q, postcode=False: [])
    monkeypatch.setattr(L, "photon", lambda q: [])
    assert "Nothing called" in L.find("Qwertyuiop Nagar").error


def test_results_outside_hyderabad_are_dropped_and_ranked(monkeypatch):
    monkeypatch.setattr(L, "nominatim", lambda q, postcode=False: [
        L.Located(12.97, 77.59, "Far away", "place", "Place match, at its mapped position", "OpenStreetMap Nominatim"),
        L.Located(17.44, 78.38, "A street", "street", "Street level", "OpenStreetMap Nominatim")])
    monkeypatch.setattr(L, "photon", lambda q: [
        L.Located(17.45, 78.39, "Cyber Towers", "place", "Place match, at its mapped position", "Photon (OpenStreetMap)"),
        L.Located(17.44001, 78.38001, "Same street", "street", "Street level", "Photon (OpenStreetMap)")])
    r = L.find("Cyber Towers")
    assert [h.label for h in r.hits] == ["Cyber Towers", "A street"]
