"""The AI's reading of the aerial photo at a spot: is construction visible, and at what stage.

The photo is Esri World Imagery around the clicked spot (about 30 cm per pixel in the city), sent to a multimodal
model with its size and, when Esri gives it, the day it was taken. The model answers in a fixed JSON shape: whether
construction is visible, the stage (from a fixed list), what it sees as evidence, and how sure it is. The app checks
every value against those lists and drops anything else, and always shows the photo's date next to the reading:
a photo can be months or years old, so the reading describes that day, not today."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from hcl.ai.llm import LLM, generate_json, parse_json

VISIBLE = ("yes", "no", "unclear")
STAGES = ("land clearing", "excavation or foundations", "structure rising", "finishing", "completed buildings",
          "road or flyover works", "no construction", "unclear")
CONFIDENCE = ("high", "medium", "low")

SYSTEM = f"""You read one aerial photograph of a spot in Hyderabad, India, for a construction mapping team.

The photo is north-up. Its width on the ground and the day it was taken are given. The clicked spot is at the
centre. Look mainly at the centre and the site around it.

Answer in JSON only, in this shape:
{{"construction_visible": "yes", "stage": "structure rising", "evidence": ["two tower cranes", "bare earth on the west half"], "confidence": "medium", "summary": "One sentence on what the photo shows at the centre."}}

Rules:
1. "construction_visible" is one of: {", ".join(VISIBLE)}.
2. "stage" is one of: {", ".join(STAGES)}.
3. "evidence" lists at most 4 things you can actually see (cranes, bare earth, excavation, formwork, unfinished
   floors, stacked materials, a new road surface, barricades). Never list what you cannot see.
4. "confidence" is one of: {", ".join(CONFIDENCE)}. Use "low" when the photo is blurred, cloudy or too coarse.
5. Do not guess dates, names, owners or floor counts. Do not describe people or vehicles' number plates."""


@dataclass
class PhotoReading:
    visible: str
    stage: str
    evidence: list[str] = field(default_factory=list)
    confidence: str = "low"
    summary: str = ""
    model: str = ""


def prompt(width_m: float, height_m: float, taken: str | None) -> str:
    when = f"It was taken {taken}." if taken else "Esri does not say when it was taken."
    return (f"The photo covers about {width_m:,.0f} m by {height_m:,.0f} m on the ground. {when} "
            "Read the construction at the centre. JSON only.")


def read(answer: str) -> PhotoReading | None:
    """The model's reading, with every value checked against the fixed lists. None when it is unusable."""
    j = parse_json(answer)
    visible = str(j.get("construction_visible") or "").strip().lower()
    stage = str(j.get("stage") or "").strip().lower()
    conf = str(j.get("confidence") or "").strip().lower()
    if visible not in VISIBLE or stage not in STAGES:
        return None
    evidence = [" ".join(str(e).split())[:80] for e in (j.get("evidence") or []) if isinstance(e, str) and e.strip()]
    return PhotoReading(visible=visible, stage=stage, evidence=evidence[:4],
                        confidence=conf if conf in CONFIDENCE else "low",
                        summary=" ".join(str(j.get("summary") or "").split())[:300])


_done: dict[str, tuple[float, PhotoReading | None]] = {}
_lock = threading.Lock()


def read_photo(llm: LLM, photo: bytes, width_m: float, height_m: float, taken: str | None) -> PhotoReading | None:
    """Reads one photo (remembered for a day per photo and model)."""
    import hashlib

    key = "\x1f".join([llm.provider, llm.tier, hashlib.sha1(photo).hexdigest(), taken or ""])
    with _lock:
        hit = _done.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    # a thorough model thinks before it answers, and the thinking counts against the limit
    reading = read(generate_json(llm, SYSTEM, prompt(width_m, height_m, taken), images=[photo],
                                 max_tokens=16000 if llm.tier == "deep" else 2000))
    if reading is not None:
        reading.model = llm.label
    with _lock:
        _done[key] = (time.time() + 24 * 3600, reading)
    return reading
