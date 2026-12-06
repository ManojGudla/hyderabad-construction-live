"""Every construction in Hyderabad in one list, and where the city is building most.

Both come from the city-wide layers the map already draws (TomTom's road works feed and OpenStreetMap's
construction), so they cost no extra request and always match the map. The density view groups them into Uber's
H3 hexagons at resolution 8: cells of about 0.74 km², the same size everywhere, so two parts of the city can be
compared fairly (a grid of squares would stretch, and wards differ in size)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

import h3
import pandas as pd

from hcl.models import SourceResult

H3_RES = 8  # about 0.74 km² a cell, an edge of about 0.53 km
ROAD_COLUMNS = ["Type", "Description", "Road", "From", "To", "State", "Starts", "Ends", "Length (m)", "Delay (min)",
                "Delay level", "Reports", "Last report", "Likelihood", "id", "lat", "lon"]
SITE_COLUMNS = ["Type", "Name", "Being built", "Start date", "Opening date", "Developer", "Operator", "Floors",
                "Height (m)", "Reference", "Description", "All tags", "id", "lat", "lon"]


def _rows(res: SourceResult | None) -> list[dict]:
    if res is None or res.status not in ("ok", "empty") or res.data is None:
        return []
    return list(getattr(res.data, "rows", None) or [])


def road_table(res: SourceResult | None) -> pd.DataFrame:
    """Every road work and closure in the city, every field TomTom gives, active ones first."""
    df = pd.DataFrame(_rows(res))
    if df.empty:
        return pd.DataFrame(columns=ROAD_COLUMNS)
    for c in ROAD_COLUMNS:
        if c not in df:
            df[c] = None
    df = df[ROAD_COLUMNS]
    return df.sort_values(["State", "Type", "Road", "From"], key=lambda col: col.astype(str)).reset_index(drop=True)


def site_table(res: SourceResult | None) -> pd.DataFrame:
    """Every construction mapped in OpenStreetMap in the city, with all its tags, named ones first."""
    df = pd.DataFrame(_rows(res))
    if df.empty:
        return pd.DataFrame(columns=SITE_COLUMNS)
    for c in SITE_COLUMNS:
        if c not in df:
            df[c] = None
    df = df[SITE_COLUMNS]
    df["_unnamed"] = df["Name"].fillna("").eq("")
    return df.sort_values(["_unnamed", "Type", "Name"]).drop(columns="_unnamed").reset_index(drop=True)


def search(df: pd.DataFrame, text: str) -> pd.DataFrame:
    """Rows where any column contains every word typed, in any order, ignoring case."""
    words = [w for w in (text or "").lower().split() if w]
    if not words or df.empty:
        return df
    # every cell as text, empty cells as "" (pandas 3 keeps missing values missing even as text)
    hay = df.astype("object").where(df.notna(), "").astype(str).agg(" ".join, axis=1).str.lower()
    keep = pd.Series(True, index=df.index)
    for w in words:
        keep &= hay.str.contains(w, regex=False)
    return df[keep]


def hexes(construction: SourceResult | None, roadworks: SourceResult | None) -> pd.DataFrame:
    """One row per H3 cell with anything in it: counts by kind, the cell's centre and a few names for the tooltip."""
    counts: dict[str, Counter] = defaultdict(Counter)
    names: dict[str, list[str]] = defaultdict(list)
    for kind, res, label in (("construction", construction, "Name"), ("roadworks", roadworks, "Road")):
        for r in _rows(res):
            lat, lon = r.get("lat"), r.get("lon")
            if lat is None or lon is None:
                continue
            cell = h3.latlng_to_cell(float(lat), float(lon), H3_RES)
            counts[cell][kind] += 1
            name = (r.get(label) or "").strip() if kind == "construction" else \
                " ".join(x for x in [r.get("Type") or "", f"on {r['Road']}" if r.get("Road") else ""] if x)
            if name and name not in names[cell] and len(names[cell]) < 3:
                names[cell].append(name)
    rows = []
    for cell, c in counts.items():
        lat, lon = h3.cell_to_latlng(cell)
        total = c["construction"] + c["roadworks"]
        rows.append({"hex": cell, "lat": round(lat, 5), "lon": round(lon, 5), "construction": c["construction"],
                     "roadworks": c["roadworks"], "total": total, "names": ", ".join(names[cell]) or "No names mapped"})
    df = pd.DataFrame(rows, columns=["hex", "lat", "lon", "construction", "roadworks", "total", "names"])
    return df.sort_values("total", ascending=False).reset_index(drop=True)


