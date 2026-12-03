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
