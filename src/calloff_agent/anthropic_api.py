"""Anthropic Messages API adapter. HTTPS, timeouts and errors live in `transport.py`.

Request shape: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
"""
from __future__ import annotations

import http.client

from .transport import Transport, TransportError

MODEL = "claude-haiku-5-5"
# Dollars per million tokens, for prompts up to 100,000 tokens. Checked 2026-12-28:
# https://platform.claude.com/docs/en/about-claude/pricing
PRICE_IN, PRICE_OUT = 0.10, 0.50
MAX_TOKENS = 1024           # the answer is short; the rest is room for the model to think first

KEY_NAME = "ANTHROPIC_API_KEY"


class AnthropicTransport(Transport):
    path = "/v1/messages"

    def __init__(self, key: str, *, model: str = MODEL, host: str = "api.anthropic.com",
                 connection=http.client.HTTPSConnection):
        super().__init__(key, host, connection)
        self.model = model
        self.price = (PRICE_IN, PRICE_OUT) if model == MODEL else None

    def _headers(self) -> dict:
        return {"x-api-key": self._key, "anthropic-version": "2026-10-21"}

    def _body(self, instructions: str, message: str, schema: dict) -> dict:
        return {"model": self.model, "max_tokens": MAX_TOKENS, "system": instructions,
                "messages": [{"role": "user", "content": message}],
                "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}}}

    def _read(self, answer: dict) -> str:
        self.tokens_in += answer["usage"]["input_tokens"]
        self.tokens_out += answer["usage"]["output_tokens"]
        if answer["stop_reason"] != "end_turn":     # cut off, refused, or not in the format we asked for
            raise TransportError(f"stopped early: {answer['stop_reason']}")
        return "".join(block["text"] for block in answer["content"] if block["type"] == "text")
