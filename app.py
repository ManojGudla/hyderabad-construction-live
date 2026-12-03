"""Hyderabad Construction Live

Click any spot in Hyderabad to see construction and road works there, from live public sources,
with an AI site brief (GenAI) that cites a source for every point.

Run locally:  streamlit run app.py
"""

from __future__ import annotations

import html
import os
import time
from datetime import datetime
from pathlib import Path

import altair as alt
import folium
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from hcl import config, layers
from hcl.ai import brief as ai
from hcl.ai.llm import PROVIDER_NAMES, LLMError, get_llm
from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.present import FRESHNESS, ago, distance, source_line, tile_status, with_crosshair
from hcl.sources import place as place_src
from hcl.sources import rera as rera_src
from hcl.sources import satellite as sat_src
from hcl.spot import fetch_all

HERE = Path(__file__).resolve().parent

# Palette
INK, SLATE, LINE = "#1F2428", "#5B646B", "#D3D8D5"
GREEN = "#1E5E45"  # site-board green
RUST = "#C2410C"  # construction
AMBER = "#E0A000"  # road works
RED = "#C0392B"  # closures / errors
TEAL = "#00897B"  # vegetation series

SOURCES = [  # (key in results, tile title)
    ("roadworks", "Road works"),
    ("osm", "Mapped sites"),
    ("satellite", "Satellite"),
    ("rera", "RERA list"),
    ("news", "News"),
]
SOURCE_LABELS = {
    "place": "Address (OpenStreetMap)",
    "osm": "Mapped construction (OpenStreetMap)",
    "roadworks": "Road works (TomTom)",
    "satellite": "Satellite (Sentinel-2)",
    "rera": "RERA list",
    "news": "News (GDELT)",
}

st.set_page_config(
    page_title="Hyderabad Construction Live",
    page_icon=str(HERE / "static" / "favicon.png"),
    layout="wide",
    initial_sidebar_state="collapsed",
)


# ---------------------------------------------------------------- setup
def load_secrets() -> None:
    """Copies Streamlit secrets into environment variables, where the data modules read them."""
    try:
        items = dict(st.secrets)
    except Exception:  # no secrets file: plain environment variables still work
        return
    for k, v in items.items():
        if isinstance(v, (str, int, float)) and str(v).strip() and not os.environ.get(k):
            os.environ[k] = str(v)


def init_state() -> None:
    ss = st.session_state
    ss.setdefault("point", None)  # (lat, lon) of the selected spot
    ss.setdefault("center", None)  # map centre we asked for
    ss.setdefault("zoom", None)
    ss.setdefault("last_click", None)
    ss.setdefault("spots", {})  # point key -> results
    ss.setdefault("briefs", {})
    ss.setdefault("chats", {})
    ss.setdefault("compare", {})
    ss.setdefault("layer_snapshot", {})
    if ss.point is None and "lat" in st.query_params and "lon" in st.query_params:
        try:
            lat, lon = float(st.query_params["lat"]), float(st.query_params["lon"])
            if config.in_hyderabad(lat, lon):
                ss.point = (round(lat, 5), round(lon, 5))
                ss.center, ss.zoom = ss.point, 15
        except ValueError:
            pass


def select_point(lat: float, lon: float, zoom: int | None = None) -> None:
    ss = st.session_state
    ss.point = (round(lat, 5), round(lon, 5))
    ss.center = ss.point
    if zoom:
        ss.zoom = zoom
    st.query_params.update(lat=f"{ss.point[0]:.5f}", lon=f"{ss.point[1]:.5f}")


def pick(lat: float, lon: float) -> None:
    """Button callback: go to a search result and clear the search box."""
    select_point(lat, lon, zoom=15)
    st.session_state.search_q = ""


def jump(name: str) -> None:
    """Button callback for the quick picks: find the place and select it."""
    try:
        hits = place_src.search(name)
    except Exception as e:  # noqa: BLE001 - shown to the user
        st.session_state.flash = f"Search is unavailable right now ({e})."
        return
    if hits:
        select_point(hits[0].lat, hits[0].lon, zoom=15)
    else:
        st.session_state.flash = f"{name} was not found by the place search."


def pkey(p: tuple[float, float]) -> str:
    return f"{p[0]:.5f},{p[1]:.5f}"


def esc(s) -> str:
    return html.escape(str(s or ""))


