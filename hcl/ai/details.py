"""Construction details read out of the live web pages by the AI, and checked against those pages.

The plan search returns, for each page, the passage of text the search engine matched. The model is asked to
pull out a short list of facts about one named project (developer, towers, floors, units, land area, RERA
number, status, possession date and so on), each with the number of the passage it came from. The app then
checks every value against that passage: a number that does not appear in it, or a value with none of its words
in it, is dropped. What reaches the page is therefore a fact some website states, with a link to that website;
it can still be out of date or wrong on that website, and the page says so."""

from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass

from hcl.ai.llm import LLM
from hcl.models import PlanHit

FIELDS = ["Developer", "Project type", "Land area", "Towers", "Floors", "Units", "Configurations", "Unit sizes",
          "Status", "Launch", "Possession", "RERA number", "Approvals", "Architect", "Contractor"]
MAX_PASSAGES = 8

SYSTEM = f"""You read web search passages about one construction project in Hyderabad, India, and list facts about it.

Rules:
1. Use ONLY the passages. Never add knowledge of your own.
2. Only facts about the named project, not about other projects on the same page.
3. Copy numbers, dates and names exactly as the passage writes them.
4. One fact per field, at most. Fields: {", ".join(FIELDS)}.
5. Each fact names the passage it came from by its number.
6. Answer with JSON only, in this shape: {{"facts": [{{"field": "Towers", "value": "6", "passage": 2}}]}}
7. If the passages say nothing about the project, answer {{"facts": []}}."""


@dataclass
class Fact:
    field: str
    value: str
    url: str
    domain: str


def _passages(hits: list[PlanHit]) -> list[PlanHit]:
    return [h for h in hits if h.matches and (h.text or h.snippet)][:MAX_PASSAGES]


def prompt(name: str, hits: list[PlanHit]) -> str:
    lines = [f"Project: {name}", ""]
    for i, h in enumerate(_passages(hits), 1):
        lines.append(f"[{i}] {h.title} ({h.domain})\n{h.text or h.snippet}\n")
    lines.append("List the facts as JSON.")
    return "\n".join(lines)


def _json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        out = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}
    return out if isinstance(out, dict) else {}


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", s.lower().replace(",", "")))


def supported(value: str, passage: str) -> bool:
    """True when the passage carries the value: every number in it, and three in four of its words of four or
    more letters (all of them in a short value)."""
    v, text = _norm(value), _norm(passage)
    if not v:
        return False
    numbers = re.findall(r"\d+(?:\.\d+)?", value.replace(",", ""))
    if not all(re.search(rf"(?<![\d.]){re.escape(n)}(?![\d])", passage.replace(",", "")) for n in numbers):
        return False
    words = [w for w in v.split() if len(w) >= 4 and not w.isdigit()]
    if not words:
        return bool(numbers) or v in text
    found = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", text))
    return found >= max(1, math.ceil(0.75 * len(words)))


def read_facts(answer: str, hits: list[PlanHit]) -> list[Fact]:
    """The model's facts that its own cited passage supports, one per field, in the fixed field order."""
    passages = _passages(hits)
    found: dict[str, Fact] = {}
    for item in _json(answer).get("facts") or []:
        if not isinstance(item, dict):
            continue
        field_name = str(item.get("field") or "").strip()
        value = " ".join(str(item.get("value") or "").split())[:160]
        try:
            n = int(item.get("passage"))
        except (TypeError, ValueError):
            continue
        canonical = next((f for f in FIELDS if f.lower() == field_name.lower()), None)
        if not canonical or not value or canonical in found or not 1 <= n <= len(passages):
            continue
        h = passages[n - 1]
        if supported(value, f"{h.title} {h.text or h.snippet}"):
            found[canonical] = Fact(canonical, value, h.url, h.domain)
    return [found[f] for f in FIELDS if f in found]


_read: dict[str, tuple[float, list[Fact]]] = {}
_lock = threading.Lock()


def extract(llm: LLM, name: str, hits: list[PlanHit]) -> list[Fact]:
    """Facts about the project from the pages that name it. Remembered for a day per project and set of pages."""
    if not _passages(hits):
        return []
    key = "\x1f".join([llm.provider, name, *(h.url for h in _passages(hits))])
    with _lock:
        hit = _read.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    facts = read_facts(llm.generate(SYSTEM, prompt(name, hits), max_tokens=1500), hits)
    with _lock:
        _read[key] = (time.time() + 24 * 3600, facts)
        if len(_read) > 200:
            for k in sorted(_read, key=lambda k: _read[k][0])[:50]:
                _read.pop(k, None)
    return facts
