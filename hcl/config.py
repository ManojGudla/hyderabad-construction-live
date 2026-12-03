"""Area covered, search radii and app identity."""

import os

# Hyderabad metropolitan area: inside and around the Outer Ring Road.
# ~80 km x 66 km (~5,300 km²) - under TomTom's 10,000 km² limit for one incident request.
WEST, SOUTH, EAST, NORTH = 78.10, 17.15, 78.85, 17.75
CENTER = (17.385, 78.4867)  # (lat, lon)

OSM_RADIUS_M = 500  # mapped construction around the clicked point
ROADWORKS_RADIUS_M = 1500  # live road works / closures
RERA_RADIUS_M = 1500  # projects in your RERA list
SAT_IMAGE_BOX_M = 1200  # satellite picture width
SAT_STATS_BOX_M = 300  # square used for the vegetation / built-up index

TIMEZONE = "Asia/Kolkata"


def in_hyderabad(lat: float, lon: float) -> bool:
    return SOUTH <= lat <= NORTH and WEST <= lon <= EAST


def hyd_bbox() -> tuple[float, float, float, float]:
    """(min_lon, min_lat, max_lon, max_lat)"""
    return (WEST, SOUTH, EAST, NORTH)


def setting(name: str, default: str | None = None) -> str | None:
    """Reads a setting from the environment (Streamlit secrets are copied there at start-up)."""
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def user_agent() -> str:
    # OpenStreetMap services ask every app to identify itself with a contact address.
    contact = setting("CONTACT_EMAIL") or "contact not set"
    return f"HyderabadConstructionLive/1.0 ({contact})"
