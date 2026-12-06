"""The AI's second opinion on which search results are about the construction at the click.

The keyword rule (hcl.project.about) is fast but blunt: a headline can name the stretch without being about the
works there ("Paradise biryani opens a new outlet"), or be about the works without naming the stretch the way the
search did. So the model reads every result the searches found (headline, website and, for web pages, the passage
the search engine matched) next to what the live sources say about the construction, and sorts each one into
"this construction", "same area" or "something else", with a short reason. It only sorts what it is given: it
never adds a source, and a result it leaves out keeps the keyword rule's answer."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass

from hcl.ai.llm import LLM, generate_json, parse_json
from hcl.models import SourceResult

VERDICTS = ("this", "area", "other")
LABELS = {"this": "About this construction", "area": "About the area", "other": "About something else"}
MAX_ITEMS = 36

SYSTEM = """You check search results against one construction in Hyderabad, India.

You get the construction, as the live map sources describe it (JSON), then numbered search results: a title, the
website, and sometimes a passage from the page.

For each result decide:
- "this": it is about this construction: the same project, the same works or road stretch, or the same building.
- "area": it is about the same neighbourhood, road or a nearby project, but not this construction.
- "other": it is about something else, or it only shares a word (a shop or restaurant with the same name).

Rules:
1. Use only the text given. Do not guess what a page says beyond its title and passage.
2. When unsure between "this" and "area", choose "area".
3. Each reason is one short phrase, at most 14 words, in plain English.
4. Answer with JSON only: {"results": [{"n": 1, "verdict": "this", "reason": "Names the Paradise flyover works on NH44"}]}"""


@dataclass
class Judgement:
    verdict: str  # "this", "area" or "other"
    reason: str


def items(results: dict[str, SourceResult]) -> list[dict]:
    """Every result the web, news and plan searches found, once each: url, title, website and passage."""
    out: list[dict] = []
    seen: set[str] = set()

    def add(url: str, title: str, site: str, passage: str = "") -> None:
        key = url.split("#")[0].rstrip("/")
        if key in seen or len(out) >= MAX_ITEMS:
            return
        seen.add(key)
        out.append({"url": url, "title": title, "site": site, "passage": " ".join(passage.split())[:400]})

    pl = results.get("plans")
    if pl is not None and pl.status == "ok" and pl.data is not None:
        for h in pl.data.hits:
            add(h.url, h.title, h.domain, h.text or h.snippet)
    web = results.get("web")
    if web is not None and web.status == "ok" and web.data is not None:
        for h in web.data.hits:
            add(h.url, h.title, h.source)
    news = results.get("news")
    if news is not None and news.status == "ok" and news.data is not None:
        for a in news.data.articles:
            add(a.url, a.title, a.domain)
    return out


def construction(results: dict[str, SourceResult]) -> dict:
    """What the live sources say about the construction at the click, for the model to compare against."""
    from hcl.project import identify, target  # late import: hcl.project imports hcl.ai.brief

    found = identify(results)
    t = target(results)
    return {"searched_for": t.label, "name": found.name, "kind": found.kind, "how_identified": found.how,
            "being_built": found.building, "details": dict(found.details) or None, "locality": found.locality}


def prompt(about: dict, rows: list[dict]) -> str:
    lines = ["Construction:", json.dumps(about, ensure_ascii=False), "", "Results:"]
    for i, r in enumerate(rows, 1):
        lines.append(f"[{i}] {r['title']} ({r['site']})" + (f"\n{r['passage']}" if r["passage"] else ""))
    lines.append("\nSort every result. JSON only.")
    return "\n".join(lines)


def read(answer: str, rows: list[dict]) -> dict[str, Judgement]:
    """url -> judgement, for the results the model sorted with a valid verdict."""
    out: dict[str, Judgement] = {}
    for item in parse_json(answer).get("results") or []:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        verdict = str(item.get("verdict") or "").strip().lower()
        if not 1 <= n <= len(rows) or verdict not in VERDICTS:
            continue
        reason = " ".join(str(item.get("reason") or "").split())[:140]
        out[rows[n - 1]["url"]] = Judgement(verdict, reason)
    return out


_done: dict[str, tuple[float, dict[str, Judgement]]] = {}
_lock = threading.Lock()


def judge(llm: LLM, results: dict[str, SourceResult]) -> dict[str, Judgement]:
    """Sorts every result found for the spot. Remembered for an hour per construction and set of results."""
    rows = items(results)
    if not rows:
        return {}
    about = construction(results)
    key = "\x1f".join([llm.provider, json.dumps(about, sort_keys=True, ensure_ascii=False), *(r["url"] for r in rows)])
    with _lock:
        hit = _done.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    verdicts = read(generate_json(llm, SYSTEM, prompt(about, rows), max_tokens=6000), rows)
    with _lock:
        _done[key] = (time.time() + 3600, verdicts)
        if len(_done) > 200:
            for k in sorted(_done, key=lambda k: _done[k][0])[:50]:
                _done.pop(k, None)
    return verdicts
