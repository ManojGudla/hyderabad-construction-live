"""Offline tests for the site plan sheet: what is read from OpenStreetMap, how the sheet is framed and drawn,
and the access points list."""

import io
import math

from PIL import Image

from hcl import siteplan
from hcl.sources import building, osm

LAT, LON = 17.4186, 78.3449  # a made-up point used only in these tests


def _square(cx, cy, half, way_id, tags):
    ring = [(cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half),
            (cx - half, cy - half)]
    return {"type": "way", "id": way_id, "tags": tags, "geometry": [{"lat": y, "lon": x} for x, y in ring]}


def body():
    tower = _square(LON, LAT, 0.0003, 1, {"building": "office", "name": "Tower 2.3", "building:levels": "14"})
    return {"elements": [
        {"type": "area", "id": 3600000001, "tags": {"name": "Some Mandal", "admin_level": "6"}},
        tower,
        _square(LON + 0.0012, LAT, 0.0003, 2, {"building": "office", "name": "Tower 3", "building:levels": "20"}),
        _square(LON - 0.0012, LAT + 0.0006, 0.0002, 3, {"building": "yes"}),
        _square(LON, LAT, 0.0025, 4, {"landuse": "commercial", "name": "Sample Tech Park"}),
        _square(LON + 0.0005, LAT - 0.0012, 0.0002, 5, {"amenity": "parking", "parking": "surface"}),
        {"type": "way", "id": 6, "tags": {"highway": "secondary", "name": "Sample Main Road"},
         "geometry": [{"lat": LAT - 0.002, "lon": LON - 0.003}, {"lat": LAT - 0.002, "lon": LON + 0.003}]},
        {"type": "way", "id": 7, "tags": {"highway": "service"},
         "geometry": [{"lat": LAT - 0.002, "lon": LON}, {"lat": LAT - 0.0003, "lon": LON}]},
        {"type": "node", "id": 8, "lat": LAT - 0.0003, "lon": LON, "tags": {"entrance": "main", "name": "Lobby"}},
        {"type": "node", "id": 9, "lat": LAT - 0.0019, "lon": LON, "tags": {"barrier": "lift_gate", "ref": "Gate 2"}},
        {"type": "node", "id": 10, "lat": LAT + 0.001, "lon": LON, "tags": {"barrier": "bollard"}},
        tower,  # the same building again, as Overpass sends it in two parts of the answer
    ]}


def jpeg(w, h):
    out = io.BytesIO()
    Image.new("RGB", (w, h), (90, 110, 80)).save(out, "JPEG")
    return out.getvalue()


def test_context_reads_buildings_roads_parking_entrances_and_gates_once():
    data = building.parse(body(), LAT, LON)
    kinds = sorted(f.kind for f in data.context)
    assert kinds == ["building", "building", "building", "entrance", "gate", "parking", "road", "road"]
    gate = next(f for f in data.context if f.kind == "gate")
    assert gate.name == "Gate 2" and gate.coords == [(LON, LAT - 0.0019)] and gate.osm_id == "node/9"
    road = next(f for f in data.context if f.name == "Sample Main Road")
    assert len(road.coords) == 2 and road.tags["highway"] == "secondary"
    assert data.building.name == "Tower 2.3" and data.complex.name == "Sample Tech Park"


def test_the_sheet_frames_the_campus_at_seven_by_five():
    data = building.parse(body(), LAT, LON)
    minx, miny, maxx, maxy = siteplan.extent(data, LAT, LON)
    assert abs((maxx - minx) / (maxy - miny) - 1.4) < 1e-9
    for lon, lat in data.complex.ring:  # the whole campus is on the sheet
        x, y = siteplan.merc(lon, lat)
        assert minx < x < maxx and miny < y < maxy
    assert abs(siteplan.lat_of(siteplan.merc(LON, LAT)[1]) - LAT) < 1e-9

    alone = building.parse({"elements": [body()["elements"][1]]}, LAT, LON)  # a lone small building
    minx, miny, maxx, maxy = siteplan.extent(alone, LAT, LON)
    real_width = (maxx - minx) * math.cos(math.radians(LAT))
    assert abs(real_width - siteplan.MIN_SPAN_M * 1.4) < 1


def test_big_campuses_are_drawn_around_the_building():
    els = body()["elements"]
    els[4] = _square(LON, LAT, 0.004, 4, {"landuse": "commercial", "name": "Big Park"})  # about 0.75 km²
    data = building.parse({"elements": els}, LAT, LON)
    assert data.complex.name == "Big Park" and siteplan.focus(data) is data.building


