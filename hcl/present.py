"""Formatting helpers for the interface (no Streamlit imports, so they stay easy to test)."""

from __future__ import annotations

import io
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFont

from hcl.ai.brief import ist
from hcl.models import SourceResult

# How fresh each source is, in plain words (shown under each source tile)
FRESHNESS = {
    "roadworks": "Live, 1.5 km",
    "osm": "Minutes after edits, 500 m",
    "satellite": "New pass every ~5 days",
    "rera": "Your list, 1.5 km",
    "news": "Indexed within hours",
    "web": "Searched on click",
    "building": "OSM outline",
    "plans": "Web search on click",
}


def distance(m: int | float | None, inside: bool = False) -> str:
    if inside:
        return "you clicked inside it"
    if m is None:
        return ""
    return f"{round(m)} m away" if m < 1000 else f"{m / 1000:.1f} km away"


def ago(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    s = (datetime.now(timezone.utc) - then).total_seconds()
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} days ago"


def tile_status(name: str, res: SourceResult | None) -> tuple[str, str]:
    """(short status line, tone) for the strip of source tiles. Tone: found, none, setup, error, wait."""
    if res is None:
        return "Checking…", "wait"
    if res.status == "not_configured":
        return "Not set up", "setup"
    if res.status == "error":
        return "Couldn't load", "error"
    if res.status == "outside_area":
        return "Outside area", "none"
    d = res.data
    if name == "roadworks":
        n = len(d.incidents) if d else 0
        return (f"{n} found" if n else "None found"), ("found" if n else "none")
    if name == "osm":
        n = len(d.sites) if d else 0
        return (f"{n} mapped" if n else "None mapped"), ("found" if n else "none")
    if name == "satellite":
        if not d:
            return "No clear pass", "none"
        return {"change": "Change signal", "stable": "No strong change", "insufficient": "Too cloudy"}[
            d.reading.level], ("found" if d.reading.level == "change" else "none")
    if name == "rera":
        n = len(d.projects) if d else 0
        if n:
            return f"{n} nearby", "found"
        return ("List is empty" if d and d.total_in_list == 0 else "None nearby"), "none"
    if name == "news":
        n = len(d.articles) if d else 0
        return (f"{n} stories" if n else "No stories"), ("found" if n else "none")
    if name == "web":
        n = len(d.hits) if d else 0
        return (f"{n} results" if n else "No results"), ("found" if n else "none")
    if name == "building":
        if d and d.building:
            label = d.building.name or (f"In {d.complex.name}" if d.complex and d.complex.name else "Unnamed building")
            return label[:28], "found"
        if d and d.complex:
            return (d.complex.name or "Mapped site")[:28], "found"
        return "None mapped", "none"
    if name == "plans":
        n = len(d.hits) if d else 0
        return (f"{n} links" if n else "No links"), ("found" if n else "none")
    return res.status, "none"


def source_line(res: SourceResult) -> str:
    """'Source: X. Licence. Checked … Data as of …' for the foot of each section."""
    parts = [f"Source: {res.meta.name}.", f"{res.meta.licence}."]
    checked = ist(res.fetched_at)
    if checked:
        parts.append(f"Checked {checked}.")
    if res.as_of:
        parts.append(f"Data as of {ist(res.as_of, with_time=len(res.as_of) > 10)}.")
    return " ".join(parts)


def with_crosshair(jpeg: bytes, box_m: int) -> bytes:
    """Marks the clicked point and adds a 500 m scale bar, so people and the AI read the picture the same way."""
    im = Image.open(io.BytesIO(jpeg)).convert("RGB")
    d = ImageDraw.Draw(im)
    w, h = im.size
    cx, cy, r = w // 2, h // 2, 11
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255), width=2)
    for x0, y0, x1, y1 in [(cx - r - 9, cy, cx - r + 3, cy), (cx + r - 3, cy, cx + r + 9, cy),
                           (cx, cy - r - 9, cx, cy - r + 3), (cx, cy + r - 3, cx, cy + r + 9)]:
        d.line([x0, y0, x1, y1], fill=(255, 255, 255), width=2)
    bar = round(w * 500 / box_m)
    x0, y0 = 12, h - 16
    d.rectangle([x0 - 4, y0 - 16, x0 + bar + 4, y0 + 8], fill=(0, 0, 0))
    d.line([x0, y0, x0 + bar, y0], fill=(255, 255, 255), width=3)
    try:
        font = ImageFont.load_default(size=12)
    except TypeError:  # very old Pillow
        font = ImageFont.load_default()
    d.text((x0, y0 - 15), "500 m", fill=(255, 255, 255), font=font)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()
