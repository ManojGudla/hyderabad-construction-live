"""Shapes of the data every source returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Status = Literal["ok", "empty", "not_configured", "error", "outside_area"]
Freshness = Literal["live", "near-real-time", "periodic", "your-list"]


@dataclass(frozen=True)
class SourceMeta:
    key: str  # short tag used in the AI brief, e.g. "TomTom"
    name: str
    url: str
    licence: str
    freshness: Freshness
    freshness_note: str
    licence_url: str | None = None


@dataclass
class SourceResult:
    status: Status
    meta: SourceMeta
    fetched_at: str  # when this app asked the source (UTC ISO)
    as_of: str | None = None  # timestamp the source reports for its own data, if any
    message: str | None = None  # plain-language note for empty / error / not configured
    data: Any = None
    seconds: float | None = None  # how long the source took


# ---------- Place ----------
@dataclass
class Place:
    display_name: str
    locality: str | None
    area: str | None
    city: str | None
    district: str | None
    postcode: str | None


# ---------- OpenStreetMap ----------
@dataclass
class OsmSite:
    id: str  # "way/123"
    kind: Literal["building", "site", "road", "rail", "other"]
    label: str
    name: str | None
    details: list[tuple[str, str]]
    distance_m: int
    inside: bool
    lat: float
    lon: float
    last_edited: str | None
    url: str


@dataclass
class AdminArea:
    name: str
    level: int | None


@dataclass
class OsmSpot:
    sites: list[OsmSite]
    admin_areas: list[AdminArea]
    radius_m: int
    ghmc_split_note: bool


# ---------- TomTom ----------
@dataclass
class RoadIncident:
    id: str
    category: Literal["roadWorks", "roadClosed", "laneClosed", "other"]
    category_label: str
    description: str
    from_: str | None
    to: str | None
    roads: list[str]
    start_time: str | None
    end_time: str | None
    length_m: float | None
    delay_s: float | None
    magnitude: str | None
    time_validity: str | None  # "present" | "future"
    probability: str | None
    last_report_time: str | None
    coordinates: list[tuple[float, float]]  # (lon, lat)
    distance_m: int | None = None


@dataclass
class Roadworks:
    incidents: list[RoadIncident]
    radius_m: int
    api: str  # "orbis" or "v5"


# ---------- Satellite ----------
@dataclass
class Scene:
    date: str  # YYYY-MM-DD (UTC acquisition day)
    cloud_cover: float | None  # % for the whole satellite tile
    image: bytes | None = None  # JPEG


@dataclass
class IndexPoint:
    start: str
    end: str
    ndvi: float | None
    ndbi: float | None
    valid_pct: int | None


@dataclass
class Reading:
    level: Literal["change", "stable", "insufficient"]
    headline: str
    detail: str


@dataclass
class Satellite:
    latest: Scene | None
    earlier: Scene | None
    series: list[IndexPoint]
    reading: Reading
    image_box_m: int
    stats_box_m: int


# ---------- News ----------
@dataclass
class Article:
    title: str
    url: str
    domain: str
    seen_at: str | None


@dataclass
class News:
    place: str
    query: str
    articles: list[Article]


# ---------- Live web search (site plans, approvals, construction) ----------
@dataclass
class WebHit:
    title: str
    source: str  # publisher, as Google News names it
    url: str
    published: str | None  # ISO time in UTC, or None when the feed gave no date
    topic: str  # which search found it: "Approvals and plans", "Construction", ...


@dataclass
class WebSearch:
    place: str
    area: str | None
    hits: list[WebHit]
    searches: list[tuple[str, str]]  # (topic, query) exactly as sent
    widened: bool = False  # True when nothing recent was found and the time limit was dropped


# ---------- RERA ----------
@dataclass
class ReraProject:
    rera_number: str
    project_name: str
    promoter: str | None
    project_type: str | None
    locality: str | None
    lat: float
    lon: float
    proposed_completion: str | None
    status: str | None
    rera_url: str | None
    checked_on: str | None
    distance_m: int | None = None


@dataclass
class Rera:
    projects: list[ReraProject]
    total_in_list: int
    skipped_rows: int
    radius_m: int
    list_source: str  # "repo-csv" or "remote-csv"


# ---------- City-wide layers ----------
@dataclass
class Layer:
    feature_count: int
    geojson: dict = field(default_factory=dict)
