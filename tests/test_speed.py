"""Offline tests for the speed work: Overpass servers asked in turn without waiting out a slow one,
background checks that fill in as each source answers, and the AI brief written in the background."""

import time

import pytest

from hcl.http import SourceError
from hcl.sources import osm


def test_a_slow_overpass_server_is_not_waited_out(monkeypatch):
    asked = []

    def fake_ask(endpoint, query, timeout):
        asked.append(endpoint)
        if endpoint == osm.ENDPOINTS[0]:
            time.sleep(1.5)  # the first server is slow
            return {"elements": [], "who": "first"}
        return {"elements": [], "who": "second"}

    monkeypatch.setattr(osm, "_ask", fake_ask)
    started = time.time()
    body = osm.run_overpass("q", timeout=10, hedge_after=0.1)
    assert body["who"] == "second" and time.time() - started < 1.0
    assert asked[:2] == osm.ENDPOINTS[:2]


def test_a_failing_overpass_server_hands_over_at_once(monkeypatch):
    asked = []

    def fake_ask(endpoint, query, timeout):
        asked.append(endpoint)
        if endpoint != osm.ENDPOINTS[2]:
            raise SourceError("Overpass returned 429 (busy or rate-limited).")
        return {"elements": [1]}

    monkeypatch.setattr(osm, "_ask", fake_ask)
    started = time.time()
    assert osm.run_overpass("q", timeout=10, hedge_after=5)["elements"] == [1]
    assert time.time() - started < 1.0 and asked == osm.ENDPOINTS[:3]


def test_overpass_reports_the_last_problem_when_every_server_fails(monkeypatch):
    monkeypatch.setattr(osm, "_ask", lambda e, q, t: (_ for _ in ()).throw(SourceError(f"down: {e[-20:]}")))
    with pytest.raises(SourceError, match="down"):
        osm.run_overpass("q", timeout=5, hedge_after=0.05)


# ---------- background checks and brief ----------
from hcl import live  # noqa: E402
from hcl.ai import brief as ai  # noqa: E402
from hcl.ai.llm import LLM, LLMError  # noqa: E402
from hcl.models import SourceResult  # noqa: E402
from hcl.sources import meta  # noqa: E402


def _wait(cond, limit=5.0):
    end = time.time() + limit
    while not cond() and time.time() < end:
        time.sleep(0.01)
    return cond()


def test_checks_fill_in_as_each_source_answers(monkeypatch):
    gate = {"open": False}

    def fake_fetch_all(lat, lon, on_done=None, fresh=False):
        out = {"place": SourceResult("ok", meta.PLACE, "t"), "rera": SourceResult("empty", meta.RERA, "t")}
        on_done("place", out["place"])
        _wait(lambda: gate["open"])  # the slow source holds the rest back
        on_done("rera", out["rera"])
        return out

    monkeypatch.setattr(live, "fetch_all", fake_fetch_all)
    job = live.start_checks(17.40001, 78.40001)
    assert _wait(lambda: "place" in job.results()) and not job.done and "rera" not in job.results()
    assert live.start_checks(17.40001, 78.40001) is job  # a second click joins the running checks
    gate["open"] = True
    assert _wait(lambda: job.done) and set(job.results()) == {"place", "rera"}
    assert live.start_checks(17.40001, 78.40001) is job  # just finished: reused
    again = live.start_checks(17.40001, 78.40001, fresh=True)
    assert again is not job and again.fresh


def test_checks_always_finish_even_when_something_breaks(monkeypatch):
    def broken(lat, lon, on_done=None, fresh=False):
        raise RuntimeError("surprise")

    monkeypatch.setattr(live, "fetch_all", broken)
    job = live.start_checks(17.40002, 78.40002)
    assert _wait(lambda: job.done)
    assert job.results()["building"].status == "error" and "RuntimeError" in job.results()["place"].message


class StreamingLLM(LLM):
    provider, model = "gemini", "test-model"

    def __init__(self, pieces=None, fail=None):
        self.pieces, self.fail, self.calls = pieces or [], fail, 0

    def stream(self, system, prompt, max_tokens=4096):
        self.calls += 1
        if self.fail:
            raise LLMError(self.fail)
        for p in self.pieces:
            time.sleep(0.02)
            yield p


def test_the_brief_is_written_in_the_background_and_remembered():
    ai._written.clear()
    llm = StreamingLLM(["**Headline:** ", "work ", "here [OSM]"])
    facts = {"location": {"lat": 1}, "sources": []}
    job = live.start_brief("k1", llm, facts, missing=["satellite"])
    assert not job.done
    assert _wait(lambda: job.done) and job.text == "**Headline:** work here [OSM]" and job.error is None
    assert job.missing == ["satellite"] and job.at
    assert live.start_brief("k1", llm, facts, missing=[]) is job  # the same brief is not written twice
    again = live.start_brief("k2", llm, facts, missing=[])  # e.g. another viewer: remembered, no new AI request
    assert _wait(lambda: again.done) and again.text == job.text and llm.calls == 1


def test_a_brief_that_fails_says_why():
    job = live.start_brief("k3", StreamingLLM(fail="Gemini is busy right now (503)."), {"sources": [1]}, missing=[])
    assert _wait(lambda: job.done) and job.error == "Gemini is busy right now (503)." and job.text == ""
