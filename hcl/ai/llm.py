"""One small interface over three GenAI providers: Google Gemini (default), OpenAI and Anthropic Claude."""

from __future__ import annotations

import base64
import threading
import time
from typing import Iterator

from hcl import config

DEFAULT_MODELS = {
    # Gemini: tried in order until one is available to the key (all have a free tier as of Dec 2026)
    "gemini": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"],
    "openai": ["gpt-5.4-mini"],
    "anthropic": ["claude-haiku-5-5"],
}
PROVIDER_NAMES = {"gemini": "Google Gemini", "openai": "OpenAI", "anthropic": "Anthropic Claude"}
_BUSY = {500, 502, 503, 504}  # errors on Google's side that usually clear within seconds
_RETRY_PAUSE_S = 2.0


class LLMError(Exception):
    """The language model could not answer; the message is safe to show to users."""


def _b64(img: bytes) -> str:
    return base64.b64encode(img).decode("ascii")


class LLM:
    provider: str
    model: str

    @property
    def label(self) -> str:
        return f"{PROVIDER_NAMES[self.provider]} · {self.model}"

    def generate(self, system: str, prompt: str, images: list[bytes] | None = None, max_tokens: int = 4096) -> str:
        raise NotImplementedError

    def stream(self, system: str, prompt: str, max_tokens: int = 4096) -> Iterator[str]:
        """The answer in pieces as the model writes it. Providers without streaming here give it in one piece."""
        yield self.generate(system, prompt, max_tokens=max_tokens)


class GeminiLLM(LLM):
    provider = "gemini"
    _think_low = True  # Gemini 3 answers sooner when told to think "low"; switched off if a model refuses it

    def __init__(self, api_key: str, model: str | None):
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._candidates = [model] if model else list(DEFAULT_MODELS["gemini"])
        self.model = self._candidates[0]

    def _config(self, system: str, max_tokens: int):
        from google.genai import types

        # Temperature stays at Gemini 3's default: Google advises against lowering it for these models.
        extra = {"thinking_config": types.ThinkingConfig(thinking_level="low")} if self._think_low else {}
        return types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens, **extra)

    def generate(self, system, prompt, images=None, max_tokens=4096):
        return "".join(self._answer(system, prompt, images, max_tokens, streaming=False))

    def stream(self, system, prompt, max_tokens=4096):
        yield from self._answer(system, prompt, None, max_tokens, streaming=True)

    def _answer(self, system, prompt, images, max_tokens, streaming: bool) -> Iterator[str]:
        """Tries each model in turn: a busy one (5xx) gets one more try after a short pause; a missing (404) or
        rate-limited (429) one hands over to the next, since free-tier limits are per model."""
        from google.genai import errors, types

        contents = [types.Part.from_bytes(data=img, mime_type="image/jpeg") for img in images or []] + [prompt]
        tried: list[str] = []
        codes: set[int] = set()
        for model in self._candidates:
            retried = False
            while True:
                given = False  # once text has been passed on, a failure can't be hidden by asking again
                try:
                    config = self._config(system, max_tokens)
                    if streaming:
                        for chunk in self._client.models.generate_content_stream(model=model, contents=contents,
                                                                                 config=config):
                            piece = chunk.text or ""
                            if piece:
                                given = True
                                yield piece
                    else:
                        resp = self._client.models.generate_content(model=model, contents=contents, config=config)
                        text = (resp.text or "").strip()
                        if text:
                            given = True
                            yield text
                    if not given:
                        raise LLMError("Gemini returned an empty answer. Try again.")
                    self.model = model
                    return
                except LLMError:
                    raise
                except errors.ClientError as e:
                    if given:
                        raise LLMError(f"Gemini stopped part-way ({e.code}). Try again.") from e
                    if e.code == 400 and self._think_low and "think" in str(e).lower():
                        self._think_low = False  # this model takes no thinking level: ask again without one
                        continue
                    if e.code in (400, 401, 403) and "key" in str(e).lower():
                        raise LLMError("Gemini rejected the API key. Check GEMINI_API_KEY in your app secrets.") from e
                    if e.code not in (404, 429):
                        raise LLMError(f"Gemini could not answer ({e.code}).") from e
                    codes.add(e.code)  # 404: model not open to this key; 429: its free limit is used up
                    break
                except errors.APIError as e:  # 5xx: Google's servers are busy or failing
                    if given:
                        raise LLMError(f"Gemini stopped part-way ({e.code}). Try again.") from e
                    codes.add(e.code)
                    if e.code in _BUSY and not retried:
                        retried = True
                        time.sleep(_RETRY_PAUSE_S)
                        continue
                    break
                except Exception as e:  # network problems
                    if given:
                        raise LLMError(f"Gemini stopped part-way ({e.__class__.__name__}). Try again.") from e
                    raise LLMError(f"Could not reach Gemini ({e.__class__.__name__}).") from e
            tried.append(model)
        if codes <= {404}:
            raise LLMError(
                f"None of the Gemini models ({', '.join(tried)}) is available to this key. "
                "Set GEMINI_MODEL in your secrets."
            )
        if codes <= {404, 429}:
            raise LLMError("Gemini's free request limit was reached on every model. Wait a minute and try again.")
        shown = "/".join(str(c) for c in sorted(codes))
        raise LLMError(f"Gemini is busy right now ({shown}; tried {len(tried)} models). Try again in a minute.")


