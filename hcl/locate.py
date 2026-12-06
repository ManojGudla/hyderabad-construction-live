"""Find a spot from anything people paste: coordinates in any common format, a Google plus code, a Google
Maps link (long or short), a place or POI name, or a full address with a house number.

Inputs that carry their own position (coordinates, plus codes, links) are read directly, with no lookup.
Names and addresses go to two free OpenStreetMap geocoders, Nominatim and Photon. Indian addresses often
carry flat, plot and door numbers that OpenStreetMap does not hold, so when the full address finds nothing
the search drops those parts one step at a time, and every result says how precise it is: house number,
place, street, area or PIN code. Nothing is presented as more exact than it is."""

from __future__ import annotations

import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

from hcl import config
from hcl.cache import ttl_cache
from hcl.http import SourceError, json_or_none, request

NOMINATIM = "https://nominatim.openstreetmap.org/search"
PHOTON = "https://photon.komoot.io/api/"


@dataclass
class Located:
    lat: float
    lon: float
    label: str
    kind: str  # coordinates, plus code, Google Maps link, house number, place, street, area, PIN code
    precision: str  # in plain words, shown next to the result
    source: str
    exact: bool = False  # the input itself carried the position
    pick: dict | None = None  # when it is a construction from the city-wide layers: which one (layer and id)


@dataclass
class LocateResult:
    hits: list[Located] = field(default_factory=list)
    note: str | None = None  # e.g. which simpler form of an address finally matched
    error: str | None = None


def inside(lat: float, lon: float) -> bool:
    return config.in_hyderabad(lat, lon)


def _outside(lat: float, lon: float) -> LocateResult:
    return LocateResult(error=f"That point ({lat:.5f}, {lon:.5f}) is outside the Hyderabad area this app covers.")


# ---------------------------------------------------------------- coordinates
_NUM = r"[+-]?\d{1,3}(?:\.\d+)?"
_DMS = re.compile(
    r"(?P<deg>\d{1,3}(?:\.\d+)?)\s*(?:°|deg|\s)\s*"
    r"(?:(?P<min>\d{1,2}(?:\.\d+)?)\s*(?:'|min|\s)\s*)?"
    r"(?:(?P<sec>\d{1,2}(?:\.\d+)?)\s*(?:\"|''|sec)?\s*)?"
    r"(?P<hem>[NSEW])\b",
    re.I,
)
_COORD_WORDS = re.compile(r"\b(?:lat(?:itude)?|lo?ng?(?:itude)?|coordinates?|gps|location|point)\b\s*[:=]?", re.I)


def _norm(text: str) -> str:
    for a, b in (("º", "°"), ("˚", "°"), ("′", "'"), ("’", "'"), ("‘", "'"), ("″", '"'), ("”", '"'), ("“", '"')):
        text = text.replace(a, b)
    return text.strip()


def _order(a: float, b: float) -> tuple[float, float, bool] | None:
    """(lat, lon, swapped). Hyderabad is near 17 N, 78 E, so the order is clear even when people paste lon, lat."""
    if -90 <= a <= 90 and -180 <= b <= 180 and not (abs(a) > 60 and abs(b) <= 60):
        return a, b, False
    if -90 <= b <= 90 and -180 <= a <= 180:
        return b, a, True
    return None


def parse_coordinates(text: str) -> tuple[float, float, bool] | None:
    """Reads '17.4486, 78.3908', '78.3908 17.4486', 'lat 17.4486 lng 78.3908', '17.4486° N, 78.3908° E',
    '17°26'55.0"N 78°23'27.0"E' or '17 26.917 N 78 23.450 E'. Returns (lat, lon, swapped) or None."""
    s = _norm(text)
    if not s or len(s) > 80:
        return None
    # degrees, minutes, seconds with N/S and E/W
    parts = list(_DMS.finditer(s))
    if len(parts) == 2:
        vals: dict[str, float] = {}
        for m in parts:
            v = float(m["deg"]) + float(m["min"] or 0) / 60 + float(m["sec"] or 0) / 3600
            hem = m["hem"].upper()
            if hem in "SW":
                v = -v
            vals["lat" if hem in "NS" else "lon"] = v
        leftover = _DMS.sub("", s).strip(" ,;/")
        if len(vals) == 2 and not re.search(r"[A-Za-z]{2,}", leftover):
            return vals["lat"], vals["lon"], False
    # two decimal numbers, maybe with labels, degree signs or N/E letters
    plain = _COORD_WORDS.sub(" ", s)
    plain = re.sub(r"°", " ", plain)
    m = re.fullmatch(rf"\s*([NS])?\s*({_NUM})\s*([NSEW])?\s*[,;/\s]\s*([EW])?\s*({_NUM})\s*([NSEW])?\s*", plain, re.I)
    if not m:
        return None
    a, b = float(m[2]), float(m[5])
    hem_a = (m[1] or m[3] or "").upper()
    hem_b = (m[4] or m[6] or "").upper()
    if hem_a in ("S", "W"):
        a = -a
    if hem_b in ("S", "W"):
        b = -b
    if hem_a in ("E", "W") or hem_b in ("N", "S"):  # letters say the first number is the longitude
        return b, a, True
    if "." not in m[2] or "." not in m[5]:
        return None  # "500034 12" or "36 12" are not coordinates
    return _order(a, b)


