"""Name, licence and freshness of every source, shown on every section of the app."""

from hcl.models import SourceMeta

_OSM_LICENCE = "ODbL 1.0, © OpenStreetMap contributors"
_OSM_COPYRIGHT = "https://www.openstreetmap.org/copyright"

PLACE = SourceMeta(
    key="OSM",
    name="OpenStreetMap Nominatim",
    url="https://nominatim.openstreetmap.org/",
    licence=_OSM_LICENCE,
    licence_url=_OSM_COPYRIGHT,
    freshness="near-real-time",
    freshness_note="Address from OpenStreetMap.",
)

OSM = SourceMeta(
    key="OSM",
    name="OpenStreetMap via Overpass API",
    url="https://overpass-api.de/",
    licence=_OSM_LICENCE,
    licence_url=_OSM_COPYRIGHT,
    freshness="near-real-time",
    freshness_note="Updates minutes after volunteers edit the map, so it is only as complete as local mapping.",
)

ROADWORKS = SourceMeta(
    key="TomTom",
    name="TomTom Traffic Incidents",
    url="https://developer.tomtom.com/traffic-api",
    licence="© TomTom, used under TomTom developer terms",
    freshness="live",
    freshness_note="Real-time feed of road works, road closures and lane closures.",
)

SATELLITE = SourceMeta(
    key="Sentinel-2",
    name="Copernicus Sentinel-2 (Copernicus Data Space Ecosystem)",
    url="https://dataspace.copernicus.eu/",
    licence="Contains modified Copernicus Sentinel data, free and open",
    freshness="near-real-time",
    freshness_note="A new satellite pass about every 5 days. Clouds can hide a pass.",
)

NEWS = SourceMeta(
    key="News",
    name="GDELT Project (DOC 2.0 API)",
    url="https://www.gdeltproject.org/",
    licence="Headlines link to the original publishers",
    freshness="near-real-time",
    freshness_note="News indexed within hours, matched by the place name, so a story may not be about this exact spot.",
)

RERA = SourceMeta(
    key="RERA",
    name="TG-RERA registered projects (your curated list)",
    url="https://rera.telangana.gov.in/",
    licence="Public register of the Telangana Real Estate Regulatory Authority",
    freshness="your-list",
    freshness_note="Builders file progress quarterly. Each row shows the date you last checked it on the portal.",
)

WEB = SourceMeta(
    key="Web",
    name="Google News search (live web search)",
    url="https://news.google.com/",
    licence="Headlines and links belong to their publishers",
    freshness="live",
    freshness_note="Searched the moment you clicked, newest first. Stories are matched by place name, so open each one "
                   "to check it is about this spot.",
)

NEWS_BACKUP = SourceMeta(
    key="News",
    name="Google News search (GDELT did not answer)",
    url="https://news.google.com/",
    licence="Headlines link to the original publishers",
    freshness="near-real-time",
    freshness_note="GDELT did not answer, so these stories come from Google News, matched by the place name, so a "
                   "story may not be about this exact spot.",
)

BUILDING = SourceMeta(
    key="OSM",
    name="OpenStreetMap buildings via Overpass API",
    url="https://www.openstreetmap.org/",
    licence=_OSM_LICENCE,
    licence_url=_OSM_COPYRIGHT,
    freshness="near-real-time",
    freshness_note="Building outlines and tags as mapped by volunteers; floors and height only where someone added them.",
)

PLANS = SourceMeta(
    key="Web",
    name="Tavily web search",
    url="https://tavily.com/",
    licence="Pages and pictures belong to their owners; open each link to check it",
    freshness="live",
    freshness_note="Searched the web the moment you clicked, for this building's plans, approvals and construction. "
                   "Results are matched by name, so check each one is about this building.",
)

BUILDING_NOMINATIM = SourceMeta(
    key="OSM",
    name="OpenStreetMap Nominatim (outline with the address)",
    url="https://nominatim.openstreetmap.org/",
    licence=_OSM_LICENCE,
    licence_url=_OSM_COPYRIGHT,
    freshness="near-real-time",
    freshness_note="The outline OpenStreetMap holds for the object at your click, used when Overpass was busy.",
)
