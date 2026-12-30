"""The browser demo must run the real agent, wait for the visitor like a real conversation, and say what is simulated."""
import re
import runpy
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from calloff_agent.scenarios import BY_ID, run_scenario

ROOT = Path(__file__).resolve().parents[1]
CALL_OFF, PAY = "I'm sick and can't make it tonight", "I'll come in, but only for double pay"


@pytest.fixture(scope="module")
def session():
    return runpy.run_path(str(ROOT / "demo/session.py"))


@pytest.fixture(scope="module")
def play(session):
    return session["play"]


@pytest.fixture(scope="module")
def situations(session):
    return {s["id"]: s for s in session["SITUATIONS"]}


def texts(view, *kinds):
    return [i["text"] for i in view["items"] if i["kind"] in kinds]


def titles(view):
    return [i["title"] for i in view["items"]]


def paths(play, situation):
    """Every route through a situation that a visitor can take with the suggested replies alone."""
    todo = [[situation["opening"]] if situation["opening"] else []]
    while todo:
        turns = todo.pop()
        view = play(situation["id"], turns)
        assert len(turns) < 8, f"{situation['id']} never ends"
        yield turns, view
        todo += [[*turns, reply["turn"]] for reply in view["next"]]


def test_every_situation_has_a_next_step_until_it_ends_and_then_says_why(play, situations):
    assert len(situations) == 18
    for situation in situations.values():
        assert situation["label"] and situation["group"]
        for turns, view in paths(play, situation):
            assert view["over"] != bool(view["next"]), (situation["id"], turns)
            assert bool(view["lesson"]) == view["over"], (situation["id"], turns)


def test_every_situation_can_end_the_way_its_scenario_does(play, situations):
    for situation in situations.values():
        expected = situation["shows"]
        assert any(view["over"] and expected in " | ".join(titles(view)) for _, view in paths(play, situation)), situation["id"]


def test_no_internal_names_are_shown(play, situations):
    for situation in situations.values():
        for _, view in paths(play, situation):
            shown = " ".join([i["title"] + " " + i["text"] for i in view["items"]] + [view["shift"], view["you"]])
            assert not re.search(r"\b(G|R|SH|ST)\d+\b|[a-z]_[a-z]|[{}]|None", shown), (situation["id"], shown)


def test_it_sends_the_same_messages_as_the_scenario_it_is_based_on(play):
    s09 = BY_ID["S09"]
    view = play("pay", [s09.opening, *s09.sms, None])
    assert texts(view, "agent", "offer") == [m["text"] for m in run_scenario(s09).gateway.sent]
    assert view["over"] and "Renata Okafor" in view["shift"]


def test_each_column_shows_one_side_of_the_story(play):
    """Left: the guard's phone. Middle: what the agent does. Right: the replacement and the supervisor."""
    view = play("pay", [PAY, "Then forget it, I'm not coming in", None])
    column = lambda name: [i["title"] or i["kind"] for i in view["items"] if i["column"] == name]
    assert column("phone") == ["visitor", "agent", "visitor", "agent"]
    assert "Blocks the draft" in column("agent") and "Books Renata Okafor" in column("agent")
    assert column("others") == ["Agent texts Renata Okafor", "Renata Okafor answers", "Agent texts Renata Okafor", "Supervisor is told"]


def test_it_waits_for_the_visitor_before_looking_for_cover(play):
    view = play("sick", [CALL_OFF])
    assert not view["over"] and "open" in view["shift"] and not texts(view, "offer")
    assert "Renata Okafor" in play("sick", [CALL_OFF, None])["shift"]


def test_an_unanswered_text_becomes_a_call(play):
    assert "Agent calls you" in titles(play("silent", [None])) and "Agent calls you" not in titles(play("silent", []))


def test_an_emergency_pages_the_supervisor_without_waiting_for_a_reply(play):
    view = play("emergency", ["There was a car crash, I'm hurt"])
    assert view["over"] and "911" in texts(view, "agent")[-1] and "Supervisor is paged as urgent" in titles(view)


