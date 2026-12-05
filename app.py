"""Hyderabad Construction Live

Click any spot in Hyderabad to see construction, road works, satellite change and site-plan news there,
from live public sources, with an AI site brief (GenAI) that cites a source for every point.
Part of maNOWj GeoIntel, by Manoj Kumar Gudla.

Run locally:  streamlit run app.py
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load_fresh_code() -> None:
    """After a push, Streamlit Cloud runs the new app.py but keeps the old hcl modules in memory, so the app
    would run half old and half new. When any hcl file has changed, forget them all so they load again."""
    digest = hashlib.sha1()
    for f in sorted((HERE / "hcl").rglob("*.py")):
        digest.update(f.read_bytes())
    version = digest.hexdigest()
    loaded = sys.modules.get("hcl")
    if loaded is not None and getattr(loaded, "CODE_VERSION", None) != version:
        for name in [m for m in sys.modules if m == "hcl" or m.startswith("hcl.")]:
            del sys.modules[name]
    import hcl

    hcl.CODE_VERSION = version


_load_fresh_code()

import altair as alt  # noqa: E402
import folium  # noqa: E402
from branca.element import MacroElement  # noqa: E402
from jinja2 import Template  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
import streamlit.components.v1 as components  # noqa: E402
from streamlit_folium import st_folium  # noqa: E402

from hcl import city, config, layers, live, locate, model3d, portals, project, report, siteplan  # noqa: E402
from hcl.ai import brief as ai  # noqa: E402
from hcl.ai import details as ai_details  # noqa: E402
from hcl.ai.llm import PROVIDER_NAMES, LLMError, get_llm  # noqa: E402
from hcl.models import SourceResult  # noqa: E402
from hcl.present import FRESHNESS, ago, compare_html, distance, source_line, tile_status, with_crosshair  # noqa: E402
from hcl.sources import place as place_src  # noqa: E402
from hcl.sources import rera as rera_src  # noqa: E402
from hcl.sources import satellite as sat_src  # noqa: E402
from hcl.sources import building as bld_src  # noqa: E402
from hcl.sources import meta as src_meta  # noqa: E402
from hcl.sources.osm import BUILDING_NEAR_M  # noqa: E402

# Palette
INK, SLATE, LINE = "#1F2428", "#5B646B", "#D3D8D5"
GREEN = "#1E5E45"  # site-board green
RUST = "#C2410C"  # construction
AMBER = "#E0A000"  # road works
RED = "#C0392B"  # closures / errors
TEAL = "#00897B"  # vegetation series

SOURCES = [  # (key in results, tile title)
    ("building", "Building"),
    ("plans", "Plans and docs"),
    ("roadworks", "Road works"),
    ("osm", "Mapped sites"),
    ("satellite", "Satellite"),
    ("rera", "RERA"),
    ("news", "News"),
    ("web", "Approvals news"),
]
log = logging.getLogger("hcl")
ALL_SOURCES = ["place", "building", "osm", "roadworks", "rera", "web", "news", "plans", "satellite"]
BRIEF_WAIT_S = 12  # the AI brief starts when every source is in, or after this long once the address and map are in
SOURCE_LABELS = {
    "place": "Address (OpenStreetMap)",
    "osm": "Mapped construction (OpenStreetMap)",
    "roadworks": "Road works (TomTom)",
    "satellite": "Satellite (Sentinel-2)",
    "rera": "RERA list",
    "news": "News (GDELT)",
    "web": "Approvals news (Google News)",
    "building": "Building outline (OpenStreetMap)",
    "plans": "Plans and documents (web search)",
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
    ss.setdefault("brief_gen", {})  # point key -> how many times "Write it again" was pressed
    ss.setdefault("drawn", {})  # point key -> the map and site plan sheet already show the building
    ss.setdefault("took", {})  # point key -> seconds all the live checks took
    ss.setdefault("chats", {})
    ss.setdefault("compare", {})
    ss.setdefault("layer_snapshot", {})  # the copy the map draws: changes only when the map moves anyway
    ss.setdefault("live_snapshot", {})  # the newest copy: the live counts and the header follow this one
    ss.setdefault("search_hits", None)  # results waiting for a pick
    ss.setdefault("search_msg", None)  # (level, text) shown under the search box
    ss.setdefault("located", None)  # how the current spot was found, when it came from the search box
    ss.setdefault("url_point", None)  # the spot the address bar shows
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
    if ss.get("live_snapshot"):  # the map re-centres now, so it can take the newest layers without a jump
        ss.layer_snapshot = {**ss.layer_snapshot, **ss.live_snapshot}
    ss.point = (round(lat, 5), round(lon, 5))
    ss.center = ss.point
    if zoom:
        ss.zoom = zoom
    st.query_params.update(lat=f"{ss.point[0]:.5f}", lon=f"{ss.point[1]:.5f}")


def go(hit: locate.Located, typed: str, note: str | None) -> None:
    zoom = 17 if hit.exact or hit.kind == "house number" else 16 if hit.kind in ("place", "street") else 15
    select_point(hit.lat, hit.lon, zoom=zoom)
    st.session_state.located = {"point": pkey(st.session_state.point), "typed": typed, "kind": hit.kind,
                                "label": hit.label, "precision": hit.precision, "source": hit.source, "note": note}
    st.session_state.search_q = ""
    st.session_state.search_hits = None
    st.session_state.search_msg = None


def on_search() -> None:
    """Runs when the search box changes (Enter or leaving the box)."""
    ss = st.session_state
    q = (ss.search_q or "").strip()
    ss.search_hits, ss.search_msg = None, None
    if len(q) < 3:
        return
    try:
        res = locate.find(q)
    except Exception as e:  # noqa: BLE001 - shown to the user
        ss.search_msg = ("warning", f"Search is unavailable right now ({e}). Try again, or paste coordinates.")
        return
    if res.error:
        ss.search_msg = ("warning", res.error)
    elif len(res.hits) == 1 and res.hits[0].exact:  # coordinates, a plus code or a map link: go straight there
        go(res.hits[0], q, res.note)
    elif res.hits:
        ss.search_hits = {"typed": q, "note": res.note, "hits": res.hits}


def pick_hit(i: int) -> None:
    found = st.session_state.search_hits
    if found and i < len(found["hits"]):
        go(found["hits"][i], found["typed"], found["note"])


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


def guard(label: str, fn, *args, default=None, **kwargs):
    """Draws one part of the page. If that part fails, it says so in one line and the rest of the page carries on;
    the full error goes to the app's log. (Streamlit's own rerun and stop signals pass straight through.)"""
    try:
        return fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001 - one broken part must never take the page down
        log.exception("%s failed", label)
        st.markdown(f'<div class="hcl-note">{esc(label)} couldn\'t be shown just now ({esc(e.__class__.__name__)}). '
                    "Everything else on the page still works.</div>", unsafe_allow_html=True)
        return default


def show_on_map(lat: float, lon: float, key: str, label: str = "Show on map") -> None:
    """A small button that moves the selected spot here and checks it."""
    if st.button(label, key=f"go_{key}", type="tertiary", icon=":material/my_location:"):
        select_point(lat, lon, zoom=17)
        st.rerun()


def esc(s) -> str:
    return html.escape(str(s or ""))


CSS = f"""
<style>
.block-container {{ padding-top: 3.2rem; padding-bottom: 2.5rem; max-width: 1560px; }}