CSS = f"""
<style>
.block-container {{ padding-top: 1.3rem; padding-bottom: 2.5rem; max-width: 1560px; }}
h1, h2, h3 {{ letter-spacing: .005em; }}
.hcl-title {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 2.55rem;
  line-height: .95; color: {INK}; margin: 0; }}
.hcl-sub {{ color: {SLATE}; font-size: 1.02rem; margin: .45rem 0 .9rem; max-width: 62ch; }}
.hcl-loc h2 {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 2rem;
  line-height: 1; margin: 0 0 .3rem; padding: 0; color: {INK}; }}
.hcl-addr {{ color: {SLATE}; font-size: .92rem; margin: 0; line-height: 1.35; }}
.hcl-coords {{ font-family: 'IBM Plex Mono', monospace; font-size: .84rem; color: {INK}; }}
.hcl-loc .hcl-addr + .hcl-addr {{ margin-top: .3rem; }}
.hcl-strip {{ display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px; margin: .9rem 0 1rem; }}
.hcl-tile {{ background: #fff; border: 1px solid {LINE}; border-top: 4px solid var(--tone); padding: .45rem .5rem .5rem; }}
.hcl-tile b {{ display: block; font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1.02rem; color: {INK}; }}
.hcl-tile span {{ display: block; font-size: .84rem; color: {INK}; line-height: 1.25; margin-top: .1rem; }}
.hcl-tile i {{ display: block; font-style: normal; font-size: .76rem; color: {SLATE}; margin-top: .2rem; }}
@media (max-width: 1100px) {{ .hcl-strip {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }} }}
@media (max-width: 520px) {{ .hcl-strip {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}

/* The site board: the AI brief, framed like the permit board on an Indian building site */
.st-key-site_board {{ background: #fff; border: 2px solid {GREEN}; border-radius: 4px; gap: 0; position: relative; }}
.hcl-board-head {{ background: {GREEN}; color: #fff; padding: .55rem 1rem .5rem 1.6rem; display: flex; flex-wrap: wrap;
  justify-content: space-between; align-items: baseline; gap: .2rem 1rem; position: relative; }}
.hcl-board-head::before, .hcl-board-head::after {{ content: ""; position: absolute; top: 50%; width: 7px; height: 7px;
  margin-top: -3.5px; border-radius: 50%; background: #CFE0D6; box-shadow: inset 0 0 0 1.5px #8FB3A0; }}
.hcl-board-head::before {{ left: .55rem; }}
.hcl-board-head::after {{ right: .55rem; }}
.hcl-board-head strong {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 1.4rem; letter-spacing: .02em; }}
.hcl-board-head span {{ font-size: .82rem; color: #D9E8DF; padding-right: .9rem; }}
.st-key-board_body {{ padding: .85rem 1.1rem 1rem; }}
.st-key-board_body h1, .st-key-board_body h2, .st-key-board_body h3 {{ font-size: 1.15rem; }}
.hcl-check {{ font-size: .84rem; color: {SLATE}; border-top: 1px dashed {LINE}; padding-top: .55rem; margin-top: .2rem; }}
.hcl-check b {{ color: {INK}; font-weight: 600; }}
.hcl-check .warn {{ color: {RED}; font-weight: 600; }}

.hcl-item {{ border-left: 3px solid var(--tone, {LINE}); padding: .1rem 0 .1rem .75rem; margin: 0 0 .9rem; }}
.hcl-item h4 {{ font-family: Barlow, sans-serif; font-weight: 600; font-size: 1rem; margin: 0; padding: 0; color: {INK}; }}
.hcl-item p {{ margin: .15rem 0 0; font-size: .9rem; color: {INK}; line-height: 1.4; }}
.hcl-item .muted {{ color: {SLATE}; font-size: .84rem; }}
.hcl-source {{ font-size: .78rem; color: {SLATE}; border-top: 1px solid {LINE}; padding-top: .5rem; margin-top: .6rem; line-height: 1.4; }}
.hcl-note {{ font-size: .88rem; color: {INK}; background: #F6F7F6; border: 1px solid {LINE}; padding: .55rem .7rem; margin: .2rem 0 .8rem; }}
.hcl-reading {{ border: 1px solid {LINE}; border-left: 4px solid var(--tone); background: #fff; padding: .6rem .8rem; margin: .4rem 0 .8rem; }}
.hcl-reading b {{ display: block; font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1.15rem; }}
.hcl-reading p {{ margin: .2rem 0 0; font-size: .88rem; line-height: 1.4; }}
.hcl-legend {{ display: flex; flex-wrap: wrap; gap: .35rem 1.1rem; font-size: .84rem; color: {INK}; margin: .5rem 0 .2rem; }}
.hcl-legend span {{ display: inline-flex; align-items: center; gap: .4rem; }}
.hcl-sw {{ display: inline-block; width: 18px; height: 10px; }}
.hcl-layers {{ font-size: .8rem; color: {SLATE}; line-height: 1.45; }}
.hcl-intro li {{ margin-bottom: .2rem; }}
[data-testid="stTab"] p {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1.05rem; }}
/* keep the map in view while the details panel scrolls (wide screens only) */
@media (min-width: 900px) {{
  [data-testid="stColumn"]:has(.st-key-map_col) {{ position: sticky; top: 3.2rem; align-self: flex-start; }}
}}
</style>
"""


# ---------------------------------------------------------------- header + search
def header() -> None:
    left, right = st.columns([1.55, 1], gap="large", vertical_alignment="bottom")
    with left:
        st.markdown(
            '<h1 class="hcl-title">Hyderabad Construction Live</h1>'
            '<p class="hcl-sub">Click any spot in Hyderabad to see construction and road works there, '
            "from live public sources, with an AI brief that names the source of every point.</p>",
            unsafe_allow_html=True,
        )
    with right:
        q = st.text_input("Find a place in Hyderabad", placeholder="Kokapet, Gachibowli, Uppal…", key="search_q")
    if q and len(q.strip()) >= 3:
        try:
            hits = place_src.search(q.strip())
        except Exception as e:  # noqa: BLE001 - show any search problem as a message
            st.warning(f"Search is unavailable right now ({e}).")
            return
        if not hits:
            st.info(f"No place called “{q.strip()}” was found inside the Hyderabad area.")
            return
        cols = st.columns(min(len(hits), 4))
        for i, h in enumerate(hits[:4]):
            label = f"{h.name}, {h.detail}" if h.detail else h.name
            cols[i].button(label[:70], key=f"hit_{i}_{h.lat}_{h.lon}", width="stretch", on_click=pick,
                           args=(h.lat, h.lon))


