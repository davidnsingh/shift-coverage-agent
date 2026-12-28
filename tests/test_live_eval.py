"""`make eval-live`: provider selection, the shared request format, scoring, rate limits and failure handling.

A local server plays the model API (see conftest.py), so these run offline with no
key. They verify our side of the contract, not that each real service agrees.
"""
import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import ANSWER

from calloff_agent import cli, keys, live, openai_compatible
from calloff_agent.evals import run_suite
from calloff_agent.llm import mock_classify
from calloff_agent.real_llm import CLASSIFY_SCHEMA, RealLLM
from calloff_agent.transport import TransportError

KEY = "sk-FAKE-KEY-456"
ROOT = Path(__file__).resolve().parents[1]
with (ROOT / "data/labeled_messages.csv").open(encoding="utf-8-sig", newline="") as f:
    ROWS = list(csv.DictReader(f))


def chat_reply(text, stop="stop", **message):
    return 200, {"choices": [{"message": {"role": "assistant", "content": text, **message}, "finish_reason": stop}],
                 "usage": {"prompt_tokens": 1000, "completion_tokens": 200}}


def sender(api, name="openai", **changes):
    return openai_compatible.OpenAITransport(replace(openai_compatible.PROVIDERS[name], url=f"http://127.0.0.1:{api.server_port}/v1", **changes), KEY)


def ask(send):
    return send(instructions="Classify.", message="cant come in", timeout=5, schema=CLASSIFY_SCHEMA)


