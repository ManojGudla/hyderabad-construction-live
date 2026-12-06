"""The site report as a PDF: what is being built at the spot with every field its source gives, the site plan
sheet, the AI's work (the brief, the thorough note, the photo reading, the details read off web pages) with its
checks, the sources found about the construction, everything around the spot, and when each source was asked.

A PDF opens in any browser or PDF reader on any device, so the report can be emailed or printed as it is. It is set
in the app's own typeface (Barlow), with DejaVu Sans standing in for characters Barlow lacks, such as the rupee sign."""

from __future__ import annotations

import io
import re
from functools import lru_cache
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import TableCellFillMode, XPos, YPos

from hcl import project
from hcl.ai.brief import Grounding, ist
from hcl.http import now_iso
from hcl.models import SourceResult
from hcl.portals import SITE_PLAN_PORTALS
from hcl.present import distance, source_line

FONTS = Path(__file__).resolve().parent / "fonts"
GREEN = (30, 94, 69)
INK = (31, 36, 40)
SLATE = (91, 100, 107)
LINE = (211, 216, 213)
TONES = {"road": (224, 160, 0), "closure": (192, 57, 43), "rera": GREEN}
RUST = (194, 65, 12)


@lru_cache(maxsize=1)
def _covered() -> frozenset[int]:
    """Every character the bundled fonts can draw."""
    from fontTools.ttLib import TTFont

    cps: set[int] = set()
    for f in ("Barlow-Regular.ttf", "DejaVuSans-Subset.ttf"):
        cps |= set(TTFont(FONTS / f).getBestCmap())
    return frozenset(cps)


def safe(text) -> str:
    """The text with characters no bundled font can draw left out (a Telugu name, an emoji), so nothing prints as
    an empty box; runs of spaces left behind are closed up."""
    s = str(text if text is not None else "")
    ok = _covered()
    out = "".join(ch if ord(ch) in ok or ch in "\n\t" else " " for ch in s)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