# ---------------------------------------------------------------- plus codes (Open Location Code)
OLC = "23456789CFGHJMPQRVWX"
_PLUS = re.compile(r"(?<![0-9A-Z])([23456789CFGHJMPQRVWX]{2,8}0*\+[23456789CFGHJMPQRVWX]{0,7})(?![0-9A-Z])", re.I)


def olc_encode(lat: float, lon: float, length: int = 10) -> str:
    """Pair digits only (length up to 10), with the '+' after the eighth digit."""
    lat = min(max(lat, -90.0), 90.0 - 1e-10) + 90.0
    lon = (lon + 180.0) % 360.0
    res, out = 20.0, ""
    for _ in range(length // 2):
        a, b = int(lat // res), int(lon // res)
        out += OLC[a] + OLC[b]
        lat -= a * res
        lon -= b * res
        res /= 20.0
    return out[:8] + "+" + out[8:] if len(out) >= 8 else out


def olc_decode(code: str) -> tuple[float, float, float, float]:
    """(centre lat, centre lon, cell height in degrees, cell width in degrees) of a full code."""
    digits = code.upper().replace("+", "").rstrip("0")
    if len(digits) < 2 or len(digits) % 2 and len(digits) < 10 or any(c not in OLC for c in digits):
        raise ValueError("not a full plus code")
    lat, lon, lat_res, lon_res = -90.0, -180.0, 400.0, 400.0
    for i in range(0, min(len(digits), 10), 2):
        lat_res /= 20.0
        lon_res /= 20.0
        lat += OLC.index(digits[i]) * lat_res
        lon += OLC.index(digits[i + 1]) * lon_res
    for ch in digits[10:15]:  # the grid refinement after ten digits: 5 rows by 4 columns
        lat_res /= 5.0
        lon_res /= 4.0
        row, col = divmod(OLC.index(ch), 4)
        lat += row * lat_res
        lon += col * lon_res
    return lat + lat_res / 2, lon + lon_res / 2, lat_res, lon_res


def olc_recover(short: str, ref_lat: float, ref_lon: float) -> tuple[float, float, float, float]:
    """Completes a short code such as 'C9J4+WF' using a nearby reference point, as Google Maps does."""
    short = short.upper()
    missing = 8 - short.index("+")
    if missing <= 0:
        return olc_decode(short)
    resolution = 20.0 ** (2 - missing / 2)
    half = resolution / 2
    lat, lon, h, w = olc_decode(olc_encode(ref_lat, ref_lon, 10).replace("+", "")[:missing] + short)
    if ref_lat + half < lat and lat - resolution >= -90:
        lat -= resolution
    elif ref_lat - half > lat and lat + resolution <= 90:
        lat += resolution
    if ref_lon + half < lon:
        lon -= resolution
    elif ref_lon - half > lon:
        lon += resolution
    return lat, lon, h, w


def find_plus_code(text: str) -> str | None:
    m = _PLUS.search(text.upper())
    return m.group(1) if m else None


def _cell_size(h_deg: float, w_deg: float, lat: float) -> str:
    h = h_deg * 110_540
    w = w_deg * 111_320 * math.cos(math.radians(lat))
    return f"{h:,.0f} m x {w:,.0f} m" if max(h, w) >= 1 else "under 1 m"


# ---------------------------------------------------------------- Google Maps links
_GOOGLE_HOSTS = re.compile(r"(^|\.)(google\.[a-z.]{2,8}|goo\.gl|g\.co|app\.goo\.gl)$", re.I)
_PIN_3D4D = re.compile(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)")
_AT = re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)")


def find_url(text: str) -> str | None:
    m = re.search(r"https?://\S+", text)
    if m:
        return m.group(0).rstrip(").,;")
    m = re.search(r"\b((?:maps\.app\.goo\.gl|goo\.gl/maps|g\.co/kgs|(?:www\.)?google\.[a-z.]+/maps)\S*)", text, re.I)
    return f"https://{m.group(1)}" if m else None


def is_google(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return bool(_GOOGLE_HOSTS.search(host))


def read_google_url(url: str) -> tuple[tuple[float, float] | None, str | None]:
    """((lat, lon) or None, text to geocode or None) from a full Google Maps URL."""
    u = unquote(url.replace("+", " "))
    m = _PIN_3D4D.search(u)  # the pin of a place page: more exact than the map centre
    if m:
        return (float(m[1]), float(m[2])), None
    qs = parse_qs(urlparse(url).query)
    for key in ("q", "query", "ll", "destination", "daddr", "center", "sll"):
        if qs.get(key):
            val = qs[key][0]
            c = parse_coordinates(val)
            if c:
                return (c[0], c[1]), None
            if key in ("q", "query", "destination", "daddr"):
                return None, val
    path = unquote(urlparse(url).path.replace("+", " "))
    m = re.search(r"/maps/(?:place|search|dir/[^/]*)/([^/@]+)", path)
    if m:
        c = parse_coordinates(m[1])
        if c:
            return (c[0], c[1]), None
    m = _AT.search(u)
    if m:
        return (float(m[1]), float(m[2])), None
    if m := re.search(r"/maps/(?:place|search)/([^/@]+)", path):
        return None, m[1]
    return None, None


@ttl_cache(24 * 3600, keep=lambda r: bool(r))
def resolve_short_link(url: str) -> str | None:
    """Follows a maps.app.goo.gl / goo.gl/maps share link to the full Google Maps URL (Google hosts only)."""
    for _ in range(6):
        if not is_google(url):
            return None
        r = request("GET", url, allow_redirects=False, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        loc = r.headers.get("Location")
        if r.status_code in (301, 302, 303, 307, 308) and loc:
            url = urljoin(url, loc)
            if "/maps" in url and not re.search(r"(goo\.gl|g\.co)/", url):
                return url
            continue
        return url if "/maps" in url else None
    return None


# ---------------------------------------------------------------- names and addresses
_nominatim_lock = threading.Lock()
_nominatim_last = [0.0]


def _polite_wait() -> None:
    """OpenStreetMap's Nominatim allows one request per second per app."""
    with _nominatim_lock:
        wait = 1.05 - (time.time() - _nominatim_last[0])
        if wait > 0:
            time.sleep(wait)
        _nominatim_last[0] = time.time()


def _short(display: str, n: int = 3) -> str:
    parts = [p.strip() for p in display.split(",") if p.strip()]
    return ", ".join(parts[:n])


def _nominatim_kind(h: dict) -> tuple[str, str]:
    cls, typ = h.get("category") or h.get("class") or "", h.get("type") or ""
    addr = h.get("address") or {}
    if typ == "postcode" or h.get("addresstype") == "postcode":
        return "PIN code", "PIN code level, the centre of the postcode area rather than a building"
    if addr.get("house_number") and (cls in ("building", "place") or typ in ("house", "building", "residential")):
        return "house number", "House number match in OpenStreetMap"
    if cls == "highway":
        return "street", "Street level, a point on the road rather than a building"
    if cls in ("place", "boundary") and typ in ("suburb", "neighbourhood", "quarter", "village", "hamlet", "locality",
                                                "city_district", "administrative", "town", "city"):
        return "area", "Area level, the centre of the locality"
    return "place", "Place match, at its mapped position"


@ttl_cache(24 * 3600, keep=lambda r: bool(r))
def nominatim(query: str, postcode: bool = False) -> list[Located]:
    q = f"postalcode={quote(query)}&countrycodes=in" if postcode else f"q={quote(query)}&countrycodes=in"
    _polite_wait()
    r = request("GET", f"{NOMINATIM}?format=jsonv2&{q}&limit=6&addressdetails=1&accept-language=en"
                       f"&viewbox={config.WEST},{config.NORTH},{config.EAST},{config.SOUTH}&bounded=1",
                headers={"User-Agent": config.user_agent(), "Accept": "application/json"}, timeout=8)
    if r.status_code != 200:
        raise SourceError(f"Nominatim search returned {r.status_code}.")
    out: list[Located] = []
    for h in json_or_none(r) or []:
        try:
            lat, lon = float(h["lat"]), float(h["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        kind, precision = _nominatim_kind(h)
        out.append(Located(lat, lon, _short(str(h.get("display_name", ""))) or "Unnamed place", kind, precision,
                           "OpenStreetMap Nominatim"))
    return out


def _photon_kind(p: dict) -> tuple[str, str]:
    key, typ = p.get("osm_key", ""), p.get("type", "")
    if p.get("housenumber") and typ in ("house", "building") or key == "building" and p.get("housenumber"):
        return "house number", "House number match in OpenStreetMap"
    if key == "highway" or typ == "street":
        return "street", "Street level, a point on the road rather than a building"
    if key == "place" or typ in ("district", "locality", "city", "county"):
        return "area", "Area level, the centre of the locality"
    return "place", "Place match, at its mapped position"


@ttl_cache(24 * 3600, keep=lambda r: bool(r))
def photon(query: str) -> list[Located]:
    lat0, lon0 = config.CENTER
    r = request("GET", f"{PHOTON}?q={quote(query)}&limit=6&lang=en&lat={lat0}&lon={lon0}"
                       f"&bbox={config.WEST},{config.SOUTH},{config.EAST},{config.NORTH}",
                headers={"User-Agent": config.user_agent()}, timeout=8)
    if r.status_code != 200:
        raise SourceError(f"Photon returned {r.status_code}.")
    out: list[Located] = []
    for f in (json_or_none(r) or {}).get("features", []):
        p = f.get("properties") or {}
        try:
            lon, lat = (float(v) for v in f["geometry"]["coordinates"][:2])
        except (KeyError, TypeError, ValueError):
            continue
        street = " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
        bits = [p.get("name"), street, p.get("district") or p.get("locality"), p.get("city")]
        label = ", ".join(dict.fromkeys(b for b in bits if b)) or "Unnamed place"
        kind, precision = _photon_kind(p)
        out.append(Located(lat, lon, label, kind, precision, "Photon (OpenStreetMap)"))
    return out


_UNIT = re.compile(
    r"^\s*(?:(?:flat|plot|house|door|shop|unit|block|tower|floor|villa|apartment|apt|survey|sy|h|d)\s*\.?\s*"
    r"(?:no|number|num)?\s*\.?\s*[:#\-]?\s*)?#?\s*[\w./\-]*\d[\w./\-]*\s*,?\s*", re.I)
_HOUSE_NO = re.compile(r"\b\d+(?:[-/]\w+)+\b")  # 8-2-293/82/A/1, 1-98/2
_PIN = re.compile(r"\b(5\d{5})\b")  # Telangana PIN codes start with 50
_TAIL = re.compile(r",?\s*(?:telangana|india|hyderabad district)\b.*$", re.I)


CITY_NAMES = {"hyderabad", "secunderabad", "cyberabad"}


def address_steps(q: str) -> list[tuple[str, str | None, bool]]:
    """(query, note when it matches, is_postcode) from the full address down to its PIN code."""
    steps: list[tuple[str, str | None, bool]] = [(q, None, False)]
    pin = _PIN.search(q)
    body = _TAIL.sub("", _PIN.sub("", q)).strip(" ,")
    parts = [p.strip() for p in body.split(",") if p.strip()]
    dropped_numbers = False
    while parts and (_UNIT.fullmatch(parts[0] + ",") or _UNIT.fullmatch(parts[0]) or _HOUSE_NO.fullmatch(parts[0])):
        parts.pop(0)  # leading flat, plot, door or house numbers
        dropped_numbers = True
    cleaned = [_HOUSE_NO.sub("", p).strip(" -/") for p in parts]
    dropped_numbers = dropped_numbers or cleaned != parts
    parts = [p for p in cleaned if p]
    seen = {q.lower()}
    first = True
    while parts:
        if all(p.lower() in CITY_NAMES for p in parts):
            break  # the city name alone would only find the city centre
        shown = ", ".join(p for p in parts if p.lower() not in CITY_NAMES)
        cand = ", ".join(parts + ([] if any(p.lower() in CITY_NAMES for p in parts) else ["Hyderabad"]))
        if cand.lower() not in seen:
            seen.add(cand.lower())
            if dropped_numbers:
                note = (f"Matched “{shown}”: OpenStreetMap doesn't have this address with its house, flat or plot "
                        "number, so this is the closest level it knows.")
            elif first:
                note = None  # only the city, state or PIN code changed
            else:
                note = f"Matched “{shown}”, a shorter form of what you typed."
            steps.append((cand, note, False))
        parts = parts[1:]
        first = False
    if pin:
        steps.append((pin.group(1), f"Matched only the PIN code {pin.group(1)}: the point is the centre of that "
                                    "postcode area, not the building.", True))
    return steps


def _dedupe(hits: list[Located]) -> list[Located]:
    out: list[Located] = []
    for h in hits:
        if not inside(h.lat, h.lon):
            continue
        if any(abs(h.lat - o.lat) < 0.0004 and abs(h.lon - o.lon) < 0.0004 for o in out):
            continue
        out.append(h)
    return out


RANK = {"house number": 0, "place": 1, "street": 2, "area": 3, "PIN code": 4}


def spelling_variants(q: str) -> list[str]:
    """Short names are often written both ways in OpenStreetMap: "Wave Rock" and "Waverock"."""
    words = q.split()
    if 2 <= len(words) <= 3 and not any(ch.isdigit() for ch in q) and "," not in q:
        joined = "".join(words)
        return [joined]
    return []


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _rank(h: Located, q: str) -> tuple[int, int]:
    exact = _key(h.label.split(",")[0]) == _key(q)
    return (0 if exact else 1, RANK.get(h.kind, 5))


def geocode_text(q: str) -> LocateResult:
    errors: list[str] = []
    for query, note, is_pin in address_steps(q):
        found: list[Located] = []
        if is_pin:
            try:
                found = nominatim(query, postcode=True)
            except SourceError as e:
                errors.append(str(e))
        else:
            variants = spelling_variants(query) if query == q else []
            with ThreadPoolExecutor(max_workers=2 + 2 * len(variants)) as ex:
                jobs = [ex.submit(nominatim, query), ex.submit(photon, query)]
                jobs += [ex.submit(fn, v) for v in variants for fn in (nominatim, photon)]
                for j in jobs:
                    try:
                        found += j.result()
                    except SourceError as e:
                        errors.append(str(e))
        hits = _dedupe(found)
        if hits:
            hits.sort(key=lambda h: _rank(h, q))
            return LocateResult(hits=hits[:6], note=note)
    if errors and len(errors) >= 2:
        return LocateResult(error=f"The place search is unavailable right now ({errors[0]}). Try again in a moment, "
                                  "or paste coordinates.")
    return LocateResult(error=f"Nothing called “{q}” was found inside the Hyderabad area. Try a nearby landmark, the "
                              "locality name, a plus code or coordinates.")


# ---------------------------------------------------------------- one entry point
def find(text: str) -> LocateResult:
    q = re.sub(r"\s+", " ", (text or "")).strip()
    if len(q) < 3:
        return LocateResult()

    url = find_url(q)
    if url:
        if not is_google(url):
            return LocateResult(error="Only Google Maps links can be read here. Paste coordinates or an address instead.")
        full = url
        host = (urlparse(url).hostname or "").lower()
        if host.endswith(("goo.gl", "g.co")):
            try:
                full = resolve_short_link(url) or ""
            except SourceError as e:
                return LocateResult(error=f"Couldn't open that short link ({e}). In Google Maps, right-click the "
                                          "place and click its coordinates to copy them, then paste them here.")
        point, text_q = read_google_url(full) if full else (None, None)
        if point:
            if not inside(*point):
                return _outside(*point)
            return LocateResult(hits=[Located(point[0], point[1], f"{point[0]:.5f}, {point[1]:.5f}",
                                              "Google Maps link", "Exact point, from the pin in the Google Maps link",
                                              "Google Maps link", exact=True)])
        if text_q:
            res = geocode_text(text_q)
            res.note = (res.note + " " if res.note else "") + "The Google Maps link held a name, not a point."
            return res
        return LocateResult(error="That Google Maps link has no position in it. In Google Maps, right-click the "
                                  "place and click its coordinates to copy them, then paste them here.")

    c = parse_coordinates(q)
    if c:
        lat, lon, swapped = c
        if not inside(lat, lon):
            return _outside(lat, lon)
        note = "Exact point, from the coordinates you entered" + (" (read as longitude, latitude)" if swapped else "")
        return LocateResult(hits=[Located(lat, lon, f"{lat:.5f}, {lon:.5f}", "coordinates", note, "your input",
                                          exact=True)])

    code = find_plus_code(q)
    if code:
        try:
            if code.index("+") == 8:
                lat, lon, h, w = olc_decode(code)
            else:
                ref = config.CENTER
                rest = _PLUS.sub("", q).strip(" ,")
                if code.index("+") < 4 and rest:  # very short codes need a closer reference: the place named with it
                    near = geocode_text(rest)
                    if near.hits:
                        ref = (near.hits[0].lat, near.hits[0].lon)
                lat, lon, h, w = olc_recover(code, *ref)
        except ValueError:
            pass
        else:
            if not inside(lat, lon):
                return _outside(lat, lon)
            return LocateResult(hits=[Located(lat, lon, code, "plus code",
                                              f"Exact point, the centre of plus code cell {code} ({_cell_size(h, w, lat)})",
                                              "Open Location Code (Google plus code)", exact=True)])

    return geocode_text(q)