# ---------------------------------------------------------------- city-wide layers (background)
def layer_snapshot() -> dict:
    """Layers load in the background; each visitor keeps one copy so the map does not reset on its own."""
    snap = st.session_state.layer_snapshot
    for name in ("construction", "roadworks"):
        if name not in snap:
            layers.start(name)
            res = layers.peek(name)
            if res is not None:
                snap[name] = res
    if len(snap) < 2:
        _poll_layers()
    return snap


@st.fragment(run_every="3s")
def _poll_layers() -> None:
    if all(layers.peek(n) is not None for n in ("construction", "roadworks")):
        st.rerun()


def _cons_style(feature: dict) -> dict:
    line = feature["geometry"]["type"] == "LineString"
    return {"color": RUST, "weight": 3 if line else 1.2, "opacity": 0.95, "fillColor": RUST,
            "fillOpacity": 0.32, "dashArray": "6 4" if line else None}


def _rw_style(feature: dict) -> dict:
    p = feature["properties"]
    colour = {"roadWorks": AMBER, "roadClosed": RED, "laneClosed": "#D9730D"}.get(p.get("category"), AMBER)
    return {"color": colour, "weight": 5, "opacity": 0.95, "dashArray": "2 7" if p.get("when") == "future" else None}


def build_map(snap: dict) -> folium.Map:
    m = folium.Map(
        location=config.CENTER, zoom_start=11, tiles=None, min_zoom=10, max_zoom=19,
        max_bounds=True, min_lat=config.SOUTH, max_lat=config.NORTH, min_lon=config.WEST, max_lon=config.EAST,
        control_scale=True, prefer_canvas=True,
    )
    # OpenStreetMap tiles, greyed down so construction and road works stand out (switchable to full colour).
    m.get_root().header.add_child(
        folium.Element("<style>.hcl-muted{filter:grayscale(.92) contrast(.88) brightness(1.07);}</style>"))
    folium.TileLayer("OpenStreetMap", name="Street map, muted", class_name="hcl-muted").add_to(m)
    folium.TileLayer("OpenStreetMap", name="Street map, full colour").add_to(m)
    cons, rw = snap.get("construction"), snap.get("roadworks")
    if cons is not None and cons.status == "ok":
        folium.GeoJson(
            cons.data.geojson, name="Mapped construction (OpenStreetMap)", style_function=_cons_style,
            marker=folium.CircleMarker(radius=4, weight=1, color="#fff", fill=True, fill_color=RUST, fill_opacity=0.9),
            tooltip=folium.GeoJsonTooltip(fields=["label", "name"], labels=False),
        ).add_to(m)
    if rw is not None and rw.status == "ok":
        folium.GeoJson(
            rw.data.geojson, name="Road works and closures (TomTom)", style_function=_rw_style,
            marker=folium.CircleMarker(radius=5, weight=1.5, color="#fff", fill=True, fill_color=AMBER, fill_opacity=1),
            tooltip=folium.GeoJsonTooltip(fields=["label", "description", "from", "to"],
                                          aliases=["", "", "From", "To"], labels=True),
        ).add_to(m)
    folium.LayerControl(collapsed=True, position="topright").add_to(m)
    return m


def selection_layer() -> folium.FeatureGroup:
    fg = folium.FeatureGroup(name="Selected spot")
    p = st.session_state.point
    if p:
        folium.Circle(p, radius=config.ROADWORKS_RADIUS_M, color=INK, weight=1, opacity=0.5, dash_array="2 6",
                      fill=False, interactive=False).add_to(fg)
        folium.Circle(p, radius=config.OSM_RADIUS_M, color=INK, weight=1.6, opacity=0.9, dash_array="7 5",
                      fill=True, fill_color=INK, fill_opacity=0.04, interactive=False).add_to(fg)
        folium.Marker(
            p,
            icon=folium.DivIcon(
                html=(f'<div style="width:22px;height:22px;border-radius:50%;border:3px solid {INK};'
                      'background:rgba(255,255,255,.75);box-shadow:0 0 0 2px #fff;"></div>'),
                icon_size=(22, 22), icon_anchor=(11, 11),
            ),
        ).add_to(fg)
        results = st.session_state.spots.get(pkey(p))
        osm = (results or {}).get("osm")
        if osm is not None and osm.data:
            for s in osm.data.sites[:12]:
                folium.CircleMarker((s.lat, s.lon), radius=6, color="#fff", weight=2, fill=True, fill_color=RUST,
                                    fill_opacity=1, tooltip=f"{s.label}{': ' + s.name if s.name else ''}").add_to(fg)
    return fg


def render_map(snap: dict) -> None:
    out = st_folium(
        build_map(snap), key="hcl_map", height=580, use_container_width=True,
        returned_objects=["last_clicked"], feature_group_to_add=selection_layer(),
        center=st.session_state.center, zoom=st.session_state.zoom,
    )
    clicked = (out or {}).get("last_clicked")
    if clicked:
        c = (round(clicked["lat"], 5), round(clicked["lng"], 5))
        if c != st.session_state.last_click:
            st.session_state.last_click = c
            if config.in_hyderabad(*c):
                select_point(*c)
                st.rerun()
            else:
                st.toast("That spot is outside the Hyderabad area this app covers.")