# Sequential, one hue light to dark (construction rust): five classes by quantile of the counts.
RAMP = [(246, 217, 199), (238, 170, 128), (219, 120, 70), (184, 75, 25), (128, 45, 10)]


def classes(totals: pd.Series) -> tuple[list[int], list[float]]:
    """Class index (0-4) for each count, and the class edges, from quantiles so the colours spread evenly."""
    if totals.empty:
        return [], []
    edges = sorted({float(totals.quantile(q)) for q in (0.2, 0.4, 0.6, 0.8)})
    idx = [sum(1 for e in edges if t > e) for t in totals]
    top = max(idx) if idx else 0
    scale = (len(RAMP) - 1) / top if top else 0
    return [round(i * scale) for i in idx], edges


# ---------------------------------------------------------------- the search box, for constructions by name
def _words(text: str) -> list[str]:
    from hcl.project import _codes

    return re.findall(r"[a-z0-9]+", _codes(text or ""))


def find_constructions(q: str, construction: SourceResult | None, roadworks: SourceResult | None,
                       rera_projects=(), limit: int = 5) -> list:
    """Constructions whose name, road or stretch carries every word typed: mapped sites by name, road works by road
    number or place ("NH44", "Paradise"), RERA projects by name or number. Address services don't know most of
    these, so the search box asks this first."""
    from hcl.locate import Located

    words = [w for w in _words(q) if len(w) >= 2]
    if not words:
        return []
    found: list[tuple[int, object]] = []

    def score(text: str, name: str) -> int | None:
        hay = " ".join(_words(text))
        if not all(re.search(rf"\b{re.escape(w)}", hay) for w in words):
            return None
        return 0 if " ".join(_words(name)) == " ".join(words) else 1

    for r in _rows(construction):
        name = (r.get("Name") or "").strip()
        if not name:
            continue
        sc = score(f"{name} {r.get('Reference') or ''}", name)
        if sc is not None:
            found.append((sc, Located(float(r["lat"]), float(r["lon"]), name, "construction",
                                      f"{r.get('Type') or 'Construction'} mapped in OpenStreetMap",
                                      "OpenStreetMap construction layer",
                                      pick={"layer": "construction", "id": str(r["id"]), "props": {}, "geometry": {}})))
    for r in _rows(roadworks):
        text = " ".join(str(r.get(k) or "") for k in ("Type", "Road", "From", "To", "Description"))
        sc = score(text, str(r.get("Road") or ""))
        if sc is not None:
            stretch = " to ".join(x for x in [r.get("From") or "", r.get("To") or ""] if x)
            label = f"{r.get('Type') or 'Road works'}" + (f" on {r['Road']}" if r.get("Road") else "") + \
                (f", {stretch}" if stretch else "")
            found.append((sc + 1, Located(float(r["lat"]), float(r["lon"]), label, "construction",
                                          f"{r.get('State') or 'Active now'}, reported live by TomTom",
                                          "TomTom road works (live)",
                                          pick={"layer": "roadworks", "id": str(r["id"]), "props": {}, "geometry": {}})))
    for pr in rera_projects or []:
        sc = score(f"{pr.project_name} {pr.rera_number}", pr.project_name)
        if sc is not None:
            found.append((sc, Located(pr.lat, pr.lon, pr.project_name, "construction",
                                      f"RERA project {pr.rera_number} in your list", "Your TG-RERA list")))
    found.sort(key=lambda x: x[0])
    out = []
    for _sc, hit in found:
        if any(abs(hit.lat - o.lat) < 0.0003 and abs(hit.lon - o.lon) < 0.0003 for o in out):
            continue
        out.append(hit)
        if len(out) >= limit:
            break
    return out
