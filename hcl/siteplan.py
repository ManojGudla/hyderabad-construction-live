"""A site plan sheet drawn from GIS data: the clicked building, its campus, the buildings, roads, parking,
entrances and gates around it, with labels, a scale bar, a north arrow and a title block.

Two styles: over Esri World Imagery (the aerial photo), or as a blueprint (white lines on blue). It is a drawing
of what is mapped in OpenStreetMap, and the title block says so: it is not an approved plan.

The sheet is drawn in Web Mercator (EPSG:3857), the projection the aerial photo is served in, so the drawn
outlines sit exactly on the photo and shapes keep their true proportions."""

from __future__ import annotations

import io
import math
import time
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFont

from hcl.ai.brief import ist
from hcl.cache import ttl_cache
from hcl.geo import distance_to_line_m, point_in_ring
from hcl.http import SourceError, request
from hcl.models import Building, Footprint

W, H = 1400, 1000  # the map part of the sheet, in pixels (7:5)
STRIP = 176  # the title strip under the map, like the title block of a drawing sheet
MIN_SPAN_M = 240  # the smallest area a sheet shows, in metres
CAMPUS_MAX_M2 = 300_000  # campuses up to this size are drawn whole; bigger ones are drawn around the building
MARGIN = 1.45
R = 6378137.0  # Web Mercator sphere radius
LEVEL19_M_PX = 0.29858214  # Esri World Imagery's finest level here (zoom 19), Web Mercator metres per pixel
ESRI_EXPORT = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"

BLUE = (22, 72, 128)
GRID = (255, 255, 255, 34)
LINE_W = (255, 255, 255, 235)
GREEN_FILL = (46, 157, 91, 110)
GREEN_LINE = (60, 230, 150, 255)
ROAD_SAT = (255, 214, 79, 230)
ROAD_BP = (255, 255, 255, 150)
RED = (226, 59, 48, 255)
ORANGE = (245, 158, 11, 255)
PARK_BLUE = (37, 99, 235, 255)
WHITE = (255, 255, 255, 255)


def _font(size: int):
    return ImageFont.load_default(size=size)  # Pillow 10.1+: a scalable font with the © and ² signs


def merc(lon: float, lat: float) -> tuple[float, float]:
    """(lon, lat) in degrees to Web Mercator metres."""
    lat = max(min(lat, 85.0), -85.0)
    return R * math.radians(lon), R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def lat_of(y: float) -> float:
    return math.degrees(2 * math.atan(math.exp(y / R)) - math.pi / 2)


def focus(data: Building) -> Footprint | None:
    """What the sheet is centred on: the whole campus when it is small enough to read, else the building."""
    if data.complex is not None and (data.building is None or data.complex.area_m2 <= CAMPUS_MAX_M2):
        return data.complex
    return data.building


def extent(data: Building, lat: float, lon: float) -> tuple[float, float, float, float]:
    """(min x, min y, max x, max y) in Web Mercator metres, with a margin, exactly 7:5 like the sheet."""
    k = 1 / math.cos(math.radians(lat))  # Web Mercator metres per real metre at this latitude
    fp = focus(data)
    if fp is not None:
        pts = [merc(x, y) for x, y in fp.ring]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        span_x = max((max(xs) - min(xs)) * MARGIN, MIN_SPAN_M * k)
        span_y = max((max(ys) - min(ys)) * MARGIN, MIN_SPAN_M * k)
    else:
        cx, cy = merc(lon, lat)
        span_x = span_y = MIN_SPAN_M * k
    if span_x / span_y < W / H:
        span_x = span_y * W / H
    else:
        span_y = span_x * H / W
    return cx - span_x / 2, cy - span_y / 2, cx + span_x / 2, cy + span_y / 2