def render_legend(snap: dict) -> None:
    st.markdown(
        '<div class="hcl-legend">'
        f'<span><i class="hcl-sw" style="background:{RUST};opacity:.75"></i>Mapped construction (OpenStreetMap)</span>'
        f'<span><i class="hcl-sw" style="height:4px;background:{AMBER}"></i>Road works (TomTom)</span>'
        f'<span><i class="hcl-sw" style="height:4px;background:{RED}"></i>Road or lane closed (TomTom)</span>'
        f'<span><i class="hcl-sw" style="height:0;border-top:2px dashed {INK}"></i>{config.OSM_RADIUS_M} m around your spot</span>'
        "</div>",
        unsafe_allow_html=True,
    )
    lines = []
    for name, title in (("construction", "Construction layer"), ("roadworks", "Road works layer")):
        res = snap.get(name)
        if res is None:
            lines.append(f"{title}: loading…")
        elif res.status in ("ok", "empty"):
            n = res.data.feature_count if res.data else 0
            when = f", data as of {ai.ist(res.as_of)}" if res.as_of else f", checked {ai.ist(res.fetched_at)}"
            lines.append(f"{title}: {n:,} features from {res.meta.name}{when}")
        elif res.status == "not_configured":
            lines.append(f"{title}: off. {res.message}")
        else:
            lines.append(f"{title}: couldn't load. {res.message}")
    c1, c2 = st.columns([4, 1], vertical_alignment="center")
    c1.markdown('<div class="hcl-layers">' + "<br>".join(esc(x) for x in lines) + "</div>", unsafe_allow_html=True)
    if len(snap) == 2 and c2.button("Refresh layers", width="stretch"):
        st.session_state.layer_snapshot = {}
        for n in ("construction", "roadworks"):
            layers.start(n, refresh_after_s=0)
        st.rerun()


# ---------------------------------------------------------------- right-hand panel
def render_intro() -> None:
    st.markdown("### Pick a spot")
    st.markdown(
        '<div class="hcl-intro">Click anywhere inside the Hyderabad area. For that spot you get:<ul>'
        "<li>live road works and closures within 1.5 km (TomTom)</li>"
        "<li>construction mapped within 500 m (OpenStreetMap)</li>"
        "<li>a satellite before-and-after with a change reading (Sentinel-2)</li>"
        "<li>projects from your RERA list and recent local news</li>"
        "<li>an AI site brief that names the source of every point</li></ul></div>",
        unsafe_allow_html=True,
    )
    st.caption("Or jump to a part of the city with a lot of new building:")
    cols = st.columns(4)
    for i, name in enumerate(["Kokapet", "Tellapur", "Gachibowli", "Shamshabad"]):
        cols[i].button(name, key=f"jump_{name}", width="stretch", on_click=jump, args=(name,))


def get_results(p: tuple[float, float], fresh: bool = False) -> dict[str, SourceResult]:
    k = pkey(p)
    if not fresh and k in st.session_state.spots:
        return st.session_state.spots[k]
    started = time.time()
    with st.status("Checking live sources for this spot…", expanded=True) as status:
        def done(name: str, res: SourceResult) -> None:
            line, _tone = tile_status(name, res) if name != "place" else (
                "found" if res.status == "ok" else res.status, "")
            took = f" ({res.seconds:.1f} s)" if res.seconds else ""
            status.write(f"{SOURCE_LABELS[name]}: {line}{took}")

        results = fetch_all(p[0], p[1], on_done=done, fresh=fresh)
        status.update(label=f"Checked {len(results)} sources in {time.time() - started:.1f} s",
                      state="complete", expanded=False)
    st.session_state.spots[k] = results
    st.session_state.briefs.pop(k, None)
    # Run the page again so the map also shows what was found around the spot.
    st.rerun()


def render_location(p, results) -> None:
    place = results.get("place")
    title = "This spot"
    addr = ""
    if place is not None and place.status == "ok":
        title = place.data.locality or place.data.city or "This spot"
        addr = place.data.display_name
    elif place is not None and place.message:
        addr = place.message
    checked = min((r.fetched_at for r in results.values() if r.fetched_at), default=None)
    osm_link = f"https://www.openstreetmap.org/?mlat={p[0]}&mlon={p[1]}#map=17/{p[0]}/{p[1]}"
    gm_link = f"https://www.google.com/maps/search/?api=1&query={p[0]},{p[1]}"
    cop_link = f"https://browser.dataspace.copernicus.eu/?zoom=15&lat={p[0]}&lng={p[1]}"
    left, right = st.columns([3.2, 1], vertical_alignment="bottom")
    left.markdown(
        f'<div class="hcl-loc"><h2>{esc(title)}</h2><p class="hcl-addr">{esc(addr)}</p>'
        f'<p class="hcl-addr"><span class="hcl-coords">{p[0]:.5f}° N, {p[1]:.5f}° E</span>'
        f'{", checked " + esc(ago(checked)) if checked else ""}. Open in '
        f'<a href="{osm_link}" target="_blank">OpenStreetMap</a>, <a href="{gm_link}" target="_blank">Google Maps</a> or '
        f'<a href="{cop_link}" target="_blank">Copernicus Browser</a>.</p></div>',
        unsafe_allow_html=True,
    )
    if right.button("Check again", width="stretch", help="Ask the live sources again (the satellite check is kept)."):
        get_results(p, fresh=True)  # reruns the page when done