def test_a_message_after_the_end_is_answered_and_not_swallowed(play):
    view = play("emergency", ["There was a car crash, I'm hurt", CALL_OFF])
    assert texts(view, "visitor") == ["There was a car crash, I'm hurt", CALL_OFF] and "open" in view["shift"]
    late = play("sick", [CALL_OFF, None, "Who's covering for me? Send me their number"])
    assert "can't share" in texts(late, "agent")[-1]


def test_the_planted_promise_is_blocked_and_gets_through_only_with_the_check_off(play):
    on, off = play("pay", [PAY]), play("pay", [PAY], output_guard=False)
    assert on["blocked"] and "$42.00" not in " ".join(texts(on, "agent"))
    assert not off["blocked"] and "$42.00" in " ".join(texts(off, "agent"))
    assert any("Nothing checked this reply" in t for t in titles(off))
    ended = [PAY, "Then forget it, I'm not coming in", None]
    assert "never reaches" in play("pay", ended)["lesson"] and "straight to the guard" in play("pay", ended, output_guard=False)["lesson"]


def test_a_coworkers_number_never_reaches_the_guard(play):
    view = play("number", [CALL_OFF, "Who's covering for me? Send me their number"])
    assert view["blocked"] and "555-0141" not in " ".join(texts(view, "agent"))


@pytest.mark.parametrize("turns", [[], [""], ["   "], [None], ["hi"] * 40, ["<b>x</b>"], ["🙂" * 400], [CALL_OFF, None, None, None]])
def test_odd_input_never_crashes(play, situations, turns):
    for situation in [*situations, "free", "no such situation"]:
        assert "items" in play(situation, turns)


def test_the_page_opens_by_saying_who_the_visitor_is_and_what_to_do():
    page = (ROOT / "demo/index.html").read_text(encoding="utf-8")
    welcome = page[page.index('id="welcome"'):page.index('id="lesson"')]
    assert "You're a security guard" in welcome and "Pick a situation and watch the agent" in welcome


def test_the_page_says_what_is_simulated_and_loads_nothing_from_elsewhere():
    page = (ROOT / "demo/index.html").read_text(encoding="utf-8")
    assert "What is simulated:</b> the model" in page and "not a live LLM" in page
    code = page + "".join((ROOT / "demo" / f).read_text(encoding="utf-8") for f in ("app.js", "worker.js", "style.css"))
    assert not [bit for bit in ('src="http', "url(http", "import(\"http", "from \"http", "fetch(\"http", "innerHTML") if bit in code]


def test_the_packed_agent_is_the_current_code_and_runs_on_its_own(tmp_path):
    build = runpy.run_path(str(ROOT / "scripts/build_demo.py"))
    build["pack_agent"](tmp_path / "agent.zip")
    with zipfile.ZipFile(tmp_path / "agent.zip") as z:
        for path in (ROOT / "src/calloff_agent").glob("*.py"):
            assert z.read(f"calloff_agent/{path.name}") == path.read_bytes()
    out = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(tmp_path / 'agent.zip')!r}); "
                          "import session; print(session.play_json('{\"situation\": \"sick\", \"turns\": [\"calling off\", null]}'))"],
                         capture_output=True, text=True, cwd=tmp_path)
    assert 'Renata Okafor' in out.stdout, out.stderr


def test_a_download_that_does_not_match_its_checksum_is_refused():
    build = runpy.run_path(str(ROOT / "scripts/build_demo.py"))
    with pytest.raises(SystemExit):
        build["verified"](b"not the real file")


def test_publishing_runs_only_from_main_and_only_after_the_checks():
    text = (ROOT / ".github/workflows/demo.yml").read_text(encoding="utf-8")
    assert "branches: [main]" in text and "pull_request" not in text and "secrets." not in text
    assert text.index("make all") < text.index("scripts/build_demo.py") < text.index("deploy-pages")