class Report(FPDF):
    def __init__(self, made: str):
        super().__init__(format="A4", unit="mm")
        self.made = made
        self.set_margins(16, 14, 16)
        self.set_auto_page_break(True, margin=16)
        self.add_font("Barlow", "", str(FONTS / "Barlow-Regular.ttf"))
        self.add_font("Barlow", "B", str(FONTS / "Barlow-SemiBold.ttf"))
        self.add_font("BarlowC", "B", str(FONTS / "BarlowCondensed-Bold.ttf"))
        self.add_font("DejaVu", "", str(FONTS / "DejaVuSans-Subset.ttf"))
        self.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold-Subset.ttf"))
        self.set_fallback_fonts(["DejaVu"], exact_match=False)
        self.set_title("Site report, Hyderabad Construction Live")
        self.set_author("Hyderabad Construction Live (maNOWj GeoIntel)")
        self.set_creator("Hyderabad Construction Live")

    def footer(self) -> None:
        self.set_y(-11)
        self.set_font("Barlow", size=7.5)
        self.set_text_color(*SLATE)
        self.cell(0, 4, safe(f"Hyderabad Construction Live, a maNOWj GeoIntel app. Made {self.made}. "
                             f"Page {self.page_no()} of {{nb}}"), align="C")

    def _key_style(self):
        from fpdf.fonts import FontFace

        return FontFace(color=SLATE)

    # ------------------------------------------------------------ building blocks
    def heading(self, text: str) -> None:
        if self.get_y() > self.h - 40:
            self.add_page()
        self.ln(3)
        self.set_font("BarlowC", "B", 14)
        self.set_text_color(*INK)
        self.multi_cell(0, 6.5, safe(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*LINE)
        self.line(self.l_margin, self.get_y() + 0.5, self.w - self.r_margin, self.get_y() + 0.5)
        self.ln(2.2)

    def para(self, text: str, size: float = 9.5, bold: bool = False, color=INK, h: float = 4.6) -> None:
        self.set_font("Barlow", "B" if bold else "", size)
        self.set_text_color(*color)
        self.multi_cell(0, h, safe(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def bullet(self, text: str, size: float = 9.5) -> None:
        self.set_font("Barlow", "", size)
        self.set_text_color(*INK)
        x = self.get_x()
        self.cell(4, 4.6, "•")
        self.multi_cell(self.w - self.r_margin - x - 4, 4.6, safe(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def link_line(self, label: str, url: str, size: float = 8.5) -> None:
        self.set_font("Barlow", "", size)
        self.set_text_color(*GREEN)
        self.multi_cell(0, 4.2, safe(f"{label}: {url}" if label else url), link=url, new_x=XPos.LMARGIN,
                        new_y=YPos.NEXT)
        self.set_text_color(*INK)

    def kv(self, rows: list[tuple[str, str]], widths=(48, 130), size: float = 8.8) -> None:
        if not rows:
            return
        self.set_font("Barlow", "", size)
        self.set_text_color(*INK)
        self.set_draw_color(*LINE)
        self.set_fill_color(255, 255, 255)
        with self.table(col_widths=widths, text_align="LEFT", first_row_as_headings=False, line_height=4.4,
                        borders_layout="HORIZONTAL_LINES", padding=(1.1, 1.5),
                        cell_fill_mode=TableCellFillMode.NONE) as table:
            for k, v in rows:
                r = table.row()
                r.cell(safe(k), style=self._key_style())
                r.cell(safe(v))

    def grid(self, head: list[str], rows: list[list[str]], widths: tuple, size: float = 8.2) -> None:
        if not rows:
            return
        self.set_font("Barlow", "", size)
        self.set_text_color(*INK)
        self.set_draw_color(*LINE)
        self.set_fill_color(255, 255, 255)
        with self.table(col_widths=widths, text_align="LEFT", line_height=4.1, borders_layout="HORIZONTAL_LINES",
                        padding=(1, 1.4), cell_fill_mode=TableCellFillMode.NONE) as table:
            r = table.row()
            for h in head:
                r.cell(safe(h))
            for row in rows:
                r = table.row()
                for v in row:
                    r.cell(safe(v))

    def markdown(self, text: str) -> None:
        """The AI's Markdown, as headings, bullets and paragraphs (bold markers dropped)."""
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line:
                self.ln(1.2)
                continue
            plain = line.replace("**", "")
            if line.startswith("**") and line.endswith("**"):
                self.ln(0.8)
                self.para(plain, size=10, bold=True)
            elif line.startswith(("- ", "* ", "• ")):
                self.bullet(plain[2:])
            elif line.startswith("**") and ":**" in line:
                label, _sep, rest = line.partition(":**")
                self.set_font("Barlow", "B", 9.5)
                self.write(4.6, safe(label.replace("**", "")) + ": ")
                self.set_font("Barlow", "", 9.5)
                self.write(4.6, safe(rest.strip()))
                self.ln(5)
            else:
                self.para(plain)


def _ok(res: SourceResult | None) -> bool:
    return res is not None and res.status == "ok" and res.data is not None


def _check_line(g: Grounding | None) -> str:
    if g is None:
        return ""
    figures = (f"{g.numbers_checked - len(g.unmatched)} of {g.numbers_checked} figures match the source data"
               if g.numbers_checked else "no figures to check")
    tags = "every data point carries a source tag" if g.untagged_points == 0 else \
        f"{g.untagged_points} point(s) have no source tag"
    return f"Automatic check: {figures}; {tags}."


def build(lat: float, lon: float, results: dict[str, SourceResult], *, link: str, brief: dict | None = None,
          check: Grounding | None = None, analysis: dict | None = None, analysis_check: Grounding | None = None,
          photo: dict | None = None, sheet: tuple[bytes, str] | None = None, web_facts: list | None = None,
          verdicts: dict | None = None) -> bytes:
    """The whole report as PDF bytes. Every part is optional except the spot and the live results."""
    made = ist(now_iso()) or ""
    pdf = Report(made)
    pdf.alias_nb_pages()
    pdf.add_page()

    place = results.get("place")
    title = (place.data.locality or place.data.city) if _ok(place) else None
    # the green band, like the app bar
    pdf.set_fill_color(*GREEN)
    pdf.rect(0, 0, pdf.w, 30, style="F")
    pdf.set_xy(16, 8)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("BarlowC", "B", 22)
    pdf.cell(0, 9, safe(f"Site report: {title or 'selected spot'}, Hyderabad"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Barlow", "", 9)
    pdf.set_text_color(207, 224, 214)
    pdf.cell(0, 5, safe("Hyderabad Construction Live, a maNOWj GeoIntel app. Live public data, with GenAI that names "
                        "the source of every point."), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_y(35)

    rows = [("Coordinates", f"{lat:.5f}° N, {lon:.5f}° E")]
    if _ok(place):
        rows.append(("Address (OpenStreetMap)", place.data.display_name))
    rows.append(("Report made", made))
    pdf.kv(rows)
    pdf.link_line("Open this spot in the app", link)

    # ---- what is being built here
    v = project.verdict(results)
    here, near = project.at_spot(results, near_limit=5)
    pdf.heading("What is being built here")
    pdf.para(v.headline, size=11.5, bold=True)
    pdf.ln(1)
    for t in here[:4]:
        tone = TONES.get(t.kind, RUST)
        pdf.set_fill_color(*tone)
        y = pdf.get_y()
        pdf.rect(pdf.l_margin, y + 0.6, 1.4, 4.4, style="F")
        pdf.set_x(pdf.l_margin + 3)
        pdf.para(f"{t.title}", size=10.5, bold=True)
        pdf.para(t.summary, size=9, color=SLATE)
        pdf.ln(0.8)
        pdf.kv(t.fields)
        for label, url in t.links:
            pdf.link_line(label, url, size=8)
        pdf.ln(2)
    if not here and near:
        pdf.para("Nothing is mapped or reported exactly at the spot. The nearest:", size=9.5)
        for t in near:
            pdf.bullet(f"{t.title}, {distance(t.distance_m)}: {t.summary} ({t.source})")
    if v.points:
        pdf.ln(1)
        pdf.para("How the app decided, source by source:", size=9, bold=True)
        for tag, text in v.points:
            pdf.bullet(f"[{tag}] {text}", size=8.8)

    found = project.identify(results)
    pdf.ln(1)
    pdf.para(f"Identified as: {found.name or 'no named construction'} ({found.kind}, confidence {found.confidence}). "
             f"{found.how}", size=9, color=SLATE)

    # ---- site plan sheet
    if sheet is not None:
        png, drawn = sheet
        if pdf.get_y() > pdf.h - 120:
            pdf.add_page()
        pdf.heading("Site plan sheet")
        w = pdf.w - pdf.l_margin - pdf.r_margin
        pdf.image(io.BytesIO(png), x=pdf.l_margin, w=w)
        pdf.ln(1)
        pdf.para("Drawn by the app from OpenStreetMap" + (" over Esri satellite imagery" if drawn == "satellite" else "")
                 + ". It shows what is mapped, not an approved plan.", size=8.2, color=SLATE)

    # ---- the AI's work
    pdf.heading("AI site brief")
    if brief and brief.get("text"):
        pdf.markdown(brief["text"])
        line = _check_line(check)
        if line:
            pdf.ln(1)
            pdf.para(f"{line} Written {ist(brief.get('at')) or ''} by "
                     f"{str(brief.get('model', '')).replace(' · ', ', ')}.", size=8.2, color=SLATE)
    else:
        pdf.para(f"Not written: {brief['error']}" if brief and brief.get("error") else "Not written yet.", size=9)

    if analysis and analysis.get("text"):
        pdf.heading("Site intelligence note (thorough AI model)")
        pdf.markdown(analysis["text"])
        line = _check_line(analysis_check)
        pdf.ln(1)
        pdf.para(f"{line} Written {ist(analysis.get('at')) or ''} by "
                 f"{str(analysis.get('model', '')).replace(' · ', ', ')}.", size=8.2, color=SLATE)

    if photo and photo.get("reading") is not None:
        r = photo["reading"]
        pdf.heading("AI reading of the aerial photo")
        seen_it = {"yes": "Construction visible", "no": "No construction visible", "unclear": "Cannot tell"}[r.visible]
        pdf.para(f"{seen_it}: {r.stage}. {r.summary}", size=9.5)
        for e in r.evidence:
            pdf.bullet(e, size=9)
        pdf.para(f"Confidence {r.confidence}. Photo: Esri World Imagery, {photo.get('capture') or 'date not given'}. "
                 f"Read by {r.model.replace(' · ', ', ')}. It describes the day the photo was taken.", size=8.2,
                 color=SLATE)

    if web_facts:
        pdf.heading("Construction details read off web pages (checked against each page)")
        pdf.grid(["Field", "Value", "Website"], [[f.field, f.value, f.domain] for f in web_facts], (34, 96, 48))

    # ---- sources about the construction
    t = project.target(results)
    items = []
    for name, attr in (("plans", "hits"), ("web", "hits"), ("news", "articles")):
        res = results.get(name)
        if not _ok(res):
            continue
        for h in getattr(res.data, attr):
            j = verdicts.get(h.url) if verdicts else None
            about = j.verdict == "this" if j else bool(getattr(h, "matches", False))
            if about or not t.specific:
                site = getattr(h, "domain", None) or getattr(h, "source", "")
                when = getattr(h, "published", None) or getattr(h, "seen_at", None)
                items.append((h.title, site, ist(when, with_time=False) or "", h.url, j.reason if j else ""))
    pdf.heading(f"Sources about {t.label}" if t.specific else f"Sources about {t.label} (nothing at the spot has a name)")
    if items:
        seen = set()
        for title_, site, when, url, reason in items[:24]:
            if url in seen:
                continue
            seen.add(url)
            pdf.para(title_, size=9, bold=True)
            pdf.para(", ".join(x for x in [site, when, f"AI: {reason}" if reason else ""] if x), size=8.2, color=SLATE)
            pdf.link_line("", url, size=7.8)
            pdf.ln(0.8)
    else:
        pdf.para("No web page or story found so far is clearly about it.", size=9)

    # ---- around the spot
    rw = results.get("roadworks")
    pdf.heading("Road works and closures within 1.5 km (TomTom, live)")
    if _ok(rw):
        pdf.grid(["Type", "Road", "Stretch", "State", "Distance"],
                 [[i.category_label, ", ".join(project.road_codes(i)), project.stretch(i), project.road_when(i),
                   "At the spot" if (i.distance_m or 0) <= project.ROAD_HERE_M else distance(i.distance_m)]
                  for i in rw.data.incidents[:30]], (22, 18, 66, 50, 22))
    else:
        pdf.para(rw.message if rw is not None and rw.message else "Not checked.", size=9)
    osm = results.get("osm")
    pdf.heading("Construction mapped within 500 m (OpenStreetMap)")
    if _ok(osm):
        pdf.grid(["Type", "Name", "Details", "Distance"],
                 [[s.label, s.name or "", "; ".join(f"{k}: {v}" for k, v in s.details), distance(s.distance_m, s.inside)]
                  for s in osm.data.sites[:30]], (40, 42, 66, 30))
    else:
        pdf.para(osm.message if osm is not None and osm.message else "Not checked.", size=9)
    rera = results.get("rera")
    if _ok(rera) and rera.data.projects:
        pdf.heading("RERA projects within 1.5 km (your list)")
        pdf.grid(["Project", "RERA number", "Completion", "Distance"],
                 [[r.project_name, r.rera_number, r.proposed_completion or "", distance(r.distance_m)]
                  for r in rera.data.projects], (70, 40, 40, 28))
    sat = results.get("satellite")
    if _ok(sat):
        pdf.heading("Satellite change (Copernicus Sentinel-2)")
        pdf.para(f"{sat.data.reading.headline} {sat.data.reading.detail}", size=9)

    pdf.heading("Where the approved plans are kept")
    pdf.para("Approved site plans and building permissions are not open data. These official portals keep them:",
             size=9)
    for label, url, _note in SITE_PLAN_PORTALS:
        pdf.link_line(label, url)

    pdf.heading("Sources and when they were checked")
    for key in ("roadworks", "osm", "building", "place", "rera", "satellite", "plans", "web", "news"):
        res = results.get(key)
        if res is not None:
            pdf.bullet(source_line(res), size=8.4)
    pdf.ln(1)
    pdf.para("Every finding comes from the named source at the time shown. Nothing is estimated. Satellite readings "
             "and the photo reading are signals, and headlines are not approved plans, so check them on the ground.",
             size=8.2, color=SLATE)
    return bytes(pdf.output())