def render_strip(results) -> None:
    tones = {"found": INK, "none": "#AAB3AE", "setup": AMBER, "error": RED, "wait": LINE}
    tiles = []
    for name, title in SOURCES:
        res = results.get(name)
        line, tone = tile_status(name, res)
        fresh = FRESHNESS.get(name, "")
        tiles.append(f'<div class="hcl-tile" style="--tone:{tones[tone]}"><b>{esc(title)}</b>'
                     f"<span>{esc(line)}</span><i>{esc(fresh)}</i></div>")
    st.markdown('<div class="hcl-strip">' + "".join(tiles) + "</div>", unsafe_allow_html=True)


def render_board(p, results) -> None:
    k = pkey(p)
    llm = get_llm()
    facts = ai.build_facts(p[0], p[1], results)
    with st.container(key="site_board"):
        model_label = llm.label.replace(" · ", ", ") if llm else "AI is off"
        st.markdown(f'<div class="hcl-board-head"><strong>AI site brief</strong><span>{esc(model_label)}</span></div>',
                    unsafe_allow_html=True)
        with st.container(key="board_body"):
            if llm is None:
                st.markdown(
                    "The AI brief needs a GenAI key. Add a free **GEMINI_API_KEY** to the app secrets "
                    "(or an OpenAI or Anthropic key). All the live data below still works without it."
                )
                return
            entry = st.session_state.briefs.get(k)
            if entry is None or entry.get("again"):
                again = bool(entry and entry.get("again"))
                with st.spinner("Writing the brief from the data above…"):
                    try:
                        text = ai.write_brief(llm, facts, fresh=again)
                        entry = {"text": text, "model": llm.label, "at": now_iso()}
                    except LLMError as e:
                        entry = {"error": str(e)}
                st.session_state.briefs[k] = entry
            if "error" in entry:
                st.error(f"The AI brief couldn't be written: {entry['error']}")
            else:
                st.markdown(entry["text"])
                g = ai.grounding_check(entry["text"], facts)
                parts = []
                if g.numbers_checked:
                    if g.unmatched:
                        parts.append(f'<span class="warn">{len(g.unmatched)} of {g.numbers_checked} figures were not '
                                     f'found in the source data ({esc(", ".join(g.unmatched))}). Treat them with caution.</span>')
                    else:
                        parts.append(f"<b>All {g.numbers_checked} figures</b> match the source data.")
                else:
                    parts.append("No figures to check.")
                parts.append("Every data point carries a source tag." if g.untagged_points == 0 else
                             f'<span class="warn">{g.untagged_points} point(s) have no source tag.</span>')
                parts.append(f"Written {esc(ai.ist(entry['at']))} by {esc(entry['model'].replace(' · ', ', '))}.")
                st.markdown('<div class="hcl-check">Automatic check: ' + " ".join(parts) + "</div>",
                            unsafe_allow_html=True)
            if st.button("Write it again", key=f"regen_{k}", type="tertiary"):
                st.session_state.briefs[k] = {"again": True}
                st.rerun()

            chat = st.session_state.chats.setdefault(k, [])
            thread = st.container()  # keeps questions and answers above the input box
            with thread:
                for q, a in chat:
                    st.chat_message("user").markdown(q)
                    st.chat_message("assistant").markdown(a)
            question = st.chat_input("Ask about this spot, for example: is any road closed nearby?", key=f"ask_{k}")
            if question:
                with thread:
                    st.chat_message("user").markdown(question)
                    with st.chat_message("assistant"):
                        with st.spinner("Checking the data…"):
                            try:
                                answer = ai.answer_question(llm, facts, question, chat)
                            except LLMError as e:
                                answer = f"The AI couldn't answer: {e}"
                        st.markdown(answer)
                chat.append((question, answer))


def foot(res: SourceResult | None) -> None:
    if res is not None:
        st.markdown(f'<div class="hcl-source">{esc(source_line(res))} {esc(res.meta.freshness_note)}</div>',
                    unsafe_allow_html=True)


def status_note(res: SourceResult | None) -> bool:
    """Shows the message for anything other than a successful result. Returns True when there is data to show."""
    if res is None:
        st.markdown('<div class="hcl-note">Not checked yet.</div>', unsafe_allow_html=True)
        return False
    if res.status != "ok":
        st.markdown(f'<div class="hcl-note">{esc(res.message or "No data.")}</div>', unsafe_allow_html=True)
        return False
    return True


