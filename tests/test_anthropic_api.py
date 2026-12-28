"""Anthropic adapter: request shape, deadline, key storage and the smoke test.

A local server plays the API, so these run offline with no key. They verify our
side of the contract; `reports/live-runs/` holds the evidence from the real one.
"""
import csv
import http.client
import json
import stat
import time
from pathlib import Path

import pytest
from conftest import ANSWER, reply

from calloff_agent import anthropic_api, cli, keys
from calloff_agent.llm import INTENTS, REASONS, LLMTimeout
from calloff_agent.real_llm import CLASSIFY_SCHEMA, RealLLM
from calloff_agent.scenarios import SCENARIOS
from calloff_agent.transport import TransportError

KEY = "sk-ant-FAKE-KEY-123"
NAME = anthropic_api.KEY_NAME


def sender(api):
    return anthropic_api.AnthropicTransport(KEY, host=f"127.0.0.1:{api.server_port}", connection=http.client.HTTPConnection)


def ask(send, timeout=5):
    return send(instructions="Classify.", message="cant come in", timeout=timeout, schema=CLASSIFY_SCHEMA)


# ---------------------------------------------------------------- the request and the answer
def test_the_request_has_the_shape_the_api_documents(api):
    assert json.loads(ask(sender(api))) == ANSWER
    path, headers, body = api.requests[0]
    headers = {k.lower(): v for k, v in headers.items()}
    assert path == "/v1/messages" and headers["x-api-key"] == KEY and headers["anthropic-version"] == "2026-10-21"
    assert body["model"] == "claude-haiku-5-5" and body["system"] == "Classify."
    assert body["messages"] == [{"role": "user", "content": "cant come in"}]
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": CLASSIFY_SCHEMA}
    assert not {"temperature", "top_p", "top_k"} & set(body)       # this model rejects them


def test_the_answer_format_allows_exactly_what_the_agent_accepts():
    fields = CLASSIFY_SCHEMA["properties"]
    assert set(fields["intent"]["enum"]) == INTENTS and set(CLASSIFY_SCHEMA["required"]) == set(fields) == set(ANSWER)
    assert set(fields["reason"]["anyOf"][0]["enum"]) == REASONS
    assert CLASSIFY_SCHEMA["additionalProperties"] is False


@pytest.mark.parametrize("stop", ["max_tokens", "refusal", "schema_enforcement_failed"])
def test_an_answer_that_stopped_early_is_an_error_even_if_it_can_be_read(api, stop):
    api.answer = reply(json.dumps(ANSWER), stop=stop)
    send = sender(api)
    with pytest.raises(TransportError, match=stop):
        ask(send)
    assert send.cost() > 0         # it was still billed


@pytest.mark.parametrize("status", [401, 429, 500, 529])
def test_an_error_from_the_service_is_raised_without_the_key(api, status):
    api.answer = status, {"type": "error", "error": {"type": "some_error", "message": f"rejected {KEY}"}}
    with pytest.raises(TransportError, match=str(status)) as caught:
        ask(sender(api))
    assert KEY not in str(caught.value)


def test_a_redirect_is_refused_so_the_key_never_follows_it(api):
    api.answer = 302, {}
    with pytest.raises(TransportError, match="302"):
        ask(sender(api))
    assert len(api.requests) == 1


# ---------------------------------------------------------------- the time limit
def test_a_silent_service_is_cut_off_at_the_limit(api):
    api.answer = lambda body: time.sleep(1.5) or reply("{}")
    start = time.monotonic()
    with pytest.raises((LLMTimeout, TimeoutError)):
        ask(sender(api), timeout=0.3)
    assert time.monotonic() - start < 1


def test_a_service_that_trickles_its_answer_is_cut_off_too(api):
    """An ordinary network timeout restarts with every byte that arrives, so this one would never trigger it."""
    api.pause = 0.15
    start = time.monotonic()
    with pytest.raises(LLMTimeout):
        ask(sender(api), timeout=0.5)
    assert time.monotonic() - start < 1


# ---------------------------------------------------------------- the cost
def test_cost_uses_the_tokens_the_service_reports(api):
    send = sender(api)
    ask(send)
    ask(send)
    assert send.cost() == pytest.approx((2000 * 0.10 + 400 * 0.50) / 1_000_000)