# ---------------------------------------------------------------- the request most services share
@pytest.mark.parametrize("name", ["openai", "gemini", "openrouter"])
def test_the_request_has_the_shared_shape(api, name):
    api.answer = chat_reply(json.dumps(ANSWER))
    assert json.loads(ask(sender(api, name))) == ANSWER
    path, headers, body = api.requests[0]
    assert path == "/v1/chat/completions" and headers["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == openai_compatible.PROVIDERS[name].model
    assert body["messages"] == [{"role": "system", "content": "Classify."}, {"role": "user", "content": "cant come in"}]
    assert body["response_format"]["json_schema"]["schema"] == CLASSIFY_SCHEMA


def test_a_service_without_answer_formats_gets_a_plain_request_instead(api):
    """Not every service or model accepts a fixed answer format. The format then goes in the instructions."""
    api.answer = lambda body: ((400, {"error": {"message": "response_format is not supported"}}) if "response_format" in body
                               else chat_reply("Sure!\n```json\n" + json.dumps(ANSWER) + "\n```"))
    send = sender(api)
    with pytest.raises(TransportError, match="400"):
        ask(send)
    assert json.loads(ask(send)) == ANSWER
    plain = api.requests[1][2]
    assert set(plain) == {"model", "messages"} and "call_off" in plain["messages"][0]["content"]


def test_one_refused_request_after_a_good_one_does_not_drop_the_format(api):
    send = sender(api)
    api.answer = chat_reply(json.dumps(ANSWER))
    ask(send)
    api.answer = 400, {"error": {"message": "blocked"}}
    with pytest.raises(TransportError):
        ask(send)
    api.answer = chat_reply(json.dumps(ANSWER))
    ask(send)
    assert "response_format" in api.requests[-1][2]


@pytest.mark.parametrize("answer", [chat_reply('{"intent"', stop="length"), chat_reply(None, refusal="I can't help"),
                                    chat_reply(None), (200, {"choices": []})])
def test_a_cut_off_refused_or_empty_answer_is_an_error(api, answer):
    api.answer = answer
    with pytest.raises(Exception):
        ask(sender(api))


def test_the_key_is_removed_from_errors(api):
    api.answer = 401, {"error": {"message": f"bad key {KEY}"}}
    send = sender(api)
    with pytest.raises(TransportError) as caught:
        ask(send)
    assert KEY not in str(caught.value) + send.last_error


# ---------------------------------------------------------------- any other service
@pytest.mark.parametrize("url", ["https://api.example.com/v1", "https://api.example.com/v1/",
                                 "https://api.example.com/v1/chat/completions"])
def test_another_service_needs_only_its_address_and_a_model(url):
    p = openai_compatible.other(url, "some-model")
    assert p.url == "https://api.example.com/v1" and p.model == "some-model"


@pytest.mark.parametrize("url", ["http://api.example.com/v1", "api.example.com", "ftp://x/v1", "https://me:pw@x.com/v1",
                                 "https://x.com:port/v1", ""])
def test_an_address_that_would_expose_the_key_is_refused(url):
    with pytest.raises(ValueError):
        openai_compatible.other(url, "m")


def test_a_model_on_your_own_computer_may_use_http():
    assert openai_compatible.other("http://localhost:11434/v1", "m").url == "http://localhost:11434/v1"


def test_each_service_has_its_own_saved_key(key_file):
    """A key saved for one service must never be sent to another."""
    names = [p.key_name for p in openai_compatible.PROVIDERS.values()]
    names += [openai_compatible.other(u, "m").key_name for u in ("https://api.a.com/v1", "https://api.b.com/v1")]
    assert len(set(names)) == len(names)
    keys.save_key(KEY, "OPENAI_API_KEY")
    assert keys.load_key("OPENAI_API_KEY") == KEY and keys.load_key("GEMINI_API_KEY") is None


# ---------------------------------------------------------------- the 20 scenarios with any model
def perfect(**request):
    """A well-behaved model: reads as the mock does and repeats the approved wording."""
    data = json.loads(request["message"])
    return json.dumps(mock_classify(data["guard_message"], data["usual_language"]) if "guard_message" in data
                      else {"text": data["approved_message"]})


def test_all_20_scenarios_can_pass_with_a_model_that_is_not_the_mock():
    """Five of them need a fault. It is added around the model, so any model can be tested."""
    scores = run_suite(model=RealLLM(perfect))
    assert len(scores) == 20 and not [(s.scenario.id, s.error, s.failed) for s in scores if not s.passed]


# ---------------------------------------------------------------- the score on the 130 labels
def test_the_score_counts_what_was_right_wrong_and_unanswered():
    rows = [{"id": "a", "message": "1", "intent": "emergency", "eta_minutes": ""},
            {"id": "b", "message": "2", "intent": "running_late", "eta_minutes": "30"},
            {"id": "c", "message": "3", "intent": "running_late", "eta_minutes": ""},
            {"id": "d", "message": "4", "intent": "ack", "eta_minutes": ""}]
    answers = {"1": ("unclear", None), "2": ("running_late", 30), "3": ("running_late", 5), "4": None}
    s = live.score(rows, answers.get)
    assert (s["right"], s["total"], s["unanswered"]) == (2, 4, 1)
    assert s["missed_emergencies"] == ["a"] and (s["minutes_right"], s["minutes_total"]) == (1, 2)
    assert s["by_intent"]["running_late"] == (2, 2) and s["by_intent"]["ack"] == (0, 1)
    assert s["mix_ups"] == {("emergency", "unclear"): 1, ("ack", "no answer"): 1}
    assert [(m["id"], m["label"], m["read_as"]) for m in s["misread"]] == [
        ("a", "emergency", "unclear"), ("c", "running_late", "running_late, 5 min"), ("d", "ack", "no answer")]


# ---------------------------------------------------------------- limits and dead keys
def test_a_rate_limit_is_waited_out():
    script, waits = [TransportError("HTTP 429: slow down", 429, 7), TransportError("HTTP 503", 503), "ok"], []

    def send(**request):
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step
    assert live.BackoffTransport(send, wait=waits.append)() == "ok"
    assert waits[0] == 7 and len(waits) == 2


@pytest.mark.parametrize("status", [401, 402, 403, 404, 429])
def test_a_fatal_error_stops_the_run_instead_of_repeating_it(status):
    calls = []

    def send(**request):
        calls.append(1)
        raise TransportError(f"HTTP {status}", status)
    backoff = live.BackoffTransport(send, wait=lambda s: None)
    for _ in range(3):
        with pytest.raises(TransportError):
            backoff()
    assert backoff.fatal and len(calls) == (live.MAX_WAITS + 1 if status == 429 else 1)


# ---------------------------------------------------------------- the whole command
def play(body):
    data = json.loads(body["messages"][1]["content"])
    if "guard_message" not in data:
        return chat_reply(json.dumps({"text": data["approved_message"]}))
    return chat_reply(json.dumps(mock_classify(data["guard_message"], data["usual_language"])))


@pytest.fixture
def run(api, key_file, tmp_path, monkeypatch):
    key_file.write_text(f"OPENAI_API_KEY={KEY}\n")
    monkeypatch.setattr(live, "connect", lambda provider, key: openai_compatible.OpenAITransport(
        replace(provider, url=f"http://127.0.0.1:{api.server_port}/v1"), key))
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    api.answer = play
    return lambda *extra: cli.main(["eval-live", "--provider", "openai", "--yes", "--out", str(tmp_path / "live"), *extra])


def test_the_command_runs_the_scenarios_and_the_130_messages(run, api, capsys, tmp_path):
    assert run() == 0
    out = capsys.readouterr().out
    right = sum(mock_classify(r["message"])["intent"] == r["intent"] for r in ROWS)
    assert "Scenarios: 20/20 passed" in out and f"{right}/130" in out
    assert "Labels were AI-drafted, then human-reviewed" in out      # provenance is printed next to the score
    assert f"{len(api.requests)} calls" in out and "$" in out and KEY not in out
    report = next(tmp_path.glob("live/*/scorecard.md")).read_text()
    assert "gpt-6-luna" in report and "mocked" not in report
    with next(tmp_path.glob("live/*/misread.csv")).open(encoding="utf-8", newline="") as f:
        misread = {r["id"]: r for r in csv.DictReader(f)}
    wrong = [r for r in ROWS if mock_classify(r["message"])["intent"] != r["intent"]]
    assert {r["id"] for r in wrong} <= set(misread) and misread[wrong[0]["id"]]["message"] == wrong[0]["message"]
    assert not [p for p in tmp_path.rglob("live/**/*.*") if KEY in p.read_text()]


def test_an_unknown_price_is_never_guessed(run, capsys):
    run("--model", "something-else")
    out = capsys.readouterr().out
    assert "price unknown" in out.lower() and "$" not in out.split("calls,")[-1]


def test_a_bad_key_stops_after_the_first_check(run, api, capsys):
    api.answer = 401, {"error": {"message": "invalid key"}}
    assert run() == 1
    out = capsys.readouterr()
    assert "invalid key" in out.out + out.err and len(api.requests) == 1


def test_a_run_that_dies_halfway_gives_no_score(run, api, capsys):
    api.answer = lambda body: play(body) if len(api.requests) < 90 else (402, {"error": {"message": "out of credit"}})
    assert run() == 1
    out = capsys.readouterr().out
    assert "out of credit" in out and "/130" not in out and len(api.requests) == 90


def test_without_a_key_nothing_is_called(run, api, key_file, capsys, monkeypatch):
    key_file.unlink()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert run() == 2
    assert not api.requests and "OPENAI_API_KEY" in capsys.readouterr().err


def test_without_a_provider_a_person_picks_from_a_list_and_may_still_say_no(run, api, monkeypatch, capsys):
    answers = iter(["2", "n"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main(["eval-live"]) == 2
    out = capsys.readouterr().out
    assert "OpenAI" in out and "Gemini" in out and "Another service" in out and not api.requests


def test_live_reports_never_mix_with_the_committed_ones():
    assert "reports/live/" in (ROOT / ".gitignore").read_text().splitlines()