def tab_roadworks(res) -> None:
    if status_note(res):
        for i in res.data.incidents:
            tone = {"roadWorks": AMBER, "roadClosed": RED, "laneClosed": "#D9730D"}.get(i.category, AMBER)
            where = ", ".join(x for x in [", ".join(i.roads), f"from {i.from_}" if i.from_ else "",
                                          f"to {i.to}" if i.to else ""] if x)
            when = []
            when.append("Active now" if i.time_validity == "present" else "Planned" if i.time_validity == "future" else "")
            if i.start_time:
                when.append(f"started {ai.ist(i.start_time)}" if i.time_validity == "present" else f"starts {ai.ist(i.start_time)}")
            when.append(f"ends {ai.ist(i.end_time)}" if i.end_time else "end not stated")
            extra = []
            if i.length_m:
                extra.append(f"{i.length_m:,.0f} m of road")
            if i.delay_s:
                extra.append(f"delay about {round(i.delay_s / 60)} min")
            if i.last_report_time:
                extra.append(f"last report {ai.ist(i.last_report_time)}")
            st.markdown(
                f'<div class="hcl-item" style="--tone:{tone}"><h4>{esc(i.category_label)}, {esc(distance(i.distance_m))}</h4>'
                f"<p>{esc(i.description)}</p>"
                + (f"<p>{esc(where)}</p>" if where else "")
                + f'<p class="muted">{esc(", ".join(w for w in when if w))}'
                + (f". {esc(', '.join(extra))}" if extra else "") + "</p></div>",
                unsafe_allow_html=True,
            )
    foot(res)


def tab_osm(res) -> None:
    if res is not None and res.data and res.data.admin_areas:
        names = " › ".join(a.name for a in res.data.admin_areas)
        st.markdown(f'<p class="hcl-addr" style="margin-bottom:.6rem">Admin areas in OpenStreetMap: {esc(names)}</p>',
                    unsafe_allow_html=True)
        if res.data.ghmc_split_note:
            st.markdown(
                '<div class="hcl-note">OpenStreetMap may still show the old GHMC limits. Since 11 February 2026 that '
                "area is split into three corporations: Greater Hyderabad (GHMC), Cyberabad (CMC) and Malkajgiri (MMC)."
                "</div>", unsafe_allow_html=True)
    if status_note(res):
        for s in res.data.sites:
            details = "; ".join(f"{k}: {v}" for k, v in s.details)
            edited = f"Last edited in OpenStreetMap {ai.ist(s.last_edited, with_time=False)}" if s.last_edited else ""
            st.markdown(
                f'<div class="hcl-item" style="--tone:{RUST}"><h4>{esc(s.label)}{": " + esc(s.name) if s.name else ""}</h4>'
                f"<p>{esc(distance(s.distance_m, s.inside).capitalize())}"
                + (f". {esc(details)}" if details else "") + "</p>"
                f'<p class="muted">{esc(edited)}. <a href="{esc(s.url)}" target="_blank">Open {esc(s.id)}</a></p></div>',
                unsafe_allow_html=True,
            )
    foot(res)


def index_chart(series) -> alt.Chart | None:
    rows = []
    for pt in series:
        a = datetime.fromisoformat(pt.start.replace("Z", "+00:00"))
        b = datetime.fromisoformat(pt.end.replace("Z", "+00:00"))
        mid = (a + (b - a) / 2).replace(tzinfo=None)
        rows.append({"month": mid, "series": "Vegetation (NDVI)", "short": "Vegetation", "value": pt.ndvi,
                     "clear": pt.valid_pct})
        rows.append({"month": mid, "series": "Built-up (NDBI)", "short": "Built-up", "value": pt.ndbi,
                     "clear": pt.valid_pct})
    df = pd.DataFrame(rows)
    if df.empty or df["value"].notna().sum() == 0:
        return None
    x = alt.X("month:T", title=None, axis=alt.Axis(format="%b %y", labelColor=SLATE, tickColor=LINE, domainColor=LINE,
                                                  grid=False, labelFont="Barlow", labelFontSize=12))
    y = alt.Y("value:Q", title="Index value", axis=alt.Axis(labelColor=SLATE, titleColor=SLATE, gridColor="#E9ECEA",
                                                            domain=False, ticks=False, tickCount=5, labelFont="Barlow",
                                                            titleFont="Barlow", titleFontWeight=500))
    colour = alt.Color("series:N", scale=alt.Scale(domain=["Vegetation (NDVI)", "Built-up (NDBI)"], range=[TEAL, RUST]),
                       legend=alt.Legend(title=None, orient="top", direction="horizontal", labelFont="Barlow",
                                         labelFontSize=12, labelColor=INK, symbolType="stroke", symbolStrokeWidth=3))
    base = alt.Chart(df)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#C9CFCB", strokeWidth=1).encode(y="y:Q")
    lines = base.mark_line(strokeWidth=2, invalid="break-paths-show-domains").encode(x=x, y=y, color=colour)
    pts = base.transform_filter("isValid(datum.value)").mark_point(filled=True, size=70, stroke="#fff",
                                                                   strokeWidth=1.5, opacity=1).encode(x=x, y=y, color=colour)
    labels = (base.transform_filter("isValid(datum.value)")
              .transform_window(rank="rank()", sort=[alt.SortField("month", order="descending")], groupby=["series"])
              .transform_filter("datum.rank == 1")
              .mark_text(align="left", dx=8, font="Barlow", fontSize=12, color=INK)
              .encode(x=x, y=y, text="short:N"))
    hover = alt.selection_point(fields=["month"], nearest=True, on="pointerover", clear="pointerout", empty=False)
    rule = (base.transform_pivot("short", value="value", groupby=["month", "clear"])
            .mark_rule(color=SLATE, strokeWidth=1)
            .encode(x=x, opacity=alt.when(hover).then(alt.value(0.55)).otherwise(alt.value(0)),
                    tooltip=[alt.Tooltip("month:T", title="Month", format="%b %Y"),
                             alt.Tooltip("Vegetation:Q", title="Vegetation (NDVI)", format=".2f"),
                             alt.Tooltip("Built-up:Q", title="Built-up (NDBI)", format=".2f"),
                             alt.Tooltip("clear:Q", title="Clear pixels (%)")])
            .add_params(hover))
    return ((zero + lines + pts + labels + rule)
            .properties(height=220, padding={"left": 4, "right": 74, "top": 4, "bottom": 4})
            .configure_view(stroke=None)
            .configure(background="#FFFFFF", font="Barlow"))