# ---------------------------------------------------------------- the key
def test_a_saved_key_is_private_and_can_be_read_back(key_file):
    assert keys.load_key(NAME) is None
    keys.save_key(f"  {KEY}\n", NAME)
    assert keys.load_key(NAME) == KEY and stat.S_IMODE(key_file.stat().st_mode) == 0o600


def test_saving_a_key_keeps_the_other_lines(key_file):
    key_file.write_text("OTHER=1\nANTHROPIC_API_KEY=old\n")
    keys.save_key(KEY, NAME)
    assert keys.load_key(NAME) == KEY and "OTHER=1" in key_file.read_text() and "old" not in key_file.read_text()


@pytest.mark.parametrize("bad", ["", "two words", "ключ", "a\nb"])
def test_a_key_that_cannot_be_right_is_refused_without_repeating_it(key_file, bad):
    with pytest.raises(ValueError) as caught:
        keys.save_key(bad, NAME)
    assert not key_file.exists() and (not bad or bad not in str(caught.value))


def test_the_key_file_is_in_the_project_and_git_ignores_it():
    root = Path(__file__).resolve().parents[1]
    assert keys.KEY_FILE == root / ".env" and ".env" in (root / ".gitignore").read_text().splitlines()


# ---------------------------------------------------------------- the five-message trial
def play_model(body):
    """Reads every message as a call-off and repeats the approved wording as its draft."""
    data = json.loads(body["messages"][0]["content"])
    return reply(json.dumps(ANSWER if "guard_message" in data else {"text": data["approved_message"]}))


@pytest.fixture
def trial(api, key_file, monkeypatch):
    key_file.write_text(f"ANTHROPIC_API_KEY={KEY}\n")
    monkeypatch.setattr(cli, "AnthropicTransport", lambda key: sender(api))
    api.answer = play_model
    return api


def test_the_trial_shows_five_readings_and_the_real_cost(trial, capsys):
    assert cli.main(["try-live"]) == 0
    out = capsys.readouterr().out
    assert all(text in out for text in cli.TRIAL) and len(cli.TRIAL) == 5
    assert out.count("Model read it as: call_off") == 5
    assert f"{len(trial.requests)} calls" in out and "$0.0020" in out         # 10 calls x (1000 in, 200 out)
    assert KEY not in out


def test_the_trial_stops_at_the_first_failure_and_says_why(trial, capsys):
    trial.answer = 401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
    assert cli.main(["try-live"]) == 1
    out = capsys.readouterr().out
    assert "401" in out and "invalid x-api-key" in out and len(trial.requests) == 3        # one message, three tries


def test_the_trial_without_a_key_calls_nothing(api, key_file, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    monkeypatch.setattr(cli, "AnthropicTransport", lambda key: pytest.fail("called the service without a key"))
    assert cli.main(["try-live"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_the_trial_asks_for_a_missing_key_once_and_saves_it(api, key_file, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt: KEY)
    monkeypatch.setattr(cli, "AnthropicTransport", lambda key: sender(api))
    api.answer = play_model
    assert cli.main(["try-live"]) == 0
    assert keys.load_key(NAME) == KEY and KEY not in capsys.readouterr().out


def test_trial_messages_are_not_from_the_labeled_set_or_the_scenarios():
    """The 130 labeled messages are held out. Trying the prompt on them first would contaminate the score."""
    exam = (Path(__file__).resolve().parents[1] / "data/labeled_messages.csv").read_text(encoding="utf-8-sig")
    assert not [t for t in cli.TRIAL if t in exam or t in {s.opening for s in SCENARIOS}]


def test_the_prompt_quotes_no_labeled_message():
    path = Path(__file__).resolve().parents[1] / "data/labeled_messages.csv"
    seen = []
    RealLLM(lambda **request: seen.append(request["instructions"])).complete(
        "classify", {"message": "x", "default_language": "en", "state": "open"})
    with path.open(encoding="utf-8-sig") as f:
        # One and two word messages such as "ok" and "late" are ordinary words, so they can't be told apart.
        messages = [r["message"].lower() for r in csv.DictReader(f) if len(r["message"].split()) > 2]
    assert len(messages) > 100 and not [m for m in messages if m in seen[0].lower()]