def request_size(bbox: tuple[float, float, float, float]) -> tuple[int, int]:
    """Pixels to ask Esri for: no finer than its zoom 19 imagery (finer would show 'no data' tiles), still 7:5."""
    span = bbox[2] - bbox[0]
    unit = max(1, min(W // 7, int(span / LEVEL19_M_PX / 7)))
    return unit * 7, unit * 5


_failed: dict[tuple, float] = {}  # bbox -> when the photo last failed, so a failure isn't retried on every rerun
RETRY_AFTER_S = 120


@ttl_cache(24 * 3600, keep=lambda r: bool(r))
def esri_image(bbox: tuple[float, float, float, float]) -> bytes | None:
    """The aerial photo for the sheet, from Esri World Imagery's export service, in Web Mercator."""
    if time.time() - _failed.get(bbox, 0) < RETRY_AFTER_S:
        return None
    w, h = request_size(bbox)
    minx, miny, maxx, maxy = bbox
    url = (f"{ESRI_EXPORT}?bbox={minx:.2f},{miny:.2f},{maxx:.2f},{maxy:.2f}&bboxSR=3857&imageSR=3857"
           f"&size={w},{h}&format=jpg&f=image")
    try:
        r = request("GET", url, timeout=12)
        ok = r.status_code == 200 and r.headers.get("Content-Type", "").startswith("image")
        if ok:
            Image.open(io.BytesIO(r.content)).verify()
    except SourceError:
        ok = False
    except Exception:  # noqa: BLE001 - the answer was not a picture
        ok = False
    if not ok:
        _failed[bbox] = time.time()
        return None
    return r.content


def _dashed(d: ImageDraw.ImageDraw, pts, fill, width, dash=14, gap=9) -> None:
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        length = math.hypot(x2 - x1, y2 - y1)
        if length == 0:
            continue
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        pos = 0.0
        while pos < length:
            end = min(pos + dash, length)
            d.line([(x1 + ux * pos, y1 + uy * pos), (x1 + ux * end, y1 + uy * end)], fill=fill, width=width)
            pos += dash + gap


def _clip(a, b, x0, y0, x1, y1):
    """The part of segment a-b inside the box (Liang-Barsky), or None."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return None
            t0 = max(t0, t)
        else:
            if t < t0:
                return None
            t1 = min(t1, t)
    return (ax + t0 * dx, ay + t0 * dy), (ax + t1 * dx, ay + t1 * dy)


def _overlaps(r, boxes) -> bool:
    return any(r[0] < b[2] and b[0] < r[2] and r[1] < b[3] and b[1] < r[3] for b in boxes)


def draw(data: Building, lat: float, lon: float, style: str = "satellite", base: bytes | None = None,
         title: str | None = None, made: str | None = None, fmt: str = "png") -> bytes:
    """The sheet as PNG bytes, or JPEG with fmt="jpeg" (a photo-based sheet is about a tenth of the size as JPEG,
    so it reaches a phone much faster). style "satellite" needs the aerial photo in base; without it, a blueprint."""
    minx, miny, maxx, maxy = extent(data, lat, lon)
    metres_per_px = (maxx - minx) / W * math.cos(math.radians(lat_of((miny + maxy) / 2)))

    def px(p):
        x, y = merc(p[0], p[1])
        return (x - minx) / (maxx - minx) * W, (maxy - y) / (maxy - miny) * H

    satellite = style == "satellite" and base is not None
    if satellite:
        img = Image.open(io.BytesIO(base)).convert("RGBA").resize((W, H), Image.LANCZOS)
        img = Image.alpha_composite(img, Image.new("RGBA", (W, H), (0, 0, 0, 46)))
    else:
        img = Image.new("RGBA", (W, H), BLUE + (255,))
    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    halo = (0, 0, 0, 255) if satellite else BLUE + (255,)
    f_small, f_label, f_main, f_title = _font(19), _font(21), _font(25), _font(31)

    if not satellite:  # blueprint grid every 50 m
        step = 50 / metres_per_px
        x = 0.0
        while x < W:
            d.line([(x, 0), (x, H)], fill=GRID, width=1)
            x += step
        y = 0.0
        while y < H:
            d.line([(0, y), (W, y)], fill=GRID, width=1)
            y += step

    # ---- features
    ctx = data.context
    kinds = {f.kind for f in ctx}
    selected = data.building.osm_id if data.building is not None else None
    for f in ctx:
        if f.kind == "parking":
            d.polygon([px(p) for p in f.coords], fill=(255, 255, 255, 30 if satellite else 18),
                      outline=(255, 255, 255, 130))
    for f in ctx:
        if f.kind == "road":
            major = f.tags.get("highway") in ("motorway", "trunk", "primary", "secondary", "tertiary")
            path = f.tags.get("highway") in ("footway", "path", "pedestrian", "steps", "cycleway")
            d.line([px(p) for p in f.coords], fill=ROAD_SAT if satellite else ROAD_BP,
                   width=6 if major else 2 if path else 3, joint="curve")
    if data.complex is not None:
        _dashed(d, [px(p) for p in data.complex.ring], GREEN_LINE if satellite else WHITE, 4)
    for f in ctx:
        if f.kind == "building" and f.osm_id != selected:
            d.polygon([px(p) for p in f.coords], fill=(255, 255, 255, 34 if satellite else 22), outline=LINE_W)
    if data.building is not None:
        ring = [px(p) for p in data.building.ring]
        d.polygon(ring, fill=GREEN_FILL)
        d.line(ring, fill=GREEN_LINE, width=5, joint="curve")
    markers = []
    for f in ctx:
        if f.kind in ("entrance", "gate"):
            x, y = px(f.coords[0])
            r = 9
            if f.kind == "entrance":
                d.ellipse([x - r, y - r, x + r, y + r], fill=RED, outline=WHITE, width=2)
            else:
                d.rectangle([x - r, y - r, x + r, y + r], fill=ORANGE, outline=WHITE, width=2)
            markers.append((x - r - 2, y - r - 2, x + r + 2, y + r + 2))

    # ---- the legend and north arrow, measured first so labels keep clear of them
    legend: list[tuple[str, tuple, str]] = []
    if data.building is not None:
        legend.append(("Selected building", GREEN_LINE, "fill"))
    if data.complex is not None:
        legend.append(("Campus or site boundary", GREEN_LINE if satellite else WHITE, "dash"))
    if "building" in kinds:
        legend.append(("Other buildings", LINE_W, "box"))
    if "road" in kinds:
        legend.append(("Roads and paths", ROAD_SAT if satellite else ROAD_BP, "line"))
    if "parking" in kinds:
        legend.append(("Parking", PARK_BLUE, "park"))
    if "entrance" in kinds:
        legend.append(("Entrance", RED, "dot"))
    if "gate" in kinds:
        legend.append(("Gate", ORANGE, "square"))
    lx, ly = 28, 28
    legend_w = (max(d.textlength(t, font=f_small) for t, _c, _k in legend) + 62) if legend else 0
    legend_box = (lx - 10, ly - 10, lx + legend_w, ly + 28 * len(legend)) if legend else (0, 0, 0, 0)
    north_box = (W - 92, 16, W - 28, 124)

    # ---- labels, most important first, so they win any overlap
    taken = [legend_box, north_box] + markers
    for f in ctx:  # a parking sign in each car park big enough to hold one
        if f.kind == "parking":
            pts = [px(p) for p in f.coords]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            if max(xs) - min(xs) > 36 and max(ys) - min(ys) > 30:
                cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
                d.rounded_rectangle([cx - 12, cy - 12, cx + 12, cy + 12], 4, fill=PARK_BLUE, outline=WHITE, width=2)
                d.text((cx, cy + 1), "P", font=f_small, fill=WHITE, anchor="mm")
                taken.append((cx - 14, cy - 14, cx + 14, cy + 14))

    def place(text: str, spots, font, fill=WHITE) -> bool:
        l, t, r, b = font.getbbox(text)
        tw, th = r - l, b - t
        for x, y in spots:
            box = (x - tw / 2 - 5, y - th / 2 - 4, x + tw / 2 + 5, y + th / 2 + 4)
            if box[0] < 8 or box[1] < 8 or box[2] > W - 8 or box[3] > H - 8 or _overlaps(box, taken):
                continue
            taken.append(box)
            d.text((x, y), text, font=font, fill=fill, anchor="mm", stroke_width=3, stroke_fill=halo)
            return True
        return False

    def place_along(text: str, segs, font, fill) -> bool:
        """A road name written along the road, upright."""
        l, t, r, b = font.getbbox(text)
        tw, th = r - l, b - t
        for (x1, y1), (x2, y2) in segs:
            length = math.hypot(x2 - x1, y2 - y1)
            if length < tw + 40:
                continue
            angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
            if angle > 90:
                angle -= 180
            elif angle <= -90:
                angle += 180
            stamp = Image.new("RGBA", (int(tw + 16), int(th + 16)), (0, 0, 0, 0))
            ImageDraw.Draw(stamp).text((stamp.width / 2, stamp.height / 2), text, font=font, fill=fill, anchor="mm",
                                       stroke_width=3, stroke_fill=halo)
            stamp = stamp.rotate(-angle, expand=True, resample=Image.BICUBIC)
            for k in (0.5, 0.3, 0.7):
                cx, cy = x1 + (x2 - x1) * k, y1 + (y2 - y1) * k
                box = (cx - stamp.width / 2, cy - stamp.height / 2, cx + stamp.width / 2, cy + stamp.height / 2)
                if box[0] < 8 or box[1] < 8 or box[2] > W - 8 or box[3] > H - 8 or _overlaps(box, taken):
                    continue
                taken.append(box)
                over.alpha_composite(stamp, (int(box[0]), int(box[1])))
                return True
        return False

    def around(pts, text, font):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
        half = d.textlength(text, font=font) / 2
        return [(cx, cy), (cx, min(ys) - 18), (cx, max(ys) + 18), (max(xs) + half + 12, cy),
                (min(xs) - half - 12, cy)]

    if data.building is not None:
        levels = data.building.tags.get("building:levels")
        text = (data.building.name or "Selected building")[:34] + (f" ({levels} floors)" if levels else "")
        place(text, around([px(p) for p in data.building.ring], text, f_main), f_main)
    for f in ctx:
        if f.kind in ("entrance", "gate") and f.name:
            x, y = px(f.coords[0])
            place(f.name[:26], [(x, y - 24), (x, y + 24)], f_small)
    for f in ctx:
        if f.kind == "building" and f.osm_id != selected and (f.name or f.tags.get("building:levels")):
            levels = f.tags.get("building:levels")
            text = (f.name or "Building")[:30] + (f" ({levels} floors)" if levels else "")
            place(text, around([px(p) for p in f.coords], text, f_label), f_label)
    if data.complex is not None and data.complex.name:
        pts = [px(p) for p in data.complex.ring]
        top, cx = min(p[1] for p in pts), sum(p[0] for p in pts) / len(pts)
        place(data.complex.name[:40], [(cx, top + 26), (cx, top - 22)], f_label, GREEN_LINE if satellite else WHITE)
    roads: dict[str, list] = {}
    for f in ctx:
        if f.kind == "road" and f.name:
            pts = [px(p) for p in f.coords]
            for a, b in zip(pts, pts[1:]):
                seg = _clip(a, b, 30, 30, W - 30, H - 30)
                if seg:
                    roads.setdefault(f.name, []).append(seg)
    for road, segs in roads.items():
        segs.sort(key=lambda s: -math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]))
        place_along(road[:34], segs, f_small, (255, 236, 170, 255) if satellite else (255, 255, 255, 230))

    # ---- north arrow
    nx, ny = W - 60, 66
    d.polygon([(nx, ny - 36), (nx - 15, ny + 10), (nx, ny), (nx + 15, ny + 10)], fill=(255, 255, 255, 240),
              outline=(0, 0, 0, 200))
    d.text((nx, ny + 32), "N", font=f_label, fill=WHITE, anchor="mm", stroke_width=3, stroke_fill=halo)

    # ---- legend: only what is on the sheet
    if legend:
        d.rectangle(legend_box, fill=(0, 0, 0, 150))
        for i, (text, colour, kind) in enumerate(legend):
            y = ly + 28 * i + 10
            if kind == "fill":
                d.rectangle([lx, y - 8, lx + 26, y + 8], fill=GREEN_FILL, outline=colour, width=3)
            elif kind == "dash":
                _dashed(d, [(lx, y), (lx + 26, y)], colour, 3, dash=7, gap=4)
            elif kind == "box":
                d.rectangle([lx, y - 8, lx + 26, y + 8], fill=(255, 255, 255, 30), outline=colour, width=2)
            elif kind == "line":
                d.line([(lx, y), (lx + 26, y)], fill=colour, width=5)
            elif kind == "dot":
                d.ellipse([lx + 5, y - 8, lx + 21, y + 8], fill=colour, outline=WHITE, width=2)
            elif kind == "park":
                d.rounded_rectangle([lx + 3, y - 10, lx + 23, y + 10], 4, fill=colour, outline=WHITE, width=2)
                d.text((lx + 13, y + 1), "P", font=_font(15), fill=WHITE, anchor="mm")
            else:
                d.rectangle([lx + 5, y - 8, lx + 21, y + 8], fill=colour, outline=WHITE, width=2)
            d.text((lx + 40, y), text, font=f_small, fill=WHITE, anchor="lm")

    # ---- the title strip under the map: what it is, where, when, the scale and the credits
    sheet = Image.new("RGB", (W, H + STRIP), (16, 24, 20) if satellite else (13, 46, 84))
    sheet.paste(Image.alpha_composite(img, over).convert("RGB"), (0, 0))
    s = ImageDraw.Draw(sheet)
    s.line([(0, H), (W, H)], fill=(255, 255, 255), width=2)
    fp = data.building or data.complex
    name = title or (fp.name if fp and fp.name else "Selected spot")
    made = made or ist(datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"))
    lines = ["Drawn from OpenStreetMap" + (" over Esri World Imagery" if satellite else "")
             + ": what is mapped, not an approved plan."]
    if data.building is not None:
        b = data.building
        lines.append(f"Selected building: {b.area_m2:,.0f} sq m ({b.area_m2 * 10.7639:,.0f} sq ft) footprint, "
                     f"{b.perimeter_m:,.0f} m around.")
    lines.append(f"Made {made}. Centre {lat_of((miny + maxy) / 2):.5f}, {math.degrees((minx + maxx) / 2 / R):.5f}.")
    lines.append("© OpenStreetMap contributors (ODbL)" + ("; imagery © Esri, Maxar, Earthstar Geographics."
                                                         if satellite else "."))
    s.text((28, H + 16), ("Site plan sheet: " + name)[:60], font=f_title, fill=(255, 255, 255))
    for i, text in enumerate(lines):
        s.text((28, H + 62 + 26 * i), text, font=f_small, fill=(222, 230, 226))

    metres = 10
    for metres in (500, 200, 100, 50, 20, 10):
        if metres / metres_per_px < W * 0.18:
            break
    bar = metres / metres_per_px
    sx, sy = W - 40 - bar, H + 104
    s.line([(sx, sy), (sx + bar, sy)], fill=(255, 255, 255), width=4)
    for x, wd in ((sx, 3), (sx + bar / 2, 2), (sx + bar, 3)):
        s.line([(x, sy - 9), (x, sy + 9)], fill=(255, 255, 255), width=wd)
    s.text((sx + bar / 2, sy - 26), f"{metres} m", font=f_label, fill=(255, 255, 255), anchor="mm")
    s.text((sx + bar / 2, sy + 30), "Scale", font=f_small, fill=(190, 200, 196), anchor="mm")

    out = io.BytesIO()
    if fmt == "jpeg":
        sheet.save(out, "JPEG", quality=86, optimize=True, progressive=True)
    else:
        sheet.save(out, "PNG", compress_level=6)
    return out.getvalue()


def access_points(data: Building) -> list[tuple[str, str | None, float, float, int | None, str]]:
    """(kind, name or ref, lat, lon, metres from the selected building, OSM id) for entrances and gates."""
    out = []
    for f in data.context:
        if f.kind not in ("entrance", "gate"):
            continue
        lon, lat = f.coords[0]
        dist = None
        if data.building is not None:
            ring = data.building.ring
            dist = 0 if point_in_ring(lat, lon, ring) else round(distance_to_line_m(lat, lon, ring))
        value = f.tags.get("entrance", "yes") if f.kind == "entrance" else f.tags.get("barrier", "gate")
        kind = "Entrance" if f.kind == "entrance" else "Gate"
        if value not in ("yes", "gate"):
            kind += f" ({value.replace('_', ' ')})"
        out.append((kind, f.name, lat, lon, dist, f.osm_id))
    out.sort(key=lambda a: (a[4] is None, a[4] or 0))
    return out