def tab_satellite(p, res) -> None:
    k = pkey(p)
    if res is not None and res.status == "not_configured":
        status_note(res)
        st.link_button("See this spot in Copernicus Browser (free, no key)",
                       f"https://browser.dataspace.copernicus.eu/?zoom=15&lat={p[0]}&lng={p[1]}")
        foot(res)
        return
    if not status_note(res):
        foot(res)
        return
    d = res.data
    c1, c2 = st.columns(2)
    for col, scene, label in ((c1, d.earlier, "About a year ago"), (c2, d.latest, "Latest clear pass")):
        with col:
            if scene and scene.image:
                cc = f", tile cloud {scene.cloud_cover:.0f}%" if scene.cloud_cover is not None else ""
                st.image(with_crosshair(scene.image, d.image_box_m), caption=f"{label}: {ai.ist(scene.date)}{cc}",
                         width="stretch")
            else:
                st.markdown(f'<div class="hcl-note">{label}: no clear picture in the search window.</div>',
                            unsafe_allow_html=True)
    tone = {"change": RUST, "stable": TEAL, "insufficient": "#AAB3AE"}[d.reading.level]
    st.markdown(f'<div class="hcl-reading" style="--tone:{tone}"><b>{esc(d.reading.headline)}</b>'
                f"<p>{esc(d.reading.detail)}</p></div>", unsafe_allow_html=True)

    chart = index_chart(d.series)
    if chart is not None:
        st.markdown(f"**Vegetation and built-up index, monthly median of a {d.stats_box_m} m square**")
        st.altair_chart(chart, width="stretch", theme=None)
        st.caption("Gaps are months when clouds hid this spot. Vegetation falling while built-up rises often means "
                   "land clearing or construction.")
        with st.expander("Show the numbers"):
            st.dataframe(pd.DataFrame([{"From": x.start[:10], "To": x.end[:10],
                                        "Vegetation (NDVI)": None if x.ndvi is None else round(x.ndvi, 3),
                                        "Built-up (NDBI)": None if x.ndbi is None else round(x.ndbi, 3),
                                        "Clear pixels (%)": x.valid_pct} for x in d.series]), hide_index=True)

    llm = get_llm()
    if llm and d.latest and d.earlier and d.latest.image and d.earlier.image:
        cmp = st.session_state.compare.get(k)
        if cmp is None and st.button("Compare the two pictures with AI", key=f"cmp_{k}"):
            with st.spinner("The AI is looking at both pictures…"):
                try:
                    text = ai.compare_images(llm, with_crosshair(d.earlier.image, d.image_box_m),
                                             with_crosshair(d.latest.image, d.image_box_m),
                                             ai.ist(d.earlier.date), ai.ist(d.latest.date), d.image_box_m)
                    cmp = {"text": text, "model": llm.label}
                except LLMError as e:
                    cmp = {"error": str(e)}
            st.session_state.compare[k] = cmp
        if cmp:
            if "error" in cmp:
                st.error(f"The AI couldn't compare the pictures: {cmp['error']}")
            else:
                st.markdown(f'<div class="hcl-reading" style="--tone:{GREEN}"><b>AI reading of the two pictures</b>'
                            f"<p>{esc(cmp['text'])}</p><p class='muted'>By {esc(cmp['model'].replace(' · ', ', '))}. "
                            "It can be wrong; look at the pictures yourself.</p></div>", unsafe_allow_html=True)
    foot(res)


def tab_rera(p, res) -> None:
    if status_note(res):
        for r in res.data.projects:
            bits = [x for x in [r.promoter, r.project_type, r.locality] if x]
            meta_line = [f"RERA no. {r.rera_number}"]
            if r.proposed_completion:
                meta_line.append(f"proposed completion {r.proposed_completion}")
            if r.status:
                meta_line.append(r.status)
            checked = f"Checked on the TG-RERA portal {r.checked_on}" if r.checked_on else "Check date not recorded"
            link = f' <a href="{esc(r.rera_url)}" target="_blank">Open on TG-RERA</a>' if r.rera_url else ""
            st.markdown(
                f'<div class="hcl-item" style="--tone:{GREEN}"><h4>{esc(r.project_name)}, {esc(distance(r.distance_m))}</h4>'
                f"<p>{esc(', '.join(bits))}</p><p>{esc('; '.join(meta_line))}</p>"
                f'<p class="muted">{esc(checked)}.{link}</p></div>', unsafe_allow_html=True)
    st.markdown(
        f'<p class="hcl-addr">Add projects to <code>data/rera_projects.csv</code> from the '
        f'<a href="https://rera.telangana.gov.in/" target="_blank">TG-RERA portal</a>. '
        f"Coordinates of this spot for your list: <code>{p[0]:.5f}, {p[1]:.5f}</code></p>",
        unsafe_allow_html=True)
    foot(res)


