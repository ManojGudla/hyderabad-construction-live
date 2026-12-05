"""Gemini fallback: a busy or rate-limited model must not stop the AI brief while another model can answer."""

import pytest

pytest.importorskip("google.genai")

from google.genai import errors  # noqa: E402

from hcl.ai import llm as llm_mod  # noqa: E402

A, B, C = llm_mod.DEFAULT_MODELS["gemini"]


def busy():
    return errors.ServerError(503, {"error": {"code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE"}})


def limit():
    return errors.ClientError(429, {"error": {"code": 429, "message": "Quota exceeded.", "status": "RESOURCE_EXHAUSTED"}})


def gone():
    return errors.ClientError(404, {"error": {"code": 404, "message": "Model not found.", "status": "NOT_FOUND"}})


class FakeModels:
    def __init__(self, script):
        self.script = {m: list(v) for m, v in script.items()}
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        outcome = self.script[model].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return type("Response", (), {"text": outcome})()


def gemini(script):
    g = llm_mod.GeminiLLM.__new__(llm_mod.GeminiLLM)
    g._client = type("Client", (), {})()
    g._client.models = FakeModels(script)
    g._candidates = [A, B, C]
    g.model = A
    return g


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(llm_mod, "_RETRY_PAUSE_S", 0)


def test_busy_model_is_retried_once_then_next_model_answers():
    g = gemini({A: [busy(), busy()], B: ["brief"], C: []})
    assert g.generate("system", "prompt") == "brief"
    assert g._client.models.calls == [A, A, B]
    assert g.model == B


def test_busy_model_that_recovers_on_retry_keeps_first_model():
    g = gemini({A: [busy(), "brief"], B: [], C: []})
    assert g.generate("system", "prompt") == "brief"
    assert g._client.models.calls == [A, A]


def test_rate_limit_moves_to_next_model_without_retry():
    g = gemini({A: [limit()], B: [gone()], C: ["brief"]})
    assert g.generate("system", "prompt") == "brief"
    assert g._client.models.calls == [A, B, C]


def test_every_model_busy_gives_a_clear_message():
    g = gemini({A: [busy(), busy()], B: [busy(), busy()], C: [busy(), busy()]})
    with pytest.raises(llm_mod.LLMError, match="busy right now"):
        g.generate("system", "prompt")


def test_every_model_rate_limited_says_so():
    g = gemini({A: [limit()], B: [limit()], C: [limit()]})
    with pytest.raises(llm_mod.LLMError, match="free request limit"):
        g.generate("system", "prompt")


class FakeStreams(FakeModels):
    def generate_content_stream(self, model, contents, config):
        self.calls.append(model)
        self.configs = getattr(self, "configs", []) + [config]
        outcome = self.script[model].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return iter(type("Chunk", (), {"text": piece})() for piece in outcome)


def streaming(script):
    g = gemini({})
    g._client.models = FakeStreams(script)
    return g


def test_the_brief_streams_in_pieces_and_asks_for_low_thinking():
    g = streaming({A: [["**Headline:** ", "two cranes", " on site."]], B: [], C: []})
    assert list(g.stream("system", "prompt")) == ["**Headline:** ", "two cranes", " on site."]
    cfg = g._client.models.configs[0]
    assert str(cfg.thinking_config.thinking_level).endswith("LOW") and cfg.temperature is None


def test_a_busy_model_is_skipped_before_any_text_is_shown():
    g = streaming({A: [busy(), busy()], B: [["brief"]], C: []})
    assert "".join(g.stream("system", "prompt")) == "brief" and g.model == B


def test_a_model_that_refuses_a_thinking_level_is_asked_again_without_one():
    refuse = errors.ClientError(400, {"error": {"code": 400, "message": "thinking_level is not supported by this model.",
                                                "status": "INVALID_ARGUMENT"}})
    g = streaming({A: [refuse, ["brief"]], B: [], C: []})
    assert "".join(g.stream("system", "prompt")) == "brief"
    assert g._think_low is False and g._client.models.configs[1].thinking_config is None