def test_satellite_requests_never_go_finer_than_zoom_19():
    data = building.parse(body(), LAT, LON)
    bbox = siteplan.extent(data, LAT, LON)
    w, h = siteplan.request_size(bbox)
    assert w * 5 == h * 7 and w <= siteplan.W
    assert (bbox[2] - bbox[0]) / w >= siteplan.LEVEL19_M_PX
    wide = (0, 0, 5000, 5000 / 1.4)
    assert siteplan.request_size(wide) == (siteplan.W, siteplan.H)


def test_both_sheet_styles_draw_a_full_size_picture():
    data = building.parse(body(), LAT, LON)
    for style, base in (("blueprint", None), ("satellite", jpeg(700, 500)), ("satellite", None)):
        png = siteplan.draw(data, LAT, LON, style, base, made="3 Dec 2026, 4:00 pm IST")
        im = Image.open(io.BytesIO(png))
        assert im.format == "PNG" and im.size == (siteplan.W, siteplan.H + siteplan.STRIP)
    blueprint = Image.open(io.BytesIO(siteplan.draw(data, LAT, LON, "blueprint"))).convert("RGB")
    assert blueprint.getpixel((siteplan.W - 300, 300))[2] > 100  # blue paper away from the drawing


def test_a_sheet_is_drawn_even_with_no_building_or_nothing_mapped():
    els = [e for e in body()["elements"] if e.get("tags", {}).get("highway") or e["type"] == "node"]
    data = building.parse({"elements": els}, LAT, LON)
    assert data.building is None and data.complex is None and data.context
    Image.open(io.BytesIO(siteplan.draw(data, LAT, LON, "blueprint"))).verify()
    empty = building.parse({"elements": []}, LAT, LON)
    Image.open(io.BytesIO(siteplan.draw(empty, LAT, LON, "blueprint"))).verify()


def test_access_points_are_listed_nearest_first():
    data = building.parse(body(), LAT, LON)
    aps = siteplan.access_points(data)
    assert [a[0] for a in aps] == ["Entrance (main)", "Gate (lift gate)"]
    lobby, gate = aps
    assert lobby[1] == "Lobby" and lobby[4] == 0 and lobby[5] == "node/8"
    assert gate[1] == "Gate 2" and 170 < gate[4] < 190 and (gate[2], gate[3]) == (LAT - 0.0019, LON)


def test_the_same_construction_site_is_listed_once():
    site = _square(LON, LAT, 0.0003, 11, {"building": "construction", "name": "New Block"})
    spot, _base = osm.parse_spot({"elements": [site, site]}, LAT, LON, 500)
    assert len(spot.sites) == 1 and spot.sites[0].inside


def test_the_aerial_photo_is_asked_for_in_web_mercator_and_failures_wait(monkeypatch):
    asked = []

    class Resp:
        def __init__(self, status, ctype, content):
            self.status_code, self.headers, self.content = status, {"Content-Type": ctype}, content

    data = building.parse(body(), LAT, LON)
    bbox = siteplan.extent(data, LAT, LON)
    monkeypatch.setattr(siteplan, "request", lambda m, url, timeout=None: asked.append(url) or
                        Resp(200, "image/jpeg", jpeg(*siteplan.request_size(bbox))))
    siteplan.esri_image.cache_clear()
    siteplan._failed.clear()
    assert siteplan.esri_image(bbox) and "bboxSR=3857&imageSR=3857" in asked[0] and "f=image" in asked[0]
    w, h = siteplan.request_size(bbox)
    assert f"size={w},{h}" in asked[0]

    other = (bbox[0] + 10, bbox[1], bbox[2] + 10, bbox[3])
    monkeypatch.setattr(siteplan, "request", lambda m, url, timeout=None: asked.append(url) or
                        Resp(200, "text/html", b"<html>error</html>"))
    assert siteplan.esri_image(other) is None and siteplan.esri_image(other) is None
    assert len(asked) == 2  # the failure is not asked again straight away


def test_the_site_report_lists_the_access_points():
    from hcl.models import SourceResult
    from hcl.report import site_report
    from hcl.sources import meta

    res = {"building": SourceResult("ok", meta.BUILDING, "2026-12-03T08:00:00Z", data=building.parse(body(), LAT, LON))}
    text = site_report(LAT, LON, res, None, None)
    assert "- Lobby, entrance (main): 17.418300, 78.344900, on the building. https://www.openstreetmap.org/node/8" in text
    assert "- Gate 2, gate (lift gate): " in text and "not an approved plan" in text
