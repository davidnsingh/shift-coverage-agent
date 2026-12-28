"""Provider registry, and one adapter for every service that accepts OpenAI's "chat completions" request.

Covers OpenAI, Gemini, OpenRouter and self-hosted models. Anthropic's API differs, so it has its own adapter
in `anthropic_api.py`.
"""
from __future__ import annotations

import http.client
import json
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

from . import anthropic_api
from .transport import Transport, TransportError


@dataclass(frozen=True)
class Provider:
    label: str
    key_name: str                       # one per service, so a key is never sent to another one
    model: str
    url: str = ""
    price: Optional[tuple] = None       # dollars per million tokens, (in, out), for `model` only
    options: tuple = ()                 # extra request fields


_ROOM = 2048                            # tokens for a short answer, plus thinking before it
# Models and prices checked 2026-12-28. Pages: developers.openai.com/api/docs/models/gpt-6-luna,
# ai.google.dev/gemini-api/docs/pricing, openrouter.ai/models/openai/gpt-6-luna
PROVIDERS = {
    "anthropic": Provider("Anthropic (Claude)", anthropic_api.KEY_NAME, anthropic_api.MODEL,
                          price=(anthropic_api.PRICE_IN, anthropic_api.PRICE_OUT)),
    "openai": Provider("OpenAI", "OPENAI_API_KEY", "gpt-6-luna", "https://api.openai.com/v1", (0.10, 0.50),
                       (("max_completion_tokens", _ROOM), ("reasoning_effort", "low"))),
    "gemini": Provider("Gemini (Google)", "GEMINI_API_KEY", "gemini-3.5-flash-lite",
                       "https://generativelanguage.googleapis.com/v1beta/openai", (0.30, 2.50),
                       (("max_tokens", _ROOM), ("reasoning_effort", "low"))),
    "openrouter": Provider("OpenRouter (one key, many models)", "OPENROUTER_API_KEY", "openai/gpt-6-luna",
                           "https://openrouter.ai/api/v1", (0.10, 0.50), (("max_tokens", _ROOM),)),
}


def other(url: str, model: str) -> Provider:
    """Any other service with an OpenAI-compatible address."""
    url = url.strip().rstrip("/").removesuffix("/chat/completions")
    parts = urlsplit(url)
    local = parts.hostname in ("localhost", "127.0.0.1")
    if not parts.hostname or parts.username or parts.query or parts.scheme not in (("https", "http") if local else ("https",)):
        raise ValueError("The address must start with https:// and hold no password, such as https://api.example.com/v1. "
                         "Only a model on this computer may use http://localhost.")
    parts.port      # raises ValueError if it isn't a number
    if not model.strip():
        raise ValueError("Name the model to use, as the service spells it.")
    return Provider(parts.netloc, "AI_KEY_" + re.sub(r"\W", "_", parts.netloc.upper()), model.strip(), url,
                    options=(("max_tokens", _ROOM),))


def connect(provider: Provider, key: str) -> Transport:
    return OpenAITransport(provider, key) if provider.url else anthropic_api.AnthropicTransport(key, model=provider.model)


class OpenAITransport(Transport):
    def __init__(self, provider: Provider, key: str):
        parts = urlsplit(provider.url)
        super().__init__(key, parts.netloc,
                         http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection)
        self.path = parts.path + "/chat/completions"
        self.provider, self.price = provider, provider.price
        self._plain = self._worked = False

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}"}

    def _body(self, instructions: str, message: str, schema: dict) -> dict:
        if self._plain:
            instructions += "\nAnswer with one JSON object and nothing else. It must fit this schema:\n" + json.dumps(schema)
        body = {"model": self.provider.model,
                "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": message}]}
        if not self._plain:
            body.update(self.provider.options, response_format={
                "type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}})
        return body

    def _checked(self, status, raw, retry_after) -> dict:
        # Not every service or model knows the extra fields. If the first request is refused, the next one goes
        # without them. The agent checks every answer anyway, so a looser format is safe.
        if status in (400, 422) and not self._worked:
            self._plain = True
        answer = super()._checked(status, raw, retry_after)
        self._worked = True
        return answer

    def _read(self, answer: dict) -> str:
        usage = answer.get("usage") or {}
        self.tokens_in += usage.get("prompt_tokens") or 0
        self.tokens_out += usage.get("completion_tokens") or 0
        choice = answer["choices"][0]
        if choice["finish_reason"] != "stop":       # cut off or blocked
            raise TransportError(f"stopped early: {choice['finish_reason']}")
        text = choice["message"].get("content")
        if not text:
            raise TransportError("refused" if choice["message"].get("refusal") else "empty answer")
        # Without a fixed format, models like to wrap the JSON in chatter.
        return text[text.find("{"):text.rfind("}") + 1] if self._plain else text
