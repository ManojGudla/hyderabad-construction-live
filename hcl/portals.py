"""Official places where approved site plans and permissions for the Hyderabad area are kept.

None of these publishes plans as open data or accepts coordinates: they search by district, mandal and
village, survey number, project name or application number. So the app links to them and says plainly
that it is a handoff, rather than pretending to show a plan it does not have."""

GEOINTEL = "https://www.manowj.com/"


def geointel_link(lat: float, lon: float) -> str:
    """Opens the spot in maNOWj GeoIntel's map, on its site plans tab (its share-link format: lat, lon, z, r, t)."""
    return f"https://www.manowj.com/?lat={lat:.5f}&lon={lon:.5f}&z=16&r=500&t=site"


# (label, url, what you find there)
SITE_PLAN_PORTALS = [
    ("TG-RERA project search", "https://rerait.telangana.gov.in/SearchList/Search",
     "Every registered real estate project in Telangana, with its sanctioned plans, promoter and completion date. "
     "Pick the district, mandal and village, or enter a survey number. It asks for a CAPTCHA."),
    ("BuildNow building permissions", "https://buildnow.telangana.gov.in/",
     "Telangana's building permission system. It replaced TG-bPASS for new applications on 15 December 2025; plans "
     "sanctioned under TG-bPASS stay valid. Look up a permit by its application number."),
    ("HMDA master plan, zone by zone", "https://www.hmda.gov.in/masterplan-huda/",
     "HMDA's master plan sheets for each zone of the Hyderabad area, showing the land use each plot is zoned for."),
    ("Bhu Bharati village maps", "https://bhubharati.telangana.gov.in/gis/",
     "The official cadastral map. Pick the district, division, mandal and village, then tap a parcel to see its "
     "details."),
    ("IGRS Telangana (registration and EC)", "https://registration.telangana.gov.in/",
     "The registration department's portal: encumbrance certificate (EC) search and market value for registered "
     "property."),
]

CIVIC_NOTE = ("Since 11 February 2026 the old GHMC area is split into three corporations: Greater Hyderabad (GHMC), "
              "Cyberabad (CMC) and Malkajgiri (MMC).")


def _q(s: str) -> str:
    from urllib.parse import quote

    return quote(s, safe="")


def apple_maps(lat: float, lon: float, label: str = "Selected spot", satellite: bool = False) -> str:
    return f"https://maps.apple.com/?ll={lat:.6f},{lon:.6f}&q={_q(label)}&z=18" + ("&t=k" if satellite else "")


def view_links(lat: float, lon: float, name: str | None) -> list[tuple[str, str, str]]:
    """(label, url, what you see there) for this exact spot or building. All work without an account."""
    d = 0.004
    google = (f"https://www.google.com/maps/search/?api=1&query={_q(name + ', Hyderabad')}" if name
              else f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}")
    return [
        ("Google Maps", google, "The place page with photos and reviews" if name else "This point on Google Maps"),
        ("Google Earth 3D", f"https://earth.google.com/web/@{lat:.6f},{lon:.6f},560a,700d,35y,0h,60t,0r",
         "The building in 3D on satellite"),
        ("Street View", f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat:.6f},{lon:.6f}",
         "Street-level photos, where Google has them"),
        ("Apple Maps", apple_maps(lat, lon, name or "Selected spot", satellite=True), "Satellite view in Apple Maps"),
        ("Bing Maps aerial", f"https://www.bing.com/maps?cp={lat:.6f}~{lon:.6f}&lvl=18&style=a", "Aerial photos"),
        ("Esri Wayback", f"https://livingatlas.arcgis.com/wayback/#mapCenter={lon:.5f}%2C{lat:.5f}%2C17"
                         f"&ext={lon - d:.5f}%2C{lat - d:.5f}%2C{lon + d:.5f}%2C{lat + d:.5f}",
         "Satellite pictures from past years: watch the construction over time"),
        ("Wikimapia", f"https://wikimapia.org/#lang=en&lat={lat:.6f}&lon={lon:.6f}&z=18&m=w",
         "Outlines and notes people have added"),
        ("Mapillary", f"https://www.mapillary.com/app/?lat={lat:.6f}&lng={lon:.6f}&z=17", "Street photos shared by users"),
        ("OpenStreetMap features here",
         f"https://www.openstreetmap.org/query?lat={lat:.6f}&lon={lon:.6f}#map=19/{lat:.6f}/{lon:.6f}",
         "Every mapped feature at this point, with its tags and history"),
    ]


def search_links(name: str) -> list[tuple[str, str, str]]:
    """(label, url, what it finds) as Google searches that open in the browser."""
    g = "https://www.google.com/search?q="
    n = f'"{name}" Hyderabad'
    return [
        ("Site plan and layout PDFs", g + _q(f'{n} ("site plan" OR "layout plan" OR "master plan") filetype:pdf'),
         "Brochures and approval documents as PDF files"),
        ("Pictures of the plans", "https://www.google.com/search?tbm=isch&q=" + _q(f"{n} site plan floor plan layout"),
         "Image search for site, floor and layout plans"),
        ("Floor plans", g + _q(f'{n} "floor plan" OR "typical floor"'), "Floor plates and unit plans"),
        ("Environmental clearance", g + _q(f'"{name}" Hyderabad (site:parivesh.nic.in OR "environmental clearance")'),
         "Large projects file their site and layout plans with this clearance"),
        ("TG-RERA records", g + _q(f'"{name}" (site:rerait.telangana.gov.in OR site:rera.telangana.gov.in OR RERA)'),
         "Registration, sanctioned plans and progress reports"),
        ("Property portals", g + _q(f'"{name}" Hyderabad (site:99acres.com OR site:magicbricks.com OR '
                                    'site:housing.com OR site:squareyards.com)'),
         "Listings with plans, photos and specifications"),
        ("Construction news", "https://www.google.com/search?tbm=nws&q=" + _q(f"{n} construction"),
         "News about building work here"),
    ]
