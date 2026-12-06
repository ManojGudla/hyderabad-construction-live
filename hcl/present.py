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
    "rera": "Web search + your list",
    "news": "Indexed within hours",
    "web": "News search on click",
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
        about = sum(1 for a in d.articles if a.matches) if d and d.specific else None
        if about is not None and n:
            return (f"{about} about it" if about else f"{n} {'story' if n == 1 else 'stories'}, none about it"), \
                ("found" if about else "none")
        return (f"{n} {'story' if n == 1 else 'stories'}" if n else "No stories"), ("found" if n else "none")
    if name == "web":
        n = len(d.hits) if d else 0
        about = sum(1 for h in d.hits if h.matches) if d and d.specific else None
        if about is not None and n:
            return (f"{about} about it" if about else f"{n} found, none about it"), ("found" if about else "none")
        return (f"{n} {'result' if n == 1 else 'results'}" if n else "No results"), ("found" if n else "none")
    if name == "building":
        if d and d.building:
            label = d.building.name or (f"In {d.complex.name}" if d.complex and d.complex.name else "Unnamed building")
            return label[:28], "found"
        if d and d.complex:
            return (d.complex.name or "Mapped site")[:28], "found"
        return "None mapped", "none"
    if name == "plans":
        n = len(d.hits) if d else 0
        if d is not None and d.kind == "area":
            return "Nothing named here", "none"
        about = sum(1 for h in d.hits if h.matches) if d else 0
        return (f"{about} of {n} about it" if n else "No links"), ("found" if about else "none")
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


def compare_html(before: bytes, after: bytes, before_label: str, after_label: str) -> str:
    """A before/after slider for two pictures of the same square: drag (or use the arrow keys) to wipe between them.
    Self-contained HTML for an iframe; the pictures are embedded, so nothing is fetched."""
    import base64
    import html as h

    b = base64.b64encode(before).decode()
    a = base64.b64encode(after).decode()
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
html, body {{ margin: 0; font-family: 'IBM Plex Sans', system-ui, sans-serif; }}
.cmp {{ position: relative; width: min(100%, 440px); aspect-ratio: 1 / 1; overflow: hidden; border-radius: 3px;
  background: #e7ebe8; user-select: none; }}
.cmp img {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }}
.cmp .before {{ clip-path: inset(0 50% 0 0); }}
.cmp .line {{ position: absolute; top: 0; bottom: 0; left: 50%; width: 2px; background: #fff;
  box-shadow: 0 0 0 1px rgba(0,0,0,.35); pointer-events: none; }}
.cmp .knob {{ position: absolute; top: 50%; left: 50%; width: 30px; height: 30px; margin: -15px 0 0 -15px;
  border-radius: 50%; background: #fff; box-shadow: 0 1px 4px rgba(0,0,0,.45); pointer-events: none;
  display: grid; place-items: center; font-size: 13px; color: #1E5E45; font-weight: 700; }}
.cmp label {{ position: absolute; top: 8px; padding: 2px 7px; font-size: 12px; color: #fff;
  background: rgba(16,24,20,.72); border-radius: 2px; pointer-events: none; }}
.cmp .l {{ left: 8px; }} .cmp .r {{ right: 8px; }}
.cmp input {{ position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: ew-resize; }}
.cmp input:focus-visible ~ .knob {{ outline: 3px solid #E0A000; }}
</style></head><body>
<div class="cmp">
  <img src="data:image/jpeg;base64,{a}" alt="{h.escape(after_label)}">
  <img class="before" src="data:image/jpeg;base64,{b}" alt="{h.escape(before_label)}">
  <div class="line"></div>
  <label class="l">{h.escape(before_label)}</label><label class="r">{h.escape(after_label)}</label>
  <input type="range" min="0" max="100" value="50" aria-label="Wipe between the earlier and the latest picture">
  <div class="knob">&#x2194;</div>
</div>
<script>
const r = document.querySelector('input'), before = document.querySelector('.before'),
      line = document.querySelector('.line'), knob = document.querySelector('.knob');
r.addEventListener('input', () => {{
  before.style.clipPath = 'inset(0 ' + (100 - r.value) + '% 0 0)';
  line.style.left = knob.style.left = r.value + '%';
}});
</script></body></html>"""
