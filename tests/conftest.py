"""Shared fixtures: a local HTTP server that plays the model API, and a throwaway key file."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from calloff_agent import keys

ANSWER = {"intent": "call_off", "confidence": 0.9, "language": "en", "flags": [], "eta_minutes": None,
          "reason": "sick", "named_guard": None}


def reply(text, stop="end_turn", tokens=(1000, 200)):
    """What the API sends back. Thinking comes first, so code must look for the text and not take item one."""
    return 200, {"content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": text}],
                 "stop_reason": stop, "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]}}


@pytest.fixture
def api():
    """A local server. Set .answer to (status, body) or to a function of the request; read .requests afterwards."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.requests.append((self.path, dict(self.headers), body))
            status, answer = server.answer(body) if callable(server.answer) else server.answer
            raw = json.dumps(answer).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Location", "/elsewhere")
                self.end_headers()
                for i in range(0, len(raw), 20):
                    self.wfile.write(raw[i:i + 20])
                    self.wfile.flush()
                    time.sleep(server.pause)
            except OSError:
                pass        # the client gave up, which is what some tests want

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.answer, server.pause = [], reply(json.dumps(ANSWER)), 0
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(keys, "KEY_FILE", tmp_path / ".env")
    return tmp_path / ".env"
