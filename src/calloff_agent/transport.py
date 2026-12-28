"""One HTTPS request to a model API, with a hard deadline. Shared by both provider adapters.

An adapter supplies three things: its headers, its request body and how to read the answer.
"""
from __future__ import annotations

import http.client
import json
import queue
import threading
from typing import Callable, Optional

from .llm import LLMTimeout


class TransportError(Exception):
    def __init__(self, text: str, status: Optional[int] = None, retry_after: Optional[int] = None):
        super().__init__(text)
        self.status, self.retry_after = status, retry_after


class Transport:
    """One request, one answer, no retries. Adds up what the service says each call used."""

    path = ""
    price: Optional[tuple] = None       # dollars per million tokens, (in, out). None if unknown

    def __init__(self, key: str, host: str, connection=http.client.HTTPSConnection):
        self._key, self._host, self._connection = key, host, connection
        self.tokens_in = self.tokens_out = 0
        self.last_error: Optional[str] = None       # for a person to read, with the key removed

    def __call__(self, *, instructions: str, message: str, timeout: float, schema: dict) -> str:
        body = self._body(instructions, message, schema)
        try:
            return self._read(self._checked(*_within(timeout, lambda: self._post(body, timeout))))
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}".replace(self._key, "[key]")
            raise

    def _headers(self) -> dict:
        raise NotImplementedError

    def _body(self, instructions: str, message: str, schema: dict) -> dict:
        raise NotImplementedError

    def _read(self, answer: dict) -> str:
        raise NotImplementedError

    def _post(self, body: dict, timeout: float) -> tuple:
        # http.client never follows a redirect, so the key only ever goes to this host.
        conn = self._connection(self._host, timeout=timeout)
        try:
            conn.request("POST", self.path, json.dumps(body).encode(), {"content-type": "application/json", **self._headers()})
            response = conn.getresponse()
            return response.status, response.read(), response.getheader("retry-after")
        finally:
            conn.close()

    def _checked(self, status: int, raw: bytes, retry_after: Optional[str]) -> dict:
        if status == 200:
            return json.loads(raw)
        try:
            answer = json.loads(raw)
            why = (answer[0] if isinstance(answer, list) else answer)["error"]
            why = why["message"] if isinstance(why, dict) else str(why)
        except (ValueError, LookupError, TypeError):
            why = "no explanation given"
        raise TransportError(f"HTTP {status}: {why}".replace(self._key, "[key]"), status,
                        int(retry_after) if (retry_after or "").isdecimal() else None)

    def cost(self) -> Optional[float]:
        """Dollars, for the calls that came back. One that timed out may still be billed; the service has the final figure."""
        return (self.tokens_in * self.price[0] + self.tokens_out * self.price[1]) / 1_000_000 if self.price else None


def _within(seconds: float, work: Callable[[], tuple]) -> tuple:
    """Run `work`, but stop waiting after `seconds` in total. A network timeout alone restarts with every byte received."""
    done: queue.Queue = queue.Queue()

    def run():
        try:
            done.put((work(), None))
        except Exception as e:
            done.put((None, e))

    threading.Thread(target=run, daemon=True).start()
    try:
        result, error = done.get(timeout=seconds)
    except queue.Empty:
        raise LLMTimeout(f"no answer within {seconds} seconds") from None
    if error:
        raise error
    return result