/* app bar: the site-board green band at the top */
.st-key-appbar {{ background: {GREEN}; border-radius: 4px; padding: 1rem 1.35rem 1.35rem; margin-bottom: .35rem; }}
.st-key-appbar .hcl-title {{ margin-top: -.15rem; }}
.st-key-appbar .hcl-title {{ color: #fff; font-size: 2.3rem; }}
.st-key-appbar .hcl-sub {{ color: #CFE0D6; margin: .4rem 0 0; }}
.st-key-appbar .hcl-live {{ color: #D9E8DF; }}
.st-key-appbar .hcl-live i {{ background: #7BE0A3; }}
.st-key-appbar .hcl-live.off i {{ background: #AAB3AE; }}
.st-key-appbar .hcl-brand {{ border-color: #fff; }}
.st-key-appbar [data-testid="stWidgetLabel"] p {{ color: #E7F1EA; font-weight: 500; }}
.st-key-appbar [data-testid="stTooltipIcon"] {{ color: #E7F1EA; }}
.st-key-appbar button[data-testid="stBaseButton-tertiary"], .st-key-appbar button[data-testid="stBaseButton-tertiary"] p
  {{ color: #E7F1EA !important; }}
.st-key-appbar button[data-testid="stBaseButton-tertiary"]:hover p {{ color: #fff !important; text-decoration: underline; }}
.st-key-appbar [data-testid="stTooltipIcon"] svg, .st-key-appbar [data-testid="stTooltipHoverTarget"] svg {{
  stroke: #E7F1EA; color: #E7F1EA; }}
.st-key-appbar [data-testid="stTextInputRootElement"] {{ border-color: #fff; background: #fff; min-height: 2.9rem; }}
.st-key-appbar [data-testid="stTextInputRootElement"] input {{ font-size: 1.02rem; }}

/* white cards for the map and the panel */
.st-key-map_col, .st-key-intro_card, .st-key-spot_head, .st-key-detail_tabs, .st-key-sheet_card {{ background: #fff;
  border: 1px solid {LINE}; border-radius: 4px; }}
.st-key-sheet_card {{ padding: .8rem 1rem .9rem; }}
.st-key-sheet_card [data-testid="stImage"] img {{ border-radius: 2px; }}
.st-key-map_col {{ padding: .55rem .55rem .7rem; }}
.st-key-intro_card, .st-key-spot_head {{ padding: .9rem 1.05rem 1rem; }}
.st-key-detail_tabs {{ padding: .35rem 1.05rem 1rem; }}
.st-key-spot_head .hcl-strip {{ margin-bottom: .2rem; }}
.st-key-spot_head .hcl-tile {{ background: #F7F8F7; }}
h1, h2, h3 {{ letter-spacing: .005em; }}
.hcl-title {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 2.55rem;
  line-height: .95; color: {INK}; margin: 0; }}
.hcl-sub {{ color: {SLATE}; font-size: 1.02rem; margin: .45rem 0 .9rem; max-width: 62ch; }}
.hcl-loc h2 {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 2rem;
  line-height: 1; margin: 0 0 .3rem; padding: 0; color: {INK}; }}
.hcl-addr {{ color: {SLATE}; font-size: .92rem; margin: 0; line-height: 1.35; }}
.hcl-coords {{ font-family: 'IBM Plex Mono', monospace; font-size: .84rem; color: {INK}; }}
.hcl-loc .hcl-addr + .hcl-addr {{ margin-top: .3rem; }}
.hcl-busy {{ display: flex; align-items: center; gap: .45rem; }}
.hcl-loc .hcl-busy {{ color: {GREEN}; font-weight: 500; }}
.hcl-dot {{ width: .5rem; height: .5rem; border-radius: 50%; background: {GREEN}; flex: none;
  animation: hcl-blink 1.2s ease-in-out infinite; }}
@keyframes hcl-blink {{ 0%, 100% {{ opacity: .25; }} 50% {{ opacity: 1; }} }}
@media (prefers-reduced-motion: reduce) {{ .hcl-dot {{ animation: none; }} }}
.hcl-strip {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; margin: .9rem 0 1rem; }}
.hcl-tile {{ background: #fff; border: 1px solid {LINE}; border-top: 4px solid var(--tone); padding: .45rem .5rem .5rem; }}
.hcl-tile b {{ display: block; font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1.02rem; color: {INK}; }}
.hcl-tile span {{ display: block; font-size: .84rem; color: {INK}; line-height: 1.25; margin-top: .1rem; }}
.hcl-tile i {{ display: block; font-style: normal; font-size: .76rem; color: {SLATE}; margin-top: .2rem; }}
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
/* brand bar and live status */
.hcl-brandbar {{ display: flex; flex-wrap: wrap; align-items: center; gap: .4rem 1rem; margin: 0 0 .6rem; }}
.hcl-brand {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1rem; color: {INK} !important;
  text-decoration: none !important; border: 1px solid {LINE}; background: #fff; padding: .14rem .6rem .1rem; border-radius: 3px; }}
.hcl-brand b {{ color: {GREEN}; font-weight: 700; }}
.hcl-brand:hover {{ border-color: {GREEN}; }}
.hcl-live {{ display: inline-flex; align-items: center; gap: .45rem; font-size: .86rem; color: {SLATE}; }}
.hcl-live i {{ width: 8px; height: 8px; border-radius: 50%; background: #2E9D5B; animation: hcl-beat 2.4s ease-out infinite; }}
.hcl-live.off i {{ background: #AAB3AE; animation: none; }}
@keyframes hcl-beat {{ 0% {{ box-shadow: 0 0 0 0 rgba(46,157,91,.45); }} 70% {{ box-shadow: 0 0 0 7px rgba(46,157,91,0); }}
  100% {{ box-shadow: 0 0 0 0 rgba(46,157,91,0); }} }}
@media (prefers-reduced-motion: reduce) {{ .hcl-live i {{ animation: none; }} }}

/* the city right now */
.hcl-pulse {{ display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; margin: .3rem 0 1.15rem; }}
.hcl-kpi {{ background: #fff; border: 1px solid {LINE}; border-left: 5px solid var(--tone); padding: .55rem .8rem .6rem; }}
.hcl-kpi b {{ display: block; font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 2.15rem;
  line-height: 1; color: {INK}; font-variant-numeric: tabular-nums; }}
.hcl-kpi b.small {{ font-size: 1.45rem; padding-top: .35rem; }}
.hcl-kpi span {{ display: block; font-size: .9rem; color: {INK}; margin-top: .3rem; line-height: 1.25; }}
.hcl-kpi i {{ display: block; font-style: normal; font-size: .76rem; color: {SLATE}; margin-top: .15rem; }}
@media (max-width: 1100px) {{ .hcl-pulse {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }} }}
@media (max-width: 560px) {{ .hcl-pulse {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .hcl-kpi b {{ font-size: 1.8rem; }} }}

/* busiest stretches: buttons drawn as a list */
.st-key-hotspots {{ gap: 6px; }}
.st-key-hotspots button {{ justify-content: flex-start; text-align: left; border-radius: 3px; border: 1px solid {LINE};
  border-left: 5px solid {RED}; background: #fff; padding: .5rem .8rem; min-height: 0; }}
.st-key-hotspots button:hover {{ border-color: {INK}; border-left-color: {RED}; color: {INK}; }}
.st-key-hotspots button > div, .st-key-hotspots button [data-testid="stMarkdownContainer"] {{
  justify-content: flex-start !important; text-align: left !important; width: 100%; }}
.st-key-hotspots button p {{ font-size: .93rem; line-height: 1.35; text-align: left !important; }}
.st-key-search_area {{ margin-top: -.55rem; }}
.st-key-search_hits {{ gap: 6px; margin-bottom: .6rem; }}
.st-key-search_hits button {{ justify-content: flex-start; text-align: left; border-radius: 3px; border: 1px solid {LINE};
  border-left: 5px solid {GREEN}; background: #fff; padding: .45rem .8rem; min-height: 0; }}
.st-key-search_hits button > div, .st-key-search_hits button [data-testid="stMarkdownContainer"] {{
  justify-content: flex-start !important; text-align: left !important; width: 100%; }}
.st-key-search_hits button p {{ font-size: .9rem; line-height: 1.35; text-align: left !important; }}
.hcl-found {{ background: #E7F1EA; border-left: 3px solid {GREEN}; padding: .3rem .55rem; margin: .1rem 0 .4rem !important;
  color: {INK} !important; }}
.hcl-facts {{ display: grid; grid-template-columns: max-content 1fr; gap: .28rem 1rem; font-size: .9rem; margin: .5rem 0 .7rem; }}
.hcl-facts dt {{ color: {SLATE}; }}
.hcl-facts dd {{ margin: 0; color: {INK}; overflow-wrap: anywhere; }}
.hcl-topic {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1rem; color: {SLATE};
  margin: .9rem 0 .35rem; text-transform: none; }}
.hcl-links {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; margin: .3rem 0 .6rem; }}
.hcl-link {{ border: 1px solid {LINE}; border-left: 4px solid {GREEN}; background: #fff; padding: .42rem .65rem; }}
.hcl-link a {{ font-weight: 600; font-size: .92rem; }}
.hcl-link span {{ display: block; font-size: .78rem; color: {SLATE}; line-height: 1.3; margin-top: .1rem; }}
.hcl-pics {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin: .3rem 0 .4rem; }}
.hcl-pics a {{ display: block; aspect-ratio: 4 / 3; background: #F2F4F2; border: 1px solid {LINE}; overflow: hidden; }}
.hcl-pics img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
@media (max-width: 560px) {{ .hcl-links {{ grid-template-columns: 1fr; }} }}
.hcl-tablewrap {{ overflow-x: auto; }}
.hcl-table {{ width: 100%; border-collapse: collapse; font-size: .84rem; margin: .3rem 0 .4rem; }}
.hcl-table th {{ text-align: left; font-weight: 600; color: {SLATE}; border-bottom: 1px solid {LINE}; padding: .3rem .4rem; }}
.hcl-table td {{ border-bottom: 1px solid #EEF0EE; padding: .3rem .4rem; vertical-align: top; }}
.hcl-table td.mono {{ font-family: 'IBM Plex Mono', monospace; font-size: .78rem; white-space: nowrap; }}
.hcl-table td a {{ font-weight: 600; }}
.hcl-table td .muted {{ display: block; color: {SLATE}; font-size: .78rem; }}
.hcl-steps {{ margin: .1rem 0 .4rem; padding-left: 1.25rem; }}
.hcl-steps li {{ margin-bottom: .25rem; }}
.hcl-card {{ background: #fff; border: 1px solid {LINE}; border-left: 5px solid {GREEN}; padding: .65rem .9rem; margin: 1rem 0 .3rem; }}
.hcl-card p {{ margin: 0; font-size: .92rem; line-height: 1.45; }}
.hcl-card a {{ font-weight: 600; }}
.hcl-foot {{ margin-top: 2.4rem; padding-top: .9rem; border-top: 1px solid {LINE}; font-size: .82rem; color: {SLATE};
  line-height: 1.55; max-width: 120ch; }}
.hcl-foot p {{ margin: 0 0 .4rem; }}
.hcl-foot a {{ color: {INK}; }}
.hcl-h {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 1.35rem; color: {INK};
  margin: .2rem 0 .3rem; }}
.hcl-sub2 {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 600; font-size: 1.12rem; color: {INK};
  margin: 1.1rem 0 .25rem; }}
/* construction verdict and project card */
.hcl-verdict {{ border: 1px solid {LINE}; border-left: 5px solid var(--tone); background: #fff; padding: .7rem .9rem .45rem;
  margin: .4rem 0 .6rem; }}
.hcl-verdict h3 {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 1.3rem; line-height: 1.2;
  color: {INK}; margin: 0 0 .4rem; padding: 0; }}
.hcl-verdict ul {{ list-style: none; margin: 0; padding: 0; }}
.hcl-verdict li {{ display: flex; gap: .55rem; align-items: baseline; font-size: .9rem; line-height: 1.4; margin: 0 0 .32rem; }}
.hcl-tag {{ flex: none; font-family: 'IBM Plex Mono', monospace; font-size: .7rem; color: {SLATE}; border: 1px solid {LINE};
  border-radius: 2px; padding: 0 .3rem; background: #F6F7F6; }}
.hcl-project {{ border: 1px solid {LINE}; background: #fff; padding: .7rem .9rem .35rem; margin: .2rem 0 .3rem; }}
.hcl-project-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: .8rem; }}
.hcl-project h3 {{ font-family: 'Barlow Condensed', Barlow, sans-serif; font-weight: 700; font-size: 1.45rem; line-height: 1.15;
  margin: 0; padding: 0; color: {INK}; }}
.hcl-project p {{ font-size: .9rem; line-height: 1.45; margin: .25rem 0 .3rem; }}
.hcl-badge {{ flex: none; font-size: .76rem; font-weight: 600; color: var(--tone); border: 1px solid var(--tone);
  border-radius: 999px; padding: .05rem .55rem; white-space: nowrap; margin-top: .25rem; }}
.hcl-kv th {{ width: 34%; color: {SLATE}; font-weight: 500; border-bottom: 1px solid #EEF0EE; }}
.hcl-plain {{ list-style: none; padding: 0; margin: .2rem 0 .3rem; font-size: .9rem; }}
.hcl-plain li {{ margin: 0 0 .25rem; font-size: .9rem; }}
.hcl-rera-web .hcl-addr {{ font-size: .88rem; margin-bottom: .6rem; }}
button[data-testid="stBaseButton-tertiary"] {{ min-height: 0; padding: 0 0 .2rem; color: {GREEN}; }}
button[data-testid="stBaseButton-tertiary"] p {{ font-size: .84rem; }}
/* keep the map in view while the details panel scrolls (wide screens only) */
@media (min-width: 900px) {{
  [data-testid="stColumn"]:has(.st-key-map_col):not(:has(.st-key-sheet_card)) {{ position: sticky; top: 3.2rem;
    align-self: flex-start; }}
}}
</style>
"""


# ---------------------------------------------------------------- header + search
def live_status(snap: dict) -> tuple[str, bool]:
    rw = snap.get("roadworks")
    if rw is None:
        return "Connecting to the live road works feed…", True
    if rw.status in ("ok", "empty"):
        return f"Live: TomTom road works checked {ai.ist(rw.fetched_at)}, refreshed every 5 minutes", True
    if rw.status == "not_configured":
        return "Live road works are off: add a TomTom key", False
    return "The live road works feed couldn't load just now", False


def header(snap: dict) -> None:
    with st.container(key="appbar"):
        _header_body(snap)
    # Always present, even when empty, so the parts below keep their place while the page reruns.
    with st.container(key="search_area"):
        render_search_results()


def _header_body(snap: dict) -> None:
    left, right = st.columns([1.55, 1], gap="large", vertical_alignment="center")
    with left:
        line, on = live_status(snap)
        st.markdown(
            '<div class="hcl-brandbar">'
            f'<a class="hcl-brand" href="{portals.GEOINTEL}" target="_blank" title="Open maNOWj GeoIntel">ma<b>NOW</b>j GeoIntel</a>'
            f'<span class="hcl-live{"" if on else " off"}"><i></i>{esc(line)}</span></div>'
            '<h1 class="hcl-title">Hyderabad Construction Live</h1>'
            '<p class="hcl-sub">Click any spot in Hyderabad to see road works, construction, satellite change and '
            "site-plan news there, with an AI brief that names the source of every point.</p>",
            unsafe_allow_html=True,
        )
    with right:
        st.text_input("Search Hyderabad", key="search_q", on_change=on_search, placeholder="Search Hyderabad",
                      label_visibility="collapsed", icon=":material/search:")
        if st.button("About the data", type="tertiary", icon=":material/info:", key="about"):
            about_dialog()


ABOUT_ROWS = [  # (source, what it gives here, how fresh)
    (src_meta.ROADWORKS, "Road works, road closures and lane closures", "Live; the city layer every 5 minutes"),
    (src_meta.OSM, "Construction sites, buildings under construction, metro and road works mapped by volunteers",
     "Minutes after an edit; the city layer every hour"),
    (src_meta.BUILDING, "The building at your click, its campus, the buildings, roads, entrances and gates around it",
     "Minutes after an edit"),
    (src_meta.PLACE, "The address of your click, and the search box", "Minutes after an edit"),
    (src_meta.SATELLITE, "Pictures a year apart and a monthly vegetation and built-up index",
     "A pass about every 5 days, when clouds allow"),
    (src_meta.PLANS, "Site plans, floor plans, RERA records and construction progress for the project named here",
     "Searched when you click"),
    (src_meta.WEB, "News about approvals, construction and public works naming the place", "Searched when you click"),
    (src_meta.NEWS, "News naming the place", "Indexed within hours"),
    (src_meta.RERA, "Projects you have checked on the TG-RERA portal (optional)", "When you update your list"),
]


@st.dialog("About the data", width="large")
def about_dialog() -> None:
    rows = "".join(
        f'<tr><td><a href="{esc(m.url)}" target="_blank">{esc(m.name)}</a></td><td>{esc(what)}</td>'
        f"<td>{esc(fresh)}</td><td>{esc(m.licence)}</td></tr>" for m, what, fresh in ABOUT_ROWS)
    st.markdown(
        '<div class="hcl-tablewrap"><table class="hcl-table"><thead><tr><th>Source</th><th>What it gives here</th>'
        f"<th>How fresh</th><th>Licence</th></tr></thead><tbody>{rows}</tbody></table></div>",
        unsafe_allow_html=True)
    st.markdown(
        "**How a click works.** The app asks every source at once and shows each answer the moment it arrives. It "
        "then names the project at the spot from what is mapped (a construction site you clicked inside, a building "
        "under construction, a nearby RERA project, or the campus), searches the web for that project's site plan, "
        "RERA record and progress, and lets the AI read details off the pages that name it. Every value the AI "
        "reads is checked against its page's text, and every point in the AI brief carries its source.\n\n"
        "**What it can't do.** Sanctioned site plans and building permissions are not open data: they are on "
        "TG-RERA, BuildNow and HMDA, linked in the Approvals tab. A brochure plan found on the web is not the "
        "sanctioned plan. The map is only as complete as OpenStreetMap is at that spot, and an empty source never "
        "proves there is no construction.\n\n"
        "**Fair use and privacy.** OpenStreetMap services are asked only when you click or search, with the app's "
        "contact address, and their answers are kept in a short-term cache, as their usage policies ask. The app "
        "has no accounts and stores nothing about you. The AI receives the public facts for the spot and any "
        "question you type; on Gemini's free tier Google may use what it receives to improve its products, so "
        "don't type anything private.")


def render_search_results() -> None:
    ss = st.session_state
    if ss.search_msg:
        level, text = ss.search_msg
        (st.warning if level == "warning" else st.info)(text)
    found = ss.search_hits
    if not found:
        return
    st.caption(f"Results for “{found['typed']}”. Each one says how exact it is; pick one to open it."
               + (f" {found['note']}" if found["note"] else ""))
    with st.container(key="search_hits"):
        for i, h in enumerate(found["hits"]):
            st.button(f"**{_md(h.label)}**: {_md(h.precision)}. {_md(h.source)}", key=f"hit_{i}", width="stretch",
                      on_click=pick_hit, args=(i,))


# ---------------------------------------------------------------- the city right now
@st.cache_data(ttl=600, show_spinner=False, max_entries=8)
def city_pulse(fetched_at: str, count: int, _geojson: dict) -> city.Pulse:
    """Counts and busiest stretches for one copy of the TomTom feed (the copy's time is the cache key)."""
    return city.pulse(_geojson)


def pulse_for(snap: dict) -> city.Pulse | None:
    rw = snap.get("roadworks")
    if rw is None or rw.status not in ("ok", "empty") or rw.data is None:
        return None
    return city_pulse(rw.fetched_at, rw.data.feature_count, rw.data.geojson)


def render_pulse(snap: dict) -> None:
    rw, cons = snap.get("roadworks"), snap.get("construction")
    pl = pulse_for(snap)

    def num(v: int | None) -> str:
        return "…" if v is None else f"{v:,}"

    if pl is not None:
        works, closed, planned = pl.works_now, pl.closures_now, pl.planned
        rw_note = "TomTom, whole city"
    else:
        works = closed = planned = None
        rw_note = "Loading…" if rw is None else ("Add a TomTom key" if rw.status == "not_configured" else "Couldn't load")
    if cons is not None and cons.status in ("ok", "empty") and cons.data is not None:
        sites, cons_note = cons.data.feature_count, "OpenStreetMap, whole city"
    else:
        sites, cons_note = None, "Loading…" if cons is None else "Couldn't load"
    checked = ai.ist(rw.fetched_at) if rw is not None and rw.status in ("ok", "empty") else None
    tiles = [
        (AMBER, num(works), "", "Road works active now", rw_note),
        (RED, num(closed), "", "Roads or lanes closed now", rw_note),
        ("#D9730D", num(planned), "", "Works planned to start", rw_note),
        (RUST, num(sites), "", "Construction mapped", cons_note),
        (INK, esc(checked.split(", ")[-1].replace(" IST", "")) if checked else "…", "small", "Road works last checked",
         "IST, refreshed every 5 minutes"),
    ]
    st.markdown(
        '<div class="hcl-pulse" role="list" aria-label="Hyderabad right now">'
        + "".join(f'<div class="hcl-kpi" role="listitem" style="--tone:{tone}"><b class="{cls}">{value}</b>'
                  f"<span>{esc(label)}</span><i>{esc(note)}</i></div>" for tone, value, cls, label, note in tiles)
        + "</div>",
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------- city-wide layers (background)
def layer_snapshot() -> dict:
    """Layers load in the background; each visitor keeps one copy so the map does not reset on its own."""
    snap, newest = st.session_state.layer_snapshot, st.session_state.live_snapshot
    for name in ("construction", "roadworks"):
        if name not in snap:
            layers.start(name)
            res = layers.peek(name)
            if res is not None:
                snap[name] = res
                newest.setdefault(name, res)
    return snap


def live_snapshot() -> dict:
    """The newest copy of the city layers, for the live counts and the header."""
    return {**st.session_state.layer_snapshot, **st.session_state.live_snapshot}


def poll_layers() -> None:
    """Every 3 seconds while the city layers load, then every minute: when TomTom (every 5 minutes) or
    OpenStreetMap (every hour) has newer data, the live counts and the header update. The map keeps its view and
    takes the new layers on the next click, or at once with Refresh."""
    loading = len(st.session_state.layer_snapshot) < 2

    @st.fragment(run_every="3s" if loading else "60s")
    def _poll() -> None:
        ss = st.session_state
        changed = False
        for n in ("construction", "roadworks"):
            layers.start(n)
            res = layers.peek(n)
            if res is None:
                continue
            if n not in ss.layer_snapshot:
                changed = True  # first load: the full run takes it
            elif res is not live_snapshot()[n] and res.fetched_at > live_snapshot()[n].fetched_at:
                ss.live_snapshot[n] = res  # a newer load (ISO times in UTC compare as text)
                changed = True
        if changed:
            st.rerun()

    _poll()


def _cons_style(feature: dict) -> dict:
    line = feature["geometry"]["type"] == "LineString"
    return {"color": RUST, "weight": 3 if line else 1.2, "opacity": 0.95, "fillColor": RUST,
            "fillOpacity": 0.32, "dashArray": "6 4" if line else None}


def _rw_style(feature: dict) -> dict:
    p = feature["properties"]
    colour = {"roadWorks": AMBER, "roadClosed": RED, "laneClosed": "#D9730D"}.get(p.get("category"), AMBER)
    return {"color": colour, "weight": 5, "opacity": 0.95, "dashArray": "2 7" if p.get("when") == "future" else None}


OSM_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a> contributors'
ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/{}/MapServer/tile/{{z}}/{{y}}/{{x}}"
ESRI_IMAGERY_ATTR = "Imagery &copy; Esri, Maxar, Earthstar Geographics and the GIS User Community"
# Each basemap: a list of (tile url, attribution, max native zoom, css class)
BASEMAPS = {
    "Streets": [("https://tile.openstreetmap.org/{z}/{x}/{y}.png", OSM_ATTR, 19, "hcl-muted")],
    "Satellite": [(ESRI.format("World_Imagery"), ESRI_IMAGERY_ATTR, 19, "")],
    "Satellite + labels": [(ESRI.format("World_Imagery"), ESRI_IMAGERY_ATTR, 19, ""),
                           (ESRI.format("Reference/World_Boundaries_and_Places"), "Labels &copy; Esri", 19, "")],
    "Terrain": [("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
                 f'Map data {OSM_ATTR}, SRTM. Style &copy; <a href="https://opentopomap.org" target="_blank">'
                 "OpenTopoMap</a> (CC-BY-SA)", 17, "")],
    "Dark": [(ESRI.format("Canvas/World_Dark_Gray_Base"), "Tiles &copy; Esri, HERE, Garmin, " + OSM_ATTR, 16, ""),
             (ESRI.format("Canvas/World_Dark_Gray_Reference"), "Labels &copy; Esri", 16, "")],
}

# The map credit shows when the map opens (OpenStreetMap's licence asks for that), then folds into an (i) button.
FOLD_CREDIT_CSS = """<style>
.hcl-muted{filter:grayscale(.92) contrast(.88) brightness(1.07);}
.leaflet-control-attribution.hcl-attr{cursor:pointer;}
.leaflet-control-attribution.hcl-attr.folded{font-size:0!important;width:22px;height:22px;padding:0!important;
  border-radius:50%;background:rgba(255,255,255,.94)!important;display:flex;align-items:center;justify-content:center;
  margin:0 6px 6px 0!important;box-shadow:0 0 0 1px rgba(0,0,0,.18);}
.leaflet-control-attribution.hcl-attr.folded>*{display:none!important;}
.leaflet-control-attribution.hcl-attr.folded::after{content:"i";font:italic 700 13px/1 Georgia,serif;color:#1F2428;}
</style>"""


class FoldCredit(MacroElement):
    """Script that runs with the map: drops the Leaflet prefix, adds the TomTom credit, and folds the credit into
    an (i) button five seconds after the map opens. Clicking the (i) opens it again."""

    _template = Template("""
        {% macro script(this, kwargs) %}
        (function() {
          var map = {{ this._parent.get_name() }};
          if (!map || !map.attributionControl) { return; }
          map.attributionControl.setPrefix(false);
          map.attributionControl.addAttribution('Road works &copy; TomTom');
          var el = map.attributionControl.getContainer();
          el.classList.add('hcl-attr');
          el.title = 'Map credits';
          setTimeout(function() { el.classList.add('folded'); }, 5000);
          el.addEventListener('click', function(e) {
            if (!el.classList.contains('folded') && e.target.closest('a')) { return; }
            e.preventDefault(); e.stopPropagation();
            el.classList.toggle('folded');
          });
        })();
        {% endmacro %}
    """)


def build_map(snap: dict, basemap: str = "Streets") -> folium.Map:
    m = folium.Map(
        location=config.CENTER, zoom_start=11, tiles=None, min_zoom=10, max_zoom=19,
        max_bounds=True, min_lat=config.SOUTH, max_lat=config.NORTH, min_lon=config.WEST, max_lon=config.EAST,
        control_scale=True, prefer_canvas=True,
    )
    m.get_root().header.add_child(folium.Element(FOLD_CREDIT_CSS))
    for url, attr, native, css in BASEMAPS.get(basemap, BASEMAPS["Streets"]):
        folium.TileLayer(url, attr=attr, name=basemap, max_zoom=19, max_native_zoom=native, control=False,
                         **({"class_name": css} if css else {})).add_to(m)
    FoldCredit().add_to(m)
    cons, rw = snap.get("construction"), snap.get("roadworks")
    def has_features(res) -> bool:  # folium refuses a tooltip on an empty layer
        return res is not None and res.status == "ok" and res.data is not None and bool(res.data.geojson.get("features"))

    if has_features(cons):
        folium.GeoJson(
            cons.data.geojson, name="Mapped construction (OpenStreetMap)", style_function=_cons_style,
            marker=folium.CircleMarker(radius=4, weight=1, color="#fff", fill=True, fill_color=RUST, fill_opacity=0.9),
            tooltip=folium.GeoJsonTooltip(fields=["label", "name"], labels=False),
        ).add_to(m)
    if has_features(rw):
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
        results, _checks = spot_results(p)
        bld = results.get("building")
        if bld is not None:
            st.session_state.drawn[pkey(p)] = True
        if bld is not None and bld.data is not None:
            cx, fp = bld.data.complex, bld.data.building
            if cx is not None:
                folium.Polygon([(la, lo) for lo, la in cx.ring], color=GREEN, weight=2, dash_array="7 5", fill=False,
                               tooltip=f"{cx.name}: {cx.area_m2:,.0f} m²").add_to(fg)
            if fp is not None:
                folium.Polygon([(la, lo) for lo, la in fp.ring], color="#0F3D2C", weight=3, fill=True,
                               fill_color="#2E9D5B", fill_opacity=0.28,
                               tooltip=f"{fp.name or 'Building'}: {fp.area_m2:,.0f} m² footprint").add_to(fg)
        osm = results.get("osm")
        if osm is not None and osm.data:
            for s in osm.data.sites[:12]:
                folium.CircleMarker((s.lat, s.lon), radius=6, color="#fff", weight=2, fill=True, fill_color=RUST,
                                    fill_opacity=1, tooltip=f"{s.label}{': ' + s.name if s.name else ''}").add_to(fg)
    return fg


def render_map(snap: dict) -> None:
    choice = st.segmented_control("Map style", options=list(BASEMAPS), default="Streets", key="basemap",
                                  label_visibility="collapsed") or "Streets"
    out = st_folium(
        build_map(snap, choice), key=f"hcl_map_{choice}", height=580, use_container_width=True,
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
    newest = live_snapshot()
    waiting = [n for n in ("construction", "roadworks")
               if n in snap and n in newest and newest[n].fetched_at != snap[n].fetched_at]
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
    if waiting:
        lines.append("Newer data is in: the map takes it on your next click, or press Refresh.")
    c1, c2 = st.columns([3, 1.1], vertical_alignment="center")
    c1.markdown('<div class="hcl-layers">' + "<br>".join(esc(x) for x in lines) + "</div>", unsafe_allow_html=True)
    if len(snap) == 2 and c2.button("Refresh", icon=":material/refresh:", width="stretch",
                                    help="Load the city-wide construction and road works layers again."):
        if waiting:
            st.session_state.layer_snapshot = live_snapshot()
        else:
            st.session_state.layer_snapshot = {}
            st.session_state.live_snapshot = {}
            for n in ("construction", "roadworks"):
                layers.start(n, refresh_after_s=0)
        st.rerun()


# ---------------------------------------------------------------- right-hand panel
def _md(s: str) -> str:
    """Escapes the characters a button label would read as Markdown."""
    for ch in "\\*_`[]":
        s = s.replace(ch, "\\" + ch)
    return s


def render_intro(snap: dict) -> None:
    st.markdown('<p class="hcl-h">Where to look first</p>', unsafe_allow_html=True)
    pl = pulse_for(snap)
    if pl is not None and pl.hotspots:
        st.caption(f"Stretches with the most road works and closures within {pl.radius_m / 1000:g} km, from TomTom's "
                   "live feed and named from its own road descriptions. Click one to open it.")
        with st.container(key="hotspots"):
            for i, h in enumerate(pl.hotspots):
                name = h.label or f"{h.lat:.4f}° N, {h.lon:.4f}° E"
                extra = [f"{h.closures} closed" if h.closures else "", f"{h.planned} planned" if h.planned else ""]
                extra = [x for x in extra if x]
                roads = f" on {', '.join(h.roads)}" if h.roads else ""
                label = (f"**{_md(name)}**{_md(roads)}: {h.total} works and closures"
                         + (f", {', '.join(extra)}" if extra else ""))
                st.button(label, key=f"hot_{i}", width="stretch", on_click=select_point, args=(h.lat, h.lon, 15))
    elif snap.get("roadworks") is None:
        st.caption("Loading TomTom's live feed to find the busiest stretches…")
    else:
        st.caption("The busiest stretches appear here when the live road works feed is on.")

    st.markdown('<p class="hcl-sub2">Growth areas</p>', unsafe_allow_html=True)
    st.caption("Parts of the city with a lot of new building:")
    for row in (["Kokapet", "Tellapur"], ["Gachibowli", "Shamshabad"]):
        cols = st.columns(2)
        for i, name in enumerate(row):
            cols[i].button(name, key=f"jump_{name}", width="stretch", on_click=jump, args=(name,),
                           icon=":material/location_on:")

    st.markdown('<p class="hcl-sub2">How it works</p>', unsafe_allow_html=True)
    st.markdown(
        '<ol class="hcl-steps">'
        "<li>Click any spot on the map, or search for it at the top. A place name, an address with a house "
        "number, coordinates, a plus code or a Google Maps link all work.</li>"
        "<li>The app asks the live sources for that spot at the same moment: TomTom road works, OpenStreetMap "
        "construction, a Sentinel-2 satellite before-and-after, your RERA list, local news and a live web search "
        "for approvals and site plans.</li>"
        "<li>GenAI writes a site brief from only that data, with a source on every point, and an automatic check "
        "compares its figures with the sources.</li></ol>",
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<div class="hcl-card"><p>Looking outside Hyderabad, or at a building\'s property type? '
        f'<a href="{portals.GEOINTEL}" target="_blank">Open maNOWj GeoIntel</a>, which covers any place in the world.'
        "</p></div>",
        unsafe_allow_html=True,
    )


def spot_results(p: tuple[float, float]) -> tuple[dict[str, SourceResult], live.Checks | None]:
    """What has arrived for the spot so far, and the checks still running (None once every source is in).
    The checks run in the background, so this never waits."""
    k = pkey(p)
    have = st.session_state.spots.get(k)
    if have is not None:
        return have, None
    checks = live.start_checks(p[0], p[1])
    results = checks.results()
    if checks.done:
        st.session_state.spots[k] = results
        st.session_state.took[k] = checks.seconds()
        return results, None
    return results, checks


def check_again(p: tuple[float, float]) -> None:
    """Asks every live source again (the satellite check is kept: passes come every few days)."""
    k = pkey(p)
    for store in ("spots", "briefs", "drawn", "took"):
        st.session_state[store].pop(k, None)
    live.start_checks(p[0], p[1], fresh=True)


def render_location(p, results, checks: live.Checks | None) -> None:
    place = results.get("place")
    title = "This spot"
    addr = ""
    if place is not None and place.status == "ok":
        title = place.data.locality or place.data.city or "This spot"
        addr = place.data.display_name
    elif place is not None and place.message:
        addr = place.message
    elif place is None:
        addr = "Finding the address…"
    checked = min((r.fetched_at for r in results.values() if r.fetched_at), default=None)
    if checks is not None:
        n_in = sum(1 for n in ALL_SOURCES if n in results)
        progress = (f'<p class="hcl-addr hcl-busy"><span class="hcl-dot"></span>Checking {len(ALL_SOURCES)} live sources: '
                    f"{n_in} in so far, {checks.seconds():.0f} s. Each part below fills in as its source answers.</p>")
    else:
        took = st.session_state.took.get(pkey(p))
        progress = (f'<p class="hcl-addr">All {len(ALL_SOURCES)} live sources checked in {took:.1f} s.</p>'
                    if took else "")
    osm_link = f"https://www.openstreetmap.org/?mlat={p[0]}&mlon={p[1]}#map=17/{p[0]}/{p[1]}"
    gm_link = f"https://www.google.com/maps/search/?api=1&query={p[0]},{p[1]}"
    cop_link = f"https://browser.dataspace.copernicus.eu/?zoom=15&lat={p[0]}&lng={p[1]}"
    gi_link = portals.geointel_link(p[0], p[1])
    loc = st.session_state.located
    found_line = ""
    if loc and loc.get("point") == pkey(p):
        found_line = (f'<p class="hcl-addr hcl-found">You searched “{esc(loc["typed"])}”. {esc(loc["precision"])}. '
                      f'Source: {esc(loc["source"])}.' + (f' {esc(loc["note"])}' if loc.get("note") else "") + "</p>")
    left, right = st.columns([2.5, 1.1], vertical_alignment="bottom")
    left.markdown(
        f'<div class="hcl-loc"><h2>{esc(title)}</h2>{found_line}<p class="hcl-addr">{esc(addr)}</p>'
        f'<p class="hcl-addr"><span class="hcl-coords">{p[0]:.5f}° N, {p[1]:.5f}° E</span>'
        f'{", checked " + esc(ago(checked)) if checked else ""}. Open in '
        f'<a href="{osm_link}" target="_blank">OpenStreetMap</a>, <a href="{gm_link}" target="_blank">Google Maps</a>, '
        f'<a href="{portals.apple_maps(p[0], p[1], title)}" target="_blank">Apple Maps</a>, '
        f'<a href="{cop_link}" target="_blank">Copernicus Browser</a> or '
        f'<a href="{gi_link}" target="_blank">maNOWj GeoIntel</a>.</p>{progress}</div>',
        unsafe_allow_html=True,
    )
    if right.button("Check again", icon=":material/sync:", width="stretch", disabled=checks is not None,
                    help="Ask the live sources again (the satellite check is kept).", key=f"again_{pkey(p)}"):
        check_again(p)
        st.rerun()


def render_strip(results) -> None:
    tones = {"found": INK, "none": "#AAB3AE", "setup": AMBER, "error": RED, "wait": LINE}
    tiles = []
    for name, title in SOURCES:
        res = results.get(name)
        line, tone = tile_status(name, res)
        if name == "rera" and tone != "found" and res is not None and res.status in ("ok", "empty"):
            numbers = web_rera(results)
            if numbers:
                line, tone = f"{numbers[0][0]} on the web", "found"
            elif results.get("plans") is None:
                line, tone = "Checking the web…", "wait"
            else:
                line, tone = "None found", "none"
        fresh = FRESHNESS.get(name, "")
        tiles.append(f'<div class="hcl-tile" style="--tone:{tones[tone]}"><b>{esc(title)}</b>'
                     f"<span>{esc(line)}</span><i>{esc(fresh)}</i></div>")
    st.markdown('<div class="hcl-strip">' + "".join(tiles) + "</div>", unsafe_allow_html=True)


def render_board(p, results, checks: live.Checks | None) -> bool:
    """The AI brief card. Returns True while the brief is waiting or being written, so the panel keeps refreshing."""
    k = pkey(p)
    llm = get_llm()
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
                if checks is None:
                    report_button(p, results, None, None)
                return False
            entry = st.session_state.briefs.get(k)
            if entry is None or entry.get("again"):
                n_in = sum(1 for n in ALL_SOURCES if n in results)
                key_in = all(n in results for n in ("place", "osm"))
                if checks is not None and not (key_in and checks.seconds() >= BRIEF_WAIT_S):
                    st.progress(n_in / len(ALL_SOURCES),
                                text=f"The brief starts when the live sources are in: {n_in} of {len(ALL_SOURCES)} so "
                                     "far. Read the parts that have arrived while you wait.")
                    return True
                missing = [n for n in ALL_SOURCES if n not in results]
                facts = ai.build_facts(p[0], p[1], results)
                if missing:
                    facts["not_in_yet"] = [SOURCE_LABELS[n] for n in missing]
                gen = st.session_state.brief_gen.get(k, 0)
                job = live.start_brief(f"{k}|{gen}|{llm.label}|{ai.facts_json(facts)}", llm, facts, missing,
                                       fresh=bool(entry and entry.get("again")))
                if not job.done:
                    text = job.text
                    st.markdown(text + " ▍" if text else '<p class="hcl-addr">Writing the brief from the live data…</p>',
                                unsafe_allow_html=not text)
                    return True
                entry = ({"error": job.error} if job.error else
                         {"text": job.text, "model": job.model, "at": job.at, "missing": job.missing, "facts": facts})
                st.session_state.briefs[k] = entry
            g = None
            if "error" in entry:
                st.error(f"The AI brief couldn't be written: {entry['error']}")
                st.caption("Everything else on this page is live data and still works. Try the brief again in a "
                           "minute.")
            else:
                st.markdown(entry["text"])
                g = ai.grounding_check(entry["text"], entry.get("facts") or ai.build_facts(p[0], p[1], results))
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
                late = [SOURCE_LABELS[n] for n in entry.get("missing", []) if n in results]
                if late and checks is None:
                    parts.append(f"Written before {esc(', '.join(late))} answered: press Write it again to include "
                                 f"{'it' if len(late) == 1 else 'them'}.")
                st.markdown('<div class="hcl-check">Automatic check: ' + " ".join(parts) + "</div>",
                            unsafe_allow_html=True)
            if checks is not None:
                return False  # the buttons and questions come once every source is in
            c1, c2 = st.columns([1, 1.25], vertical_alignment="center")
            if c1.button("Try again" if "error" in entry else "Write it again", key=f"regen_{k}",
                         icon=":material/refresh:", width="stretch"):
                st.session_state.briefs[k] = {"again": True}
                st.session_state.brief_gen[k] = st.session_state.brief_gen.get(k, 0) + 1
                st.rerun()
            with c2:
                report_button(p, results, entry, g)

            facts = ai.build_facts(p[0], p[1], results)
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
    return False


def report_button(p, results, entry: dict | None, g) -> None:
    place = results.get("place")
    slug = (place.data.locality if place is not None and place.status == "ok" and place.data.locality else "spot")
    slug = "".join(ch if ch.isalnum() else "-" for ch in slug.lower()).strip("-") or "spot"
    st.download_button(
        "Download site report", data=report.site_report(p[0], p[1], results, entry, g),
        file_name=f"site-report-{slug}-{p[0]:.4f}-{p[1]:.4f}.md", mime="text/markdown", key=f"dl_{pkey(p)}",
        icon=":material/download:", width="stretch",
        help="The brief, the automatic check and every finding with its source and time, as a Markdown file.",
    )


def foot(res: SourceResult | None) -> None:
    if res is not None:
        st.markdown(f'<div class="hcl-source">{esc(source_line(res))} {esc(res.meta.freshness_note)}</div>',
                    unsafe_allow_html=True)


def status_note(res: SourceResult | None) -> bool:
    """Shows the message for anything other than a successful result. Returns True when there is data to show."""
    if res is None:
        st.markdown('<div class="hcl-note hcl-busy"><span class="hcl-dot"></span>Checking now: this fills in as soon '
                    "as the source answers.</div>", unsafe_allow_html=True)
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
            if i.coordinates:
                mid_lon, mid_lat = i.coordinates[len(i.coordinates) // 2]
                if config.in_hyderabad(mid_lat, mid_lon):
                    show_on_map(mid_lat, mid_lon, f"rw_{i.id}")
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
            if not s.inside:
                show_on_map(s.lat, s.lon, f"site_{s.id}")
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
    both = d.earlier and d.latest and d.earlier.image and d.latest.image

    def pictures() -> None:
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

    if both:
        components.html(compare_html(with_crosshair(d.earlier.image, d.image_box_m),
                                     with_crosshair(d.latest.image, d.image_box_m),
                                     ai.ist(d.earlier.date, with_time=False), ai.ist(d.latest.date, with_time=False)),
                        height=450)
        st.caption(f"Drag across the picture to wipe between {ai.ist(d.earlier.date, with_time=False)} and "
                   f"{ai.ist(d.latest.date, with_time=False)}. Sentinel-2, {d.image_box_m / 1000:g} km square, "
                   "your spot at the crosshair.")
        with st.expander("See the two pictures side by side"):
            pictures()
    else:
        pictures()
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


def web_rera(results) -> list[tuple[str, str, str]]:
    """TG-RERA numbers named by the web pages that name the project at the spot."""
    pl = results.get("plans")
    if pl is None or pl.status != "ok" or pl.data is None:
        return []
    return project.rera_numbers(*((h.text or h.snippet, h.url, h.title) for h in pl.data.hits if h.matches))


def tab_rera(p, results) -> None:
    res, pl = results.get("rera"), results.get("plans")
    numbers = web_rera(results)
    st.markdown('<p class="hcl-sub2" style="margin-top:.3rem">Found on the live web</p>', unsafe_allow_html=True)
    if pl is None:
        status_note(None)
    elif numbers:
        for n, url, title in numbers[:6]:
            st.markdown(f'<div class="hcl-item" style="--tone:{GREEN}"><h4>{esc(n)}</h4>'
                        f'<p>Named on <a href="{esc(url)}" target="_blank">{esc(_domain(url))}</a>: {esc(title)}</p>'
                        "</div>", unsafe_allow_html=True)
        st.markdown(f'<p class="hcl-addr"><a href="{TG_RERA_SEARCH}" target="_blank">Open the TG-RERA project '
                    "search</a> and enter the number to see the registered plans, promoter and completion date.</p>",
                    unsafe_allow_html=True)
    else:
        name = pl.data.name if pl.data is not None else "this spot"
        st.markdown(f'<div class="hcl-note">No TG-RERA registration number (P024…) appears on the pages found for '
                    f"“{esc(name)}”.</div>", unsafe_allow_html=True)

    st.markdown('<p class="hcl-sub2">Your RERA list</p>', unsafe_allow_html=True)
    if res is not None and res.status in ("ok", "empty") and res.data is not None and res.data.total_in_list == 0:
        st.markdown('<p class="hcl-addr">Optional: add projects you have checked on the TG-RERA portal to '
                    "<code>data/rera_projects.csv</code>, and they show here and on every click within 1.5 km.</p>",
                    unsafe_allow_html=True)
    elif status_note(res):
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
            show_on_map(r.lat, r.lon, f"rera_{r.rera_number}")
    st.markdown(f'<p class="hcl-addr">Coordinates of this spot for your list: <code>{p[0]:.5f}, {p[1]:.5f}</code></p>',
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


TOPIC_TONE = {"Approvals and plans": GREEN, "Construction": RUST, "Public works": AMBER, "Nearby": "#AAB3AE"}
KIND_TONE = {"PDF": RUST, "Government": GREEN, "Property portal": AMBER, "News": SLATE, "Other website": "#AAB3AE"}
PLAN_TOPICS = ["Site and master plans", "Floor and building plans", "Approvals", "Construction and developer"]


def _centre(ring: list[tuple[float, float]]) -> tuple[float, float]:
    pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    return sum(la for _lo, la in pts) / len(pts), sum(lo for lo, _la in pts) / len(pts)


def _links(items: list[tuple[str, str, str]]) -> str:
    return ('<div class="hcl-links">' + "".join(
        f'<div class="hcl-link"><a href="{esc(url)}" target="_blank">{esc(label)}</a><span>{esc(note)}</span></div>'
        for label, url, note in items) + "</div>")


def _footprint_block(fp, cx, kind: str) -> None:
    title = fp.name or ("Unnamed building" if kind == "building" else "Unnamed site")
    if kind == "building":
        where = "You clicked inside it." if fp.distance_m == 0 else \
            f"The nearest mapped building, {fp.distance_m} m from your click."
    else:
        where = "No single building is mapped at your click, but it is inside this site."
    part = f" Part of <b>{esc(cx.name)}</b>." if kind == "building" and cx is not None and cx.name else ""
    st.markdown(f'<p class="hcl-h" style="margin-bottom:.1rem">{esc(title)}</p>'
                f'<p class="hcl-addr">{esc(where)}{part}</p>', unsafe_allow_html=True)
    rows = [("Footprint area", f"{fp.area_m2:,.0f} m² ({fp.area_m2 * 10.7639:,.0f} sq ft)"),
            ("Outline length", f"{fp.perimeter_m:,.0f} m")] + bld_src.facts(fp)
    rows.append(("OpenStreetMap", f'<a href="https://www.openstreetmap.org/{fp.osm_id}" target="_blank">{fp.osm_id}</a>, '
                                  f'<a href="https://www.openstreetmap.org/{fp.osm_id}/history" target="_blank">history</a>'
                                  + (f", last edited {esc(ai.ist(fp.last_edited, with_time=False))}" if fp.last_edited else "")))
    st.markdown('<dl class="hcl-facts">' + "".join(
        f"<dt>{esc(k)}</dt><dd>{v if k == 'OpenStreetMap' else esc(v)}</dd>" for k, v in rows) + "</dl>",
        unsafe_allow_html=True)
    if kind == "building" and not any(k in fp.tags for k in ("building:levels", "height")):
        st.caption("Floors and height aren't mapped for this building in OpenStreetMap yet, so they aren't shown.")
    slug = "".join(ch if ch.isalnum() else "-" for ch in (fp.name or fp.osm_id).lower()).strip("-")[:40]
    c1, c2 = st.columns(2)
    c1.download_button("Footprint as GeoJSON", data=json.dumps(bld_src.geojson(fp), ensure_ascii=False, indent=1),
                       file_name=f"{slug}-footprint.geojson", mime="application/geo+json", icon=":material/download:",
                       width="stretch", key=f"gj_{fp.osm_id}", help="Opens in QGIS, ArcGIS, geojson.io and most GIS tools.")
    c2.download_button("Footprint as KML", data=bld_src.kml(fp), file_name=f"{slug}-footprint.kml",
                       mime="application/vnd.google-earth.kml+xml", icon=":material/download:", width="stretch",
                       key=f"kml_{fp.osm_id}", help="Opens in Google Earth.")


@st.cache_data(ttl=3600, show_spinner="Drawing the site plan sheet…", max_entries=64)
def sheet_png(key: str, drawn: str, lat: float, lon: float, _data, _base) -> bytes:
    # On the photo it is a JPEG: about a tenth of the size of a PNG, so it reaches a phone much sooner.
    return siteplan.draw(_data, lat, lon, drawn, _base, fmt="jpeg" if drawn == "satellite" else "png")


def site_sheet(key: str, style: str, data, lat: float, lon: float) -> tuple[bytes, str]:
    """PNG of the sheet and the style actually drawn (blueprint when the aerial photo can't be fetched)."""
    base = None
    if style == "Satellite":
        with st.spinner("Fetching the satellite picture…"):
            base = siteplan.esri_image(siteplan.extent(data, lat, lon))
    drawn = "satellite" if base else "blueprint"
    return sheet_png(key, drawn, lat, lon, data, base), drawn


NEAR_M = BUILDING_NEAR_M


def sheet_data(p):
    """The building answer for the selected spot, when there is something to draw a site plan sheet from."""
    if p is None:
        return None
    b = spot_results(p)[0].get("building")
    if b is None or b.data is None:
        return None
    if b.status == "ok" or (b.status == "empty" and b.data.context):
        return b.data
    return None


def render_sheet_card() -> None:
    """The site plan sheet, under the map: drawn by the app from the GIS data mapped at the selected building."""
    p = st.session_state.point
    data = sheet_data(p)
    if data is None:
        return
    target = data.building or data.complex
    name = target.name if target is not None and target.name else None
    key = "|".join([data.building.osm_id if data.building else "", data.complex.osm_id if data.complex else "",
                    str(len(data.context))])
    with st.container(key="sheet_card"):
        c1, c2 = st.columns([1.75, 1], vertical_alignment="bottom")
        with c1:
            what = (f"{esc(name)}, with the buildings, roads, parking, entrances and gates mapped around it."
                    if name else "No building is mapped at your click, so this is drawn around it from the "
                    "buildings, roads, parking, entrances and gates mapped nearby.")
            st.markdown(f'<p class="hcl-h" style="margin-bottom:.1rem">Site plan</p><p class="hcl-addr">{what}</p>',
                        unsafe_allow_html=True)
        with c2:
            style = st.segmented_control("Sheet style", ["Satellite", "Blueprint", "3D"], default="Satellite",
                                         key=f"sheet_{key}", label_visibility="collapsed") or "Satellite"
        if style == "3D":
            guard("The 3D view", render_3d, data, p)
            return
        png, drawn = site_sheet(key, style, data, p[0], p[1])
        st.image(png, width="stretch")
        note = ("Drawn by this app from OpenStreetMap" + (" over Esri satellite imagery" if drawn == "satellite" else "")
                + ". It shows what is mapped, not an approved plan. Use the full-screen button on the picture to "
                "read it large.")
        if style == "Satellite" and drawn != "satellite":
            note += " The satellite picture couldn't be fetched just now, so it is drawn as a blueprint."
        st.caption(note)
        slug = "".join(ch if ch.isalnum() else "-" for ch in (name or "spot").lower()).strip("-")[:40] or "spot"
        ext, mime, kind = ("jpg", "image/jpeg", "JPEG") if drawn == "satellite" else ("png", "image/png", "PNG")
        st.download_button(f"Download the site plan sheet ({kind})", data=png,
                           file_name=f"{slug}-site-plan-{drawn}.{ext}", mime=mime, icon=":material/download:",
                           key=f"sheet_dl_{key}_{drawn}")


def render_3d(data, p) -> None:
    deck = model3d.deck(data, p[0], p[1])
    st.pydeck_chart(deck, height=520)
    buildings, _roads = model3d.rows(data)
    unmapped = sum(1 for b in buildings if b["how"].startswith("no height"))
    st.caption(f"{len(buildings)} buildings from OpenStreetMap, raised to their mapped height or floors"
               + (f"; {unmapped} {'has' if unmapped == 1 else 'have'} neither mapped, so "
                  f"{'it stands' if unmapped == 1 else 'they stand'} 2 floors high" if unmapped else "")
               + ". Green is the selected building, orange is under construction. Drag to move, right-drag or "
               "Ctrl-drag to tilt and turn, scroll to zoom, hover for details. Basemap © CARTO, © OpenStreetMap "
               "contributors.")


def render_access_points(data) -> None:
    aps = siteplan.access_points(data)
    st.markdown('<p class="hcl-sub2">Access points mapped here</p>', unsafe_allow_html=True)
    if not aps:
        st.markdown(f'<div class="hcl-note">No entrances or gates are mapped in OpenStreetMap within {NEAR_M} m of '
                    "this spot yet. Anyone can add them on openstreetmap.org.</div>", unsafe_allow_html=True)
        return
    rows = "".join(
        f'<tr><td><a href="https://www.openstreetmap.org/{oid}" target="_blank">{esc(nm or kind)}</a>'
        + (f'<span class="muted">{esc(kind)}</span>' if nm else "") + "</td>"
        f"<td>{'' if dist is None else esc(distance(dist) if dist else 'on the building')}</td>"
        f'<td class="mono">{la:.6f},<br>{lo:.6f}</td></tr>'
        for kind, nm, la, lo, dist, oid in aps[:25])
    st.markdown('<div class="hcl-tablewrap"><table class="hcl-table"><thead><tr><th>Access point</th>'
                "<th>From the building</th><th>Latitude, longitude</th></tr></thead>"
                f"<tbody>{rows}</tbody></table></div>", unsafe_allow_html=True)
    st.caption(f"Entrances and gates within {NEAR_M} m of your click, as mapped in OpenStreetMap. Open one to see it "
               "on the map. They are also marked on the site plan sheet.")


def tab_building(p, results) -> None:
    b = results.get("building")
    pl = results.get("plans")
    data = b.data if b is not None and b.data is not None else None
    if b is None:
        status_note(None)  # still on its way
    elif b.status == "ok" and data is not None:
        if data.building is not None:
            _footprint_block(data.building, data.complex, "building")
        else:
            _footprint_block(data.complex, None, "complex")
        st.markdown('<div class="hcl-note">The <b>site plan sheet</b> for this building is under the map: a drawing '
                    "of it, its campus, roads, parking, entrances and gates, over satellite imagery or as a "
                    "blueprint.</div>", unsafe_allow_html=True)
        render_access_points(data)
    else:
        status_note(b)
        if b.status == "empty" and data is not None and data.context:
            st.markdown('<div class="hcl-note">No outline at the exact spot, so the <b>site plan sheet</b> under the '
                        "map is drawn around your click from the roads, buildings and entrances mapped nearby.</div>",
                        unsafe_allow_html=True)
            render_access_points(data)
    foot(b)

    target = (data.building or data.complex) if data is not None else None
    lat, lon = _centre(target.ring) if target is not None else p
    name = data.search_name if data is not None and data.search_name else None
    if name is None and pl is not None and pl.data is not None:
        name = pl.data.name

    if pl is not None:
        st.markdown('<div class="hcl-note" style="margin-top:1rem">The site plan pictures, documents and construction '
                    "details found on the web for this spot are in the <b>Construction</b> tab.</div>",
                    unsafe_allow_html=True)

    if name:
        st.markdown('<p class="hcl-sub2">Search the web yourself</p>', unsafe_allow_html=True)
        st.caption(f"Google searches for “{name}” that open in a new tab.")
        st.markdown(_links(portals.search_links(name)), unsafe_allow_html=True)
    st.markdown('<p class="hcl-sub2">See this building</p>', unsafe_allow_html=True)
    st.markdown(_links(portals.view_links(lat, lon, name)), unsafe_allow_html=True)


def tab_siteplans(p, results) -> None:
    web = results.get("web")
    place = results.get("place")
    locality = place.data.locality if place is not None and place.status == "ok" else None
    st.markdown('<p class="hcl-sub2" style="margin-top:.3rem">News about approvals, site plans and works named at '
                "this place</p>", unsafe_allow_html=True)
    if status_note(web):
        d = web.data
        if d.widened:
            st.markdown('<div class="hcl-note">Nothing from the last few months, so older stories are included. '
                        "Check each date.</div>", unsafe_allow_html=True)
        for h in d.hits:
            when = ai.ist(h.published, with_time=False) or "date not given"
            st.markdown(
                f'<div class="hcl-item" style="--tone:{TOPIC_TONE.get(h.topic, LINE)}">'
                f'<h4><a href="{esc(h.url)}" target="_blank">{esc(h.title)}</a></h4>'
                f'<p class="muted">{esc(h.source)}, {esc(when)}. Found by the {esc(h.topic.lower())} search.</p></div>',
                unsafe_allow_html=True,
            )
        names = d.place + (f" and {d.area}" if d.area else "")
        st.caption(f"Searched Google News (India edition) the moment you clicked, for stories naming {names}. "
                   "A headline about an approval is not the approved plan itself: open the portals below for that.")
    foot(web)

    st.markdown('<p class="hcl-sub2" style="margin-top:1.7rem">Where the approved site plans are kept</p>',
                unsafe_allow_html=True)
    st.markdown(
        '<div class="hcl-note">Approved site plans and building permissions are not published as open data, so no '
        "app can draw them on a map. They are kept on these official portals, which search by place name, survey "
        "number or application number"
        + (f": search for <b>{esc(locality)}</b>." if locality else ".") + "</div>",
        unsafe_allow_html=True,
    )
    for label, url, note in portals.SITE_PLAN_PORTALS:
        st.markdown(
            f'<div class="hcl-item" style="--tone:{GREEN}"><h4><a href="{esc(url)}" target="_blank">{esc(label)}</a></h4>'
            f"<p>{esc(note)}</p></div>",
            unsafe_allow_html=True,
        )
    st.markdown(f'<div class="hcl-item" style="--tone:#AAB3AE"><h4>Civic body</h4><p>{esc(portals.CIVIC_NOTE)}</p></div>',
                unsafe_allow_html=True)
    st.caption("The portal links are fixed reference links, not live data. The web search above is live.")


LEVEL_TONE = {"here": RUST, "near": AMBER, "signs": "#D9730D", "none": GREEN, "checking": "#AAB3AE"}
CONFIDENCE = {"high": ("Identified", GREEN), "medium": ("Likely match", "#B7791F"), "low": ("Not identified", "#7C8782")}
TG_RERA_SEARCH = portals.SITE_PLAN_PORTALS[0][1]


def render_verdict(results, final: bool) -> None:
    v = project.verdict(results, still_loading=not final)
    rows = "".join(f'<li><span class="hcl-tag">{esc(tag)}</span><span>{esc(text)}</span></li>' for tag, text in v.points)
    st.markdown(f'<div class="hcl-verdict" style="--tone:{LEVEL_TONE.get(v.level, LINE)}"><h3>{esc(v.headline)}</h3>'
                + (f"<ul>{rows}</ul>" if rows else "") + "</div>", unsafe_allow_html=True)


def render_project_card(p, found: project.Project) -> None:
    named = found.name and found.kind != "Area"
    badge, tone = CONFIDENCE[found.confidence]
    title = found.name if named else "No named project at this spot"
    where = ", ".join(x for x in [found.kind if named else "", distance(found.distance_m) if found.distance_m else ""]
                      if x)
    facts = list(found.details)
    if found.rera_number and not any(k == "RERA number" for k, _v in facts):
        facts.insert(0, ("RERA number", found.rera_number))
    dl = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in facts)
    links = []
    if found.url:
        links.append(f'<a href="{esc(found.url)}" target="_blank">Open in '
                     f'{"TG-RERA" if found.source == "RERA" else "OpenStreetMap"}</a>')
    if found.rera_number:
        links.append(f'<a href="{TG_RERA_SEARCH}" target="_blank">Check {esc(found.rera_number)} on TG-RERA</a>')
    if named:
        links.append(f'<a href="https://www.google.com/search?q={portals._q(chr(34) + found.name + chr(34) + " Hyderabad")}"'
                     ' target="_blank">Search Google</a>')
    st.markdown(
        f'<div class="hcl-project"><div class="hcl-project-head"><h3>{esc(title)}</h3>'
        f'<span class="hcl-badge" style="--tone:{tone}">{esc(badge)}</span></div>'
        + (f'<p class="hcl-addr">{esc(where)}</p>' if where else "")
        + f"<p>{esc(found.how)}</p>"
        + (f'<dl class="hcl-facts">{dl}</dl>' if dl else "")
        + (f'<p class="hcl-addr">{" · ".join(links)}</p>' if links else "") + "</div>",
        unsafe_allow_html=True,
    )
    if found.lat is not None and found.distance_m and found.distance_m > 25:
        show_on_map(found.lat, found.lon, f"project_{found.osm_id or found.rera_number}", "Move the spot to it")


def details_task(results) -> live.Task | None:
    """The AI reading construction details off the pages that name the project (started once, in the background)."""
    pl = results.get("plans")
    llm = get_llm()
    if pl is None or pl.status != "ok" or pl.data is None or llm is None:
        return None
    matched = [h for h in pl.data.hits if h.matches][:ai_details.MAX_PASSAGES]
    if not matched:
        return None
    key = "details|" + llm.label + "|" + pl.data.name + "|" + "|".join(h.url for h in matched)
    return live.start_task(key, ai_details.extract, llm, pl.data.name, pl.data.hits)


def render_web_details(results) -> bool:
    """Construction details the AI read off the pages that name the project. True while it is still reading."""
    pl = results.get("plans")
    llm = get_llm()
    if pl is None or pl.status != "ok" or llm is None:
        return False
    d = pl.data
    matched = [h for h in d.hits if h.matches]
    st.markdown('<p class="hcl-sub2">Construction details from the web</p>', unsafe_allow_html=True)
    if not matched:
        st.markdown(f'<div class="hcl-note">None of the {len(d.hits)} pages the search found names “{esc(d.name)}”, '
                    "so no details were read from them.</div>", unsafe_allow_html=True)
        return False
    task = details_task(results)
    if task is None:
        return False
    if not task.done:
        st.markdown(f'<div class="hcl-note hcl-busy"><span class="hcl-dot"></span>The AI is reading the '
                    f"{min(len(matched), ai_details.MAX_PASSAGES)} pages that name “{esc(d.name)}”…</div>",
                    unsafe_allow_html=True)
        return True
    if task.error:
        st.markdown(f'<div class="hcl-note">The AI couldn\'t read the pages just now: {esc(task.error)}</div>',
                    unsafe_allow_html=True)
    elif not task.result:
        st.markdown(f'<div class="hcl-note">The pages that name “{esc(d.name)}” state no details that could be '
                    "checked against their text.</div>", unsafe_allow_html=True)
    else:
        rows = "".join(f"<tr><th>{esc(f.field)}</th><td>{esc(f.value)}</td>"
                       f'<td><a href="{esc(f.url)}" target="_blank">{esc(f.domain)}</a></td></tr>' for f in task.result)
        st.markdown(f'<div class="hcl-tablewrap"><table class="hcl-table hcl-kv"><tbody>{rows}</tbody></table></div>',
                    unsafe_allow_html=True)
        st.caption(f"Read by {llm.label.replace(' · ', ', ')} from the pages that name “{d.name}”. Each value was "
                   "checked against its page's text and links to it. Websites can be out of date: confirm with the "
                   "developer or on TG-RERA.")
    return False


def render_site_plans(results) -> None:
    pl = results.get("plans")
    name = pl.data.name if pl is not None and pl.data is not None else None
    st.markdown(f'<p class="hcl-sub2">Site plan and documents{" for " + esc(name) if name else ""}</p>',
                unsafe_allow_html=True)
    if status_note(pl):
        d = pl.data
        matched = [h for h in d.hits if h.matches]
        st.caption(f"Searched the web for “{d.name}” the moment you clicked"
                   + (": site and master plans, floor plans, RERA records and construction progress." if d.building
                      else ": site and master plans, floor and building plans, approvals and the developer.")
                   + f" {len(matched)} of {len(d.hits)} pages name it.")
        if d.images:
            label = "Plan pictures found on the web" + (" (those naming the project first)" if d.matched_images else "")
            st.markdown(f'<p class="hcl-topic">{label}</p>', unsafe_allow_html=True)
            st.markdown('<div class="hcl-pics">' + "".join(
                f'<a href="{esc(u)}" target="_blank" title="{esc(desc or u)}"><img src="{esc(u)}" alt="{esc(desc)}" '
                'loading="lazy" referrerpolicy="no-referrer"></a>' for u, desc in d.images) + "</div>",
                unsafe_allow_html=True)
            st.caption("Each picture opens in full. They belong to the websites they came from, and a brochure plan "
                       "is not the sanctioned plan.")
        numbers = project.rera_numbers(*((h.text or h.snippet, h.url, h.title) for h in matched))
        if numbers:
            chips = "".join(f'<li><b>{esc(n)}</b> named on <a href="{esc(u)}" target="_blank">'
                            f"{esc(_domain(u))}</a></li>" for n, u, _title in numbers[:4])
            st.markdown(f'<div class="hcl-rera-web"><p class="hcl-topic">TG-RERA registration found on the web</p>'
                        f'<ul class="hcl-plain">{chips}</ul><p class="hcl-addr"><a href="{TG_RERA_SEARCH}" '
                        'target="_blank">Open the TG-RERA project search</a> to see the registered plans, then compare '
                        "the number.</p></div>", unsafe_allow_html=True)

        def items(hits) -> None:
            for topic in PLAN_TOPICS:
                group = [h for h in hits if h.topic == topic]
                if not group:
                    continue
                st.markdown(f'<p class="hcl-topic">{esc(topic)}</p>', unsafe_allow_html=True)
                for h in group:
                    st.markdown(
                        f'<div class="hcl-item" style="--tone:{KIND_TONE.get(h.kind, LINE)}">'
                        f'<h4><a href="{esc(h.url)}" target="_blank">{esc(h.title)}</a></h4>'
                        f'<p class="muted">{esc(h.domain)}, {esc(h.kind.lower())}</p>'
                        + (f"<p>{esc(h.snippet)}</p>" if h.snippet else "") + "</div>",
                        unsafe_allow_html=True,
                    )

        items(matched)
        others = [h for h in d.hits if not h.matches]
        if others:
            with st.expander(f"{len(others)} more results that don't name “{d.name}” (may be about something else)"):
                items(others)
        if d.keyless:
            st.caption("Searching without a key, which has a rate limit. A free TAVILY_API_KEY (no card) lifts it.")
    foot(pl)


def _domain(url: str) -> str:
    from urllib.parse import urlparse

    return (urlparse(url).hostname or url).removeprefix("www.")


def tab_construction(p, results, final: bool) -> bool:
    """What is being built here, how sure the app is, its site plan and the details the web gives.
    Returns True while the AI is still reading pages (so the panel keeps refreshing)."""
    guard("The construction verdict", render_verdict, results, final)
    found = project.identify(results)
    st.markdown('<p class="hcl-sub2">Project at this spot</p>', unsafe_allow_html=True)
    if not all(k in results for k in ("osm", "building", "place")):
        status_note(None)
    else:
        guard("The project card", render_project_card, p, found)
    busy = guard("Construction details from the web", render_web_details, results, default=False)
    guard("The site plan search", render_site_plans, results)
    note = f"https://www.openstreetmap.org/note/new#map=19/{p[0]}/{p[1]}"
    edit = f"https://www.openstreetmap.org/edit#map=19/{p[0]}/{p[1]}"
    st.markdown(f'<p class="hcl-addr" style="margin-top:1.2rem">Something being built here that isn\'t on the map, '
                f'or a name that is missing? <a href="{note}" target="_blank">Leave a note for OpenStreetMap mappers</a> '
                f'or <a href="{edit}" target="_blank">map it yourself</a>. The official sanctioned plans are on the '
                "portals in the Approvals tab.</p>", unsafe_allow_html=True)
    return bool(busy)


def render_tabs(p, results, final: bool = True) -> bool:
    """The detail tabs. Returns True while a tab is still working in the background (the AI reading pages)."""
    def count(name):
        r = results.get(name)
        if not final or r is None or r.status != "ok" or not r.data:
            return ""
        n = {"roadworks": lambda d: len(d.incidents), "osm": lambda d: len(d.sites),
             "rera": lambda d: len(d.projects), "news": lambda d: len(d.articles),
             "web": lambda d: len(d.hits), "plans": lambda d: len(d.hits)}.get(name)
        return f" ({n(r.data)})" if n else ""

    tabs = st.tabs(["Construction", "Building", f"Road works{count('roadworks')}", f"Sites{count('osm')}",
                    "Satellite", f"Approvals{count('web')}", "RERA", f"News{count('news')}"])
    with tabs[0]:
        busy = guard("The Construction tab", tab_construction, p, results, final, default=False)
    with tabs[1]:
        guard("The Building tab", tab_building, p, results)
    with tabs[2]:
        guard("The Road works tab", tab_roadworks, results.get("roadworks"))
    with tabs[3]:
        guard("The Sites tab", tab_osm, results.get("osm"))
    with tabs[4]:
        guard("The Satellite tab", tab_satellite, p, results.get("satellite"))
    with tabs[5]:
        guard("The Approvals tab", tab_siteplans, p, results)
    with tabs[6]:
        guard("The RERA tab", tab_rera, p, results)
    with tabs[7]:
        guard("The News tab", tab_news, results.get("news"))
    return bool(busy)


def panel_body(p, results, checks: live.Checks | None) -> bool:
    """The details for the spot, drawn from whatever has arrived. Returns True while anything is still coming."""
    with st.container(key="spot_head"):
        guard("The location", render_location, p, results, checks)
        guard("The source tiles", render_strip, results)
    st.write("")
    writing = guard("The AI brief", render_board, p, results, checks, default=False)
    st.write("")
    with st.container(key="detail_tabs"):
        reading = render_tabs(p, results, final=checks is None)
    return checks is not None or writing or reading


def needs_refresh(p, checks: live.Checks | None, results: dict) -> bool:
    if checks is not None:
        return True
    task = details_task(results)
    if task is not None and not task.done:
        return True
    if get_llm() is None:
        return False
    entry = st.session_state.briefs.get(pkey(p))
    return entry is None or bool(entry.get("again"))


def render_panel(snap: dict) -> None:
    flash = st.session_state.pop("flash", None)
    if flash:
        st.warning(flash)
    p = st.session_state.point
    if p is None:
        with st.container(key="intro_card"):
            render_intro(snap)
        return
    results, checks = spot_results(p)
    refresh = 1.0 if needs_refresh(p, checks, results) else None

    # The details are a fragment: while sources answer and the AI writes, it redraws itself every second
    # without touching the map; once everything is in, it stays still. The same fragment either way, so the
    # page doesn't jump when loading ends.
    @st.fragment(run_every=refresh)
    def details() -> None:
        if st.session_state.point != p:
            return
        res, chk = spot_results(p)
        if refresh and "building" in res and not st.session_state.drawn.get(pkey(p)):
            st.rerun()  # the building is in: redraw the whole page so the map outline and site plan sheet show
        still = panel_body(p, res, chk)
        if refresh and not still:
            st.rerun()  # everything is in: one full redraw, which also stops the refreshing

    details()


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
        ("Web search", "ready (Google News, no key needed)"),
        ("Building plans search", "ready with a free key (Tavily)" if config.setting("TAVILY_API_KEY")
         else "ready without a key (Tavily, rate-limited; add TAVILY_API_KEY for more)"),
    ]
    with st.sidebar:
        st.markdown("### System status")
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
            "your TG-RERA list, plus a live Google News search. Don't copy data from this app into a client's map; "
            "follow each source's licence.\n\n"
            f"Built by Manoj Kumar Gudla, part of [maNOWj GeoIntel]({portals.GEOINTEL})."
        )
        if st.button("Clear cached data"):
            for store in ("spots", "briefs", "drawn", "took", "brief_gen"):
                st.session_state[store].clear()
            st.rerun()


def footer() -> None:
    st.markdown(
        '<div class="hcl-foot">'
        f'<p>Built by Manoj Kumar Gudla as part of <a href="{portals.GEOINTEL}" target="_blank">maNOWj GeoIntel</a>. '
        "Python, Streamlit and GenAI, on public data only.</p>"
        "<p>Road works © TomTom. Map and mapped construction © OpenStreetMap contributors, ODbL. Satellite pictures "
        "contain modified Copernicus Sentinel data. News from GDELT and Google News, linked to their publishers. "
        "RERA projects from your list of the TG-RERA register. Every section names its source and when it was "
        "checked, and nothing is estimated.</p></div>",
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------- page
load_secrets()
init_state()
if st.session_state.point and st.session_state.point != st.session_state.url_point:
    # The address bar follows the spot, also when a button inside the details panel moved it.
    st.query_params.update(lat=f"{st.session_state.point[0]:.5f}", lon=f"{st.session_state.point[1]:.5f}")
    st.session_state.url_point = st.session_state.point
st.markdown(CSS, unsafe_allow_html=True)
snapshot = layer_snapshot()
header(live_snapshot())
guard("The city counts", render_pulse, live_snapshot())
col_map, col_panel = st.columns([1.42, 1], gap="large")
with col_map:
    with st.container(key="map_col"):
        guard("The map", render_map, snapshot)
        guard("The map legend", render_legend, snapshot)
with col_panel:
    render_panel(live_snapshot())
with col_map:
    guard("The site plan", render_sheet_card)  # after the panel, so a slow satellite picture never holds it up
guard("The footer", footer)
guard("The sidebar", render_sidebar)
poll_layers()  # last on the page, so it moves nothing above it
