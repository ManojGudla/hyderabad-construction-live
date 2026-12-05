"""A 3D model of the buildings around a clicked spot, for pydeck (deck.gl).

Each building mapped in OpenStreetMap within reach of the click is raised to its mapped height, or to its mapped
number of floors at 3.2 m a floor, or, with neither mapped, to two floors. The selected building is green,
buildings mapped as under construction are orange, roads are grey lines and the click is a dark dot. The
tooltip says which height was used and why, so a mapper can see at once which buildings still lack floors."""

from __future__ import annotations

import re

import pydeck as pdk

from hcl.models import Building

FLOOR_M = 3.2
DEFAULT_FLOORS = 2
GREEN = [46, 157, 91, 235]
ORANGE = [194, 65, 12, 225]
GREY = [178, 186, 182, 215]
ROAD = [92, 102, 97, 170]


def height(tags: dict) -> tuple[float, str]:
    """(metres, how it was worked out) for one building."""
    raw = str(tags.get("height") or "").lower().replace(",", ".")
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(m|metres|meters)?\s*$", raw)
    if m:
        h = float(m.group(1))
        if 2 <= h <= 400:
            return h, f"{h:g} m, as mapped"
    try:
        floors = int(float(str(tags.get("building:levels") or "").strip()))
    except ValueError:
        floors = 0
    if 1 <= floors <= 120:
        return floors * FLOOR_M, f"{floors} floors mapped, {floors * FLOOR_M:g} m at {FLOOR_M:g} m a floor"
    return DEFAULT_FLOORS * FLOOR_M, f"no height or floors mapped: drawn {DEFAULT_FLOORS} floors high"


def rows(data: Building) -> tuple[list[dict], list[dict]]:
    """(buildings, roads) as pydeck rows."""
    selected = data.building.osm_id if data.building is not None else None
    found = [f for f in data.context if f.kind == "building" and len(f.coords) >= 4]
    if data.building is not None and selected not in {f.osm_id for f in found}:
        from hcl.models import SiteFeature

        found.append(SiteFeature("building", data.building.name, data.building.ring, data.building.tags, selected))
    buildings = []
    for f in found:
        h, how = height(f.tags)
        being_built = f.tags.get("building") == "construction"
        buildings.append({
            "polygon": [[x, y] for x, y in f.coords],
            "height": h,
            "name": f.name or ("Selected building" if f.osm_id == selected else "Building"),
            "how": how,
            "state": "Under construction" if being_built else "Selected" if f.osm_id == selected else "Mapped",
            "color": GREEN if f.osm_id == selected else ORANGE if being_built else GREY,
            "osm": f.osm_id,
        })
    roads = [{"path": [[x, y] for x, y in f.coords], "name": f.name or "Road"}
             for f in data.context if f.kind == "road" and len(f.coords) >= 2]
    return buildings, roads


def deck(data: Building, lat: float, lon: float) -> pdk.Deck:
    buildings, roads = rows(data)
    layers = [
        pdk.Layer("PathLayer", roads, get_path="path", get_color=ROAD, get_width=3, width_units="pixels",
                  pickable=False),
        pdk.Layer("PolygonLayer", buildings, get_polygon="polygon", get_elevation="height", extruded=True,
                  wireframe=True, get_fill_color="color", get_line_color=[255, 255, 255, 160], pickable=True,
                  auto_highlight=True, highlight_color=[30, 94, 69, 120]),
        pdk.Layer("ScatterplotLayer", [{"position": [lon, lat]}], get_position="position", get_radius=6,
                  radius_units="meters", get_fill_color=[16, 24, 20, 230], stroked=True, get_line_color=[255, 255, 255],
                  line_width_min_pixels=2),
    ]
    if data.building is not None:  # centre on the selected building
        xs, ys = [p[0] for p in data.building.ring], [p[1] for p in data.building.ring]
        lon, lat = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return pdk.Deck(
        layers=layers,
        initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=16.3, pitch=52, bearing=-28),
        map_provider="carto",
        map_style=pdk.map_styles.CARTO_LIGHT,
        tooltip={"html": "<b>{name}</b><br/>{state}<br/>Height: {how}<br/>{osm}",
                 "style": {"backgroundColor": "#101814", "color": "#fff", "fontSize": "12px"}},
    )