def tab_news(res) -> None:
    if status_note(res):
        for a in res.data.articles:
            when = ai.ist(a.seen_at, with_time=False) or "date not given"
            st.markdown(
                f'<div class="hcl-item"><h4><a href="{esc(a.url)}" target="_blank">{esc(a.title)}</a></h4>'
                f'<p class="muted">{esc(a.domain)}, {esc(when)}</p></div>', unsafe_allow_html=True)
        st.caption(f"Matched on the place name “{res.data.place}”, so a story may be about a nearby part of the city.")
    foot(res)


def tab_verify() -> None:
    st.markdown(
        '<div class="hcl-item" style="--tone:#AAB3AE"><h4>Building permissions</h4>'
        "<p>Telangana's BuildNow portal issues building and layout permissions in the Hyderabad area. It replaced "
        "TG-bPASS for new applications on 15 December 2025. Look up a permit by its BP number on the portal.</p>"
        '<p><a href="https://buildnow.telangana.gov.in/" target="_blank">Open BuildNow</a></p></div>'
        '<div class="hcl-item" style="--tone:#AAB3AE"><h4>Real-estate projects</h4>'
        "<p>Check a project's registration and quarterly progress reports on the TG-RERA portal.</p>"
        '<p><a href="https://rera.telangana.gov.in/" target="_blank">Open TG-RERA</a></p></div>'
        '<div class="hcl-item" style="--tone:#AAB3AE"><h4>Civic body</h4>'
        "<p>Since 11 February 2026 the old GHMC area is split into three corporations: Greater Hyderabad (GHMC), "
        "Cyberabad (CMC) and Malkajgiri (MMC).</p></div>",
        unsafe_allow_html=True,
    )
    st.caption("These are fixed reference notes, not live data.")


def render_tabs(p, results) -> None:
    def count(name):
        r = results.get(name)
        if r is None or r.status != "ok" or not r.data:
            return ""
        n = {"roadworks": lambda d: len(d.incidents), "osm": lambda d: len(d.sites),
             "rera": lambda d: len(d.projects), "news": lambda d: len(d.articles)}.get(name)
        return f" ({n(r.data)})" if n else ""

    tabs = st.tabs([f"Road works{count('roadworks')}", f"Sites{count('osm')}", "Satellite",
                    f"RERA{count('rera')}", f"News{count('news')}", "Verify"])
    with tabs[0]:
        tab_roadworks(results.get("roadworks"))
    with tabs[1]:
        tab_osm(results.get("osm"))
    with tabs[2]:
        tab_satellite(p, results.get("satellite"))
    with tabs[3]:
        tab_rera(p, results.get("rera"))
    with tabs[4]:
        tab_news(results.get("news"))
    with tabs[5]:
        tab_verify()


def render_panel() -> None:
    flash = st.session_state.pop("flash", None)
    if flash:
        st.warning(flash)
    p = st.session_state.point
    if p is None:
        render_intro()
        return
    results = get_results(p)
    render_location(p, results)
    render_strip(results)
    render_board(p, results)
    st.write("")
    render_tabs(p, results)


# ---------------------------------------------------------------- sidebar
def render_sidebar() -> None:
    llm = get_llm()
    try:
        rera_count = len(rera_src.load()[0])
        rera_line = f"{rera_count} project(s) in your list"
    except Exception as e:  # noqa: BLE001
        rera_line = f"couldn't read the list ({e})"
    rows = [
        ("GenAI", f"ready: {PROVIDER_NAMES[llm.provider]}, {llm.model}" if llm else "missing: add GEMINI_API_KEY"),
        ("Road works", "ready" if config.setting("TOMTOM_API_KEY") else "missing: add TOMTOM_API_KEY"),
        ("Satellite", "ready" if sat_src.configured() else "missing: add CDSE_CLIENT_ID and CDSE_CLIENT_SECRET"),
        ("OpenStreetMap", "ready" + ("" if config.setting("CONTACT_EMAIL") else " (add CONTACT_EMAIL, their policy asks for it)")),
        ("RERA list", rera_line),
    ]
    with st.sidebar:
        st.markdown("### Setup")
        for name, value in rows:
            st.markdown(f"**{name}**: {value}")
        st.markdown("### How the AI stays honest")
        st.markdown(
            "- It only sees the data fetched for the spot, as JSON.\n"
            "- Every point must carry a source tag such as [TomTom] or [OSM].\n"
            "- An automatic check compares every figure in the brief with the source data.\n"
            "- Empty sources are reported as gaps, never as proof that nothing is there.\n"
            "- Satellite readings are signals, and the AI picture comparison is labelled as an interpretation."
        )
        st.markdown("### About")
        st.markdown(
            "Python, Streamlit, Folium and GenAI. Data: TomTom, OpenStreetMap, Copernicus Sentinel-2, GDELT and "
            "your TG-RERA list. Don't copy data from this app into a client's map; follow each source's licence.\n\n"
            "Built by Manoj Kumar Gudla."
        )
        if st.button("Clear cached data"):
            st.session_state.spots.clear()
            st.session_state.briefs.clear()
            st.rerun()


# ---------------------------------------------------------------- page
load_secrets()
init_state()
st.markdown(CSS, unsafe_allow_html=True)
header()
snapshot = layer_snapshot()
col_map, col_panel = st.columns([1.42, 1], gap="large")
with col_map:
    with st.container(key="map_col"):
        render_map(snapshot)
        render_legend(snapshot)
with col_panel:
    render_panel()
render_sidebar()