class OpenAILLM(LLM):
    provider = "openai"

    def __init__(self, api_key: str, model: str | None, base_url: str | None = None):
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key, base_url=base_url) if base_url else OpenAI(api_key=api_key)
        self.model = model or DEFAULT_MODELS["openai"][0]

    def generate(self, system, prompt, images=None, max_tokens=4096):
        import openai

        content = [{"type": "input_text", "text": prompt}] + [
            {"type": "input_image", "image_url": f"data:image/jpeg;base64,{_b64(img)}"} for img in images or []
        ]
        try:
            resp = self._client.responses.create(
                model=self.model,
                instructions=system,
                input=[{"role": "user", "content": content}],
                max_output_tokens=max_tokens,
            )
        except openai.AuthenticationError as e:
            raise LLMError("OpenAI rejected the API key. Check OPENAI_API_KEY in your app secrets.") from e
        except openai.RateLimitError as e:
            raise LLMError("OpenAI's rate limit or quota was reached. Try again shortly.") from e
        except openai.NotFoundError as e:
            raise LLMError(f"OpenAI model '{self.model}' was not found. Set OPENAI_MODEL in your secrets.") from e
        except openai.APIError as e:
            raise LLMError(f"OpenAI could not answer ({e.__class__.__name__}).") from e
        text = (resp.output_text or "").strip()
        if not text:
            raise LLMError("OpenAI returned an empty answer. Try again.")
        return text


class AnthropicLLM(LLM):
    provider = "anthropic"

    def __init__(self, api_key: str, model: str | None):
        import anthropic

        self._client = anthropic.Anthropic(api_key=api_key)
        self.model = model or DEFAULT_MODELS["anthropic"][0]

    def generate(self, system, prompt, images=None, max_tokens=4096):
        import anthropic

        content = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _b64(img)}}
            for img in images or []
        ] + [{"type": "text", "text": prompt}]
        try:
            resp = self._client.messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": content}],
            )
        except anthropic.AuthenticationError as e:
            raise LLMError("Anthropic rejected the API key. Check ANTHROPIC_API_KEY in your app secrets.") from e
        except anthropic.RateLimitError as e:
            raise LLMError("Anthropic's rate limit was reached. Try again shortly.") from e
        except anthropic.NotFoundError as e:
            raise LLMError(f"Claude model '{self.model}' was not found. Set ANTHROPIC_MODEL in your secrets.") from e
        except anthropic.APIError as e:
            raise LLMError(f"Claude could not answer ({e.__class__.__name__}).") from e
        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()
        if not text:
            raise LLMError("Claude returned an empty answer. Try again.")
        return text


_clients: dict[tuple, LLM] = {}
_lock = threading.Lock()


def keys() -> dict[str, str | None]:
    return {
        "gemini": config.setting("GEMINI_API_KEY") or config.setting("GOOGLE_API_KEY"),
        "openai": config.setting("OPENAI_API_KEY"),
        "anthropic": config.setting("ANTHROPIC_API_KEY"),
    }


def get_llm() -> LLM | None:
    """The configured model, or None when no AI key is set. AI_PROVIDER picks one if several keys exist."""
    k = keys()
    provider = (config.setting("AI_PROVIDER") or "").lower()
    if provider not in k or not k.get(provider):
        provider = next((p for p in ("gemini", "openai", "anthropic") if k[p]), "")
    if not provider:
        return None
    model = config.setting(f"{provider.upper()}_MODEL")
    cache_key = (provider, model, k[provider], config.setting("OPENAI_BASE_URL"))
    with _lock:
        if cache_key not in _clients:
            if provider == "gemini":
                _clients[cache_key] = GeminiLLM(k[provider], model)
            elif provider == "openai":
                _clients[cache_key] = OpenAILLM(k[provider], model, config.setting("OPENAI_BASE_URL"))
            else:
                _clients[cache_key] = AnthropicLLM(k[provider], model)
        return _clients[cache_key]
